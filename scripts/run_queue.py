#!/usr/bin/env python3
"""并发消费任务队列，并从每条运行的账本生成批次账。"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RUN_TASK = PROJECT_ROOT / "scripts" / "run_task.py"
MULTIPLICITY_ALPHA = 0.05
sys.path.insert(0, str(PROJECT_ROOT))

from shijie.metrics.multiplicity import benjamini_hochberg  # noqa: E402


FIVE_VALUES = (
    "sig_pos",
    "sig_neg",
    "null",
    "conditional",
    "cannot_identify",
)

CONCEPT_SUFFIXES = ("_says", "_count", "_per_10k")
SelectionCombination = tuple[str, str, str]


@dataclass(frozen=True)
class QueueItem:
    line_no: int
    task_key: str
    payload: dict[str, Any] | None
    parse_error: str | None = None


def _positive_int(raw: str) -> int:
    value = int(raw)
    if value < 1:
        raise argparse.ArgumentTypeError("必须大于等于 1")
    return value


def _nonnegative_int(raw: str) -> int:
    value = int(raw)
    if value < 0:
        raise argparse.ArgumentTypeError("必须大于等于 0")
    return value


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="消费 JSONL 任务队列，逐条调用 run_task.py 的 --params-json 真实轨",
        epilog=(
            "重跑时会读取输出目录的 batch.jsonl；账本仍有 ARCHIVE 事件的成功 task_key "
            "默认跳过，error 会重试。--offset/--limit 按队列非空行选择分片。"
        ),
    )
    parser.add_argument("queue", type=Path, help="queue/<batch_id>.jsonl")
    parser.add_argument("--model", choices=("scripted", "deepseek"))
    parser.add_argument("--script", type=Path, help="scripted 模型的 YAML 脚本")
    parser.add_argument("--concurrency", type=_positive_int, default=5)
    parser.add_argument("--limit", type=_nonnegative_int)
    parser.add_argument("--offset", type=_nonnegative_int, default=0)
    parser.add_argument(
        "--select",
        choices=("rank", "diverse"),
        default="rank",
        help="rank 保持队列顺序；diverse 按 rank_score 与概念/y 硬配额选取",
    )
    parser.add_argument("--max-per-concept", type=_positive_int)
    parser.add_argument("--max-per-outcome", type=_positive_int)
    parser.add_argument(
        "--exclude-batches",
        type=Path,
        nargs="+",
        default=[],
        metavar="BATCH_DIR",
        help="从历史批次账排除已执行的 (x, y, sample_domain) 组合",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只向 stdout 输出选中的 JSONL，不创建批次目录或执行任务",
    )
    parser.add_argument(
        "--out",
        type=Path,
        help="批次账目录；默认 docs/rounds/<队列文件名去后缀>",
    )
    args = parser.parse_args()
    if not args.dry_run and args.model is None:
        parser.error("非 dry-run 必须提供 --model")
    if not args.dry_run and args.model == "scripted" and args.script is None:
        parser.error("--model scripted 必须提供 --script")
    if args.model == "deepseek" and args.script is not None:
        parser.error("--model deepseek 不使用 --script")
    if args.select == "diverse":
        if args.limit is None:
            parser.error("--select diverse 必须提供 --limit")
        if args.max_per_concept is None or args.max_per_outcome is None:
            parser.error(
                "--select diverse 必须同时提供 --max-per-concept 和 --max-per-outcome"
            )
    elif args.max_per_concept is not None or args.max_per_outcome is not None:
        parser.error("概念/y 配额只用于 --select diverse")
    return args


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _read_queue(path: Path) -> list[QueueItem]:
    items: list[QueueItem] = []
    seen: set[str] = set()
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            items.append(
                QueueItem(
                    line_no=line_no,
                    task_key=f"line_{line_no}",
                    payload=None,
                    parse_error=f"JSON 无效：{exc}",
                )
            )
            continue
        if not isinstance(payload, dict):
            items.append(
                QueueItem(
                    line_no=line_no,
                    task_key=f"line_{line_no}",
                    payload=None,
                    parse_error="队列行顶层必须是对象",
                )
            )
            continue
        task_key = payload.get("task_key")
        if not isinstance(task_key, str) or not task_key:
            items.append(
                QueueItem(
                    line_no=line_no,
                    task_key=f"line_{line_no}",
                    payload=None,
                    parse_error="缺少非空 task_key",
                )
            )
            continue
        if task_key in seen:
            raise ValueError(f"task_key 重复：{task_key}（第 {line_no} 行）")
        seen.add(task_key)
        items.append(QueueItem(line_no=line_no, task_key=task_key, payload=payload))
    return items


def _concept_key(x_name: str) -> str:
    for suffix in CONCEPT_SUFFIXES:
        if x_name.endswith(suffix):
            return x_name.removesuffix(suffix)
    return x_name


def _selection_combination(item: QueueItem) -> SelectionCombination | None:
    if not isinstance(item.payload, dict):
        return None
    params = item.payload.get("generator_params")
    if not isinstance(params, dict):
        return None
    values = (params.get("x"), params.get("y"), params.get("sample_domain"))
    if not all(isinstance(value, str) and value for value in values):
        return None
    x_name, y_name, sample_domain = values
    assert isinstance(x_name, str)
    assert isinstance(y_name, str)
    assert isinstance(sample_domain, str)
    return x_name, y_name, sample_domain


def _required_selection_combination(
    item: QueueItem,
    *,
    source: str,
) -> SelectionCombination:
    combination = _selection_combination(item)
    if combination is None:
        raise ValueError(
            f"{source} 的 task_key={item.task_key} 缺少非空 x/y/sample_domain"
        )
    return combination


def _rank_score(item: QueueItem) -> float:
    if not isinstance(item.payload, dict):
        raise ValueError(f"task_key={item.task_key} 无法参与 diverse 选取")
    value = item.payload.get("rank_score")
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"task_key={item.task_key} 缺少数值 rank_score")
    return float(value)


def _select_items(
    items: list[QueueItem],
    *,
    method: str,
    offset: int,
    limit: int | None,
    max_per_concept: int | None = None,
    max_per_outcome: int | None = None,
) -> list[QueueItem]:
    if method == "rank":
        end = None if limit is None else offset + limit
        return items[offset:end]
    if method != "diverse":
        raise ValueError(f"未知批次选取方式：{method}")
    if limit is None or max_per_concept is None or max_per_outcome is None:
        raise ValueError("diverse 选取需要 limit、max_per_concept、max_per_outcome")

    ordered = sorted(items, key=lambda item: (-_rank_score(item), item.task_key))
    concept_counts: Counter[str] = Counter()
    outcome_counts: Counter[str] = Counter()
    selected: list[QueueItem] = []
    for item in ordered[offset:]:
        x_name, y_name, _ = _required_selection_combination(
            item,
            source="候选队列",
        )
        concept = _concept_key(x_name)
        if concept_counts[concept] >= max_per_concept:
            continue
        if outcome_counts[y_name] >= max_per_outcome:
            continue
        selected.append(item)
        concept_counts[concept] += 1
        outcome_counts[y_name] += 1
        if len(selected) >= limit:
            break
    return selected


def _load_excluded_combinations(
    batch_dirs: list[Path],
) -> set[SelectionCombination]:
    combinations: set[SelectionCombination] = set()
    for raw_batch_dir in batch_dirs:
        batch_dir = raw_batch_dir.resolve()
        batch_path = batch_dir / "batch.jsonl"
        queue_path = PROJECT_ROOT / "queue" / f"{batch_dir.name}.jsonl"
        if not batch_path.is_file():
            raise ValueError(f"历史批次账不存在：{batch_path}")
        if not queue_path.is_file():
            raise ValueError(f"历史批次对应队列不存在：{queue_path}")
        records = _load_results(batch_path)
        queue_by_key = {
            item.task_key: item
            for item in _read_queue(queue_path)
            if item.parse_error is None
        }
        executed_keys = {
            task_key
            for record in records
            for task_key in [record.get("task_key")]
            if isinstance(task_key, str) and task_key
        }
        for task_key in executed_keys:
            item = queue_by_key.get(task_key)
            if item is None:
                raise ValueError(
                    f"{batch_path} 的 task_key={task_key} 不在 {queue_path}"
                )
            combinations.add(
                _required_selection_combination(item, source=str(queue_path))
            )
    return combinations


def _exclude_items(
    items: list[QueueItem],
    combinations: set[SelectionCombination],
) -> tuple[list[QueueItem], int]:
    if not combinations:
        return items, 0
    kept: list[QueueItem] = []
    excluded_count = 0
    for item in items:
        if _selection_combination(item) in combinations:
            excluded_count += 1
        else:
            kept.append(item)
    return kept, excluded_count


def _load_results(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    records: list[dict[str, Any]] = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            record = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path} 第 {line_no} 行损坏：{exc}") from exc
        if not isinstance(record, dict):
            raise ValueError(f"{path} 第 {line_no} 行不是对象")
        records.append(record)
    return records


def _append_result(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
    with path.open("a", encoding="utf-8") as output:
        output.write(encoded)
        output.flush()
        os.fsync(output.fileno())


def _latest_results(
    records: list[dict[str, Any]],
    task_keys: set[str] | None = None,
) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for record in records:
        task_key = record.get("task_key")
        if not isinstance(task_key, str):
            continue
        if task_keys is None or task_key in task_keys:
            latest[task_key] = record
    return latest


def _run_dir(record: dict[str, Any]) -> Path | None:
    raw = record.get("run_dir")
    if isinstance(raw, str) and raw:
        path = Path(raw)
        return path if path.is_absolute() else PROJECT_ROOT / path
    run_id = record.get("run_id")
    if isinstance(run_id, str) and run_id:
        return PROJECT_ROOT / "runs" / run_id
    return None


def _load_ledger(run_dir: Path) -> list[dict[str, Any]]:
    ledger_path = run_dir / "ledger.jsonl"
    if not ledger_path.is_file():
        return []
    events: list[dict[str, Any]] = []
    for raw in ledger_path.read_text(encoding="utf-8").splitlines():
        if raw.strip():
            event = json.loads(raw)
            if isinstance(event, dict):
                events.append(event)
    return events


def _has_archive(record: dict[str, Any]) -> bool:
    run_dir = _run_dir(record)
    if run_dir is None:
        return False
    return any(event.get("event") == "ARCHIVE" for event in _load_ledger(run_dir))


def _successful_task_keys(records: list[dict[str, Any]]) -> set[str]:
    successful: set[str] = set()
    for task_key, record in _latest_results(records).items():
        if record.get("status") == "success" and _has_archive(record):
            successful.add(task_key)
    return successful


def _parse_run_id(stdout: str) -> str | None:
    for line in stdout.splitlines():
        if line.startswith("run_id="):
            value = line.removeprefix("run_id=").strip()
            return value or None
    return None


def _error_text(completed: subprocess.CompletedProcess[str]) -> str:
    text = completed.stderr.strip() or completed.stdout.strip()
    if not text:
        return f"run_task.py 退出码 {completed.returncode}，无错误文本"
    return "\n".join(text.splitlines()[-12:])[-3000:]


def _error_record(item: QueueItem, message: str, returncode: int | None) -> dict[str, Any]:
    return {
        "task_key": item.task_key,
        "queue_line": item.line_no,
        "status": "error",
        "returncode": returncode,
        "error": message,
        "finished_at": _now(),
    }


def _run_one(
    item: QueueItem,
    *,
    model: str,
    script: Path | None,
) -> dict[str, Any]:
    assert item.payload is not None
    connector = item.payload.get("connector")
    params = item.payload.get("generator_params")
    seed = item.payload.get("seed")
    if not isinstance(connector, str) or not connector:
        return _error_record(item, "connector 必须是非空字符串", None)
    if not isinstance(params, dict):
        return _error_record(item, "generator_params 必须是对象", None)
    if not isinstance(seed, int) or isinstance(seed, bool):
        return _error_record(item, "seed 必须是整数", None)

    command = [
        sys.executable,
        str(RUN_TASK),
        "--params-json",
        json.dumps(params, ensure_ascii=False, sort_keys=True),
        "--connector",
        connector,
        "--seed",
        str(seed),
        "--model",
        model,
    ]
    if script is not None:
        command.extend(("--script", str(script)))
    started_at = _now()
    try:
        environment = os.environ.copy()
        with ExitStack() as stack:
            if not environment.get("SHIJIE_PRIVATE_STORE_ROOT"):
                private_root = stack.enter_context(
                    tempfile.TemporaryDirectory(prefix="shijie-queue-private-")
                )
                environment["SHIJIE_PRIVATE_STORE_ROOT"] = private_root
            completed = subprocess.run(
                command,
                cwd=PROJECT_ROOT,
                env=environment,
                check=False,
                capture_output=True,
                text=True,
            )
    except OSError as exc:
        return _error_record(item, f"无法启动 run_task.py：{exc}", None)
    if completed.returncode != 0:
        return _error_record(item, _error_text(completed), completed.returncode)

    run_id = _parse_run_id(completed.stdout)
    if run_id is None:
        return _error_record(item, "run_task.py 成功退出但未回显 run_id", 0)
    record = {
        "task_key": item.task_key,
        "queue_line": item.line_no,
        "status": "success",
        "returncode": 0,
        "run_id": run_id,
        "run_dir": f"runs/{run_id}",
        "started_at": started_at,
        "finished_at": _now(),
    }
    if not _has_archive(record):
        return _error_record(item, f"{run_id} 账本缺少 ARCHIVE 事件", 0)
    return record


def _numeric_costs(value: Any, found: dict[str, float]) -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            if key in {"cost_cny", "cost_usd"} and isinstance(nested, (int, float)):
                found[key] = found.get(key, 0.0) + float(nested)
            else:
                _numeric_costs(nested, found)
    elif isinstance(value, list):
        for nested in value:
            _numeric_costs(nested, found)


def _summarize_run(record: dict[str, Any]) -> dict[str, Any] | None:
    run_dir = _run_dir(record)
    if run_dir is None:
        return None
    events = _load_ledger(run_dir)
    archive = next((event for event in events if event.get("event") == "ARCHIVE"), None)
    if archive is None:
        return None
    archive_payload = archive.get("payload")
    claim = archive_payload.get("claim") if isinstance(archive_payload, dict) else None
    result = claim.get("result") if isinstance(claim, dict) else None
    value = result.get("verdict_value") if isinstance(result, dict) else None
    caveats = result.get("caveats") if isinstance(result, dict) else None

    prereg_ok: bool | None = None
    verdict_event = next(
        (event for event in events if event.get("event") == "VERDICT"),
        None,
    )
    if verdict_event is not None:
        payload = verdict_event.get("payload")
        verdict = payload.get("verdict") if isinstance(payload, dict) else None
        real_track = verdict.get("real_track") if isinstance(verdict, dict) else None
        if isinstance(real_track, dict) and isinstance(real_track.get("prereg_ok"), bool):
            prereg_ok = real_track["prereg_ok"]

    costs: dict[str, float] = {}
    for event in events:
        _numeric_costs(event.get("payload"), costs)
    return {
        "task_key": record.get("task_key"),
        "run_id": record.get("run_id"),
        "verdict_value": value,
        "caveats": len(caveats) if isinstance(caveats, list) else 0,
        "prereg_ok": prereg_ok,
        "costs": costs,
    }


def _prereg_concepts(events: list[dict[str, Any]]) -> tuple[str | None, str | None]:
    for event in reversed(events):
        payload = event.get("payload")
        claim = payload.get("claim") if isinstance(payload, dict) else None
        prereg = claim.get("prereg") if isinstance(claim, dict) else None
        if not isinstance(prereg, dict):
            continue
        x_concept = prereg.get("x_concept")
        y_concept = prereg.get("y_concept")
        return (
            x_concept if isinstance(x_concept, str) and x_concept else None,
            y_concept if isinstance(y_concept, str) and y_concept else None,
        )
    return None, None


def _latest_finalized_multiplicity(
    events: list[dict[str, Any]],
) -> dict[str, Any] | None:
    for event in reversed(events):
        if event.get("event") != "FINALIZE":
            continue
        payload = event.get("payload")
        if not isinstance(payload, dict) or payload.get("status") != "submitted":
            continue
        multiplicity = payload.get("multiplicity")
        return multiplicity if isinstance(multiplicity, dict) else None
    return None


def _main_hypothesis_p(
    events: list[dict[str, Any]],
    prereg_x: str | None,
    prereg_y: str | None,
) -> tuple[float | None, str | None, str | None]:
    multiplicity = _latest_finalized_multiplicity(events)
    family = multiplicity.get("family") if isinstance(multiplicity, dict) else None
    if not isinstance(family, list):
        return None, None, None

    members = [member for member in family if isinstance(member, dict)]
    if prereg_x is not None and prereg_y is not None:
        matching = [
            member
            for member in members
            if member.get("x") == prereg_x and member.get("y") == prereg_y
        ]
    else:
        matching = members if len(members) == 1 else []
    if len(matching) != 1:
        return None, None, None

    member = matching[0]
    raw_p = member.get("p")
    if (
        not isinstance(raw_p, (int, float))
        or isinstance(raw_p, bool)
        or not 0.0 <= float(raw_p) <= 1.0
    ):
        return None, None, None
    family_x = member.get("x")
    family_y = member.get("y")
    return (
        float(raw_p),
        family_x if isinstance(family_x, str) and family_x else None,
        family_y if isinstance(family_y, str) and family_y else None,
    )


def _queue_params(item: QueueItem | None) -> dict[str, Any]:
    if item is None or not isinstance(item.payload, dict):
        return {}
    params = item.payload.get("generator_params")
    return params if isinstance(params, dict) else {}


def _apply_batch_bh(
    rows: list[dict[str, Any]],
    *,
    group_field: str | None,
    adjusted_field: str,
    survives_field: str,
    family_size_field: str,
) -> dict[tuple[str, ...], list[dict[str, Any]]]:
    grouped: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for row in rows:
        if row["p_raw"] is None:
            continue
        if group_field is None:
            key = ("全批次族",)
        else:
            group_value = row[group_field]
            if group_value is None:
                continue
            key = (str(group_value), str(row["sample_domain"]))
        grouped.setdefault(key, []).append(row)

    for family_rows in grouped.values():
        adjusted = benjamini_hochberg([row["p_raw"] for row in family_rows])
        for row, p_adjusted in zip(family_rows, adjusted, strict=True):
            row[adjusted_field] = p_adjusted
            row[survives_field] = p_adjusted < MULTIPLICITY_ALPHA
            row[family_size_field] = len(family_rows)
    return grouped


def _scope_summary(
    rows: list[dict[str, Any]],
    grouped: dict[tuple[str, ...], list[dict[str, Any]]],
    *,
    family_definition: str,
    survives_field: str,
    conservative: bool,
) -> dict[str, Any]:
    raw_significant = sum(
        row["p_raw"] is not None and row["p_raw"] < MULTIPLICITY_ALPHA
        for row in rows
    )
    surviving = sum(row[survives_field] is True for row in rows)
    return {
        "family_definition": family_definition,
        "conservative": conservative,
        "family_count": len(grouped),
        "raw_significant_count": raw_significant,
        "surviving_count": surviving,
        "lost_significance_count": raw_significant - surviving,
        "missing_main_p_count": sum(row["p_raw"] is None for row in rows),
    }


def _batch_multiplicity(
    records: list[dict[str, Any]],
    queue_items: list[QueueItem],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    queue_by_key = {item.task_key: item for item in queue_items}
    rows: list[dict[str, Any]] = []
    for record in sorted(records, key=lambda row: int(row.get("queue_line", 0))):
        task_key = str(record.get("task_key", ""))
        params = _queue_params(queue_by_key.get(task_key))
        queue_x = params.get("x")
        queue_y = params.get("y")
        sample_domain = params.get("sample_domain")
        queue_x = queue_x if isinstance(queue_x, str) and queue_x else None
        queue_y = queue_y if isinstance(queue_y, str) and queue_y else None
        sample_domain = (
            sample_domain
            if isinstance(sample_domain, str) and sample_domain
            else "未标注样本域"
        )

        run_dir = _run_dir(record)
        events = _load_ledger(run_dir) if run_dir is not None else []
        prereg_x, prereg_y = _prereg_concepts(events)
        raw_p, family_x, family_y = _main_hypothesis_p(
            events,
            prereg_x,
            prereg_y,
        )
        group_x = prereg_x or queue_x or family_x
        group_y = prereg_y or queue_y or family_y
        x_mismatch = (
            queue_x is not None and prereg_x is not None and queue_x != prereg_x
        )
        rows.append(
            {
                "queue_line": record.get("queue_line"),
                "task_key": task_key,
                "run_id": record.get("run_id"),
                "status": record.get("status"),
                "queue_x": queue_x,
                "prereg_x": prereg_x,
                "x_mismatch": x_mismatch,
                "group_x": group_x,
                "group_y": group_y,
                "sample_domain": sample_domain,
                "y": group_y,
                "p_raw": raw_p,
                "p_adjusted": None,
                "survives_alpha_0_05": None,
                "family_size": None,
                "p_adjusted_by_x": None,
                "survives_by_x_alpha_0_05": None,
                "family_size_by_x": None,
                "p_adjusted_by_y": None,
                "survives_by_y_alpha_0_05": None,
                "family_size_by_y": None,
                "p_adjusted_full_batch": None,
                "survives_full_batch_alpha_0_05": None,
                "full_batch_family_size": None,
            }
        )

    full_batch = _apply_batch_bh(
        rows,
        group_field=None,
        adjusted_field="p_adjusted_full_batch",
        survives_field="survives_full_batch_alpha_0_05",
        family_size_field="full_batch_family_size",
    )
    by_x = _apply_batch_bh(
        rows,
        group_field="group_x",
        adjusted_field="p_adjusted_by_x",
        survives_field="survives_by_x_alpha_0_05",
        family_size_field="family_size_by_x",
    )
    by_y = _apply_batch_bh(
        rows,
        group_field="group_y",
        adjusted_field="p_adjusted_by_y",
        survives_field="survives_by_y_alpha_0_05",
        family_size_field="family_size_by_y",
    )
    for row in rows:
        # 兼容既有批次账消费者：未带口径名的字段仍表示按 x 分组。
        row["p_adjusted"] = row["p_adjusted_by_x"]
        row["survives_alpha_0_05"] = row["survives_by_x_alpha_0_05"]
        row["family_size"] = row["family_size_by_x"]

    full_batch_summary = _scope_summary(
        rows,
        full_batch,
        family_definition="本批全部能取到主假说 p 的 run 组成一个家族",
        survives_field="survives_full_batch_alpha_0_05",
        conservative=True,
    )
    by_x_summary = _scope_summary(
        rows,
        by_x,
        family_definition=(
            "按处理变量 x 与 generator_params.sample_domain 分组；"
            "x 优先取账本预注册 x_concept，缺失时依次回退到队列 x 与 multiplicity family x"
        ),
        survives_field="survives_by_x_alpha_0_05",
        conservative=False,
    )
    by_y_summary = _scope_summary(
        rows,
        by_y,
        family_definition=(
            "按结果变量 y 与 generator_params.sample_domain 分组；"
            "y 优先取账本预注册 y_concept，缺失时依次回退到队列 y 与 multiplicity family y"
        ),
        survives_field="survives_by_y_alpha_0_05",
        conservative=False,
    )
    by_x_summary["family_sizes"] = [
        {
            "x": x,
            "sample_domain": sample_domain,
            "run_count": len(family_rows),
        }
        for (x, sample_domain), family_rows in sorted(by_x.items())
    ]
    by_y_summary["family_sizes"] = [
        {
            "y": y,
            "sample_domain": sample_domain,
            "run_count": len(family_rows),
        }
        for (y, sample_domain), family_rows in sorted(by_y.items())
    ]
    full_batch_summary["family_sizes"] = [
        {"run_count": len(family_rows)} for family_rows in full_batch.values()
    ]

    summary = {
        "method": "benjamini_hochberg",
        "alpha": MULTIPLICITY_ALPHA,
        "conservative_scope": "full_batch",
        "conclusion_basis": "full_batch",
        "scopes": {
            "full_batch": full_batch_summary,
            "by_x_sample_domain": by_x_summary,
            "by_y_sample_domain": by_y_summary,
        },
        # 以下字段保留 FIX-MULT 的按 x 口径，避免破坏既有读取方。
        "family_definition": by_x_summary["family_definition"],
        "family_count": by_x_summary["family_count"],
        "family_sizes": by_x_summary["family_sizes"],
        "raw_significant_count": by_x_summary["raw_significant_count"],
        "surviving_count": by_x_summary["surviving_count"],
        "lost_significance_count": by_x_summary["lost_significance_count"],
        "missing_main_p_count": sum(row["p_raw"] is None for row in rows),
        "x_mismatch_count": sum(row["x_mismatch"] for row in rows),
    }
    return summary, rows


def summarize_batch(
    records: list[dict[str, Any]],
    task_keys: set[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    latest = _latest_results(records, task_keys)
    failures = [record for record in latest.values() if record.get("status") == "error"]
    archived = [
        summary
        for record in latest.values()
        if record.get("status") == "success"
        for summary in [_summarize_run(record)]
        if summary is not None
    ]
    distribution = {value: 0 for value in FIVE_VALUES}
    caveat_total = 0
    prereg_ok = 0
    costs: dict[str, float] = {}
    for summary in archived:
        value = summary["verdict_value"]
        if value in distribution:
            distribution[value] += 1
        caveat_total += int(summary["caveats"])
        prereg_ok += int(summary["prereg_ok"] is True)
        for key, amount in summary["costs"].items():
            costs[key] = costs.get(key, 0.0) + amount

    total = len(latest)
    archived_count = len(archived)
    failure_count = len(failures)
    cannot_identify = distribution["cannot_identify"]
    summary = {
        "run_count": total,
        "archived_count": archived_count,
        "failure_count": failure_count,
        "failure_rate": failure_count / total if total else 0.0,
        "five_value_distribution": distribution,
        "abstention_count": cannot_identify,
        "abstention_rate": cannot_identify / archived_count if archived_count else 0.0,
        "mean_caveats": caveat_total / archived_count if archived_count else 0.0,
        "prereg_ok_count": prereg_ok,
        "cost": costs or "未采集",
    }
    return summary, archived, list(latest.values())


def _cost_text(cost: dict[str, float] | str) -> str:
    if cost == "未采集":
        return cost
    assert isinstance(cost, dict)
    return "；".join(f"{key}={amount:g}" for key, amount in sorted(cost.items()))


def _batch_diversity(
    records: list[dict[str, Any]],
    queue_items: list[QueueItem],
    *,
    excluded_count: int,
) -> dict[str, Any]:
    queue_by_key = {item.task_key: item for item in queue_items}
    concepts: Counter[str] = Counter()
    outcomes: Counter[str] = Counter()
    sample_domains: Counter[str] = Counter()
    for record in records:
        task_key = record.get("task_key")
        item = queue_by_key.get(task_key) if isinstance(task_key, str) else None
        combination = _selection_combination(item) if item is not None else None
        if combination is None:
            continue
        x_name, y_name, sample_domain = combination
        concepts[_concept_key(x_name)] += 1
        outcomes[y_name] += 1
        sample_domains[sample_domain] += 1
    return {
        "concept_count": len(concepts),
        "outcome_count": len(outcomes),
        "sample_domain_count": len(sample_domains),
        "concept_distribution": dict(sorted(concepts.items())),
        "outcome_distribution": dict(sorted(outcomes.items())),
        "sample_domain_distribution": dict(sorted(sample_domains.items())),
        "excluded_count": excluded_count,
    }


def _write_reports(
    *,
    out_dir: Path,
    queue_path: Path,
    records: list[dict[str, Any]],
    task_keys: set[str],
    excluded_count: int = 0,
) -> dict[str, Any]:
    summary, archived, latest = summarize_batch(records, task_keys)
    queue_items = _read_queue(queue_path)
    diversity = _batch_diversity(
        latest,
        queue_items,
        excluded_count=excluded_count,
    )
    summary["batch_diversity"] = diversity
    multiplicity_summary, multiplicity_rows = _batch_multiplicity(
        latest,
        queue_items,
    )
    summary["batch_multiplicity"] = multiplicity_summary
    snapshot = {
        "queue": str(queue_path),
        "generated_at": _now(),
        "summary": summary,
        "results": sorted(latest, key=lambda row: int(row.get("queue_line", 0))),
        "multiplicity_results": multiplicity_rows,
    }
    batch_path = out_dir / "batch.json"
    temp_path = out_dir / "batch.json.tmp"
    temp_path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temp_path.replace(batch_path)

    archived_by_key = {row["task_key"]: row for row in archived}
    lines = [
        f"# 批次账：{queue_path.stem}",
        "",
        "批次状态从 `batch.jsonl` 读取；归档、五值、caveats、prereg_ok 与成本均从对应 `runs/` 账本重算。",
        "",
        "| 指标 | 数值 |",
        "|---|---:|",
        f"| 运行数 | {summary['run_count']} |",
        f"| 正常归档数 | {summary['archived_count']} |",
        f"| 失败数 | {summary['failure_count']} |",
        f"| 失败率 | {summary['failure_rate']:.2%} |",
        f"| 弃权数 | {summary['abstention_count']} |",
        f"| 弃权率 | {summary['abstention_rate']:.2%} |",
        f"| 平均 caveats | {summary['mean_caveats']:.2f} |",
        f"| prereg_ok 通过数 | {summary['prereg_ok_count']} |",
        f"| 成本 | {_cost_text(summary['cost'])} |",
        "",
        "## 五值分布",
        "",
        "| 五值 | 数量 |",
        "|---|---:|",
    ]
    lines.extend(
        f"| {value} | {summary['five_value_distribution'][value]} |"
        for value in FIVE_VALUES
    )
    lines.extend(
        [
            "",
            "## 批次选取多样性与排除",
            "",
            "| 指标 | 数值 |",
            "|---|---:|",
            f"| 不同概念数 | {diversity['concept_count']} |",
            f"| 不同 y 数 | {diversity['outcome_count']} |",
            f"| 不同样本域数 | {diversity['sample_domain_count']} |",
            f"| 被历史批次排除条数 | {diversity['excluded_count']} |",
            "",
            "### 概念分布",
            "",
            "| 概念 | 条数 |",
            "|---|---:|",
        ]
    )
    lines.extend(
        f"| {concept} | {count} |"
        for concept, count in diversity["concept_distribution"].items()
    )
    lines.extend(
        [
            "",
            "### y 分布",
            "",
            "| y | 条数 |",
            "|---|---:|",
        ]
    )
    lines.extend(
        f"| {outcome} | {count} |"
        for outcome, count in diversity["outcome_distribution"].items()
    )
    lines.extend(
        [
            "",
            "### 样本域分布",
            "",
            "| 样本域 | 条数 |",
            "|---|---:|",
        ]
    )
    lines.extend(
        f"| {sample_domain} | {count} |"
        for sample_domain, count in diversity[
            "sample_domain_distribution"
        ].items()
    )
    lines.extend(
        [
            "",
            "## 批次层面多重性",
            "",
            "> **结论以最保守口径为准；分组口径只用于看多重性来自哪个方向。**",
            "",
            "| 口径 | 性质 | 校正前 p<0.05 条数 | 校正后存活条数 | 无主假说 p |",
            "|---|---|---:|---:|---:|",
            (
                "| 全批次族 | **保守口径** | "
                f"{multiplicity_summary['scopes']['full_batch']['raw_significant_count']} | "
                f"{multiplicity_summary['scopes']['full_batch']['surviving_count']} | "
                f"{multiplicity_summary['scopes']['full_batch']['missing_main_p_count']} |"
            ),
            (
                "| 按 (x, 样本域) 分组 | 方向诊断 | "
                f"{multiplicity_summary['scopes']['by_x_sample_domain']['raw_significant_count']} | "
                f"{multiplicity_summary['scopes']['by_x_sample_domain']['surviving_count']} | "
                f"{multiplicity_summary['scopes']['by_x_sample_domain']['missing_main_p_count']} |"
            ),
            (
                "| 按 (y, 样本域) 分组 | 方向诊断 | "
                f"{multiplicity_summary['scopes']['by_y_sample_domain']['raw_significant_count']} | "
                f"{multiplicity_summary['scopes']['by_y_sample_domain']['surviving_count']} | "
                f"{multiplicity_summary['scopes']['by_y_sample_domain']['missing_main_p_count']} |"
            ),
            "",
            "### 保守口径明细",
            "",
            "| 指标 | 数值 |",
            "|---|---:|",
            (
                "| 校正前 p<0.05 条数 | "
                f"{multiplicity_summary['scopes']['full_batch']['raw_significant_count']} |"
            ),
            (
                "| 校正后存活条数 | "
                f"{multiplicity_summary['scopes']['full_batch']['surviving_count']} |"
            ),
            (
                "| 无主假说 p | "
                f"{multiplicity_summary['scopes']['full_batch']['missing_main_p_count']} |"
            ),
            (
                "| 队列 x 与账本 x_concept 不一致 | "
                f"{multiplicity_summary['x_mismatch_count']} |"
            ),
            "",
            "### 按 (x, 样本域) 家族",
            "",
            "| x | 样本域 | 家族内 run 数 |",
            "|---|---|---:|",
        ]
    )
    lines.extend(
        f"| {family['x']} | {family['sample_domain']} | {family['run_count']} |"
        for family in multiplicity_summary["family_sizes"]
    )
    lines.extend(
        [
            "",
            "### 按 (y, 样本域) 家族",
            "",
            "| y | 样本域 | 家族内 run 数 |",
            "|---|---|---:|",
        ]
    )
    lines.extend(
        f"| {family['y']} | {family['sample_domain']} | {family['run_count']} |"
        for family in multiplicity_summary["scopes"]["by_y_sample_domain"][
            "family_sizes"
        ]
    )
    lost_significance = multiplicity_summary["scopes"]["full_batch"][
        "lost_significance_count"
    ]
    if lost_significance:
        lines.extend(
            [
                "",
                (
                    f"> **本批有 {lost_significance} 条在单 run 口径下显著，"
                    "经全批次族保守校正后不再显著。**"
                ),
            ]
        )
    lines.extend(
        [
            "",
            "| 队列行 | task_key | x | 样本域 | y | 原始 p | 按 x BH p | 按 x 存活 | 按 y BH p | 按 y 存活 | 全批次 BH p | 全批次存活 | x 核对 |",
            "|---:|---|---|---|---|---:|---:|---|---:|---|---:|---|---|",
        ]
    )
    for row in multiplicity_rows:
        raw_p = "无主假说 p" if row["p_raw"] is None else f"{row['p_raw']:.6f}"
        scope_cells: list[str] = []
        for adjusted_field, survives_field in (
            ("p_adjusted_by_x", "survives_by_x_alpha_0_05"),
            ("p_adjusted_by_y", "survives_by_y_alpha_0_05"),
            ("p_adjusted_full_batch", "survives_full_batch_alpha_0_05"),
        ):
            adjusted = row[adjusted_field]
            survives = row[survives_field]
            scope_cells.extend(
                (
                    "无主假说 p" if adjusted is None else f"{adjusted:.4f}",
                    "无主假说 p"
                    if survives is None
                    else "是" if survives else "否",
                )
            )
        x_check = "一致"
        if row["x_mismatch"]:
            x_check = f"不一致：队列={row['queue_x']}；账本={row['prereg_x']}"
        lines.append(
            f"| {row['queue_line'] or ''} | {row['task_key']} | "
            f"{row['group_x'] or ''} | {row['sample_domain']} | {row['y'] or ''} | "
            f"{raw_p} | {' | '.join(scope_cells)} | {x_check} |"
        )
    lines.extend(
        [
            "",
            "## 运行明细",
            "",
            "| 队列行 | task_key | 状态 | run_id / 错误 | 五值 |",
            "|---:|---|---|---|---|",
        ]
    )
    for record in sorted(latest, key=lambda row: int(row.get("queue_line", 0))):
        task_key = str(record.get("task_key", ""))
        if record.get("status") == "success":
            run_summary = archived_by_key.get(task_key, {})
            detail = str(record.get("run_id", ""))
            value = str(run_summary.get("verdict_value", ""))
        else:
            detail = str(record.get("error", "")).replace("\n", " ").replace("|", "\\|")
            value = ""
        lines.append(
            f"| {record.get('queue_line', '')} | {task_key} | {record.get('status', '')} | {detail} | {value} |"
        )
    (out_dir / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    args = _arguments()
    queue_path = args.queue.resolve()
    if not queue_path.is_file():
        print(f"队列文件不存在：{queue_path}", file=sys.stderr)
        return 2
    try:
        all_items = _read_queue(queue_path)
        excluded_combinations = _load_excluded_combinations(args.exclude_batches)
        candidates, excluded_count = _exclude_items(
            all_items,
            excluded_combinations,
        )
        selected = _select_items(
            candidates,
            method=args.select,
            offset=args.offset,
            limit=args.limit,
            max_per_concept=args.max_per_concept,
            max_per_outcome=args.max_per_outcome,
        )
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    if args.dry_run:
        for item in selected:
            if item.payload is None:
                print(
                    f"task_key={item.task_key} 不是可输出的有效队列对象",
                    file=sys.stderr,
                )
                return 2
            print(
                json.dumps(
                    item.payload,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )
        print(f"selected_count={len(selected)}", file=sys.stderr)
        print(f"excluded_count={excluded_count}", file=sys.stderr)
        return 0

    out_dir = (
        args.out.resolve()
        if args.out is not None
        else PROJECT_ROOT / "docs" / "rounds" / queue_path.stem
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    result_path = out_dir / "batch.jsonl"
    try:
        existing = _load_results(result_path)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    queue_task_keys = {item.task_key for item in all_items}
    completed_keys = _successful_task_keys(existing)

    pending: list[QueueItem] = []
    for item in selected:
        if item.task_key in completed_keys:
            continue
        if item.parse_error is not None:
            record = _error_record(item, item.parse_error, None)
            _append_result(result_path, record)
            existing.append(record)
        else:
            pending.append(item)

    script = args.script.resolve() if args.script is not None else None
    futures: dict[Future[dict[str, Any]], QueueItem] = {}
    with ThreadPoolExecutor(max_workers=args.concurrency) as executor:
        for item in pending:
            future = executor.submit(_run_one, item, model=args.model, script=script)
            futures[future] = item
        for future in as_completed(futures):
            item = futures[future]
            try:
                record = future.result()
            except Exception as exc:  # 子任务异常不能终止整批。
                record = _error_record(item, f"消费器异常：{type(exc).__name__}: {exc}", None)
            _append_result(result_path, record)
            existing.append(record)

    summary = _write_reports(
        out_dir=out_dir,
        queue_path=queue_path,
        records=existing,
        task_keys=queue_task_keys,
        excluded_count=excluded_count,
    )
    print(f"batch_dir={out_dir}")
    print(f"run_count={summary['run_count']}")
    print(f"archived_count={summary['archived_count']}")
    print(f"failure_count={summary['failure_count']}")
    print(f"selected_count={len(selected)}")
    print(f"excluded_count={excluded_count}")
    return 1 if summary["failure_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())

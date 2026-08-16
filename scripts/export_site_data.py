from __future__ import annotations

import argparse
import json
import math
import os
import re
import tempfile
from datetime import UTC, datetime
from numbers import Integral, Real
from pathlib import Path
from typing import Any, Sequence

import pandas as pd
import yaml

from shijie.core.ledger import Ledger


PROJECT_ROOT = Path(__file__).resolve().parents[1]
RUNS_DIR = PROJECT_ROOT / "runs"
PANEL_PATH = PROJECT_ROOT / "data" / "mock_v1" / "firm_year_panel.parquet"
OUTPUT_DIR = PROJECT_ROOT / "shijie" / "demo" / "static" / "data"
BENCHMARK_PATH = OUTPUT_DIR / "benchmark.json"
SITE_PATH = OUTPUT_DIR / "site.json"

ARM_ORDER = (
    "shijie",
    "shijie_feedback_off",
    "baseline_kw_fe",
    "baseline_oneshot_llm",
    "baseline_pipeline",
)
ARM_LABELS = {
    "shijie": "实界（完整）",
    "shijie_feedback_off": "实界（关闭反馈）",
    "baseline_kw_fe": "关键词+固定效应基线",
    "baseline_oneshot_llm": "单次 LLM 基线",
    "baseline_pipeline": "固定流水线基线",
}
AGGREGATION = (
    "按臂跨 run 聚合：总分与获奖次数求和；其余指标按对应轨道任务数"
    "加权平均；任一参与聚合的指标缺失时记为 null。"
)
RUN_TIMESTAMP = re.compile(r"(?:batch|run)_(\d{8}T\d{12}Z)")

JsonObject = dict[str, Any]


class ExportError(RuntimeError):
    """站点数据无法可靠导出。"""


def _arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="从本地 runs/ 与合成面板导出站点 Benchmark 数据。",
    )
    parser.add_argument(
        "--now",
        type=_parse_now,
        metavar="ISO-8601",
        help=(
            "注入导出时间，例如 2026-07-23T00:00:00Z；未提供时使用 runs/ "
            "目录名中最新的运行时间戳。"
        ),
    )
    return parser.parse_args(argv)


def _parse_now(raw: str) -> str:
    normalized = raw.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("--now 必须是有效的 ISO-8601 时间") from exc
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError("--now 必须包含时区，例如末尾的 Z")
    return _format_timestamp(parsed.astimezone(UTC))


def _format_timestamp(value: datetime) -> str:
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _load_yaml_mapping(path: Path) -> JsonObject:
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ExportError(f"无法读取 YAML：{path}：{exc}") from exc
    if not isinstance(payload, dict):
        raise ExportError(f"YAML 顶层必须是对象：{path}")
    return payload


def _task_count(scorecard: JsonObject, track: str, path: Path) -> int:
    counts = scorecard.get("n_tasks")
    value = counts.get(track) if isinstance(counts, dict) else None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ExportError(f"任务数无效：{path} 的 n_tasks.{track}")
    return value


def _nested_value(payload: JsonObject, keys: tuple[str, ...]) -> Any:
    current: Any = payload
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    return current


def _number_or_none(value: Any) -> float | int | None:
    if isinstance(value, bool) or not isinstance(value, Real):
        return None
    if not math.isfinite(float(value)):
        return None
    return int(value) if isinstance(value, Integral) else float(value)


def _weighted_metric(
    scorecards: list[tuple[Path, JsonObject]],
    keys: tuple[str, ...],
    track: str,
) -> float | None:
    numerator = 0.0
    denominator = 0
    for path, scorecard in scorecards:
        weight = _task_count(scorecard, track, path)
        if weight == 0:
            continue
        value = _number_or_none(_nested_value(scorecard, keys))
        if value is None:
            return None
        numerator += float(value) * weight
        denominator += weight
    return numerator / denominator if denominator else None


def _sum_metric(
    scorecards: list[tuple[Path, JsonObject]],
    keys: tuple[str, ...],
) -> float | int | None:
    values: list[float | int] = []
    for _, scorecard in scorecards:
        value = _number_or_none(_nested_value(scorecard, keys))
        if value is None:
            return None
        values.append(value)
    if not values:
        return None
    total = sum(values)
    return int(total) if all(isinstance(value, int) for value in values) else float(total)


def _load_scorecards() -> list[tuple[Path, JsonObject]]:
    if not RUNS_DIR.is_dir():
        raise ExportError(f"找不到 runs 目录：{RUNS_DIR}")
    paths = sorted(RUNS_DIR.glob("*/scorecard.yaml"))
    if not paths:
        raise ExportError(f"未找到 scorecard.yaml：{RUNS_DIR}")

    scorecards: list[tuple[Path, JsonObject]] = []
    for path in paths:
        scorecard = _load_yaml_mapping(path)
        arm = scorecard.get("arm")
        if arm not in ARM_LABELS:
            raise ExportError(f"发现未知 arm：{arm!r}（{path}）")
        _task_count(scorecard, "truth", path)
        _task_count(scorecard, "real", path)
        scorecards.append((path, scorecard))
    return scorecards


def _aggregate_arm(
    arm: str,
    scorecards: list[tuple[Path, JsonObject]],
) -> JsonObject:
    selected = [item for item in scorecards if item[1].get("arm") == arm]
    truth_tasks = sum(_task_count(data, "truth", path) for path, data in selected)
    real_tasks = sum(_task_count(data, "real", path) for path, data in selected)
    return {
        "arm": arm,
        "label": ARM_LABELS[arm],
        "n_tasks": truth_tasks + real_tasks,
        "score_total": _sum_metric(selected, ("score_total",)),
        "truth_track": {
            "pass_rate": _weighted_metric(
                selected,
                ("truth_track", "pass_rate"),
                "truth",
            ),
            "false_discovery_rate": _weighted_metric(
                selected,
                ("truth_track", "false_discovery_rate"),
                "truth",
            ),
            "abstention": {
                "precision": _weighted_metric(
                    selected,
                    ("truth_track", "abstention", "precision"),
                    "truth",
                ),
                "recall": _weighted_metric(
                    selected,
                    ("truth_track", "abstention", "recall"),
                    "truth",
                ),
            },
            "trap_detection_rate": _weighted_metric(
                selected,
                ("truth_track", "trap_detection_rate"),
                "truth",
            ),
        },
        "real_track": {
            "mean_compliance": _weighted_metric(
                selected,
                ("real_track", "mean_compliance"),
                "real",
            ),
            "l2_awarded": _sum_metric(selected, ("real_track", "l2_awarded")),
            "l3_awarded": _sum_metric(selected, ("real_track", "l3_awarded")),
        },
    }


def _difference(left: Any, right: Any) -> float | None:
    left_number = _number_or_none(left)
    right_number = _number_or_none(right)
    if left_number is None or right_number is None:
        return None
    return float(left_number) - float(right_number)


def _feedback_contrast(arms: list[JsonObject]) -> JsonObject:
    by_arm = {str(arm["arm"]): arm for arm in arms}
    on = by_arm["shijie"]
    off = by_arm["shijie_feedback_off"]

    def summary(arm: JsonObject) -> JsonObject:
        return {
            "arm": arm["arm"],
            "label": arm["label"],
            "n_tasks": arm["n_tasks"],
            "score_total": arm["score_total"],
            "pass_rate": _nested_value(arm, ("truth_track", "pass_rate")),
        }

    on_summary = summary(on)
    off_summary = summary(off)
    return {
        "on": on_summary,
        "off": off_summary,
        "difference_on_minus_off": {
            "score_total": _difference(
                on_summary["score_total"],
                off_summary["score_total"],
            ),
            "pass_rate": _difference(
                on_summary["pass_rate"],
                off_summary["pass_rate"],
            ),
        },
    }


def _generated_at(scorecards: list[tuple[Path, JsonObject]]) -> str:
    timestamps: list[datetime] = []
    for path, _ in scorecards:
        match = RUN_TIMESTAMP.search(path.parent.name)
        if match is None:
            continue
        try:
            timestamps.append(datetime.strptime(match.group(1), "%Y%m%dT%H%M%S%fZ"))
        except ValueError:
            continue
    if timestamps:
        return _format_timestamp(max(timestamps).replace(tzinfo=UTC))

    # 旧目录名没有时间戳时，退回到真实 scorecard 文件时间，不伪造日期。
    try:
        latest_mtime = max(path.stat().st_mtime for path, _ in scorecards)
    except OSError as exc:
        raise ExportError(f"无法确定导出时间：{exc}") from exc
    return _format_timestamp(datetime.fromtimestamp(latest_mtime, tz=UTC))


def _panel_summary() -> JsonObject:
    if not PANEL_PATH.is_file():
        raise ExportError(f"找不到面板文件：{PANEL_PATH}")
    try:
        panel = pd.read_parquet(PANEL_PATH)
    except Exception as exc:
        raise ExportError(f"无法读取面板文件：{PANEL_PATH}：{exc}") from exc

    def unique_count(column: str) -> int | None:
        return int(panel[column].nunique(dropna=True)) if column in panel else None

    def year_bound(kind: str) -> int | float | None:
        if "year" not in panel or panel["year"].dropna().empty:
            return None
        value = panel["year"].min() if kind == "min" else panel["year"].max()
        number = _number_or_none(value)
        if number is None:
            return None
        return int(number) if float(number).is_integer() else float(number)

    return {
        "panel_rows": int(panel.shape[0]),
        "panel_cols": int(panel.shape[1]),
        "n_firms": unique_count("firm_id"),
        "n_cities": unique_count("city_id"),
        "year_min": year_bound("min"),
        "year_max": year_bound("max"),
    }


def _run_directories() -> list[Path]:
    return sorted(
        path
        for path in RUNS_DIR.iterdir()
        if path.is_dir()
        and ((path / "run.yaml").exists() or (path / "ledger.jsonl").exists())
    )


def _verify_chains(run_directories: list[Path]) -> tuple[int, list[JsonObject]]:
    passed = 0
    failures: list[JsonObject] = []
    for run_directory in run_directories:
        run_meta_path = run_directory / "run.yaml"
        ledger_path = run_directory / "ledger.jsonl"
        if not run_meta_path.is_file():
            failures.append({"run_id": run_directory.name, "reason": "缺少 run.yaml"})
            continue
        if not ledger_path.is_file():
            failures.append({"run_id": run_directory.name, "reason": "缺少 ledger.jsonl"})
            continue
        try:
            run_meta = _load_yaml_mapping(run_meta_path)
            report = Ledger(ledger_path, run_meta).verify_chain()
        except Exception as exc:
            failures.append(
                {"run_id": run_directory.name, "reason": f"校验异常：{exc}"}
            )
            continue
        if report.ok:
            passed += 1
            continue
        failures.append(
            {
                "run_id": run_directory.name,
                "reason": report.reason or "哈希链校验失败",
                "bad_seq": report.bad_seq,
                "checked_entries": report.checked_entries,
            }
        )
    return passed, failures


def _task_instance_count() -> int:
    return sum(1 for _ in RUNS_DIR.glob("*/tasks/*/scorecard_row.json"))


def _write_json(path: Path, payload: JsonObject) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f"{path.stem}-",
            suffix=".json",
            delete=False,
        ) as temporary:
            json.dump(
                payload,
                temporary,
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            )
            temporary.write("\n")
            temporary_path = Path(temporary.name)
        os.replace(temporary_path, path)
    except (OSError, TypeError, ValueError) as exc:
        raise ExportError(f"无法写出 {path}：{exc}") from exc
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def export(now: str | None = None) -> tuple[Path, Path]:
    scorecards = _load_scorecards()
    arms = [_aggregate_arm(arm, scorecards) for arm in ARM_ORDER]
    generated_at = now or _generated_at(scorecards)
    benchmark = {
        "generated_by": "scripts/export_site_data.py",
        "generated_at": generated_at,
        "runs_scanned": len(scorecards),
        "aggregation": AGGREGATION,
        "arms": arms,
        "feedback_contrast": _feedback_contrast(arms),
    }

    panel_summary = _panel_summary()
    run_directories = _run_directories()
    chain_ok_runs, chain_failures = _verify_chains(run_directories)
    site = {
        "generated_by": "scripts/export_site_data.py",
        "generated_at": generated_at,
        **panel_summary,
        "n_tasks": _task_instance_count(),
        "n_runs": len(run_directories),
        "chain_ok_runs": chain_ok_runs,
        "chain_total_runs": len(run_directories),
        "chain_failures": chain_failures,
        "arm_task_counts": {arm["arm"]: arm["n_tasks"] for arm in arms},
    }

    _write_json(BENCHMARK_PATH, benchmark)
    _write_json(SITE_PATH, site)
    return BENCHMARK_PATH, SITE_PATH


def main(argv: Sequence[str] | None = None) -> int:
    args = _arguments(argv)
    try:
        benchmark_path, site_path = export(now=args.now)
    except ExportError as exc:
        print(f"导出失败：{exc}")
        return 1
    print(f"已写出：{benchmark_path.relative_to(PROJECT_ROOT)}")
    print(f"已写出：{site_path.relative_to(PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

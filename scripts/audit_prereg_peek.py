from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class RunAudit:
    run_id: str
    task_id: str | None
    x: str | None
    y: str | None
    pre_propose_run_python: int
    joint_xy_slices: int
    unknown_xy_slices: int


def _entries(path: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{line_number}: JSON 无法解析") from exc
        if not isinstance(value, dict):
            raise ValueError(f"{path}:{line_number}: 账本行必须是对象")
        entries.append(value)
    return entries


def _task(entries: list[dict[str, Any]]) -> dict[str, Any]:
    for entry in entries:
        if entry.get("event") == "TASK_ISSUED":
            task = entry.get("payload", {}).get("task")
            return task if isinstance(task, dict) else {}
    return {}


def _columns_from_path(raw_path: Any, ledger_path: Path) -> set[str] | None:
    if not isinstance(raw_path, str) or not raw_path:
        return None
    path = Path(raw_path).expanduser()
    candidates = [path] if path.is_absolute() else [Path.cwd() / path, ledger_path.parent / path]
    resolved = next((candidate for candidate in candidates if candidate.is_file()), None)
    if resolved is None or resolved.suffix.casefold() not in {".parquet", ".pq"}:
        return None
    try:
        import pyarrow.parquet as pq

        return set(pq.ParquetFile(resolved).schema_arrow.names)
    except Exception:
        return None


def _call_slice_status(
    entries: list[dict[str, Any]],
    start_index: int,
    end_index: int,
    *,
    x: str,
    y: str,
    ledger_path: Path,
) -> str:
    window = entries[start_index:end_index]
    query = next(
        (
            entry
            for entry in window
            if entry.get("payload", {}).get("method") == "fetch_python_panel"
        ),
        None,
    )
    if query is not None:
        columns = {str(column) for column in query["payload"].get("columns", [])}
        return "joint" if {x, y} <= columns else "not_joint"

    rejected = any(
        entry.get("payload", {}).get("tool") == "run_python"
        and entry.get("payload", {}).get("status") == "rejected"
        for entry in window
    )
    if rejected:
        return "not_joint"

    arguments = entries[start_index].get("payload", {}).get("tool_call", {}).get(
        "arguments", {}
    )
    inputs = arguments.get("inputs", {}) if isinstance(arguments, dict) else {}
    if not isinstance(inputs, dict):
        return "unknown"

    requested = inputs.get("panel_columns")
    if isinstance(requested, list):
        columns = {str(column) for column in requested}
        return "joint" if {x, y} <= columns else "not_joint"

    if "panel.parquet" in inputs:
        columns = _columns_from_path(inputs["panel.parquet"], ledger_path)
        if columns is None:
            return "unknown"
        return "joint" if {x, y} <= columns else "not_joint"

    completed = any(
        entry.get("payload", {}).get("tool") == "run_python"
        and entry.get("payload", {}).get("status") == "completed"
        for entry in window
    )
    if completed:
        # 旧实现对 inputs={} 无条件注入整张任务面板，且没有 fetch_python_panel 留痕。
        return "joint"
    return "unknown"


def audit_ledger(path: Path) -> RunAudit:
    entries = _entries(path)
    task = _task(entries)
    params = task.get("params", {}) if isinstance(task, dict) else {}
    x = params.get("x") if isinstance(params, dict) else None
    y = params.get("y") if isinstance(params, dict) else None
    x = x if isinstance(x, str) and x else None
    y = y if isinstance(y, str) and y else None

    propose_index = next(
        (index for index, entry in enumerate(entries) if entry.get("event") == "PROPOSE"),
        len(entries),
    )
    starts = [
        index
        for index, entry in enumerate(entries[:propose_index])
        if entry.get("payload", {}).get("tool_call", {}).get("name")
        == "run_python"
    ]
    joint = 0
    unknown = 0
    if x is None or y is None:
        unknown = len(starts)
    else:
        for position, start_index in enumerate(starts):
            end_index = (
                starts[position + 1]
                if position + 1 < len(starts)
                else propose_index
            )
            status = _call_slice_status(
                entries,
                start_index,
                end_index,
                x=x,
                y=y,
                ledger_path=path,
            )
            joint += status == "joint"
            unknown += status == "unknown"

    run_id = path.parent.name
    if entries and isinstance(entries[0].get("run_id"), str):
        run_id = entries[0]["run_id"]
    task_id = task.get("task_id") if isinstance(task.get("task_id"), str) else None
    return RunAudit(
        run_id=run_id,
        task_id=task_id,
        x=x,
        y=y,
        pre_propose_run_python=len(starts),
        joint_xy_slices=joint,
        unknown_xy_slices=unknown,
    )


def audit_runs(runs_dir: Path) -> list[RunAudit]:
    return [
        audit_ledger(path)
        for path in sorted(runs_dir.glob("*/ledger.jsonl"))
    ]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="只读审计历史账本中 PROPOSE 前的 run_python 联合 X/Y 切片。"
    )
    parser.add_argument("runs_dir", nargs="?", type=Path, default=Path("runs"))
    parser.add_argument("--summary-only", action="store_true")
    args = parser.parse_args()

    audits = audit_runs(args.runs_dir)
    if not args.summary_only:
        for audit in audits:
            print(json.dumps(asdict(audit), ensure_ascii=False, sort_keys=True))
    summary = {
        "ledger_files": len(audits),
        "runs_with_pre_propose_run_python": sum(
            audit.pre_propose_run_python > 0 for audit in audits
        ),
        "pre_propose_run_python": sum(
            audit.pre_propose_run_python for audit in audits
        ),
        "joint_xy_slices": sum(audit.joint_xy_slices for audit in audits),
        "unknown_xy_slices": sum(audit.unknown_xy_slices for audit in audits),
    }
    print(json.dumps({"summary": summary}, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

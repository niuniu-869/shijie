#!/usr/bin/env python3
"""批次级验收：把 PRESPEC 第 4 节的五条门槛逐条算出来。

只读账本与会话日志，不 import 被审计的模块。任何一条不达标都打印为 FAIL，
由人决定放行与否——脚本不做放行决定。

用法：.venv/bin/python engine/scripts/verify_batch.py <批次目录名>
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EXPECTED_TOOL_COUNT = 16


def _load_audit():
    spec = importlib.util.spec_from_file_location(
        "audit_prereg_peek", REPO / "scripts" / "audit_prereg_peek.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # 必须先登记再 exec：被加载的模块里有 @dataclass(slots=True)，
    # dataclasses 会回查 sys.modules[cls.__module__]，没登记就 AttributeError。
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_audit = _load_audit()


def _events(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _session_headers(session_root: Path) -> list[list[str]]:
    """取会话日志里每条 request/header 的工具名清单。

    按会话根目录整体扫，不按 run 逐条对：会话目录以 runner 的 pid 命名，
    早先版本的 runner 认错 run 目录，逐条对映射不可信；而本批次窗口内的每个
    会话都属于本批次，「所有 request/header 都是 16 个」与逐条核验等价。
    """

    surfaces: list[list[str]] = []
    for log in session_root.glob("*/*/*/session.jsonl"):
        with log.open(encoding="utf-8") as handle:
            for line in handle:
                if '"request/header"' not in line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("type") != "request/header":
                    continue
                tools = event["data"]["header"].get("tools") or []
                surfaces.append(sorted(t["name"] for t in tools))
    return surfaces


def _bash_peek(session_root: Path) -> tuple[int, list[str]]:
    """扫会话日志里 propose_claim 之前、碰过 parquet 的 bash 调用。

    预注册锁装在公共域服务上，管得住 run_python 要什么列；`bash` 是上游工具、
    以 root 跑、能读整台机器，绕过去只要一句 `find / -name panel.parquet`。
    研究账本里没有 bash 事件，所以这条路只能从 dsh 会话日志取证。
    """

    hits: list[str] = []
    sessions = 0
    for log in sorted(session_root.glob("*/*/*/session.jsonl")):
        sessions += 1
        with log.open(encoding="utf-8") as handle:
            for line in handle:
                if '"tool/call"' not in line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("type") != "tool/call":
                    continue
                data = event["data"]
                if data.get("name") == "propose_claim":
                    break
                if data.get("name") != "bash":
                    continue
                args = data.get("arguments") or ""
                if "parquet" in args:
                    hits.append(f"{log.parts[1]}:{args[:80]}")
    return sessions, hits


def _prereg_peek(run_dir: Path) -> tuple[int, int]:
    """返回 (PROPOSE 前的 run_python 次数, 其中取到任务 x+y 联合切片的次数)。

    直接复用 scripts/audit_prereg_peek.py：它按 `inputs.panel_columns` 或落地
    parquet 的**实际列名**判联合，不是在 payload 文本里找变量名。
    我先手写过一版文本匹配的，结果把账本里记录的 Actor 系统提示词也算成了偷看
    ——系统提示词里的 `<dataset_profile>` 本来就列着所有列名。判据宁可复用一个
    验证过的，也不要自己再造一个会误报的。
    """

    audit = _audit.audit_ledger(run_dir / "ledger.jsonl")
    return audit.pre_propose_run_python, audit.joint_xy_slices


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("batch")
    args = parser.parse_args()

    batch_dir = REPO / "docs" / "rounds" / args.batch
    rows = _events(batch_dir / "batch.jsonl")
    queue = {
        json.loads(line)["task_key"]: json.loads(line)
        for line in (REPO / "queue" / f"{args.batch}.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    }

    archived = [r for r in rows if r.get("run_id") and r.get("archived")]
    print(f"批次 {args.batch}：队列 {len(queue)} 题，账 {len(rows)} 行，归档 {len(archived)} 条")

    source_ok = sum(1 for r in rows if queue.get(r["task_key"], {}).get("source") == "taskgen_auto")
    print(f"[{'PASS' if source_ok == len(rows) else 'FAIL'}] source=taskgen_auto  {source_ok}/{len(rows)}")

    task_ok = 0
    forced = 0
    peek_runs = 0
    peek_joint = 0
    for row in archived:
        run_dir = REPO / "runs" / row["run_id"]
        events = _events(run_dir / "ledger.jsonl")
        if events and events[0].get("task_id") == row["task_key"]:
            task_ok += 1
        if row.get("forced_archive"):
            forced += 1
        before, joint = _prereg_peek(run_dir)
        peek_runs += 1 if before else 0
        peek_joint += joint

    sessions, bash_hits = _bash_peek(REPO / ".dsh-sessions")
    print(
        f"[{'PASS' if not bash_hits else 'WARN'}] 预注册前用 bash 碰 parquet："
        f"{len(bash_hits)} 次（扫了 {sessions} 个会话）"
    )
    for hit in bash_hits[:5]:
        print(f"       {hit}")

    surfaces = _session_headers(REPO / ".dsh-sessions")
    surface_bad = [
        f"{len(s)}个:{sorted(set(s) ^ set(surfaces[0]))[:3]}"
        for s in surfaces
        if len(s) != EXPECTED_TOOL_COUNT
    ]
    n = len(archived)
    print(f"[{'PASS' if task_ok == n else 'FAIL'}] 队列 task_key ↔ 账本 task_id  {task_ok}/{n}")
    print(f"[INFO] 强制弃权 {forced}/{n}")
    print(
        f"[{'PASS' if peek_joint == 0 else 'FAIL'}] 预注册锁：PROPOSE 前取得 x+y 联合切片 "
        f"{peek_joint} 次（{peek_runs}/{n} 条运行在预注册前用过 run_python）"
    )
    if not surfaces:
        print("[FAIL] 工具面：没有可核验的会话日志（批次未带 --keep-session）")
    else:
        print(
            f"[{'PASS' if not surface_bad else 'FAIL'}] 工具面恰为 {EXPECTED_TOOL_COUNT} 个："
            f"核验 {len(surfaces)} 条 request/header，异常 {surface_bad[:5]}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

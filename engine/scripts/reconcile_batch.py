#!/usr/bin/env python3
"""用各 run 自己的账本重建批次账，不采信 runner 自报的归属。

为什么需要：`run_dsh_research.py` 早先靠「运行前后 runs/ 目录集合作差」认领
自己的 run 目录。4 并发下这会认到兄弟进程刚建的目录——实测两条已正常归档的
运行被记成「ARCHIVE 无、rc=1」，而它们的账本里 `finalize_claim` 明明返回了
`status: archived`。归属的唯一可信来源是 run 自己账本首行 RUN_START 的 task_id。

用法：
    .venv/bin/python engine/scripts/reconcile_batch.py <批次目录名> [--since ISO8601]
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _ledger_head(run_dir: Path) -> dict | None:
    path = run_dir / "ledger.jsonl"
    if not path.is_file():
        return None
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                try:
                    return json.loads(line)
                except json.JSONDecodeError:
                    return None
    return None


def _run_facts(run_dir: Path) -> dict:
    events = [
        json.loads(line)
        for line in (run_dir / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    archived = [e for e in events if e["event"] == "ARCHIVE"]
    forced = False
    caveats: list = []
    if archived:
        claim = archived[-1]["payload"].get("claim", {})
        # caveats 在 claim.result 下，不在顶层——读错层会把 8–10 条报成 0。
        caveats = (claim.get("result") or {}).get("caveats") or []
        forced = any(
            "forced_archive" in json.dumps(c, ensure_ascii=False) for c in caveats
        )
    return {
        "event_count": len(events),
        "event_kinds": sorted({e["event"] for e in events}),
        "archived": bool(archived),
        "forced_archive": forced,
        "caveat_count": len(caveats),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("batch")
    parser.add_argument(
        "--since",
        help=(
            "只认这个**本地时刻**之后建的 run 目录，例：2026-08-14T03:50:00。"
            "run_id 里的时间戳是 UTC，本机是 UTC+8，两者差 8 小时，别直接抄 run_id"
        ),
    )
    args = parser.parse_args()

    batch_dir = REPO / "docs" / "rounds" / args.batch
    queue_path = REPO / "queue" / f"{args.batch}.jsonl"
    queue = {
        json.loads(line)["task_key"]: json.loads(line)
        for line in queue_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    since = datetime.fromisoformat(args.since).timestamp() if args.since else None

    claimed: dict[str, list[dict]] = {}
    for run_dir in sorted((REPO / "runs").glob("run_*")):
        if since is not None and run_dir.stat().st_mtime < since:
            continue
        head = _ledger_head(run_dir)
        if head is None or head.get("event") != "RUN_START":
            continue
        task_id = head.get("task_id")
        if task_id not in queue:
            continue
        row = {"run_id": run_dir.name, "task_key": task_id, **_run_facts(run_dir)}
        claimed.setdefault(task_id, []).append(row)

    rows = []
    for task_key, entry in queue.items():
        found = claimed.get(task_key, [])
        # 同一题重跑过就取最后一条归档成功的；都没归档则取最后一条。
        chosen = next(
            (r for r in reversed(found) if r["archived"]),
            found[-1] if found else None,
        )
        rows.append(
            {
                "task_key": task_key,
                "queue_line": list(queue).index(task_key) + 1,
                "run_id": chosen["run_id"] if chosen else None,
                "run_dir": f"runs/{chosen['run_id']}" if chosen else None,
                "status": "success" if chosen and chosen["archived"] else "error",
                "archived": bool(chosen and chosen["archived"]),
                "forced_archive": bool(chosen and chosen["forced_archive"]),
                "caveat_count": chosen["caveat_count"] if chosen else 0,
                "event_count": chosen["event_count"] if chosen else 0,
                "attempts": len(found),
                "source": entry.get("source"),
                "track": "dsh",
            }
        )

    out = batch_dir / "batch.jsonl"
    out.write_text(
        "".join(
            json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n"
            for r in sorted(rows, key=lambda r: r["queue_line"])
        ),
        encoding="utf-8",
    )
    ok = sum(1 for r in rows if r["status"] == "success")
    print(f"重建 {out}：{ok}/{len(rows)} 条归档成功")
    missing = [r["task_key"] for r in rows if r["run_id"] is None]
    if missing:
        print(f"没有找到 run 目录的题 {len(missing)} 条：{missing}")
    dup = {k: len(v) for k, v in claimed.items() if len(v) > 1}
    if dup:
        print(f"同题多次运行：{dup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

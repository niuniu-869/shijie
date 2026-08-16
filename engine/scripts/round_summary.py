#!/usr/bin/env python3
"""编排者每轮验收用：把一批运行的关键事实抽成一张表。

不看 codex 报告，只读产物。判据都是「账本里有没有这条事件」这种不可规避的形态。
用法：python3 round_summary.py <run目录...>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def load_ledger(run: Path) -> list[dict]:
    path = run / "ledger.jsonl"
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def first_index(events: list[dict], event_name: str) -> int | None:
    for i, e in enumerate(events):
        if e.get("event") == event_name:
            return i
    return None


def summarize(run: Path) -> dict:
    events = load_ledger(run)
    skills = [e["payload"].get("skill") for e in events
              if e.get("event") == "SKILL" and isinstance(e.get("payload"), dict)]
    i_skill = first_index(events, "SKILL")
    i_prop = first_index(events, "PROPOSE")

    claims = sorted(run.glob("tasks/*/claims/*/claim.json"))
    claim = json.loads(claims[0].read_text(encoding="utf-8")) if claims else {}
    prereg = claim.get("prereg") or {}

    verdicts = sorted(run.glob("**/verdict.json"))
    verdict = json.loads(verdicts[0].read_text(encoding="utf-8")) if verdicts else {}

    specs = sorted(run.glob("tasks/*/claims/*/specs/*.yaml"))

    ests: dict[str, dict] = {}
    for e in events:
        if e.get("event") == "ESTIMATE" and isinstance(e.get("payload"), dict):
            pl = e["payload"]
            r = pl.get("result") or pl
            sid = pl.get("spec_id")
            if isinstance(r, dict) and r.get("p") is not None and sid:
                ests[sid] = {k: r.get(k) for k in ("beta", "se", "p", "n")}
    main_id = claim.get("main_spec_id")
    est = ests.get(main_id)
    return {
        "run": run.name,
        "events": len(events),
        "skills_loaded": skills,
        "skill_before_propose": (
            None if i_skill is None or i_prop is None else i_skill < i_prop
        ),
        "planned_diagnostics": prereg.get("planned_diagnostics"),
        "claim_verdict": (claim.get("result") or {}).get("verdict_value"),
        "level_claimed": claim.get("level_claimed"),
        "level_awarded": verdict.get("level_awarded"),
        "prereg_ok": ((verdict.get("real_track") or {}).get("prereg_ok")
                      if isinstance(verdict.get("real_track"), dict) else None),
        "n_specs": len(specs),
        "main_spec_id": main_id,
        "estimate_main": est,
        "estimate_all": ests,
        "caveats": len((claim.get("result") or {}).get("caveats") or []),
    }


def main() -> int:
    runs = [Path(a) for a in sys.argv[1:]]
    if not runs:
        print("用法: round_summary.py <run目录...>")
        return 1
    rows = [summarize(r) for r in runs]
    print(json.dumps(rows, ensure_ascii=False, indent=1))
    n_skill = sum(1 for r in rows if r["skills_loaded"])
    n_ok = sum(1 for r in rows if r["prereg_ok"] is True)
    print(f"\n加载过 skill 的运行：{n_skill}/{len(rows)}"
          f"　prereg_ok 为真的运行：{n_ok}/{len(rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

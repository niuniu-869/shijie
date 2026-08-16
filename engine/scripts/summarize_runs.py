#!/usr/bin/env python3
"""把 runs/ 下的运行汇成一张对照表。

「说做落差」的证据不在单条运行里，在**同自变量、同固定效应、只换结果层**
的那组对照里。这个脚本只做读取与排版，不做任何再估计——数字必须与账本
里已归档的一致，任何重算都会引入「站点数字与账本对不上」的老坑。
"""

from __future__ import annotations

import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RUNS = REPO / "runs"

LAYER_LABEL = {"discourse": "说", "behavior": "做"}


def load_runs() -> list[dict]:
    rows: list[dict] = []
    for run_dir in sorted(RUNS.glob("run_*"), key=lambda p: p.name):
        for claim_path in run_dir.glob("tasks/*/claims/*/claim.json"):
            claim = json.loads(claim_path.read_text(encoding="utf-8"))
            verdict_path = claim_path.with_name("verdict.json")
            verdict = json.loads(verdict_path.read_text(encoding="utf-8")) if verdict_path.is_file() else {}
            task_path = claim_path.parents[2] / "task_public.yaml"
            question = ""
            layer = ""
            if task_path.is_file():
                text = task_path.read_text(encoding="utf-8")
                for line in text.splitlines():
                    if line.startswith("question:"):
                        question = line.split(":", 1)[1].strip().strip("'\"")
                    if "outcome_layer:" in line:
                        layer = line.split(":", 1)[1].strip().strip("'\"")
            result = claim.get("result", {})
            estimate = result.get("effect_estimate") or {}
            real = (verdict.get("real_track") or {})
            rows.append(
                {
                    "run_id": run_dir.name,
                    "layer": layer,
                    "y": claim.get("prereg", {}).get("y_concept", ""),
                    "x": claim.get("prereg", {}).get("x_concept", ""),
                    "direction": claim.get("prereg", {}).get("expected_direction", ""),
                    "verdict_value": result.get("verdict_value"),
                    "beta": estimate.get("beta"),
                    "se": estimate.get("se"),
                    "p": estimate.get("p"),
                    "n": estimate.get("n"),
                    "compliance": real.get("compliance_score"),
                    "level": real.get("level_awarded"),
                    "prereg_ok": real.get("prereg_ok"),
                    "same_sign": real.get("speccurve_share_same_sign"),
                    "wild_p": real.get("diagnostics", {}).get("wild_bootstrap_p"),
                    "status": claim.get("status"),
                    "n_caveats": len(result.get("caveats") or []),
                    "question": question,
                }
            )
    return rows


def main() -> None:
    rows = load_runs()
    if not rows:
        print("runs/ 下没有可读的 claim")
        return
    print(f"共 {len(rows)} 条已归档运行\n")
    header = f"{'层':<3}{'结果变量':<32}{'β':>12}{'se':>11}{'p':>10}{'n':>8}{'主张':>10}{'合规':>6}{'等级':>5}{'同号':>7}"
    print(header)
    print("-" * len(header))
    for row in rows:
        beta = f"{row['beta']:+.5f}" if isinstance(row["beta"], (int, float)) else "—"
        se = f"{row['se']:.5f}" if isinstance(row["se"], (int, float)) else "—"
        pval = f"{row['p']:.4f}" if isinstance(row["p"], (int, float)) else "—"
        n = f"{row['n']:,}" if isinstance(row["n"], int) else "—"
        same = f"{row['same_sign']:.2f}" if isinstance(row["same_sign"], (int, float)) else "—"
        print(
            f"{LAYER_LABEL.get(row['layer'], '?'):<3}{row['y'][:30]:<32}{beta:>12}{se:>11}{pval:>10}{n:>8}"
            f"{str(row['verdict_value']):>10}{str(row['compliance']):>6}{str(row['level']):>5}{same:>7}"
        )
    print()
    archived = [r for r in rows if r["status"] == "archived"]
    non_null = [r for r in archived if r["verdict_value"] not in (None, "null")]
    print(f"正常归档 {len(archived)}/{len(rows)}；主张非 null {len(non_null)}/{len(rows)}")
    prereg_ok = [r for r in rows if r["prereg_ok"]]
    print(f"裁决器认可预注册 {len(prereg_ok)}/{len(rows)}；获授等级（非 NA）"
          f" {len([r for r in rows if r['level'] not in (None, 'NA')])}/{len(rows)}")
    print(f"平均自写 caveat 数 {sum(r['n_caveats'] for r in rows) / len(rows):.1f}")


if __name__ == "__main__":
    main()

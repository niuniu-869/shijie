"""按批次目录里预先写死的口径挑候选发现。

不 import 被测模块，BH 自己写：判据要独立于被判的系统，否则口径一改，
「通过」的定义跟着改，等于没判。口径本身写在 `docs/rounds/<批次>/PRESPEC.md`，
先于任何结果，本脚本只执行它。

用法：.venv/bin/python engine/scripts/batch_candidates.py <批次目录名>
"""
import json, sys, re
from pathlib import Path
from collections import defaultdict

ROOT = Path(__file__).resolve().parents[2]
batch = sys.argv[1] if len(sys.argv) > 1 else "pipeline-batch-2"

def bh(ps):
    """Benjamini-Hochberg，返回与输入同序的校正 p。"""
    n = len(ps)
    if n == 0:
        return []
    order = sorted(range(n), key=lambda i: ps[i])
    adj = [0.0] * n
    prev = 1.0
    for rank, i in enumerate(reversed(order), start=1):
        k = n - rank + 1
        prev = min(prev, ps[i] * n / k)
        adj[i] = prev
    return adj

def concept(x):
    return re.sub(r"_(says|count|per_10k)$", "", x)

qrows = {}
for qf in (ROOT / "queue").glob(f"{batch}*.jsonl"):
    for line in qf.read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            qrows[r["task_key"]] = r

rows = [json.loads(l) for l in (ROOT / "docs/rounds" / batch / "batch.jsonl").read_text().splitlines() if l.strip()]
recs = []
for r in rows:
    if r.get("status") != "success" or not r.get("run_id"):
        continue
    rid = r["run_id"]
    evs = [json.loads(l) for l in (ROOT / "runs" / rid / "ledger.jsonl").read_text().splitlines() if l.strip()]
    rec = {"run": rid, "task_key": r["task_key"], "five": None, "p": None, "beta": None,
           "n": None, "x": None, "y": None, "domain": None, "caveats": 0, "forced": False,
           "prereg_ok": None, "family_p": None, "archived_spec": None, "main_spec": None,
           "spec_rebound": False}
    q = qrows.get(r["task_key"], {}).get("generator_params", {})
    rec["domain"] = q.get("sample_domain")

    # 预注册主规格＝**首个**完成估计的规格。引擎的 main_spec_id 取的是最后一个
    # （claim_compiler.py:239 的 reversed 兜底，而 Agent 从不在 finalize 里提交
    # effect_estimate，所以兜底永远生效），于是敏感性规格甚至负控规格会被当成主规格。
    # 实测 17 条归档里 5 条被绑错，最坏的一条归档的是 Y=intangible_ratio 的负控
    # （p=0.042），而主假说本身 p=0.848。本脚本一律按首个估计规格报数。
    first_est = None
    for e in evs:
        pl = e.get("payload", {})
        if e["event"] == "ESTIMATE" and pl.get("status") == "completed":
            first_est = pl.get("result") or {}
            break

    for e in evs:
        ev, pl = e["event"], e.get("payload", {})
        if ev == "ARCHIVE" and isinstance(pl.get("claim"), dict):
            c = pl["claim"]
            # 五值和 caveats 一样在 claim.result 下。早先读顶层拿到的永远是 None，
            # 只是后面 SCORE 事件又覆盖了一次，才没暴露——没有 SCORE 的运行会静默丢五值。
            rec["five"] = (c.get("result") or {}).get("verdict_value") or rec["five"]
            # caveats 在 claim.result 下，不在顶层。早先读顶层，于是 caveats 恒为 0、
            # forced 恒为 False——「强制弃权 0」这个数是结构性的，不是量出来的。
            cav = (c.get("result") or {}).get("caveats") or []
            rec["caveats"] = len(cav)
            rec["forced"] = any("forced_archive" in json.dumps(x, ensure_ascii=False) for x in cav)
            pre = c.get("prereg") or {}
            rec["x"] = pre.get("x_concept"); rec["y"] = pre.get("y_concept")
            eff = ((c.get("result") or {}).get("effect_estimate")) or {}
            rec["archived_spec"] = eff.get("spec_id")
            src = first_est if first_est else eff
            rec["main_spec"] = src.get("spec_id")
            rec["spec_rebound"] = bool(
                rec["archived_spec"] and rec["main_spec"]
                and rec["archived_spec"] != rec["main_spec"]
            )
            rec["p"] = src.get("p"); rec["beta"] = src.get("beta"); rec["n"] = src.get("n")
            rec["ci"] = src.get("ci")
        if ev == "FINALIZE":
            m = pl.get("multiplicity") or {}
            if m.get("p_adjusted") is not None:
                rec["family_p"] = m["p_adjusted"]
        if ev == "SCORE":
            rec["five"] = (pl.get("scorecard_row") or {}).get("verdict_value")
        if ev == "VERDICT":
            rt = (pl.get("verdict") or {}).get("real_track") or {}
            rec["prereg_ok"] = rt.get("prereg_ok")
    if rec["x"] is None:
        rec["x"] = q.get("x"); rec["y"] = q.get("y")
    recs.append(rec)

print(f"{batch}: 归档 {len(recs)} 条")
have_p = [r for r in recs if isinstance(r.get("p"), (int, float))]
# 全批次族（保守）
allp = [r["p"] for r in have_p]
alladj = bh(allp)
for r, a in zip(have_p, alladj):
    r["bh_batch"] = a
# 预先声明的族：同 (x 概念, y)
fam = defaultdict(list)
for r in have_p:
    fam[(concept(r["x"] or ""), r["y"])].append(r)
for key, group in fam.items():
    adj = bh([g["p"] for g in group])
    for g, a in zip(group, adj):
        g["bh_family"] = a
        g["fam_size"] = len(group)

print(f"有主假说 p 的: {len(have_p)}  原始 p<0.05: {sum(1 for r in have_p if r['p'] < 0.05)}")
print(f"族内 BH 存活: {sum(1 for r in have_p if r.get('bh_family', 1) < 0.05)}   全批次 BH 存活: {sum(1 for r in have_p if r.get('bh_batch', 1) < 0.05)}")
print()
hdr = f"{'x':>34} {'y':>30} {'域':>13} {'五值':>13} {'beta':>11} {'p':>9} {'族BH':>8} {'批BH':>8} {'n':>7} {'族':>3}"
print(hdr)
for r in sorted(have_p, key=lambda r: r["p"]):
    print(f"{str(r['x'])[:34]:>34} {str(r['y'])[:30]:>30} {str(r['domain'])[:13]:>13} {str(r['five']):>13} "
          f"{r['beta']:>11.6f} {r['p']:>9.5f} {r.get('bh_family',1):>8.4f} {r.get('bh_batch',1):>8.4f} {r['n']:>7} {r.get('fam_size',0):>3}")
print()
print("无主假说 p 的运行:", [(r["run"][-8:], r["five"], r["x"], r["y"]) for r in recs if r not in have_p])
from collections import Counter
print("五值分布:", dict(Counter(r["five"] for r in recs)))
print("强制弃权:", sum(1 for r in recs if r["forced"]), " prereg_ok 为真:", sum(1 for r in recs if r["prereg_ok"] is True))
rebound = [r for r in recs if r["spec_rebound"]]
print(f"引擎把主规格绑成了别的规格: {len(rebound)}/{len(recs)} 条（本表已按首个估计规格纠正）")
for r in rebound:
    print(f"  {r['run'][-8:]}  归档写的 {r['archived_spec']} → 实际主规格 {r['main_spec']}")

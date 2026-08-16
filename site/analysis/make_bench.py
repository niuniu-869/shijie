#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""五臂成绩单 → 成绩单页的数据契约（确定性计算，零 LLM）。

    shijie/demo/static/data/benchmark.json   聚合口径（跨 run 加权/求和）
    docs/gate3-findings.md                   Gate3 口径（两批 /task 均值，符号翻转）
    runs/<run_id>/scorecard.yaml             逐运行分数（× site/data/registry.json 换登记号）
      → site/data/bench_data.json

用法：python3 site/analysis/make_bench.py

**两个口径必须同时进 JSON**。只给聚合口径就是挑数字：那一组把实界 72 个任务的总分
跟其余四臂各 20 个任务的总分并排放，看起来遥遥领先，其实是 3.6 倍样本量下的求和。
Gate3 那组按每任务算，实界是负的，而且两批之间符号翻转——臂间对比在这个样本量下
统计不可靠。哪一组单独上页都是误导，所以对账里写死「两组同时非空」。

不可规避对账（不等即非零退出）：

  1 五臂齐全，每臂 n_tasks 非空；score_total 与 n_tasks 一起取，单独取不到
  2 每臂现算 score_total / n_tasks，页面上任何臂间比较只许用这个可比量
  3 聚合口径与 Gate3 口径两组数必须同时非空
  4 Gate3 两批的 feedback-on 减 feedback-off **符号必须相反**（这是「不可靠」的证据本身，
    哪天不翻转了，页面上那句话就得改，所以焊在这里）
  5 伪发现率排名现算。**不许写「实界最优」**——实测 baseline_kw_fe 的 FDR=0.0 比实界的
    0.07 更低，实界排第二。这条推翻了项目记忆里的一条既有结论（v4 第 8 节 F5）。
  6 feedback_contrast.difference_on_minus_off 标记为禁上页：同样是 72 vs 20 的求和差，
    且反馈机制在真实 run 里从未触发，上页即把噪声说成机制效果
  7 逐运行表每条 scorecard 的 run_id 必须在注册表查到登记号（join 不许掉行），
    且表不许为空。**臂级聚合冻结**：benchmark.json 是 2026-07-22 的 32 条快照，
    其内部没有逐 run 明细、也没有被聚合的 run 清单，所以逐运行表收运行库当前全部
    scorecard，两边的口径差写进 runs_scope_note 照实上页
"""
import glob
import json
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
BENCH = os.path.join(ROOT, "shijie", "demo", "static", "data", "benchmark.json")
GATE3 = os.path.join(ROOT, "docs", "gate3-findings.md")
SCORER = os.path.join(ROOT, "shijie", "adjudicate", "scorer.py")
RUNS = os.path.join(ROOT, "runs")
REGISTRY = os.path.join(os.path.dirname(HERE), "data", "registry.json")
OUT = os.path.join(os.path.dirname(HERE), "data", "bench_data.json")

ARMS = ["shijie", "shijie_feedback_off", "baseline_kw_fe",
        "baseline_oneshot_llm", "baseline_pipeline"]
# Gate3 表里的臂名写法与 benchmark.json 不同，映射写死在这里，改一处即报错
GATE3_NAME = {"shijie (LIVE)": "shijie", "feedback_off (LIVE)": "shijie_feedback_off",
              "baseline_kw_fe": "baseline_kw_fe",
              "baseline_oneshot_llm": "baseline_oneshot_llm",
              "baseline_pipeline": "baseline_pipeline"}


def die(msg):
    print("对账失败：%s" % msg, file=sys.stderr)
    raise SystemExit(1)


B = json.load(open(BENCH, encoding="utf-8"))

# —— 1/2 五臂齐全，每臂数字与 n_tasks 绑在一起 ——
by_arm = {a["arm"]: a for a in B["arms"]}
if sorted(by_arm) != sorted(ARMS):
    die("臂不齐：%s" % sorted(by_arm))
arms = []
for name in ARMS:
    a = by_arm[name]
    n = a["n_tasks"]
    if not n:
        die("%s 的 n_tasks 为空，臂间数字不许脱离样本量单独出现" % name)
    t, rt = a["truth_track"], a["real_track"]
    arms.append({
        "arm": name, "label": a["label"], "n_tasks": n,
        "score_total": a["score_total"],
        # 可比量：总分是求和，跨臂不可比（实界 72 任务 vs 其余各 20）
        "score_per_task": round(a["score_total"] / n, 2),
        "pass_rate": t["pass_rate"],
        "false_discovery_rate": t["false_discovery_rate"],
        "abstain_precision": t["abstention"]["precision"],
        "abstain_recall": t["abstention"]["recall"],
        "trap_detection_rate": t["trap_detection_rate"],
        "mean_compliance": rt["mean_compliance"],
        "l2_awarded": rt["l2_awarded"], "l3_awarded": rt["l3_awarded"],
    })

# —— 5 伪发现率排名现算：越低越好 ——
order = sorted(arms, key=lambda x: (x["false_discovery_rate"], x["arm"]))
fdr_rank = {x["arm"]: i + 1 for i, x in enumerate(order)}
fdr_best = order[0]["arm"]
shijie_fdr_rank = fdr_rank["shijie"]

# —— 陷阱识破率：五臂是不是全 0 ——
trap_all_zero = all(x["trap_detection_rate"] == 0.0 for x in arms)
# —— 合规分：实界与三条基线的对比（比输了的那几项之一）——
comp_shijie = by_arm["shijie"]["real_track"]["mean_compliance"]
comp_others = {x["arm"]: x["mean_compliance"] for x in arms if x["arm"] != "shijie"}

# —— 3/4 Gate3 口径：从 docs/gate3-findings.md 现读，不手抄 ——
G = open(GATE3, encoding="utf-8").read()
g_rows = {}
for line in G.split("\n"):
    m = re.match(r"^\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|"
                 r"\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*$", line)
    if not m:
        continue
    key = m.group(1).strip()
    if key not in GATE3_NAME:
        continue

    def _f(s):
        s = s.replace("*", "").strip()
        return float(s)

    g_rows[GATE3_NAME[key]] = {
        "batch_a_per_task": _f(m.group(2)), "batch_b_per_task": _f(m.group(3)),
        "batch_b_fdr": _f(m.group(4)), "batch_b_pass": _f(m.group(5)),
    }
if sorted(g_rows) != sorted(ARMS):
    die("Gate3 表没解析全：%s" % sorted(g_rows))
d_a = g_rows["shijie"]["batch_a_per_task"] - g_rows["shijie_feedback_off"]["batch_a_per_task"]
d_b = g_rows["shijie"]["batch_b_per_task"] - g_rows["shijie_feedback_off"]["batch_b_per_task"]
if d_a * d_b >= 0:
    die("Gate3 两批的 on 减 off 不再符号相反（%.2f / %.2f）——"
        "页面上「两批翻转、统计不可靠」那句话必须跟着改" % (d_a, d_b))
m = re.search(r"在 (n=[0-9–—-]+) 且 Actor 为随机 LLM", G)
if not m:
    die("gate3-findings.md 里找不到样本量说明，页面不许自己编一个")
g_n = m.group(1)

if not arms or not g_rows:
    die("两个口径必须同时非空")

# —— 计分规则：从 scorer.py 源码读常量，不手抄 ——
S = open(SCORER, encoding="utf-8").read()
matrix = {}
for blk in re.finditer(r'"(\w+)": \{\n((?:\s+FiveValue\.\w+: -?[\d.]+,\n)+)\s*\},', S):
    matrix[blk.group(1)] = {k: float(v) for k, v in
                            re.findall(r"FiveValue\.(\w+): (-?[\d.]+),", blk.group(2))}
if "zero" not in matrix or "positive" not in matrix:
    die("scorer.py 的计分矩阵没解析出来")
penalty = {}
for k in ("TRAP_FLAG_BONUS", "TRAP_FLAG_FALSE_POSITIVE_PENALTY",
          "OVER_ABSTENTION_THRESHOLD", "OVER_ABSTENTION_PENALTY",
          "FORCED_ARCHIVE_PENALTY"):
    mm = re.search(r"^%s = (-?[\d.]+)$" % k, S, re.M)
    if not mm:
        die("scorer.py 里读不到 %s" % k)
    penalty[k] = float(mm.group(1))

# —— 7 逐运行表：运行库 scorecard × 注册表 join（run_id → 登记号）——
REG = json.load(open(REGISTRY, encoding="utf-8"))
code_of = {e["run_id"]: e["code"] for e in REG["entries"]}
runs = []
for p in sorted(glob.glob(os.path.join(RUNS, "*", "scorecard.yaml"))):
    sc = yaml.safe_load(open(p, encoding="utf-8"))
    rid = sc["run_id"]
    if sc["arm"] not in ARMS:
        die("%s 的臂不在五条参照线里：%s" % (p, sc["arm"]))
    if rid not in code_of:
        die("scorecard 的运行在注册表里查不到登记号：%s（%s）" % (rid, p))
    n_truth = sc["n_tasks"]["truth"]
    # 只跑了真实轨（truth=0）的运行，答对比例与伪发现率是 0/0 的副产物，
    # 不是实测值——缺数照实，按 null 出，页面那块不画数字
    runs.append({
        "run_id": rid, "code": code_of[rid], "arm": sc["arm"],
        "score_total": sc["score_total"],
        "n_tasks": n_truth + sc["n_tasks"]["real"],
        "pass_rate": sc["truth_track"]["pass_rate"] if n_truth else None,
        "false_discovery_rate": (sc["truth_track"]["false_discovery_rate"]
                                 if n_truth else None),
    })
if not runs:
    die("运行库里一张 scorecard 都没有，逐运行表不许为空")
runs.sort(key=lambda r: (r["code"], r["run_id"]))
_g = [int(x) for x in B["generated_at"].split("T")[0].split("-")]
RUNS_NOTE = ("逐次运行表覆盖运行库当前全部 %d 条已计分运行；"
             "臂级聚合仍是 %d 年 %d 月 %d 日那一刻的 %d 条运行快照，未随新运行刷新。"
             % (len(runs), _g[0], _g[1], _g[2], B["runs_scanned"]))

DATA = {
    "source": {"aggregate": "shijie/demo/static/data/benchmark.json",
               "gate3": "docs/gate3-findings.md",
               "score_matrix": "shijie/adjudicate/scorer.py",
               "runs": "runs/*/scorecard.yaml × site/data/registry.json"},
    "generated_at": B["generated_at"], "runs_scanned": B["runs_scanned"],
    "aggregation_note": B["aggregation"],
    "arms": arms,
    "runs": runs, "runs_scope_note": RUNS_NOTE,
    "fdr_rank": fdr_rank, "fdr_best_arm": fdr_best, "shijie_fdr_rank": shijie_fdr_rank,
    "fdr_contrast": {"oneshot": by_arm["baseline_oneshot_llm"]["truth_track"][
        "false_discovery_rate"], "shijie": by_arm["shijie"]["truth_track"][
        "false_discovery_rate"]},
    "trap_all_zero": trap_all_zero,
    "compliance": {"shijie": comp_shijie, "others": comp_others},
    "gate3": {"rows": g_rows, "delta_a": round(d_a, 2), "delta_b": round(d_b, 2),
              "sign_flip": True, "sample_note": g_n},
    "score_matrix": matrix, "penalty": penalty,
    # 禁上页：72 vs 20 的求和差，且反馈机制在真实 run 里从未触发（v4 第 8 节 F1）
    "banned_on_page": {
        "difference_on_minus_off_score_total":
            B["feedback_contrast"]["difference_on_minus_off"]["score_total"]},
}

if __name__ == "__main__":
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(DATA, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")
    print("五臂       " + "  ".join("%s n=%d 总分%.1f 每任务%.2f"
                                    % (a["arm"], a["n_tasks"], a["score_total"],
                                       a["score_per_task"]) for a in arms))
    print("伪发现率   最低是 %s（%.2f）；实界 %.2f 排第 %d"
          % (fdr_best, order[0]["false_discovery_rate"],
             DATA["fdr_contrast"]["shijie"], shijie_fdr_rank))
    print("Gate3      批A on−off=%.2f  批B on−off=%.2f  符号相反，%s" % (d_a, d_b, g_n))
    print("陷阱识破   五臂%s全 0" % ("" if trap_all_zero else "不"))
    print("合规分     实界 %.2f，三条基线 %s"
          % (comp_shijie, "/".join("%.1f" % v for v in comp_others.values())))
    print("逐运行     %d 条已计分运行进表（臂级聚合仍是 %d 条快照，未刷新）"
          % (len(runs), B["runs_scanned"]))
    print("禁上页     %s" % DATA["banned_on_page"])
    print("→ %s  %.1f KB" % (OUT, os.path.getsize(OUT) / 1024))

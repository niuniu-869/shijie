#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全库运行注册表 → 站点的页面管理地基（确定性计算，零 LLM）。

    runs/*/                      →  site/data/registry.json

用法：
    python3 site/analysis/make_registry.py [--runs <目录>] [--out <文件>]

—— 为什么要有登记号 ——

一次运行要能占住一个**永久、唯一、可以口头念**的地址，过程、结果、校验挂在它下面。
在这之前站点只有一条写死的 `/run/`，全库 106 条运行里只有一条有地方可去，
换一条主展就得改构建参数——那不是页面管理，那是把一条运行钉死在一个 URL 上。

    /runs/                       总目
    /runs/<登记号>/              这一次运行
    /runs/<登记号>/log/          过程
    /runs/<登记号>/result/       结果
    /runs/<登记号>/check/        校验

—— 登记号为什么是纯数字 ——

`desk.assert_no_jargon` 规定机构层**可见文本里一个拉丁标识符都不许有**（白名单只有
DeepSeek / SHIJIE / AI）。所以 `SJ-K7M2QX` 这类号一上页就构建失败。纯数字档案号
反而是档案馆、专利、国标的通行做法，中文读者一眼认得出那是个编号。

    登记号 = 年 - 月日 - 六位内容指纹        例：2026-0802-306521

指纹取 `sha256(run_id)` 的前 32 位模一百万。**它只由 run_id 决定**：
增删别的运行不会让已发出去的号改变，这是永久链接的前提。流水号做不到这一点。

位数是 2026-08-07 在 `runs/` 全部 107 个目录上实测定的（其中 106 个有账本、入表）：
4 位撞 2 组（`2026-0723-5079` 与
`2026-0723-9859` 各被两条运行抢），5 位不撞但余量薄——最忙那天四十条运行挤在十万个号里，
再攒几条随时会撞。取 6 位。**登记号发出去就不能改，位数只有第一次这一个机会定。**

—— 不可规避对账（不等即非零退出）——

  1 登记号全库唯一。撞号不是「换一个就好」——两条运行抢同一个地址，
    旧链接会静默指向另一次运行。撞了就当场失败，让人来把指纹位数加宽。
  2 登记号可逆查：注册表里 code → run_id 与 run_id → code 双向一一对应。
  3 事件数 == ledger.jsonl 行数；seq 从 0 起连续无缺口。
  4 轨别按账本首条的 model_id 现判，不按目录名猜。**脚本轨不许被标成真实轨**——
    拿脚本回放冒充 AI 自主研究会直接撞署名分层红线。

本脚本**只做清点，不做链校验**：逐条哈希核对由 `make_ledger.py --all` 做
（全库 106 条每次都验，一条不过就不出 JSON），总目页也不展示链状态。
"""
import argparse
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
DEFAULT_RUNS = os.path.join(ROOT, "runs")
OUT = os.path.join(os.path.dirname(HERE), "data", "registry.json")

# 指纹位数。撞号时**加宽这个数**再重跑，不要去给某一条运行手工指定号——
# 手工指定会让「号只由 run_id 决定」这条失效，那才是永久链接真正的地基。
FP_DIGITS = 6

# 轨别。页面上只出现中文，英文原名留在 JSON 里作对账用。
TRACK_CN = {"real": "真实轨", "scripted": "脚本轨", "batch": "批次"}

# 裁决值 → 人话。null 是「证据不足」，不是「没有裁决」。
# **全站唯一一份**：make_ledger.py 的裁决摘要直接 import 它。此前两边各存一份，
# 结果这里漏了 `sig_pos`，77 条运行在总目上被写成「没跑到裁决那一步」——
# 它们其实都跑完了裁决，只是这张表查不到那个值就退回了缺省文案。
# 「显著」是全站禁用词（desk.BAD_PUB），所以 sig_pos 说「明显」不说「显著」。
VERDICT_CN = {"null": "证据不足", "sig_pos": "看到了明显的正向变化",
              "sig_neg": "看到了明显的反向变化", "cannot_identify": "识别不出",
              "positive": "看到了变化", "negative": "看到了反向变化",
              "conditional": "有条件成立"}

TS_RE = re.compile(r"_(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})")


def die(msg):
    print("对账失败：%s" % msg, file=sys.stderr)
    raise SystemExit(1)


def fingerprint(run_id, digits=FP_DIGITS):
    """run_id → 六位内容指纹。只由 run_id 决定，增删别的运行不影响它。"""
    h = hashlib.sha256(run_id.encode("utf-8")).hexdigest()
    return str(int(h[:8], 16) % (10 ** digits)).zfill(digits)


def code_of(run_id, digits=FP_DIGITS):
    m = TS_RE.search(run_id)
    if not m:
        die("run_id 里没有时间戳，编不出登记号：%s" % run_id)
    y, mo, d = m.group(1), m.group(2), m.group(3)
    return "%s-%s%s-%s" % (y, mo, d, fingerprint(run_id, digits))


def date_cn(run_id):
    m = TS_RE.search(run_id)
    return "%s 年 %d 月 %d 日" % (m.group(1), int(m.group(2)), int(m.group(3)))


def scan_one(runs_dir, name):
    """清点一条运行。读不动的返回 None（连账本都没有的目录不进注册表）。"""
    path = os.path.join(runs_dir, name, "ledger.jsonl")
    if not os.path.isfile(path):
        return None
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    if not rows:
        return None

    # 对账 3：seq 从 0 起连续无缺口
    seqs = [r.get("seq") for r in rows]
    if seqs != list(range(len(rows))):
        die("%s 的 seq 有缺口或不从 0 起（共 %d 条）" % (name, len(rows)))

    first = rows[0]
    model = (first.get("payload") or {}).get("model_id")
    # 对账 4：轨别按账本首条现判，不按目录名猜
    if name.startswith("batch_"):
        track = "batch"
    elif model == "scripted":
        track = "scripted"
    elif model:
        track = "real"
    else:
        track = "batch" if len(rows) > 200 else "scripted"

    verdict, question, family, arm, seed, budget = None, None, None, None, None, None
    n_members = 0
    for r in rows:
        pl = r.get("payload") or {}
        ev = r.get("event")
        if ev == "RUN_START":
            arm = pl.get("arm") or arm
            seed = pl.get("seed") if pl.get("seed") is not None else seed
        elif ev == "TASK_ISSUED":
            # 题目在 payload.task 里，不在 payload 顶层。实测全库 106 条一律是这个形状；
            # 猜顶层会静默取到 None，总目上表现为「这条运行没有题目」，不会报错。
            t = pl.get("task") or {}
            question = question or t.get("question")
            family = family or t.get("family_id")
            budget = budget or t.get("budget")
        elif ev == "SCORE":
            # 裁决取自 SCORE，不取 VERDICT——VERDICT 带的是等级与诊断，
            # 两者混淆会把「等级 NA」写成「裁决 NA」。
            # 值在 payload.scorecard_row.verdict_value，同样嵌了一层。
            row = pl.get("scorecard_row") or {}
            if row.get("verdict_value") is not None:
                verdict = str(row["verdict_value"])
                n_members += 1

    # 对账 5：取空必须是「账本里真没有」，不许是「取的路径不对」。
    # 这两条是补写的——第一版把 question 猜在 payload 顶层、verdict 猜在 SCORE 顶层，
    # 两处实际都嵌了一层，结果 18 条真实运行全部静默显示「无裁决」而构建照样成功。
    # 静默取空比报错难查得多，所以在这里焊死。
    evs = {r.get("event") for r in rows}
    if "TASK_ISSUED" in evs and question is None:
        die("%s 有领题事件却取不到题目——payload 形状变了，先查路径别改页面" % name)
    if "SCORE" in evs and verdict is None:
        die("%s 有计分事件却取不到裁决——payload 形状变了，先查路径别改页面" % name)

    # 批次轨：一条账本装的是**多个成员任务各自的裁决**，没有「这一批的一个裁决」。
    # 上面那个循环取的是最后一个成员的裁决值——2026-0722-256583 有 13 个「识别不出」、
    # 4 个「证据不足」、3 个「看到了明显的正向变化」，总目却按最后一条印成「证据不足」。
    # 一条运行只能有一个裁决这个假设，在批次轨上不成立，所以这里照实留空、另记成员数。
    if track == "batch" and n_members > 1:
        verdict = None

    return {
        "run_id": name,
        "code": code_of(name),
        "date_cn": date_cn(name),
        "track": track,
        "track_cn": TRACK_CN[track],
        "model_id": model,
        "n_events": len(rows),
        "verdict": verdict,
        "verdict_cn": VERDICT_CN.get(verdict) if verdict else None,
        # 这条账本里各自裁决过的成员任务数。非批次轨恒为 1，批次轨是这一批的题数。
        "n_members": n_members,
        "question": question,
        "family_id": family,
        "budget": budget,
        "arm": arm,
        "seed": seed,
    }


def build(runs_dir):
    names = sorted(d for d in os.listdir(runs_dir)
                   if os.path.isdir(os.path.join(runs_dir, d)))
    entries, skipped = [], []
    for n in names:
        e = scan_one(runs_dir, n)
        (entries.append(e) if e else skipped.append(n))

    # 对账 1：登记号全库唯一
    by_code = {}
    for e in entries:
        by_code.setdefault(e["code"], []).append(e["run_id"])
    dup = {c: v for c, v in by_code.items() if len(v) > 1}
    if dup:
        die("登记号撞号（把 FP_DIGITS 加宽再重跑，别给某一条手工指号）：\n  "
            + "\n  ".join("%s ← %s" % (c, "、".join(v)) for c, v in dup.items()))

    # 对账 2：code ↔ run_id 双向一一对应
    if len(by_code) != len(entries):
        die("登记号与运行不是一一对应")
    for e in entries:
        if code_of(e["run_id"]) != e["code"]:
            die("%s 的登记号不可复算" % e["run_id"])

    counts = {}
    for e in entries:
        counts[e["track"]] = counts.get(e["track"], 0) + 1

    return {
        "entries": entries,
        "n_runs": len(entries),
        "counts": counts,
        "counts_cn": {TRACK_CN[k]: v for k, v in counts.items()},
        "skipped": skipped,
        "fp_digits": FP_DIGITS,
        "code_format": "年-月日-六位内容指纹；指纹 = sha256(run_id) 前 32 位模一百万",
        "source": {"runs": os.path.relpath(runs_dir, ROOT)},
    }


def main():
    ap = argparse.ArgumentParser(description="全库运行注册表 → site/data/registry.json")
    ap.add_argument("--runs", default=DEFAULT_RUNS)
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()

    reg = build(a.runs)
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(reg, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")

    print("注册表 %s" % os.path.relpath(a.out, ROOT))
    print("运行     %d 条（%s）" % (reg["n_runs"],
          "，".join("%s %d" % (TRACK_CN[k], v) for k, v in sorted(reg["counts"].items()))))
    if reg["skipped"]:
        print("无账本   %d 个目录未入表：%s" % (len(reg["skipped"]), "、".join(reg["skipped"])))
    print("登记号   %d 位指纹，全库唯一已对账" % FP_DIGITS)
    real = [e for e in reg["entries"] if e["track"] == "real"]
    for e in real[:3]:
        print("   例  %s  ← %s  %d 步  %s"
              % (e["code"], e["run_id"], e["n_events"], e["verdict_cn"] or "无裁决"))


if __name__ == "__main__":
    main()

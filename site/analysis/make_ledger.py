#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""账本 → 运行实录页的数据契约（确定性计算，零 LLM）。

    runs/<run_id>/{run.yaml, ledger.jsonl}  →  site/data/ledger_data.json     （单条，默认主展）
                                             →  site/data/ledger/<code>.json  （--all，全量 106 条）

用法：
    python3 site/analysis/make_ledger.py [--run <run_id>]
    python3 site/analysis/make_ledger.py --all

**run_id 参数化是硬要求**（v4 第 8 节 F1）：主展换一条 run 只改这一个参数 + 重跑本脚本，
不重写页面。事件对照表、检查项、裁决段一律从账本现算，页面里不许硬编码任何计数或结论。

**全量化（2026-08-07，接口化 A 起步）**：契约 docs/design/api-schema-v1.md 把
「每条运行一份 JSON」定为 `/api/runs/<code>` 的数据源。本脚本因此对全库 106 条都能 build。
原则是契约第一条「缺数照实」：

  · 批次轨（batch_）一条账本装多个成员任务，各自提假设、各自裁决、各自计分——
    verdict 段如实给出批次成绩单（scorecard 原文）+ 逐成员明细（members），
    绝不把多个成员捏成一个分数。diag_detail 是单份形状，装不下多成员，批次轨缺省为 None。
  · 脚本轨 / 早期真实轨的裁决走 truth_track（对照标准答案），没有 real_track 的
    等级与四道关诊断——verdict 段这些键照实给 None，truth_track 原文照录。
  · 摸索段零报错的运行（20260723 批次等）：probe.repeat_error / field_error 给 None，
    页面照实写「没踩坑」。整条没有 PROPOSE 的运行（批次轨 baseline 臂不提假设）：
    probe 整段 None。
  · 短账本（事件数少于写死序号 19/32/44）：expected_readout 按实际条数截断，只出存在的序号。

不可规避对账（不等即非零退出，不是打印警告）：

  1 事件数 == ledger.jsonl 行数
  2 seq 从 0 起连续无缺口
  3 逐条 payload_hash == sha256(canonical_json(payload))
  4 逐条 entry_hash  == sha256(canonical_json(材料))，材料字段与引擎逐字同构
  5 逐条 prev_hash == 前一条 entry_hash
    **例外：seq 0 的 prev_hash 是创世值**——它不指向任何前一条，而是 run 元信息的哈希。
    本脚本不把它当例外放过：从 run.yaml 现算 sha256(canonical_json(run_meta)) 与之比对，
    对不上同样非零退出。链因此是首尾闭合的，没有「第一环凭空来」的缺口。
  6 事件类型计数之和 == 总事件数；缺席的类型记 0，不用别的 run 补齐
  7 verdict_value 取自 **SCORE** 事件（VERDICT 事件带的是 level_awarded/diagnostics，
    不带 verdict_value；两者混淆会让页面把「等级 NA」写成「裁决 NA」）

链验是全量模式的硬门槛：任何一条对账失败，那条运行不出 JSON（旧文件也先删掉），
汇总里列出 run_id，脚本非零退出。

另产出**页面无法自证的那部分**：seq 19/32/44 三处的读数期望值。它写进 JSON 给 qa.py 用，
**不写进页面**——期望值一旦嵌进页面，「拖到 44 再拖回 19 读数对不对」就成了自己考自己。
"""
import argparse
import collections
import hashlib
import json
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import make_registry  # noqa: E402  （登记号与裁决人话的唯一事实源，同目录）

ROOT = os.path.dirname(os.path.dirname(HERE))
DEFAULT_RUN = "run_20260802T180321026967Z_s42_60cc3e6e"
OUT = os.path.join(os.path.dirname(HERE), "data", "ledger_data.json")
REGISTRY = os.path.join(os.path.dirname(HERE), "data", "registry.json")
LEDGER_DIR = os.path.join(os.path.dirname(HERE), "data", "ledger")

# 环境定义的全部事件类型（取自 shijie/core/schemas.py 的 EventType，顺序即流程顺序）
EVENT_TYPES = ["RUN_START", "TASK_ISSUED", "PROPOSE", "REGISTER", "QUERY", "EXEC",
               "SPEC", "ESTIMATE", "VERIFY", "FEEDBACK", "REVISE", "FINALIZE",
               "COMPILE", "VERDICT", "SCORE", "ARCHIVE", "RUN_END"]
# 事件类型的中文说法。**页面上只出现中文**（2026-08-06 用户当轮要求：机构层不再给
# 技术审稿人看，按「评委随手翻、看不懂就划走」校准），英文原名留在这份 JSON 里作对账用。
EVENT_CN = {
    "RUN_START": "开跑", "TASK_ISSUED": "领题", "PROPOSE": "提出假设",
    "REGISTER": "把假设定下来", "QUERY": "查数据", "EXEC": "跑自己写的代码",
    "SPEC": "定算法", "ESTIMATE": "算", "VERIFY": "做检查",
    "FEEDBACK": "被退回", "REVISE": "改稿", "FINALIZE": "交稿",
    "COMPILE": "整理结论", "VERDICT": "裁决", "SCORE": "计分",
    "ARCHIVE": "归档", "RUN_END": "收工",
}

# 字段名 → 人话。账本里研究员点名要的每一列，页面上都得说成人能读的东西。
# 缺一个就会有英文串漏到页面上，构建期的拉丁标识符守卫会当场拦下。
FIELD_CN = {
    "firm_id": "公司编号", "year": "年份", "city_id": "所在城市",
    "city_name": "城市名", "province": "省份", "industry": "行业代码",
    "industry_name": "行业", "is_financial": "是不是金融业",
    "revenue_ps": "每股营业收入", "net_assets_ps": "每股净资产",
    "roa": "总资产回报率", "roe": "净资产收益率", "leverage": "负债率",
    "intangible_ratio": "无形资产比重", "asset_growth": "资产增速",
    "event_year": "获批年份", "treated_post": "获批之后",
    "rel_year": "距获批第几年", "is_soe": "是不是国企",
    "non_tech": "非技术行业", "size": "公司规模", "table": "表名",
    "firm_year_panel": "企业年度账目表", "policy_events": "试验区批复表",
    "firm_city_history": "公司所在地表",
    # —— 以下为 2026-08-07 全库化时补的（此前只覆盖主展那一条运行点过的列）——
    # 说法取自引擎自己的字段字典 `shijie/connectors/mock/connector.py::_DESCRIPTIONS`，
    # 不是在这里另起一套：同一列在账本里和页面上必须是同一个意思。
    "y": "这次要解释的那一列", "employees": "员工人数",
    "rd_intensity": "研发投入占营业收入的比重", "soft_assets": "无形资产占比",
    "patent_cnt": "专利数量", "size_tercile": "按规模分的三档",
    "event_type": "政策事件类型", "batch": "政策批次",
    "city_tier": "城市层级", "gdp_growth": "地区生产总值增长率",
    "fiscal_ratio": "财政支出占比", "city_name": "城市名",
    "start_year": "这条对应关系从哪年起算", "end_year": "这条对应关系到哪年为止",
    "nc_admin_expense": "管理费用（拿来当对照的那个指标）",
    "x_tech_reserve": "出题时预留的干扰列", "x_mediator": "出题时预留的干扰列",
    # 说与做的两套得分。概念名单取自 `shijie/taskgen/registry.py::_CONCEPT_LABELS`。
    "discourse_adoption_gap": "说与做之间的差距",
    # 出题时故意打乱数据的那几列（陷阱任务）：名字本身就是题眼，照实说清是什么。
    "claimed_event_year": "题面自报的获批年份",
    "event_year_correct": "没被打乱之前的获批年份",
    "city_id_correct": "没被打乱之前的所在城市",
    "merge_key_year": "两张表对起来用的年份",
    "merge_key_mismatch": "两张表对不上的标记",
    "prior_finding_id": "拿来对照的那条已有发现的编号",
    "prior_direction": "拿来对照的那条已有发现是什么方向",
}
# 六个概念 × 说/做两层的得分列。逐个手写会漏，随引擎的名单现生成。
CONCEPT_CN = {"ai": "人工智能", "digital_economy": "数字经济",
              "zhuanjingtexin": "专精特新", "green_transition": "绿色转型",
              "carbon_neutral": "碳中和", "new_quality_productivity": "新质生产力"}
for _k, _cn in CONCEPT_CN.items():
    FIELD_CN["kw_score_%s" % _k] = "「%s」说得多不多" % _cn
    FIELD_CN["adopt_score_%s" % _k] = "「%s」做没做" % _cn
# 检查项 → 一句话说清它在查什么。名字本身不上页。
CHECK_CN = {
    "pre_trend": "获批之前，两边的走势是不是本来就一样",
    "placebo": "把名单和时点随机打乱，还会不会算出同样的结果",
    "negative_control": "拿一个本来就不该受影响的指标试一下",
    "multiple_testing": "算了很多次，有没有把碰巧算出来的挑出来当发现",
}
# 检查项的短标签，给读数那一行用（长句子塞不进读数）。
CHECK_SHORT = {"pre_trend": "看前期走势", "placebo": "打乱重算",
               "negative_control": "拿不该受影响的指标试", "multiple_testing": "校正多次比较"}
# 算法设定的名字 → 第几版。研究员自己起的名字（`main_roa_v2`、`s_0001_f948f8`）不上页。
# 主展那一条的两版在这里留了名，是因为它的实录页按这两个说法排过版；
# 其余运行按**出场次序**现编号（`_spec_cn_of`），一条运行最多见过 104 版设定，
# 手写一张表是不可能的，而落一个就有一串拉丁名漏到页面上。
SPEC_CN = {"main_roa": "第一版设定", "main_roa_v2": "第二版设定"}

_CN_DIGIT = "〇一二三四五六七八九"


def num_cn(i):
    """1–999 的中文数字。设定版次要出现在读数那一行，不能是阿拉伯数字——
    读数那行的数字没有登记出处，白名单会当场拦下。"""
    if i < 10:
        return _CN_DIGIT[i]
    if i < 20:
        return "十" + (_CN_DIGIT[i % 10] if i % 10 else "")
    if i < 100:
        return _CN_DIGIT[i // 10] + "十" + (_CN_DIGIT[i % 10] if i % 10 else "")
    tail = i % 100
    head = _CN_DIGIT[i // 100] + "百"
    if not tail:
        return head
    if tail < 10:
        return head + "零" + _CN_DIGIT[tail]
    return head + num_cn(tail)


def spec_cn_of(rows):
    """这一条运行里出现过的算法设定 → 「第几版设定」，按出场次序编。

    主展那两版仍走 SPEC_CN 的成稿说法；它们的出场次序恰好也是一、二版，
    所以两条路给出的是同一个字，主展页面一个字不变。
    """
    out, seen = {}, []
    for r in rows:
        if r["event"] == "SPEC" and "spec" in r["payload"]:
            sid = r["payload"]["spec"]["spec_id"]
            if sid not in out:
                seen.append(sid)
                out[sid] = SPEC_CN.get(sid) or ("第%s版设定" % num_cn(len(seen)))
    return out

# 假设的预期方向 → 人话。语料实测取值：positive/pos/negative/undetermined/unknown。
# 假设原文里常夹拉丁缩写（ROA、DID），不能整段引上页，所以只复述方向。
DIRECTION_CN = {"positive": "它预期是变好。", "pos": "它预期是变好。",
                "negative": "它预期会变差。", "zero": "它预期不变。",
                "undetermined": "它没把预期方向写死。", "unknown": "它没把预期方向写死。"}
# 交稿时草稿自报的结论 → 人话。主展运行的草稿结论是 null，既有说法是「看不出变化」。
DRAFT_VERDICT_CN = {"sig_pos": "看到了明显的正向变化", "sig_neg": "看到了明显的反向变化",
                    "null": "看不出变化", "cannot_identify": "识别不出"}
# 裁决值 → 人话（truth 轨裁决摘要用）。语料实测：sig_pos/sig_neg/null/cannot_identify。
# **不在这里另存一份**：总目页与实录页说同一个裁决值，一处漏词另一处不会跟着漏，
# 这类分叉查起来极慢（77 条运行被总目写成「没跑到裁决那一步」就是这么来的）。
VERDICT_VALUE_CN = make_registry.VERDICT_CN


def cn_field(name):
    return FIELD_CN.get(name, name)


def cn_fields(names):
    return "、".join(cn_field(n) for n in names)


def diag_detail(rows, est_betas):
    """检查项明细 → 结果页可画的形状。

    只摘**图上真要用**的字段，不整块搬：账本里那一坨嵌套结构直接内联进页面，
    会把产物撑大一圈，而页面用不到其中大部分。

    两项对账（不等即非零退出）：
      · 打乱重算的次数必须等于账本自报的 n，也必须等于结果数组的长度
      · 打乱里记的「真实那一次」必须逐位等于账本里某个 ESTIMATE 事件算出来的数——
        对不上说明这两块讲的不是同一次估计，图就会把两回事画成一回事。
        多规格运行的账本里 ESTIMATE 不止一个，这里对「任何一个」比，不对「第一个」比。
    """
    out = {}
    for r in rows:
        if r.get("event") != "VERIFY" or "diagnostics" not in (r.get("payload") or {}):
            continue
        for name, d in r["payload"]["diagnostics"].items():
            det = d.get("detail") or {}
            if name == "placebo":
                betas = det.get("placebo_betas") or []
                n = det.get("n")
                if n is not None and n != len(betas):
                    die("打乱重算自报 %s 次，实际给了 %d 个结果" % (n, len(betas)))
                out["placebo"] = {"actual": det.get("actual_beta"), "betas": betas,
                                  "n": len(betas), "passed": bool(d.get("passed")),
                                  "p_value": d.get("p_value")}
            elif name == "pre_trend":
                leads = det.get("lead_estimates") or {}
                # 键长这样：`rel_year::-3.0`。页面上要的是「获批前 3 年」，
                # 在这里就换成人话，别把带冒号的原键漏到页面上去。
                items = []
                for k, v in sorted(leads.items(), key=lambda kv: float(kv[0].split("::")[-1])):
                    yr = int(float(k.split("::")[-1]))
                    items.append({"label": "获批前 %d 年" % abs(yr), "value": v})
                out["pre_trend"] = {"leads": items, "passed": bool(d.get("passed")),
                                    "p_value": d.get("p_value")}
    if "placebo" in out and out["placebo"]["actual"] is not None:
        if not any(abs(out["placebo"]["actual"] - b) <= 1e-12 for b in est_betas):
            die("打乱重算里记的「真实那一次」(%r) 与账本里任何一个算出来的数都对不上"
                % out["placebo"]["actual"])
    return out


def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")


def sha256_hex(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return "sha256:" + hashlib.sha256(data).hexdigest()


def die(msg):
    print("对账失败：%s" % msg, file=sys.stderr)
    raise SystemExit(1)


# ================================================================ 逐条摘要
# 摘要由 payload 现算，页面不许另写一份。所有出现在摘要里的数字都是账本原值，
# 页面渲染时走 .num 溯源判定（文本必须是账本原文的逐字子串）。
#
# 主展家族（real_pilot_did）的成稿说法逐字保留——它的实录页就是按这些话排的版。
# 其他家族/轨别只从账本实载的字段复述（方向、窗口、对照个数、符号、显著性），
# 不替运行编故事；假设原文、设定名里夹拉丁缩写，一律不引进中文摘要。
def _err_fields(msg):
    """从环境的报错里把字段名摘出来换成人话。

    「未知字段」有两种形态：带可用字段清单的（`未知字段: a, b；本连接器可用字段: …`）
    与不带的（`'未知字段: batch, event_type'`）。第一版只认带分号那种，
    另一种静默摘出空清单，全库 38 条事件因此印出「问的字段这个库里没有：。」——
    不报错，只是话说了一半。所以这里两种都认。
    """
    m = re.search(r"未知字段:\s*([^；']+)", msg)
    if m:
        return [x.strip() for x in m.group(1).split(",") if x.strip()]
    m = re.search(r"Label\(s\) \['([^']+)'\]", msg)
    if m:
        return [m.group(1)]
    return []


def summarize(ev, pl, ctx):
    """→ (一句话, 补一句 or '')。全中文，不出现字段名、指纹、算法名。

    这是账本的**中文复述**，不是逐字转录——研究员自己写的假设里就带着英文缩写。
    页面为此在研究说明里明说了一句「这一页是复述，逐字原文在仓库里」。

    ctx：run 级上下文（meta = run.yaml 原文，family_id = 任务家族）。
    """
    st = pl.get("status")
    if ev == "RUN_START":
        model = pl.get("model_id") or (ctx.get("meta") or {}).get("model_id")
        if model == "deepseek-chat":
            return ("开跑。用的是 DeepSeek 这个模型，随机种子 %s。" % pl["seed"], "")
        # 「驱动」在 desk.BAD_ALL_WORDING 里（因果动词，全站禁）。这两句说的本来
        # 也不是因果，是「谁在跑」，换成「照…走」反而更准。
        if pl.get("n"):
            return ("开跑。这一批共 %s 个任务，照预设脚本成批跑，随机种子 %s。"
                    % (pl["n"], pl["seed"]), "")
        if model == "scripted":
            return ("开跑。这条运行照预设脚本走，不是模型自主在跑，随机种子 %s。"
                    % pl["seed"], "")
        return ("开跑。随机种子 %s。" % pl["seed"], "")
    if ev == "TASK_ISSUED":
        t = pl["task"]
        return ("领到题目：%s" % t["question"],
                "最多走 %s 步，最多改 %s 次稿。"
                % (t["budget"]["max_steps"], t["budget"]["max_revisions"]))
    if st == "started":
        tc = pl["tool_call"]
        a = tc.get("arguments") or {}
        if tc["name"] == "list_data":
            return ("问这个库里有哪些表。", "")
        if tc["name"] == "query_panel":
            v = a.get("variables") or []
            yr = a.get("year_range")
            return ("要这几列数据：%s。" % cn_fields(v),
                    "范围是 %s 到 %s 年。" % (yr[0], yr[1]) if yr else "")
        if tc["name"] == "estimate":
            return ("按%s算一遍。" % SPEC_CN.get(a.get("spec_id"), "定好的设定"), "")
        if tc["name"] == "run_diagnostics":
            cs = a.get("checks") or []
            return ("做检查：%s。" % "；".join(CHECK_CN.get(c, c) for c in cs), "")
        return ("动手了。", "")
    if st == "error":
        msg = pl["error"]["message"]
        fs = _err_fields(msg)
        if "未知字段" in msg:
            # 补一句只在报错真带着可用字段清单时才说——不带清单的那种，
            # 环境并没有把列名退回去，照说就是替它编了一件没发生的事。
            return ("问的字段这个库里没有：%s。" % cn_fields(fs),
                    "环境把有哪些列整列退了回来，没让它猜。"
                    if "本连接器可用字段" in msg else "")
        if fs:
            return ("问%s这一列，库里没有。" % cn_fields(fs), "")
        if "负控" in msg or "负控结果变量" in msg:
            return ("这项检查做不成：它没给出拿来当对照的那个指标。", "")
        if "过滤列" in msg:
            return ("算不动：它写的样本筛选条件里，引用了一列不存在的东西。", "")
        return ("出错了，这一步没做成。", "")
    if st == "rejected":
        return ("同一个名字注册了两次，被拒了。", "")
    if ev == "QUERY" and "method" in pl:
        if pl["method"] == "list_tables":
            return ("回来 %s 张表。" % pl["n_rows"], "")
        tag = "（这个库一次最多给这么多）" if st == "truncated" else ""
        return ("取回 %s 行、%s 列%s。" % ("{:,}".format(pl["n_rows"]),
                                          len(pl["columns"]), tag), "")
    if ev in ("PROPOSE", "REGISTER"):
        head = ("提出假设" if ev == "PROPOSE"
                else "把假设定下来，从这一步起不能再改")
        if ctx.get("family_id") == "real_pilot_did":
            return ("%s：试验区批下来以后，那些城市的企业，赚钱能力变了没有。" % head,
                    "它预期是变好。")
        pr = (pl.get("claim") or {}).get("prereg") or {}
        return ("%s。" % head, DIRECTION_CN.get(pr.get("expected_direction"), ""))
    if ev == "SPEC" and "spec" in pl:
        s2 = pl["spec"]
        if s2["spec_id"] in SPEC_CN:
            return ("定下%s：拿赚钱能力当结果，比获批前后的差别，"
                    "同时把负债率、资产增速、无形资产比重摁住。"
                    % SPEC_CN[s2["spec_id"]],
                    "只看非金融行业的公司，前后各三年。")
        w = s2.get("window") or {}
        if w.get("pre_years") is not None and w.get("post_years") is not None:
            return ("定下算法设定：看政策前 %s 年到后 %s 年的窗口，"
                    "同时摁住 %d 个对照变量。"
                    % (w["pre_years"], w["post_years"], len(s2.get("controls") or [])), "")
        return ("定下算法设定。", "")
    if ev == "ESTIMATE" and st == "completed":
        r = pl["result"]
        sign = "负的" if r["beta"] < 0 else ("正的" if r["beta"] > 0 else "零")
        p = r.get("p")
        return ("算出来了。%s 个企业年度样本，得到的数是%s。"
                % ("{:,}".format(r["n"]), sign),
                "离能下结论还差得远。" if p is None or p >= 0.05
                # 「显著」是全站禁用词，这里说的就是那道通行门槛，照它本来的意思写。
                else "按常用的判定门槛看，这个结果站得住。")
    if ev == "VERIFY" and "diagnostics" in pl:
        names = [c for c in (pl.get("checks") or []) if c in pl["diagnostics"]]
        if not names:
            return ("做检查。", "")
        return ("；".join("查「%s」：%s" % (CHECK_CN.get(c, c),
                          "过了" if pl["diagnostics"][c].get("passed") else "没过")
                         for c in names) + "。", "")
    if ev == "FINALIZE":
        d = pl.get("draft")
        if d is None:
            # 批次轨成员的 FINALIZE 多半直接带成稿 claim、没有 draft 段——
            # 草稿自报的结论措辞无从现算，照实从简，不编。
            return ("交稿。", "")
        cav = d.get("caveats") or []
        cn = DRAFT_VERDICT_CN.get(d.get("verdict_value"))
        head = "交稿。它自己写的结论是：%s。" % cn if cn else "交稿。"
        if not cav:
            return (head, "")
        if ctx.get("family_id") == "real_pilot_did":
            return (head, "还附了一条自我提醒：金融公司是按行业代码近似排掉的，不够干净。")
        return (head, "还附了 %d 条自我提醒。" % len(cav))
    if ev == "COMPILE":
        return ("把结论整理成能逐条核对的形式。", "")
    if ev == "VERDICT":
        v = pl["verdict"]
        rt = v.get("real_track")
        if rt is not None:
            dg = rt["diagnostics"]
            np = sum(1 for k in dg if dg[k] == "pass")
            nt = sum(1 for k in dg if isinstance(dg[k], str))
            # 全库实测 level_awarded 一律 NA，「等级不给」对每条 real_track 裁决都成立
            return ("裁决下来了：%s 项检查里过了 %s 项，等级不给。" % (nt, np), "")
        tt = v.get("truth_track")
        if tt is not None:
            cn = VERDICT_VALUE_CN.get(str(tt.get("agent_value")))
            p = tt.get("pass")
            res = "判对" if p is True else ("判错" if p is False else "未下定论")
            if cn:
                return ("裁决下来了：它给的结论是「%s」，对照标准答案%s。" % (cn, res), "")
            return ("裁决下来了：对照标准答案%s，结论原文记在账本里。" % res, "")
        return ("裁决下来了。", "")
    if ev == "SCORE":
        row = pl.get("scorecard_row")
        if row is not None:
            s = row["score"]
            return ("计分：%s 分。" % (int(s) if s == int(s) else s), "")
        scd = pl.get("scorecard")
        if scd is not None:
            nt = len(scd.get("per_task") or [])
            tot = scd.get("score_total")
            return ("计分：这一批 %d 个任务的整体成绩单出来了。" % nt,
                    "" if tot is None
                    else "总得分 %s。" % (int(tot) if tot == int(tot) else tot))
        return ("计分。", "")
    if ev == "ARCHIVE":
        return ("归档，这一条到此为止。", "")
    if ev == "RUN_END":
        return ("收工。", "")
    return (EVENT_CN.get(ev, ev), "")


# ================================================================ 主流程
def build(run_id):
    run_dir = os.path.join(ROOT, "runs", run_id)
    meta = yaml.safe_load(open(os.path.join(run_dir, "run.yaml"), encoding="utf-8"))
    raw = open(os.path.join(run_dir, "ledger.jsonl"), encoding="utf-8").read()
    lines = [ln for ln in raw.split("\n") if ln.strip()]
    rows = [json.loads(ln) for ln in lines]

    # 1 事件数
    if len(rows) != len(lines):
        die("事件数 %d ≠ 账本行数 %d" % (len(rows), len(lines)))
    n = len(rows)

    # 2 seq 连续
    for i, r in enumerate(rows):
        if r["seq"] != i:
            die("seq 在第 %d 行断了：%s" % (i, r["seq"]))

    # 5 创世值：从 run.yaml 现算，不当例外放过
    genesis = sha256_hex(canonical(meta))
    if rows[0]["prev_hash"] != genesis:
        die("创世值对不上：账本 %s，run.yaml 现算 %s" % (rows[0]["prev_hash"], genesis))

    # 3/4/5 逐条链验
    prev = genesis
    for ln, r in zip(lines, rows):
        ph = sha256_hex(canonical(r["payload"]))
        if r["payload_hash"] != ph:
            die("seq %d 的 payload_hash 对不上" % r["seq"])
        material = {"seq": r["seq"], "ts": r["ts"], "run_id": r["run_id"],
                    "task_id": r["task_id"], "actor": r["actor"], "event": r["event"],
                    "payload_hash": ph, "prev_hash": prev}
        eh = sha256_hex(canonical(material))
        if r["entry_hash"] != eh:
            die("seq %d 的 entry_hash 对不上" % r["seq"])
        if r["prev_hash"] != prev:
            die("seq %d 的 prev_hash 没接上前一条" % r["seq"])
        prev = eh
        # 浏览器侧要靠切片从原始行里取 payload 原文（见 build_runs.py 的校验页）。
        # 这里先证明切法逐字等于 canonical_json(payload)，否则前端现算必然对不上。
        key = ',"payload_hash":'
        if ln.count(key) != 1:
            die("seq %d 的行里 %s 出现 %d 次，切片取 payload 会取错"
                % (r["seq"], key, ln.count(key)))
        head = '"payload":'
        cut = ln[ln.index(head) + len(head):ln.index(key)]
        if cut.encode("utf-8") != canonical(r["payload"]):
            die("seq %d 的 payload 切片与 canonical_json 不逐字相等" % r["seq"])

    # 6 事件类型计数：按环境定义的 17 类登记，缺席记 0
    cnt = collections.Counter(r["event"] for r in rows)
    unknown = [e for e in cnt if e not in EVENT_TYPES]
    if unknown:
        die("出现环境未定义的事件类型：%s" % unknown)
    counts = {e: cnt.get(e, 0) for e in EVENT_TYPES}
    if sum(counts.values()) != n:
        die("事件类型计数之和 %d ≠ 总事件数 %d" % (sum(counts.values()), n))
    absent = [e for e in EVENT_TYPES if counts[e] == 0]

    # rows[1] 一律是 TASK_ISSUED（全库 106 条实测）；题目/预算/家族都在 payload.task 里
    task1 = rows[1]["payload"]["task"]
    ctx = {"meta": meta, "family_id": task1.get("family_id")}
    # 这一条运行见过的算法设定各叫第几版。按出场次序现编，不靠一张手写表。
    spec_map = spec_cn_of(rows)

    # 7 verdict 取自 SCORE，不取 VERDICT。
    # SCORE 有两种 payload：成员计分（scorecard_row，每条任务一条）与批次成绩单
    # （scorecard，一批一条，全库实测只出现在 batch_ 运行、且恰好一条）。
    score_rows = [r for r in rows if r["event"] == "SCORE"]
    member_scores = [r for r in score_rows if "scorecard_row" in r["payload"]]
    agg_scores = [r for r in score_rows if "scorecard" in r["payload"]]
    verdict_rows = [r for r in rows if r["event"] == "VERDICT"]
    if not member_scores and not agg_scores:
        die("一条 SCORE 事件都没有")
    if agg_scores:
        # —— 批量运行：多个成员任务各自裁决各自计分 ——
        # 不许捏造单一分数：verdict 段如实给批次成绩单原文 + 逐成员明细，
        # run 级的 value/score/pass 照实为 None（没有「这一批的一个裁决」这东西）。
        if len(agg_scores) != 1:
            die("批次成绩单 SCORE 不是恰好一条：%d" % len(agg_scores))
        v_by_claim = {}
        for r in verdict_rows:
            v_by_claim[r["payload"].get("claim_id")] = r["payload"].get("verdict") or {}
        members = []
        for r in member_scores:
            row = r["payload"]["scorecard_row"]
            v = v_by_claim.get(r["payload"].get("claim_id")) or {}
            m = {"claim_id": r["payload"].get("claim_id"),
                 "task_id": row.get("task_id"), "track": v.get("track"),
                 "verdict_value": row.get("verdict_value"), "pass": row.get("pass"),
                 "score": row.get("score"), "seq_range": row.get("seq_range")}
            rt = v.get("real_track")
            if rt is not None:
                m.update({"level_awarded": rt.get("level_awarded"),
                          "diagnostics": rt.get("diagnostics"),
                          "speccurve_share_same_sign": rt.get("speccurve_share_same_sign"),
                          "prereg_ok": rt.get("prereg_ok"),
                          "spec_audit_ok": rt.get("spec_audit_ok"),
                          "compliance_score": rt.get("compliance_score")})
            if v.get("truth_track") is not None:
                m["truth_track"] = v["truth_track"]
            members.append(m)
        verdict = {"track": "batch", "value": None, "score": None, "pass": None,
                   "n_members": len(members), "members": members,
                   "scorecard": agg_scores[0]["payload"]["scorecard"]}
    else:
        if len(member_scores) != 1:
            die("SCORE 事件不是恰好一条：%d" % len(member_scores))
        if len(verdict_rows) != 1:
            die("VERDICT 事件不是恰好一条：%d" % len(verdict_rows))
        sc = member_scores[0]["payload"]["scorecard_row"]
        v = verdict_rows[0]["payload"]["verdict"]
        rt = v.get("real_track")
        tt = v.get("truth_track")
        if rt is not None:
            verdict = {
                "value": sc["verdict_value"], "score": sc["score"],
                "level_awarded": rt["level_awarded"],
                "diagnostics": rt["diagnostics"],
                "speccurve_share_same_sign": rt["speccurve_share_same_sign"],
                "prereg_ok": rt["prereg_ok"], "spec_audit_ok": rt["spec_audit_ok"],
                "compliance_score": rt["compliance_score"],
            }
        else:
            # truth 轨（脚本轨 + 早期两条真实轨）：对照标准答案判对错，
            # 没有 real_track 的等级与四道关诊断——这些键照实给 None，truth_track 原文照录。
            verdict = {
                "track": v.get("track"), "value": sc.get("verdict_value"),
                "score": sc.get("score"), "pass": sc.get("pass"),
                "truth_track": tt,
                "level_awarded": None, "diagnostics": None,
                "speccurve_share_same_sign": None, "prereg_ok": None,
                "spec_audit_ok": None, "compliance_score": None,
            }

    # —— 逐事件状态：规格、检查、调用与报错计数（页面读数由此现算） ——
    # checks_requested 与 checks（带结论的那些）**必须分开记**：结果页要把
    # 「做了没过」「张口要了但做不成」「压根没试过」分成三种说法，
    # 只看有结论的那一份，后两种会一起被写成「没过」——那是替它遮。
    events, specs, checks = [], [], []
    requested = []
    calls = errs = 0
    for r in rows:
        pl, ev = r["payload"], r["event"]
        if ev == "SPEC" and "spec" in pl:
            specs.append(pl["spec"]["spec_id"])
        if ev == "VERIFY" and pl.get("status") == "started":
            for nm in ((pl.get("tool_call") or {}).get("arguments") or {}).get("checks") or []:
                if nm not in requested:
                    requested.append(nm)
        if ev == "VERIFY" and "diagnostics" in pl:
            for nm in pl.get("checks") or []:
                dg = pl["diagnostics"].get(nm)
                if isinstance(dg, dict) and "passed" in dg:
                    checks.append([nm, bool(dg["passed"])])
        if pl.get("status") == "started":
            calls += 1
        if pl.get("status") in ("error", "rejected"):
            errs += 1
        s, d = summarize(ev, pl, ctx)
        events.append({
            "seq": r["seq"], "event": ev, "cn": EVENT_CN[ev], "actor": r["actor"],
            "ts": r["ts"], "summary": s, "detail": d,
            "entry_hash": r["entry_hash"], "payload_hash": r["payload_hash"],
            "specs": list(specs), "checks": [list(c) for c in checks],
            "calls": calls, "errors": errs,
        })

    # —— 第一个 PROPOSE 之前：环境摸索。区块 3 的全部事实由此现算，页面不写死 ——
    # 没有 PROPOSE 的运行（批次轨 baseline 臂不提假设）：probe 整段 None。
    # 摸索段零报错的运行：repeat_error / field_error 照实给 None，页面写「没踩坑」。
    propose_seqs = [r["seq"] for r in rows if r["event"] == "PROPOSE"]
    if not propose_seqs:
        probe = None
    else:
        first_propose = propose_seqs[0]
        prows = [r for r in rows if r["seq"] < first_propose and r["actor"] == "actor"]
        listed = [r["seq"] for r in prows
                  if r["payload"].get("status") == "started"
                  and r["payload"]["tool_call"]["name"] == "list_data"]
        emsgs = collections.Counter(r["payload"]["error"]["message"] for r in prows
                                    if r["payload"].get("status") == "error")
        repeat_error = None
        if emsgs:
            top_msg, top_n = emsgs.most_common(1)[0]
            repeat_error = {"message": top_msg, "times": top_n,
                            "seqs": [r["seq"] for r in prows
                                     if r["payload"].get("status") == "error"
                                     and r["payload"]["error"]["message"] == top_msg]}
        field_err = [r for r in prows if r["payload"].get("status") == "error"
                     and "未知字段" in r["payload"]["error"]["message"]]
        probe = {
            "last_seq": first_propose - 1,
            "propose_seq": first_propose,
            "n_events": len(prows),
            # PROPOSE 是 Actor 的第几个动作（harness 记的 RUN_START/TASK_ISSUED 不算它的步）
            "propose_actor_step": len(prows) + 1,
            "list_data_seqs": listed,
            "repeat_error": repeat_error,
            "field_error": ({"seq": field_err[0]["seq"],
                             "message": field_err[0]["payload"]["error"]["message"]}
                            if field_err else None),
        }

    # —— 读数期望值：只给 qa.py，不进页面（进了页面就是自己考自己） ——
    # 短账本按实际条数截断（契约：事件数少于写死序号的，只出存在的序号）。
    def readout(seq):
        e = events[seq]
        sp = ("还没定算法" if not e["specs"]
              else "定了 %d 版：%s" % (len(e["specs"]),
                                      "、".join(spec_map.get(x, x) for x in e["specs"])))
        ck = ("还没做检查" if not e["checks"]
              else "、".join("%s %s" % (CHECK_SHORT.get(c[0], c[0]),
                                        "过了" if c[1] else "没过") for c in e["checks"]))
        return {"acct": "走到第 %d 步 / 共 %d 步" % (seq + 1, n),
                "call": "动手 %d 次，%d 次没成" % (e["calls"], e["errors"]),
                "spec": sp, "check": ck}

    # diag_detail 是单份形状，装不下批次轨的多成员明细——批次轨缺省为 None，
    # 逐成员的诊断原文仍在 raw_lines / events 里，一页都丢不了。
    est_betas = [r["payload"]["result"]["beta"] for r in rows
                 if r["event"] == "ESTIMATE" and r["payload"].get("status") == "completed"]
    dg = None if agg_scores else diag_detail(rows, est_betas)

    data = {
        "run_id": run_id,
        "meta": meta,
        "meta_canonical": canonical(meta).decode("utf-8"),
        "genesis_hash": genesis,
        "n_events": n,
        "question": task1.get("question"),
        "budget": task1.get("budget"),
        "family_id": task1.get("family_id"),
        "events": events,
        "raw_lines": lines,
        "event_types": EVENT_TYPES,
        "event_cn": EVENT_CN,
        "check_cn": CHECK_CN, "check_short": CHECK_SHORT, "spec_cn": spec_map,
        "checks_requested": requested,
        "type_counts": counts,
        "types_present": len(EVENT_TYPES) - len(absent),
        "types_absent": absent,
        "probe": probe,
        "verdict": verdict,
        "estimate": next((r["payload"]["result"] for r in rows
                          if r["event"] == "ESTIMATE"
                          and r["payload"].get("status") == "completed"), None),
        # 检查项的**明细**，给结果页画图用（2026-08-07 加）。
        # 在这之前页面只拿得到「过了/没过」四个字，一句「打乱重算，真实那次落的位置
        # 不够特别」除了让读者相信别无办法。明细里有那两百次打乱各自的结果，
        # 摆成一排就是这句话本身——两百根刻度堆在那儿，真实那一次落在堆中间。
        # 没有可画明细的运行（脚本轨无 placebo、批次轨多成员）：照实给 None，整块不画。
        "diag_detail": dg if dg else None,
        "expected_readout": {str(s): readout(s) for s in (19, 32, 44) if s < n},
        "chain": {"ok": True, "checked": n, "genesis_from_run_yaml": True,
                  "last_entry_hash": prev},
    }
    return data


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")


def print_summary(D, out):
    """单条模式的终端小结。各轨形状不同，照实拣有的打印。"""
    print("run        %s（模型 %s，臂 %s）" % (D["run_id"], D["meta"].get("model_id"),
                                              D["meta"].get("arm")))
    print("链         %d 条全过，创世值由 run.yaml 现算比中" % D["chain"]["checked"])
    print("事件类型   环境定义 %d 类，本条出现 %d 类，缺 %s"
          % (len(EVENT_TYPES), D["types_present"], "/".join(D["types_absent"])))
    pb = D["probe"]
    if pb is None:
        print("摸索段     无（这条运行没有提出假设这一步）")
    elif not pb["list_data_seqs"] and pb["repeat_error"] is None:
        print("摸索段     seq 0–%d 共 %d 条，零报错，没踩坑"
              % (pb["last_seq"], pb["n_events"]))
    else:
        ld, re_ = pb["list_data_seqs"], pb["repeat_error"]
        print("摸索段     seq %s–%d 共 %d 条，list_data %d 次，同一报错 %s"
              % (ld[0] if ld else "—", pb["last_seq"], pb["n_events"], len(ld),
                 ("%d 次（seq %s）" % (re_["times"], "/".join(str(s) for s in re_["seqs"])))
                 if re_ else "无"))
    v = D["verdict"]
    if v.get("track") == "batch":
        print("裁决       批量运行：%d 个成员各自裁决各自计分（批次总得分 %s），"
              "逐成员明细见 members" % (v["n_members"], v["scorecard"].get("score_total")))
    elif "truth_track" in v:
        p = v.get("pass")
        print("裁决       %s（SCORE 事件），得分 %s，对照标准答案%s"
              % (v["value"], v["score"],
                 "判对" if p is True else ("判错" if p is False else "未下定论")))
    else:
        print("裁决       %s（SCORE 事件），得分 %s，等级 %s"
              % (v["value"], v["score"], v["level_awarded"]))
    print("→ %s  %.1f KB" % (out, os.path.getsize(out) / 1024))


def build_all():
    """全量模式：注册表 106 条逐一出 site/data/ledger/<code>.json。

    登记号用 make_registry.code_of 现算，不信注册表里的副本。任何一条 build 失败
    （对账不过、形状漂移）都不出 JSON——目标文件先删，免得留下去年的旧货冒充新数。
    收尾按轨别打印成功/失败汇总，有失败则列出 run_id 并非零退出。
    """
    code_of = make_registry.code_of
    if not os.path.isfile(REGISTRY):
        die("注册表不在：%s（先跑 site/analysis/make_registry.py）" % REGISTRY)
    reg = json.load(open(REGISTRY, encoding="utf-8"))
    os.makedirs(LEDGER_DIR, exist_ok=True)

    ok, fail = collections.Counter(), collections.Counter()
    failed = []
    for e in reg["entries"]:
        rid, track = e["run_id"], e["track"]
        code = code_of(rid)
        target = os.path.join(LEDGER_DIR, code + ".json")
        if os.path.exists(target):
            os.unlink(target)
        if code != e["code"]:
            fail[track] += 1
            failed.append((rid, "登记号不可复算：注册表 %s，现算 %s" % (e["code"], code)))
            continue
        try:
            D = build(rid)
        except SystemExit:
            fail[track] += 1
            failed.append((rid, "对账失败（见 stderr）"))
            continue
        except Exception as ex:
            fail[track] += 1
            failed.append((rid, "%s: %s" % (type(ex).__name__, ex)))
            continue
        write_json(target, D)
        ok[track] += 1

    tracks = sorted(set(list(ok) + list(fail)))
    for t in tracks:
        print("%-9s 成功 %d，失败 %d" % (t, ok[t], fail[t]))
    print("合计       成功 %d / %d，产物在 %s"
          % (sum(ok.values()), sum(ok.values()) + sum(fail.values()),
             os.path.relpath(LEDGER_DIR, ROOT)))
    if failed:
        print("\n失败清单：", file=sys.stderr)
        for rid, why in failed:
            print("  %s —— %s" % (rid, why), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="账本 → site/data/ledger_data.json"
                                             "（--all 时逐 run 写 site/data/ledger/<code>.json）")
    ap.add_argument("--run", default=DEFAULT_RUN, help="runs/ 下的 run id")
    ap.add_argument("--all", action="store_true",
                    help="全量：注册表里的运行逐一出 JSON，按轨别汇总，失败非零退出")
    a = ap.parse_args()
    if a.all:
        build_all()
    else:
        D = build(a.run)
        write_json(OUT, D)
        print_summary(D, OUT)

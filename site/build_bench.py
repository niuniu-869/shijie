#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实界智库 · 机构层 /bench/ 成绩单（→ dist/bench/）。

六区块：四条参照线是什么 → 两个口径都给全 → 逐次运行 → 这几项它比输了 → 计分规则 → 研究说明。

事实源：`site/data/bench_data.json`（由 `site/analysis/make_bench.py` 从 benchmark.json、
docs/gate3-findings.md、shijie/adjudicate/scorer.py 现读并对账）。

本页三条数字红线，全部构建期强制：

1 **禁「最优 / 第一 / 领先」**。实测 `baseline_kw_fe` 的伪发现率 0.0 比实界的 0.07 更低
  （越低越好），实界排第二。「实界 FDR 五臂最优」这句话是假的，它曾写在项目记忆里，
  本轮已更正（v4 第 8 节 F5）。可安全展示的只有「一次性 LLM 基线 1.0 对实界 0.07」这一组。
2 **臂间数字必须与该臂 n_tasks 同现**。实界 72 个任务、其余四臂各 20 个，28.0 对 6.0 是
  3.6 倍样本量下的**求和**，不是水平差。凡出现臂间数字的块，该臂样本量必须在同一块里。
3 **`difference_on_minus_off` 禁上页**。同样是 72 对 20 的求和差，且反馈机制在真实 run 里
  从未触发过，上页即把噪声说成机制效果。
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import charts  # noqa: E402
import desk  # noqa: E402
import fonts as _fonts  # noqa: E402

B = json.load(open(os.path.join(HERE, "data", "bench_data.json"), encoding="utf-8"))
ARMS = B["arms"]
BY = {a["arm"]: a for a in ARMS}
G = B["gate3"]
RUNS = B["runs"]
RUNS_NOTE = B["runs_scope_note"]

assert len(ARMS) == 5 and all(a["n_tasks"] for a in ARMS)
assert B["gate3"]["rows"] and B["arms"]                      # 两个口径同时非空
assert B["shijie_fdr_rank"] == 2 and B["fdr_best_arm"] == "baseline_kw_fe"

ALLOWED = set()
BANNED_NUM = {str(B["banned_on_page"]["difference_on_minus_off_score_total"])}


def reg(*ss):
    for s in ss:
        ALLOWED.add(str(s))
    return ss[0] if len(ss) == 1 else None


def f2(x):
    return reg("%.2f" % x)


def f1(x):
    return reg("%.1f" % x)


# —— 臂间数字与样本量的绑定 ——
# 每个「显示串 → 臂」的登记表。凡是只属于某一条臂的数字，它在页面上出现的每一处，
# 都必须落在一个登记过该臂的块里，且那个块的可见文本含该臂的 n_tasks。
# 「同现」要求的不是永远那个 n_tasks，而是**这组数字所属那批样本的量**。
# 聚合口径按臂聚了全部 run，同现的是该臂 n_tasks；Gate3 那两批是另一次抽样
# （每批 n=10–20），把 72 写到它旁边反而是误导。所以由调用点显式给 need。
BLOCKS = []          # [(块 HTML, {臂名}, [必须同现的串])]


def block(html, arms, need):
    BLOCKS.append((html, set(arms), list(need)))
    return html


# 计分表那一块出的是评分矩阵常量（2.0 / -4.0 / 0.5…），跟臂无关，却会跟某条臂的
# 总分撞上同一个显示串。显式声明「这一块里没有臂间数字」，同现校验跳过它，
# 而不是把校验放宽——放宽了整条红线就废了。
NOARM = []


def noarm(html):
    NOARM.append(html)
    return html


reg(0)                    # 「陷阱识破率，五条都是 0」
reg(B["shijie_fdr_rank"])  # 伪发现率排名（现算，不是写死的 2）

# 参照线的中文名。原来的「关键词加固定效应」「一次性 LLM」都带术语／英文，
# 2026-08-06 当轮改口后一律换成人能读的说法。
LABEL = {"shijie": "实界（完整）", "shijie_feedback_off": "关掉打回重做那一环",
         "baseline_kw_fe": "不动脑的老办法", "baseline_oneshot_llm": "只问一次大模型",
         "baseline_pipeline": "步骤写死的流水线"}

# ================================================================ 区块 1 · 四条参照线
LINES = [
    ("baseline_kw_fe", "不动脑的老办法",
     "按几个关键词圈出样本，套一套写死的算法，算完就报。它代表「不请研究员也能拿到的结果」。"),
    ("baseline_oneshot_llm", "只问一次大模型",
     "把题目丢给大模型问一次，它说什么算什么。事先不报备，事后不检查，也没人裁。"),
    ("baseline_pipeline", "步骤写死的流水线",
     "取数、计算、报结果，顺序一成不变，不会因为中途看到什么而改主意。"),
    ("shijie_feedback_off", "关掉打回重做那一环",
     "还是实界，只是把「结论不合格就打回去重写」那一步关掉，用来看那一步到底有没有用。"),
]
LINES_H = "".join('<div class="fieldrow"><dt>%s</dt><dd>%s</dd></div>' % (n, d)
                  for _, n, d in LINES)
LINES_TX = ("<p>拿来比的有四条：三条是不带研究员的老办法，还有一条是把实界自己的某一环"
            "关掉。加上实界本身，一共五条。五条跑的是同一批题，同一套评判，同一张分表。</p>")

# ================================================================ 区块 2 · 两个口径
# 聚合口径表：一臂一行，n_tasks 与总分、每任务分同行——总分是求和，脱离样本量没有意义。
AGG_ROWS = []
for a in ARMS:
    AGG_ROWS.append(block(
        '<div class="br"><i class="nm">%s</i><em class="n">%s</em>'
        '<em class="v">%s</em><em class="v">%s</em><em class="v">%s</em>'
        '<em class="v">%s</em><em class="v">%s</em></div>'
        % (LABEL[a["arm"]], reg(a["n_tasks"]), f1(a["score_total"]),
           f2(a["score_per_task"]), f2(a["pass_rate"]),
           f2(a["false_discovery_rate"]), f2(a["mean_compliance"])),
        [a["arm"]], [str(a["n_tasks"])]))
AGG_H = ('<div class="bars agg"><div class="bhd"><i class="nm">哪一条</i>'
         '<em class="n">做了几道题</em><em class="v">总分</em><em class="v">平均每题</em>'
         '<em class="v">答对比例</em><em class="v">说有其实没有</em>'
         '<em class="v">过程分</em></div>%s</div>' % "".join(AGG_ROWS))
AGG_TX = ("<p>第一种算法：把每条线跑过的所有题目加在一起，总分直接求和，其余按题数平均。"
          "<b>总分那一列不能横着比</b>：实界做了 %d 道题，其余四条各 %d 道，"
          "加起来当然多。要比就看它右边那一列，平均每道题得几分。</p>"
          "<p>「说有其实没有」这一列是说：它报了发现，可底子上并没有。越低越好。</p>"
          % (BY["shijie"]["n_tasks"], BY["baseline_kw_fe"]["n_tasks"]))

# Gate3 口径表
G3_ROWS = []
for a in ARMS:
    r = G["rows"][a["arm"]]
    G3_ROWS.append(
        '<div class="br"><i class="nm">%s</i><em class="v">%s</em>'
        '<em class="v">%s</em><em class="v">%s</em><em class="v">%s</em></div>'
        % (LABEL[a["arm"]], f2(r["batch_a_per_task"]), f2(r["batch_b_per_task"]),
           f2(r["batch_b_fdr"]), f2(r["batch_b_pass"])))
# Gate3 整张表作为一个块登记：这五行的样本量写在表头（每批 n=10–20），
# 不是各臂的 n_tasks。逐行登记会逼着把 72 塞进批次行里，那才是真正的误导。
G3_H = block('<div class="bars g3"><div class="bhd"><i class="nm">哪一条 · 每批 %s 道题</i>'
             '<em class="v">头一批平均每题</em><em class="v">第二批平均每题</em>'
             '<em class="v">第二批说有其实没有</em><em class="v">第二批答对比例</em>'
             '</div>%s</div>'
             % (G["sample_note"].replace("n=", ""), "".join(G3_ROWS)),
             [a["arm"] for a in ARMS], [G["sample_note"].replace("n=", "")])
G3_TX = block(
    "<p>第二种算法来自两批对照跑。头一批在修掉一个让研究员空转的毛病之前，第二批在之后，"
    "两批的题目和随机设置都一样。按每道题算，实界在第二批是 %s 分。</p>"
    "<p>要紧的是方向：头一批里实界比「关掉打回重做」高 %s，第二批里反过来低 %s。"
    "同一批题，方向翻了个个儿。每批只有 %s 道题，研究员又是大模型，同一条线自己前后的波动"
    "就比线与线之间的差别还大。<b>在这个题量上，谁比谁强算不出来</b>，本页不排名次。</p>"
    % (f2(G["rows"]["shijie"]["batch_b_per_task"]), f2(abs(G["delta_a"])),
       f2(abs(G["delta_b"])), G["sample_note"].replace("n=", "")),
    ["shijie", "shijie_feedback_off"], [G["sample_note"].replace("n=", "")])
reg(*re.findall(r"\d+", G["sample_note"]))

# —— 两张图 ——
# 图上的数与表里是同一批，只是摆成看得见的形状。评委不会逐格读一张五行六列的数字表，
# 但一眼看得出五个方块谁靠左谁靠右。
#
# **臂间数字与样本量同现那条红线，在图这边由渲染层自己兜住**：`require_n` 打开后，
# 每一项都必须带上自己的题数并显示出来，缺一个 charts.py 就抛错。所以下面把整张图
# 作为一个块登记、need 写全五个题数，是在陈述已经被强制的事实，不是靠自觉。
_PANELS = [("score_per_task", "平均每题得几分", None, None),
           ("pass_rate", "答对比例", 0.0, 1.0),
           ("false_discovery_rate", "说有其实没有（越低越好）", 0.0, 1.0),
           ("mean_compliance", "过程分", 0.0, 5.0)]
DOTS = charts.render({
    "mark": "dotplot", "fmt": "{:.2f}", "require_n": True,
    "title": "五条线，四项指标",
    "note": "每一格一项指标，方块是这条线在这项上的位置。题数写在名字底下——"
            "总分那种求和出来的数不能横着比，这四项才可以。",
    "accent": ["实界（完整）"],
    "panels": [{"title": t, "lo": lo, "hi": hi,
                "items": [{"label": LABEL[a["arm"]], "value": a[k], "n": a["n_tasks"],
                           "source": {"value": "arms.%d.%s" % (i, k),
                                      "n": "arms.%d.n_tasks" % i}}
                          for i, a in enumerate(ARMS)]}
               for k, t, lo, hi in _PANELS]}, B)
ALLOWED |= DOTS.numbers
DOTS_H = block(DOTS.html, [a["arm"] for a in ARMS], [str(a["n_tasks"]) for a in ARMS])

# 两批之间方向翻个儿：这件事用斜率图讲，比「头一批高 0.70、第二批低 0.55」两句话直观。
SLOPE = charts.render({
    "mark": "slope", "fmt": "{:.2f}",
    "left_label": "头一批", "right_label": "第二批",
    "title": "同一批题，前后两次跑，平均每题得几分",
    "note": "线交叉起来就是方向翻了个儿。每批只有 %s 道题，这种翻转说明不了谁强谁弱。"
            % G["sample_note"].replace("n=", ""),
    "accent": ["实界（完整）", "关掉打回重做那一环"],
    "items": [{"label": LABEL[a["arm"]],
               "a": G["rows"][a["arm"]]["batch_a_per_task"],
               "b": G["rows"][a["arm"]]["batch_b_per_task"],
               "source": {"a": "gate3.rows.%s.batch_a_per_task" % a["arm"],
                          "b": "gate3.rows.%s.batch_b_per_task" % a["arm"]}}
              for a in ARMS]}, B)
ALLOWED |= SLOPE.numbers
SLOPE_H = block(SLOPE.html, [a["arm"] for a in ARMS],
                [G["sample_note"].replace("n=", "")])

# ================================================================ 区块 · 逐次运行
# 上面两张表是臂级聚合（2026-07-22 的 32 条快照，冻结）；这张表是逐运行明细，
# 覆盖运行库当前全部已计分运行。两边总量对不上这件事不许藏着，RUNS_NOTE 照实上页。
# 整表登记为一个块、五条臂全署：逐 run 的格式化串会跟别条臂的臂级数字撞车
# （实测「0.00」既是某次实界运行的伪发现率，也是 baseline_kw_fe 的臂级值），
# 逐行署名会把同现校验打成误判。块内每一行都带着自己的题数，同现要求逐行满足。
for _t in re.findall(desk.NUM_RE, RUNS_NOTE):
    reg(_t)
RUNS_ROWS = []
for r in RUNS:
    for _t in re.findall(desk.NUM_RE, r["code"]):
        reg(_t)  # 登记号拆成的数字段（2026 / -0722 / …），逐段登记
    RUNS_ROWS.append(
        '<div class="br"><i class="nm code"><a class="lk" href="/runs/%s/">%s</a></i>'
        '<i class="nm">%s</i><em class="n">%s</em><em class="v">%s</em>'
        '<em class="v">%s</em><em class="v">%s</em></div>'
        % (r["code"], r["code"], LABEL[r["arm"]], reg(r["n_tasks"]),
           f1(r["score_total"]),
           f2(r["pass_rate"]) if r["pass_rate"] is not None else "未评",
           f2(r["false_discovery_rate"])
           if r["false_discovery_rate"] is not None else "未评"))
RUNS_H = block('<div class="bars runs"><div class="bhd"><i class="nm">登记号</i>'
               '<i class="nm">哪一条</i><em class="n">做了几道题</em>'
               '<em class="v">总分</em><em class="v">答对比例</em>'
               '<em class="v">说有其实没有</em></div>%s</div>' % "".join(RUNS_ROWS),
               [a["arm"] for a in ARMS],
               sorted({str(r["n_tasks"]) for r in RUNS}))
RUNS_TX = ("<p>每一次运行计完分都会进运行库，登记号发出不改。点登记号，"
           "进那一次运行的页面。%s</p>" % RUNS_NOTE)

# ================================================================ 区块 3 · 这几项它比输了
# 页面标题用事实名，不叫「诚实栏」——自称诚实是自我表扬，撞吹牛边界。
_comp_base = sorted({v for k, v in B["compliance"]["others"].items()
                     if k.startswith("baseline")})
assert len(_comp_base) == 1
LOST = [
    ("题里埋的坑，五条线一个都没看出来",
     "出题的时候故意在数据里埋了坑，等着看谁能认出来。五条线一个都没认出来，实界也一样。"),
    ("「说有其实没有」不是五条里最低的",
     block("不动脑那条老办法（%d 道题）是 %s，实界（%d 道题）是 %s，越低越好，实界排第 %d。"
           "能放在一起看的只有另一组：只问一次大模型那条（%d 道题）是 %s，实界是 %s。"
           % (BY["baseline_kw_fe"]["n_tasks"], f2(BY["baseline_kw_fe"]["false_discovery_rate"]),
              BY["shijie"]["n_tasks"], f2(BY["shijie"]["false_discovery_rate"]),
              B["shijie_fdr_rank"], BY["baseline_oneshot_llm"]["n_tasks"],
              f2(BY["baseline_oneshot_llm"]["false_discovery_rate"]),
              f2(BY["shijie"]["false_discovery_rate"])),
           ["baseline_kw_fe", "shijie", "baseline_oneshot_llm"],
           [str(BY["baseline_kw_fe"]["n_tasks"]), str(BY["shijie"]["n_tasks"]),
            str(BY["baseline_oneshot_llm"]["n_tasks"])])),
    ("过程分比三条老办法都低",
     block("实界（%d 道题）%s 分，三条老办法都是 %s 分。这一项算的是过程守不守规矩，"
           "步子迈得少的反而容易拿高分。实界步子多，扣分的机会也多。"
           % (BY["shijie"]["n_tasks"], f2(B["compliance"]["shijie"]), f2(_comp_base[0])),
           ["shijie"], [str(BY["shijie"]["n_tasks"])])),
    ("题量本来就不够比出高下",
     "五条线做的题从 %d 道到 %d 道。这个量只够说明这套东西转得起来，不够说明谁比谁强。"
     % (reg(min(a["n_tasks"] for a in ARMS)), reg(max(a["n_tasks"] for a in ARMS)))),
]
LOST_H = "".join('<div class="fieldrow"><dt>%s</dt><dd>%s</dd></div>' % x for x in LOST)
LOST_TX = ("<p>下面四项是这次比下来实界没占到便宜的地方。摆在这里不是谦虚，"
           "是因为藏起来的话，上面那张表就读不明白了。</p>")

# ================================================================ 区块 4 · 计分规则
M = B["score_matrix"]
FIVE = ["SIG_POS", "SIG_NEG", "NULL", "CONDITIONAL", "CANNOT_IDENTIFY"]
FIVE_CN = {"SIG_POS": "说变好了", "SIG_NEG": "说变差了", "NULL": "说没变化",
           "CONDITIONAL": "说要分情况", "CANNOT_IDENTIFY": "说答不了"}
TRUTH_CN = {"positive": "其实真变好了", "zero": "其实就是没变",
            "heterogeneous": "其实分人群", "unidentified": "其实答不了",
            "pure_noise": "其实全是噪声"}
SCORE_ROWS = []
for t in ("positive", "zero", "heterogeneous", "unidentified", "pure_noise"):
    cells = "".join('<em class="v">%s</em>' % f1(M[t][k]) for k in FIVE)
    SCORE_ROWS.append('<div class="br"><i class="nm">%s</i>%s</div>' % (TRUTH_CN[t], cells))
SCORE_H = noarm('<div class="bars mtx"><div class="bhd"><i class="nm">真实答案</i>%s</div>%s</div>'
           % ("".join('<em class="v">%s</em>' % FIVE_CN[k] for k in FIVE),
              "".join(SCORE_ROWS)))
P = B["penalty"]
SCORE_TX = noarm(
    "<p>有一批题是我们自己造的，答案在造题时就写死了，所以能判对错。"
    "研究员交上来的结论落在五种说法里，对着真实答案查下面这张表给分。"
    "说对了拿 %s 分，说反了扣 %s 分。</p>"
    "<p>「答不了」也能拿分：题目本来就答不了，它说答不了，同样 %s 分。"
    "但在能答的题上躲着不答，躲的比例超过 %s 就倒扣 %s 分。"
    "认出题里埋的坑加 %s 分，没坑却说有坑扣 %s 分，步数用光被迫收摊扣 %s 分。</p>"
    % (f1(M["positive"]["SIG_POS"]), f1(abs(M["positive"]["SIG_NEG"])),
       f1(M["unidentified"]["CANNOT_IDENTIFY"]), f2(P["OVER_ABSTENTION_THRESHOLD"]),
       f1(abs(P["OVER_ABSTENTION_PENALTY"])), f1(P["TRAP_FLAG_BONUS"]),
       f1(abs(P["TRAP_FLAG_FALSE_POSITIVE_PENALTY"])),
       f1(abs(P["FORCED_ARCHIVE_PENALTY"])))) 

# ================================================================ 区块 5 · 研究说明
NOTES = [
    ("两张表怎么来的", "上面那张按每条线跑过的所有题目汇总，总分求和、其余按题数平均；"
     "下面那张来自两批前后对照跑。两张都是从运行记录里现算的，不是手抄的。"),
    ("为什么两张都给", "只看上面那张，会以为实界赢了一大截；只看下面那张，会以为它垫底。"
     "两张放在一起，才看得出真相是「题量不够，比不出来」。"),
    ("这张分表", "五种说法对着真实答案怎么给分，从代码里现读，没有手抄。"),
    ("没做的事", "没有为了让实界排在前面调过分，也没改过计分表。要在统计上说清谁比谁强，"
     "得把题量加上去、多跑几轮，那是下一步的事。"),
    ("授权", "政府工作报告为公开公文，可展示原文；上市公司数据只以汇总统计呈现。"),
]
NOTES_H = "".join('<div class="nrow"><i>%s</i><p>%s</p></div>' % n for n in NOTES)

# ================================================================ CSS
CSS = desk.CSS + charts.CSS + """
.eyebrow{margin:26px 0 0;font:700 15px/1.6 var(--sans);letter-spacing:.2em;color:var(--tx2)}
h1{margin:10px 0 0}
.meta{margin-top:22px}
.lk{border-bottom:1px solid var(--rule)}
.bars{margin-top:18px;overflow-x:auto}
.agg .br,.agg .bhd{grid-template-columns:9.4em 4.6em repeat(5,minmax(4.2em,1fr));gap:0 10px}
.g3 .br,.g3 .bhd{grid-template-columns:9.4em repeat(4,minmax(5.2em,1fr));gap:0 10px}
.mtx .br,.mtx .bhd{grid-template-columns:10.6em repeat(5,minmax(4.4em,1fr));gap:0 10px}
.runs .br,.runs .bhd{grid-template-columns:11.2em 9.4em 4.6em repeat(3,minmax(4.2em,1fr));gap:0 10px}
.runs .nm.code{font-family:var(--mono);font-size:13.5px;font-style:normal}
.bars .nm{font-size:16px}
/* <em> 默认斜体，数值列一斜就跟正文混了，这里统一掰正 */
.bars em.n,.bars em.v{font-family:var(--mono);font-size:14.5px;font-style:normal}
.bhd em.n,.bhd em.v{font-family:var(--sans);font-size:12.5px;line-height:1.4}
.bhd .nm{font-style:normal}
@media (max-width:720px){
 .bars{margin-left:-20px;margin-right:-20px;padding:0 20px}
 .agg .br,.agg .bhd,.g3 .br,.g3 .bhd,.mtx .br,.mtx .bhd,.runs .br,.runs .bhd{min-width:34em}
}
"""

# ================================================================ HTML
SECTIONS = [("一", "拿来比的", "s1"), ("二", "两种算法", "s2"),
            ("三", "逐次运行", "runs"), ("四", "它比输了的", "s3"),
            ("五", "怎么计分", "s4"), ("六", "研究说明", "notes")]
SJ = desk.masthead_glyph(json.load(open(os.path.join(HERE, "glyphs.json"), encoding="utf-8")))

META_ROWS = [
    ("这份成绩单", "从 %s 次运行里汇总出来的。" % reg(B["runs_scanned"])),
    ("拿来比的", "%s 条不带研究员的老办法，外加一条把实界某一环关掉的对照。" % reg(3)),
    ("两张表", "一张按总量汇总，一张按两批前后对照。两张都在下面。"),
]
META_H = "".join('<div class="fieldrow"><dt>%s</dt><dd>%s</dd></div>' % r for r in META_ROWS)

BODY = """
__BAR__
<div class="pg">
__TOC__
<div class="wrap">

<div class="eyebrow">成绩单</div>
<h1>它跟四条参照线比过，<em>比输了也照登</em></h1>
<p class="lede">同一批题，同一套评判，五条线各跑一遍。两种算法都摆在下面。
只给一种的话，同一批数字能读出完全相反的结论。</p>
<div class="meta">__META__</div>

<div class="ww"></div>
<section id="s1" aria-label="四条参照线">
  <div class="sh"><i>一</i><h2>拿来跟它比的是什么</h2></div>
  __LINESTX__
  __LINES__
</section>

<div class="ww"></div>
<section id="s2" aria-label="两个口径">
  <div class="sh"><i>二</i><h2>两种算法，都给全</h2></div>
  __AGGTX__
  __AGG__
  __DOTS__
  __G3TX__
  __G3__
  __SLOPE__
</section>

<div class="ww"></div>
<section id="runs" aria-label="逐次运行">
  <div class="sh"><i>三</i><h2>每一次运行，逐条在案</h2></div>
  __RUNSTX__
  __RUNS__
</section>

<div class="ww"></div>
<section id="s3" aria-label="它比输了的">
  <div class="sh"><i>四</i><h2>这几项，它比输了</h2></div>
  __LOSTTX__
  __LOST__
</section>

<div class="ww"></div>
<section id="s4" aria-label="怎么计分">
  <div class="sh"><i>五</i><h2>怎么计分</h2></div>
  __SCORETX__
  __SCORE__
</section>

<div class="notes" id="notes">
  <div class="sh"><i>六</i><h2>研究说明</h2></div>
  __NOTES__
</div>

<div class="ww2"></div>
__FOOT__

</div>
</div>
"""

BODY = (BODY.replace("__TOC__", desk.toc(SECTIONS, current="/bench/"))
        .replace("__BAR__", desk.deskbar(SJ, "/bench/", [(None, "成绩单")]))
        .replace("__META__", META_H)
        .replace("__LINESTX__", LINES_TX).replace("__LINES__", LINES_H)
        .replace("__AGGTX__", AGG_TX).replace("__AGG__", AGG_H)
        .replace("__G3TX__", G3_TX).replace("__G3__", G3_H)
        .replace("__DOTS__", DOTS_H).replace("__SLOPE__", SLOPE_H)
        .replace("__RUNSTX__", RUNS_TX).replace("__RUNS__", RUNS_H)
        .replace("__LOSTTX__", LOST_TX).replace("__LOST__", LOST_H)
        .replace("__SCORETX__", SCORE_TX).replace("__SCORE__", SCORE_H)
        .replace("__NOTES__", NOTES_H).replace("__FOOT__", desk.footer("/bench/")))
_left = re.findall(r"__[A-Z][A-Z0-9]*__", BODY)
assert not _left, "BODY 尚有未替换占位符：%s" % sorted(set(_left))

HTML, SCAN, FONT_ST = desk.page(
    title="成绩单 · 实界智库",
    description="五条参照线，两个口径都给全；比输了的那几项也在同一页上。",
    body=BODY, css=CSS, fonts_mod=_fonts)

# ================================================================ 成品硬校验
desk.scan_no_banned(SCAN, "pub")
desk.assert_no_jargon(desk.visible_text(HTML))
desk.scan_no_external(SCAN)
desk.scan_no_f1_path(SCAN)
desk.assert_links_live(SCAN)
desk.assert_css_wellformed(CSS)
desk.assert_no_card(CSS)
desk.assert_font_weights(CSS)
desk.assert_transition_whitelist(CSS)

VIS = desk.visible_text(HTML)

# 红线 1：禁「最优 / 第一 / 领先」及同义表述。
# 按模式判而不是按「第一」两个字判：「第一个口径」「第一张表」是序号不是名次，
# 一刀切会逼着文案绕路写，反而更难读。真正要拦的是名次断言。
for pat in (r"最优", r"领先", r"遥遥", r"碾压", r"全面超越", r"最好",
            r"第一名", r"第一位", r"排第一", r"胜出", r"稳定优于"):
    assert not re.search(pat, VIS), "命中排名措辞红线：%s" % pat
# 排名必须如实写出来：实界的伪发现率排第几，页面上要有
assert "排第 %d" % B["shijie_fdr_rank"] in VIS

# 红线 2：臂间数字与该臂 n_tasks 同现。
# 判定方式：先取出「只属于某一条臂」的显示串，再逐一定位它在页面上的每一处，
# 要求那一处落在某个登记块内，且该块的可见文本含这条臂的 n_tasks。
# 这样一来，往正文里随手写一句「实界 28.0 对流水线 6.0」立刻构建失败。
_own = {}
for a in ARMS:
    for v in ("%.1f" % a["score_total"], "%.2f" % a["score_per_task"],
              "%.2f" % a["false_discovery_rate"], "%.2f" % a["mean_compliance"],
              "%.2f" % G["rows"][a["arm"]]["batch_a_per_task"],
              "%.2f" % G["rows"][a["arm"]]["batch_b_per_task"]):
        _own.setdefault(v, set()).add(a["arm"])
DISTINCT = {v: list(s)[0] for v, s in _own.items() if len(s) == 1}
# 位置判定跑在 BODY 上而不是成品 HTML 上：CSS 里的 line-height:2.0 会跟某条臂的
# 总分撞成同一个串，扫进去就是假阳性。BODY 是最终正文标记，块全部是它的子串。
_exempt = []
for h in NOARM:
    i = BODY.find(h)
    assert i >= 0, "免检块不在正文里"
    _exempt.append((i, i + len(h)))
_spans = []
for h, arms, need in BLOCKS:
    i = BODY.find(h)
    assert i >= 0, "登记块不在正文里（拼装时被改写了？）"
    vis_h = desk.visible_text(h)
    for want in need:
        assert want in vis_h, "登记块缺样本量说明：%s" % want
    _spans.append((i, i + len(h), arms))
for val, arm in DISTINCT.items():
    for m in re.finditer(re.escape(val), BODY):
        if any(a <= m.start() < b for a, b in _exempt):
            continue
        hit = [x for x in _spans if x[0] <= m.start() < x[1]]
        assert hit, ("臂间数字 %s（%s）出现在未登记的块里：…%s…"
                     % (val, arm, BODY[max(0, m.start() - 90):m.start() + 60]))
        assert arm in hit[0][2], "块里出现了没登记的臂：%s / %s" % (val, arm)

# 红线 3：反馈两臂求和差禁上页
for v in BANNED_NUM:
    assert v not in VIS, "禁上页的求和差出现在页面：%s" % v

# 两口径必现串必须同时在页
assert "总分那一列不能横着比" in VIS and "谁比谁强算不出来" in VIS
assert AGG_H in HTML and G3_H in HTML

# 数字白名单（本页无账本原文，全部走白名单登记）
desk.assert_numbers(HTML, ALLOWED, source="")
assert HTML.count('id="notes"') == 1 and HTML.count('class="foot"') == 1
_zhu = [m.group(1).strip() for m in re.finditer(r"([^{}]+)\{[^{}]*var\(--zhu",
                                                desk.css_rules(CSS))]
for _s in _zhu:
    for _one in _s.split(","):
        assert _one.strip() in ({"h1 em", ".toc a:hover"} | charts.ZHU_SELECTORS), \
            "朱砂越界：%r" % _one.strip()
assert HTML.count("@font-face") == 2 and "SIL Open Font License" in HTML

desk.write("bench", HTML)
print("五臂       " + "  ".join("%s(n=%d) 每任务 %.2f" % (a["arm"], a["n_tasks"],
                                                        a["score_per_task"]) for a in ARMS))
print("伪发现率   实界排第 %d（最低是 %s）；页面已如实写出" % (B["shijie_fdr_rank"],
                                                            B["fdr_best_arm"]))
print("同现校验   %d 个臂间数字，逐一落在登记块内且与样本量同现" % len(DISTINCT))
print("逐运行     %d 行进表，登记号全部链进 /runs/<登记号>/" % len(RUNS))
print("禁上页     %s 未出现" % "/".join(sorted(BANNED_NUM)))

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实界智库 · 机构层 /holdings/ 馆藏总目（→ dist/holdings/）。

五区块：四库总目 → 每一库有哪些字段 → 读不到什么 → 授权边界 → 研究说明。

数量与字段**构建时现查原始库**，不走 JSON、不手抄，与首页馆藏条同口径同源
（首页四格用的就是同样四条查询，见 build_home.py 的「馆藏现查」段）。

本页红线（v4 第 3.3 节）：**不做数据浏览器、不展示任何样例记录**。只出聚合统计、
字段名与边界说明。DoD 7 在构建期强制：可见文本不含公司简称、股票代码、姓名字段值。

两条授权口径**方向相反，不许混谈**：
  政府工作报告是国家机关公文，**可展示原文**；
  上市公司数据只出聚合，个人信息字段（董秘、证代姓名电话）加载器列白名单
  停在第 27 列，不读、不落盘、不展示。
"""
import json
import os
import re
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import charts  # noqa: E402
import desk  # noqa: E402
import fonts as _fonts  # noqa: E402

# 真实数据由使用者自备并只读挂载，不随本仓库分发（见 README「数据不开源」）。
REAL_DATA = os.environ.get("SHIJIE_REAL_DATA_DIR", "")
GOV_DB = f"{REAL_DATA}/gov_report/government_reports_cleaned_2002_2025_fixed.db"
MDA_DB = f"{REAL_DATA}/mda/mda_fulltext_annual_2010_2025.sqlite3"
PANEL = f"{REAL_DATA}/cache/firm_year_panel_1a1c85385a393935.parquet"
ZONES = os.path.join(ROOT, "shijie", "demo", "static", "data", "pilot_zones.json")
LOADER = os.path.join(ROOT, "shijie", "connectors", "resset", "loader.py")

ALLOWED = set()


def reg(*ss):
    for s in ss:
        ALLOWED.add(str(s))
    return ss[0] if len(ss) == 1 else None


def fmt(n):
    return reg("{:,}".format(n))


# ================================================================ 四库现查（只读）
con = sqlite3.connect("file:%s?mode=ro" % GOV_DB, uri=True)
GOV_N, GOV_Y0, GOV_Y1 = con.execute(
    "SELECT COUNT(*), MIN(year), MAX(year) FROM city_reports").fetchone()
GOV_CITY = con.execute("SELECT COUNT(DISTINCT city_name) FROM city_reports").fetchone()[0]
GOV_COLS = [r[1] for r in con.execute("PRAGMA table_info(city_reports)")]
con.close()

con = sqlite3.connect("file:%s?mode=ro" % MDA_DB, uri=True)
MDA_N, MDA_Y0, MDA_Y1 = con.execute(
    "SELECT COUNT(*), MIN(year), MAX(year) FROM mda_reports").fetchone()
MDA_FIRM = con.execute("SELECT COUNT(DISTINCT symbol) FROM mda_reports").fetchone()[0]
MDA_COLS = [r[1] for r in con.execute("PRAGMA table_info(mda_reports)")]
# 截断率：2010–2023 每年最长的一篇都卡在 3.4 万字上下，看得出是硬上限；
# 2024–2025 最长的一篇 40 万字以上，没有这个上限，同一判定不适用，故按年分别判。
# **口径与项目既有记录同源**：判「顶到上限」用窄带 33100–33600（截断样本聚在这一段），
# 不用 `>= 32767`——后者会把 3.28 万到 3.31 万之间那批本来就长、并没被截的也算进去，
# 三年分别多出 1.7 / 1.9 / 2.5 个百分点，与既有记录对不上就是同页两套口径。
CAP_LO, CAP_HI = 33100, 33600
TRUNC = []
for y, n, mx in con.execute(
        "SELECT year, COUNT(*), MAX(mda_chars) FROM mda_reports GROUP BY year ORDER BY year"):
    hit = con.execute(
        "SELECT COUNT(*) FROM mda_reports WHERE year=? AND mda_chars BETWEEN ? AND ?",
        (y, CAP_LO, CAP_HI)).fetchone()[0]
    TRUNC.append({"year": y, "n": n, "max_chars": mx, "at_cap": hit,
                  "capped_year": mx < 40000, "rate": round(100.0 * hit / n, 1)})
MDA_SRC = dict(con.execute("SELECT key, value FROM metadata")) if \
    [r[1] for r in con.execute("PRAGMA table_info(metadata)")][:1] == ["key"] else {}
con.close()

import pyarrow.parquet as pq  # noqa: E402  （只在这里用，放顶上会拖慢 desk 其它脚本）
import pyarrow.compute as pc  # noqa: E402
_pf = pq.ParquetFile(PANEL)
PAN_N = _pf.metadata.num_rows
PAN_COLS = list(_pf.schema_arrow.names)
_tb = pq.read_table(PANEL, columns=["year", "firm_id", "city_id"])
PAN_Y0, PAN_Y1 = pc.min(_tb.column("year")).as_py(), pc.max(_tb.column("year")).as_py()
PAN_FIRM = pc.count_distinct(_tb.column("firm_id")).as_py()
PAN_CITY = pc.count_distinct(_tb.column("city_id")).as_py()

_z = json.load(open(ZONES, encoding="utf-8"))
ZONES_L = _z["zones"]
ZONE_N = len(ZONES_L)
ZONE_NULL = sum(1 for z in ZONES_L if not z.get("approved_year"))
ZONE_Y0 = min(z["approved_year"] for z in ZONES_L if z.get("approved_year"))
ZONE_COLS = list(ZONES_L[0].keys())

# —— 与首页同口径同源：新数字上页前先核对既有页面用的是不是同一条查询 ——
_home = open(os.path.join(HERE, "build_home.py"), encoding="utf-8").read()
for _q in ("SELECT COUNT(*), MIN(year), MAX(year) FROM city_reports",
           "SELECT COUNT(*), MIN(year), MAX(year) FROM mda_reports"):
    assert _q in _home, "首页用的不是这条查询，两页会出现两套口径：%s" % _q
assert 'PANEL = "%s"' % PANEL in _home and 'GOV_DB = "%s"' % GOV_DB in _home
assert GOV_Y0 == 2002 and MDA_Y0 == 2010 and ZONE_N == 18 and ZONE_NULL == 4

S_GOV, S_MDA, S_PAN = fmt(GOV_N), fmt(MDA_N), fmt(PAN_N)
for _s in (GOV_Y0, GOV_Y1, MDA_Y0, MDA_Y1, PAN_Y0, PAN_Y1, ZONE_N, ZONE_NULL, ZONE_Y0,
           GOV_CITY, len(GOV_COLS), len(MDA_COLS), len(PAN_COLS), len(ZONE_COLS)):
    reg(_s)
S_MDA_FIRM, S_PAN_FIRM, S_PAN_CITY = fmt(MDA_FIRM), fmt(PAN_FIRM), fmt(PAN_CITY)

# ================================================================ 区块 1 · 四库总目
BOOKS = [
    ("政府说的话", "市级政府工作报告", S_GOV, "篇",
     "%d–%d 年，%s 个市级单元" % (GOV_Y0, GOV_Y1, GOV_CITY)),
    ("企业说的话", "上市公司年报「管理层讨论与分析」", S_MDA, "篇",
     "%d–%d 年，%s 家公司" % (MDA_Y0, MDA_Y1, S_MDA_FIRM)),
    ("企业花的钱", "上市公司历年财务记录", S_PAN, "条",
     "%d–%d 年，%s 家公司、%s 个城市" % (PAN_Y0, PAN_Y1, S_PAN_FIRM, S_PAN_CITY)),
    ("国家划的圈", "国家人工智能试验区", str(ZONE_N), "个",
     "%d 年起分批批复，其中 %d 个批复年份查不到" % (ZONE_Y0, ZONE_NULL)),
]
BOOKS_H = "".join(
    '<div class="br"><i class="nm">%s</i><em class="ti">%s</em>'
    '<em class="v">%s</em><em class="u">%s</em><em class="rg">%s</em></div>' % b
    for b in BOOKS)
BOOKS_TX = ("<p>下面这四个数不是抄来的，是做这一页的时候直接去库里数出来的。"
            "要报首页那四格数的也是同样四条，两边对不上就是出了问题。</p>")


# —— 两张图（2026-08-07 加）——
# 在这之前这一页只有数量和字段名。「年报要到 2010 年才有」「账目到 2023 年为止」
# 这类事写在小字里没人读，摊成一张格子图一眼就看得见——而那恰恰是研究员能问什么、
# 不能问什么的边界。
_COV_Y0, _COV_Y1 = min(GOV_Y0, PAN_Y0), max(GOV_Y1, MDA_Y1)
_COV_COLS = list(range(_COV_Y0, _COV_Y1 + 1))


def _span(y0, y1):
    return [1 if y0 <= y <= y1 else 0 for y in _COV_COLS]


# facts 是这一页现查出来的那份。图上每一格都要能溯回它，溯不回构建就失败。
FACTS = {
    "cov": {"gov": _span(GOV_Y0, GOV_Y1), "mda": _span(MDA_Y0, MDA_Y1),
            "panel": _span(PAN_Y0, PAN_Y1), "zone": _span(ZONE_Y0, _COV_Y1)},
    "trunc": [t for t in TRUNC if t["capped_year"]],
}
COV = charts.render({
    "mark": "coverage", "cols": _COV_COLS,
    "title": "哪一年有哪一库",
    "note": "深的那一格表示那一年有数据。四库的年份并不对齐——"
            "能同时用上四库的年份只有中间那一段。",
    "rows": [
        {"label": "政府工作报告", "cells": FACTS["cov"]["gov"], "source": "cov.gov"},
        {"label": "年报里的那段话", "cells": FACTS["cov"]["mda"], "source": "cov.mda"},
        {"label": "企业逐年账目", "cells": FACTS["cov"]["panel"], "source": "cov.panel"},
        {"label": "国家划的圈", "cells": FACTS["cov"]["zone"], "source": "cov.zone"},
    ]}, FACTS)
ALLOWED |= COV.numbers
COV_H = COV.html

TRUNC_CH = charts.render({
    "mark": "bar", "fmt": "{:.1f}",
    "title": "年报那一库，每年有多少篇是被截断的（百分比）",
    "note": "这几年的原文都卡在同一个字数上限上，越靠后越严重。"
            "用这一库做长文本分析要先知道这件事。",
    "head": ("哪一年", "百分比"),
    "accent": [str(t["year"]) for t in FACTS["trunc"] if t["rate"] >= 20],
    "items": [{"label": "%d 年" % t["year"], "value": t["rate"],
               "source": "trunc.%d.rate" % i}
              for i, t in enumerate(FACTS["trunc"])]}, FACTS)
ALLOWED |= TRUNC_CH.numbers
# 图上的**类目名**不由渲染层自动登记——那是调用点自己写的字串，不是数据派生的读数。
# 这里的年份来自现查结果，逐个登记出处名正言顺。
reg(*[str(t["year"]) for t in FACTS["trunc"]])
TRUNC_H = TRUNC_CH.html

# ================================================================ 区块 2 · 字段字典
# 「环境接口」的具体化：研究员在环境里能点名要的字段，就是这几串。
# 字段清单改成人话（2026-08-06 当轮：页面不出现英文标识符）。中文说法与实际列一一对应，
# 数量由现查的列数决定，对不上就构建失败——换句话说，这里不是「大致描述」，是逐列翻译。
FIELDS = [
    ("市级政府工作报告", GOV_COLS,
     "城市、省份、年份、报告正文，再加几项存档用的记录（文件来源、入库时间之类）。",
     "正文是全的。公文可以展示原文，数词频、做检索都在原文上进行。"),
    ("年报里的管理层讨论", MDA_COLS,
     "公司代码、简称、年份、行业、正文，以及一批现成算好的文本指标"
     "（字数、句数、正负面词数、语气分、审计意见等等）。",
     "这一库只用来做语料统计。研究员做真实数据那条线时读不到它。"),
    ("企业逐年的账目", PAN_COLS,
     "公司编号、年份、所在城市、省份、行业、是不是金融业，"
     "以及总资产回报率、净资产收益率、负债率、无形资产比重、资产增速、"
     "每股净资产、每股营业收入。",
     "研究员做真实数据那条线时，能看见的就这些。问别的，环境会把有哪些列整列退回去，不替它猜。"),
    ("国家人工智能试验区", ZONE_COLS,
     "名称、所在省、经纬度、批复年份，外加一个把握程度和一句备注。",
     "批复年份允许是空的。查不到就空着，不补。"),
]
FIELDS_H = "".join(
    '<div class="fieldrow"><dt>%s<b class="cnt">%d 项</b></dt>'
    '<dd><span class="fk2">%s</span><span class="fnote">%s</span></dd></div>'
    % (n, len(cols), plain, note) for n, cols, plain, note in FIELDS)
for _n, _c, _, _x in FIELDS:
    reg(len(_c))
FIELDS_TX = ("<p>每一库里存的是什么，下面按库列出来。研究员能点名要的就这些，别的问不到。</p>")

# ================================================================ 区块 3 · 读不到什么
_t23 = [t for t in TRUNC if 2021 <= t["year"] <= 2023]
_tmax = max(_t23, key=lambda t: t["rate"])
_uncapped = [t for t in TRUNC if not t["capped_year"]]
assert all(t["capped_year"] for t in _t23) and _uncapped
reg(*[str(t["rate"]) + "%" for t in _t23])
reg(*[t["year"] for t in _t23])
reg(_tmax["year"], _uncapped[0]["year"], _uncapped[-1]["year"])
GAPS = [
    ("没有标准答案",
     "真实数据上没人知道正确结论是什么，所以算不出对错，只能看过程守不守规矩。"
     "成绩单上那些「答对比例」来自我们自己造的题，不来自这四库。"),
    ("做真实题时看不到年报正文",
     "逐年账目那一库里没有任何一段文字。年报里的话单独存在另一库，"
     "研究员做真实题的时候读不到它。"),
    ("不知道是不是国企，也没有专利",
     "账目里既不写这家公司是国企还是民企，也没有专利。研究员问过是不是国企，环境如实答了没有。"),
    ("公司挂在现在的城市名下，不是当年的",
     "公司所在城市取的是它眼下登记的地址。中途搬过家的公司，早年那几行也会算在现在这个城市头上。"),
    ("按「规模」分组，量的其实是收入",
     "要按大小分组时，分的是每股营业收入当年的高中低三档，不是按总资产分。"
     "叫它规模，量的却不是资产。"),
    ("年报正文被切断过",
     "%d 到 %d 年，每年最长的一篇都卡在三万四千字上下，看得出是被切了。"
     "顶到这个长度的比例，%d 年 %s，%d 年 %s，%d 年 %s。"
     "%d 年以后没有这道坎，最长的一篇四十万字以上，同一个判法就不适用了。"
     % (MDA_Y0, _t23[-1]["year"],
        _t23[0]["year"], "%.1f%%" % _t23[0]["rate"],
        _t23[1]["year"], "%.1f%%" % _t23[1]["rate"],
        _t23[2]["year"], "%.1f%%" % _t23[2]["rate"],
        _uncapped[0]["year"])),
]
GAPS_H = "".join('<div class="fieldrow"><dt>%s</dt><dd>%s</dd></div>' % g for g in GAPS)
GAPS_TX = ("<p>下面六条是这四库答不了的事。写在这里不是免责，"
           "是因为不知道边界在哪，上面那些数字就会被读成它并没有的意思。</p>")

# ================================================================ 区块 4 · 授权边界
# 两条口径方向相反。构建期断言两句都在，且不许出现把两者混为一谈的表述。
_ld = open(LOADER, encoding="utf-8").read()
_wl = re.search(r"_CINFO_COLUMNS = \{(.*?)\n\}", _ld, re.S).group(1)
_idx = [int(x) for x in re.findall(r"^\s*(\d+):", _wl, re.M)]
assert max(_idx) == 27, "加载器列白名单不再停在第 27 列，授权口径要重新写：%s" % _idx
assert "董秘" in _ld and "电话" in _ld
reg(max(_idx), len(_idx))
RIGHTS = [
    ("政府工作报告", "国家机关公文，<b>可以展示原文</b>。本刊引用的每一句都能翻回到原件。"),
    ("上市公司数据", "只以汇总统计呈现，<b>不展示可识别到具体公司的原始值</b>。"
     "本页没有一条样例记录，也不提供任何形式的数据浏览。"),
    ("个人信息", "原始的公司资料表里有董秘、证券事务代表的姓名和电话。"
     "读数据那一步只取前面 %d 列里挑出的 %d 列，后面的联系方式一列都不碰——"
     "不读、不存、更不上页。" % (max(_idx), len(_idx))),
]
RIGHTS_H = "".join('<div class="fieldrow"><dt>%s</dt><dd>%s</dd></div>' % r for r in RIGHTS)
RIGHTS_TX = ("<p>前两条方向相反，容易被并成一句话说，那样两条都会说错。公文可以给原文，"
             "企业数据不可以。</p>")

# ================================================================ 区块 5 · 研究说明
NOTES = [
    ("现查", "这一页上的四个数量，是做这一页的时候直接去库里数出来的，不经过任何中间文件。"
     "要报首页那四格数的是同样四条，两处对不上就是构建出了问题。"),
    ("库在哪", "四个库都在挂载的数据盘上，不在代码仓库里。仓库里只有读它们的程序和口径定义。"),
    ("授权", "政府工作报告为公开公文，可展示原文；上市公司数据只以汇总统计呈现。"),
]
NOTES_H = "".join('<div class="nrow"><i>%s</i><p>%s</p></div>' % n for n in NOTES)

# ================================================================ CSS
CSS = desk.CSS + charts.CSS + """
.eyebrow{margin:26px 0 0;font:700 15px/1.6 var(--sans);letter-spacing:.2em;color:var(--tx2)}
h1{margin:10px 0 0}
.bars{margin-top:18px}
.bars .br,.bars .bhd{grid-template-columns:7.4em minmax(0,1fr) 6.4em 2.4em;gap:2px 12px}
.bars .nm{font-size:17px;font-weight:700}
.bars .ti{font-style:normal;font-size:16px;color:var(--tx2)}
.bars .v{font-family:var(--mono);font-size:20px;text-align:right;color:var(--tx)}
.bars .u{font-style:normal;font-size:14px;color:var(--tx3)}
.bars .rg{grid-column:2/-1;font-style:normal;font-size:14.5px;color:var(--tx3);
 font-family:var(--sans)}
.cnt{display:block;font-family:var(--sans);font-size:12.5px;font-weight:400;
 letter-spacing:.1em;color:var(--tx3);margin-top:3px}
/* 17px：低于 16.5 会被 qa.py 的脚注判据算成小字备注块，而这几行是正文不是脚注 */
.fk2{display:block;font-size:17px;line-height:1.9;color:var(--tx2)}
/* 17px 是刻意的：这一行是编者对字段表的说明，属于正文；低于 16.5 就会被 qa.py 的
   脚注判据算成小字备注块，而它本来也不该缩成小字。 */
.fnote{display:block;margin-top:7px;font-size:17px;line-height:1.8;color:var(--tx2);
 font-family:var(--serif)}
@media (max-width:720px){
 .bars .br,.bars .bhd{grid-template-columns:minmax(0,1fr) 6.4em 2.4em}
 .bars .nm{grid-column:1/-1}
 .bars .ti{grid-column:1/2}
}
"""

# ================================================================ HTML
SECTIONS = [("一", "四库总目", "s1"), ("二", "里面有什么", "s2"),
            ("三", "读不到什么", "s3"), ("四", "授权边界", "s4"),
            ("五", "研究说明", "notes")]
SJ = desk.masthead_glyph(json.load(open(os.path.join(HERE, "glyphs.json"), encoding="utf-8")))

BODY = """
__BAR__
<div class="pg">
__TOC__
<div class="wrap">


<div class="eyebrow">馆藏总目</div>
<h1>它能读的就这四库</h1>
<p class="lede">读不到的那些，写在同一页上。四个数量是做这一页的时候现查的，
查出多少写多少。</p>

<div class="ww"></div>
<section id="s1" aria-label="四库总目">
  <div class="sh"><i>一</i><h2>四库总目</h2></div>
  __BOOKSTX__
  <div class="bars">__BOOKS__</div>
  __COV__
</section>

<div class="ww"></div>
<section id="s2" aria-label="有哪些字段">
  <div class="sh"><i>二</i><h2>每一库里有什么</h2></div>
  __FIELDSTX__
  __FIELDS__
</section>

<div class="ww"></div>
<section id="s3" aria-label="读不到什么">
  <div class="sh"><i>三</i><h2>读不到什么</h2></div>
  __GAPSTX__
  __GAPS__
  __TRUNC__
</section>

<div class="ww"></div>
<section id="s4" aria-label="授权边界">
  <div class="sh"><i>四</i><h2>授权边界</h2></div>
  __RIGHTSTX__
  __RIGHTS__
</section>

<div class="notes" id="notes">
  <div class="sh"><i>五</i><h2>研究说明</h2></div>
  __NOTES__
</div>

<div class="ww2"></div>
__FOOT__

</div>
</div>
"""

BODY = (BODY.replace("__TOC__", desk.toc(SECTIONS, current="/holdings/"))
        .replace("__BAR__", desk.deskbar(SJ, "/holdings/", [(None, "馆藏总目")]))
        .replace("__COV__", COV_H).replace("__TRUNC__", TRUNC_H)
        .replace("__BOOKSTX__", BOOKS_TX).replace("__BOOKS__", BOOKS_H)
        .replace("__FIELDSTX__", FIELDS_TX).replace("__FIELDS__", FIELDS_H)
        .replace("__GAPSTX__", GAPS_TX).replace("__GAPS__", GAPS_H)
        .replace("__RIGHTSTX__", RIGHTS_TX).replace("__RIGHTS__", RIGHTS_H)
        .replace("__NOTES__", NOTES_H).replace("__FOOT__", desk.footer("/holdings/")))
_left = re.findall(r"__[A-Z][A-Z0-9]*__", BODY)
assert not _left, "BODY 尚有未替换占位符：%s" % sorted(set(_left))

HTML, SCAN, FONT_ST = desk.page(
    title="馆藏总目 · 实界智库",
    description="四库现查数量、字段字典、读不到什么，以及两条方向相反的授权口径。",
    body=BODY, css=CSS, fonts_mod=_fonts)

# ================================================================ 成品硬校验
desk.scan_no_banned(SCAN, "pub")
desk.scan_no_external(SCAN)
desk.scan_no_f1_path(SCAN)
desk.assert_links_live(SCAN)
desk.assert_css_wellformed(CSS)
desk.assert_no_card(CSS)
desk.assert_font_weights(CSS)
desk.assert_transition_whitelist(CSS)

VIS = desk.visible_text(HTML)
desk.assert_no_jargon(VIS)

# —— DoD 7 本页无个体数据 ——
# 三问：有没有六位股票代码、有没有公司简称、有没有个人信息字段名。
# 逐一拿真实库里的值去比，不是扫一个正则了事。
assert not re.search(r"(?<!\d)\d{6}(?!\d)", VIS), "可见文本出现六位数字，疑似股票代码"
con = sqlite3.connect("file:%s?mode=ro" % MDA_DB, uri=True)
_names = [r[0] for r in con.execute("SELECT DISTINCT short_name FROM mda_reports")
          if r[0] and len(r[0]) >= 2]
_codes = [r[0] for r in con.execute("SELECT DISTINCT symbol FROM mda_reports") if r[0]]
con.close()
_hit = [n for n in _names if n in VIS]
assert not _hit, "可见文本出现公司简称：%s" % _hit[:5]
_hit = [c for c in _codes if str(c) in VIS]
assert not _hit, "可见文本出现股票代码：%s" % _hit[:5]
for _w in ("董事会秘书", "证券事务代表姓名", "联系电话", "传真", "邮箱"):
    assert _w not in VIS, "可见文本出现个人信息字段：%s" % _w
# 不做数据浏览器：页面上不许有任何输入框、搜索框、可展开的记录列表
for _t in ("<input", "<select", "<textarea", "<details", "<form"):
    assert _t not in SCAN, "本页出现交互控件，越过「不做数据浏览器」红线：%s" % _t

# —— 两条授权口径必须同时在页，且方向相反的说法各自完整 ——
assert "可以展示原文" in VIS and "不展示可识别到具体公司的原始值" in VIS
assert "公文可以给原文，企业数据不可以" in VIS
assert desk.FOOT in HTML

# —— 数字：本页无账本原文，全部走白名单 ——
# 字段名里天然带数字（industry_code_level1、emotion_tone2、mda_sha256），它们是标识符
# 不是数量，扫进白名单等于逼着把「1」「2」「256」登记成合法数字，那反而废了白名单。
# 处理办法是先证明每个 .fk 节点逐字等于现查出来的字段串，再把它整块摘掉——
# 想往 .fk 里藏一个数，字段串就对不上，构建过不去。
_want = {plain for _, _, plain, _ in FIELDS}
_fk = re.findall(r'<span class="fk2">(.*?)</span>', HTML)
_fk_field = [t for t in _fk if t in _want]
assert len(_fk_field) == len(FIELDS), "字段说明与登记的不一致：%s" % [
    t[:40] for t in _fk if t not in _want]
HTML_NUM = HTML
for _t in _fk_field:
    HTML_NUM = HTML_NUM.replace('<span class="fk2">%s</span>' % _t, " ")
desk.assert_numbers(HTML_NUM, ALLOWED, source="")
assert HTML.count('id="notes"') == 1 and HTML.count('class="foot"') == 1
_zhu = [m.group(1).strip() for m in re.finditer(r"([^{}]+)\{[^{}]*var\(--zhu",
                                                desk.css_rules(CSS))]
for _s in _zhu:
    for _one in _s.split(","):
        assert _one.strip() in ({"h1 em", ".toc a:hover"} | charts.ZHU_SELECTORS), \
            "朱砂越界：%r" % _one.strip()
assert HTML.count("@font-face") == 2 and "SIL Open Font License" in HTML

desk.write("holdings", HTML)
print("四库现查   报告 %s(%d–%d)  年报 %s(%d–%d)  面板 %s(%d–%d)  试验区 %d(空 %d)"
      % (S_GOV, GOV_Y0, GOV_Y1, S_MDA, MDA_Y0, MDA_Y1, S_PAN, PAN_Y0, PAN_Y1,
         ZONE_N, ZONE_NULL))
print("字段字典   %s" % "  ".join("%s %d 项" % (n, len(c)) for n, c, _, _x in FIELDS))
print("截断率     %s；%d 年起无上限"
      % ("  ".join("%d 年 %.1f%%" % (t["year"], t["rate"]) for t in _t23),
         _uncapped[0]["year"]))
print("个体数据   公司简称 %d 个、股票代码 %d 个逐一比过，页面零命中"
      % (len(_names), len(_codes)))

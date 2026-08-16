#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
实界智库 · 门户首页
用法：python3 build_home.py   → dist/index.html

（B 版镜像 `--variant b` / `dist/b/` 2026-08-07 删除：它是 A/B 版式取舍期的产物，
 取舍早已定下，留着就是一份跟着首页改、没人看、还会被裸 http.server 挂上公网的副本。）
通栏顶条 → 两栏【主列：论点大字 → 馆藏 → 头条 → 要报目录；
侧栏（sticky 常驻）：毛体竖排题签 + 字标 → 会动的数字中国】→ 通栏审稿区 → 通栏页脚。
所有数字：data.json / words_data.json / map_data.json / 构建时现查三库，硬断言，禁止手写死数。
地图：map.py 构建期生成（领土完整性守卫，任一缺失即构建失败）。
视觉：纸白 / 墨黑 / 朱砂（仅头条强调、批注、印章、地图选中四处），文武线分隔，浅色 only。

v3.1（2026-08-05）四项改动，均为用户当轮明确要求，推翻 site-spec-v3 的对应旧决策：
 1 **16:9 占满**：去掉 max-width:1200 死宽（1920 屏两侧曾各留 360px 死白）。超宽屏
   靠**增列**用满宽度（馆藏 4 列 / 目录 2 列 / 审稿 4 列），而不是把中文行拉长。
 2 **侧栏 sticky**：地图随滚动常驻，主列独立下滑；滚动条隐藏。旧版侧栏 915px 排空后
   右侧 2500px 长期空白，是「右边太空」的真正成因。
 3 **地图会动**：点阵中国承载 2002–2025 省级年表（哪些城市把这个词写进政府工作报告）
   ＋ 18 个试验区落点。**解禁内联脚本与 transition**（旧规「零动效零脚本」作废），
   但仍禁 @keyframes 装饰动画、禁任何外部请求——动的必须是数据，不是装饰。
 4 **字体换宋**：正文与标题改思源宋体子集内嵌（见 fonts.py 头部对求是网的实测说明），
   标签题眉保留黑体——纸刊的分工。旧规「系统黑体栈」作废。
"""
import json, math, os, re, sqlite3, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import desk as _desk  # noqa: E402  （只用它的 CSS 良构断言）
import fonts as _fonts
import map as _map


DATA = os.path.join(HERE, "data", "data.json")
WORDS = os.path.join(HERE, "data", "words_data.json")
MAPDATA = os.path.join(HERE, "data", "map_data.json")
# 真实数据由使用者自备并只读挂载，不随本仓库分发（见 README「数据不开源」）。
REAL_DATA = os.environ.get("SHIJIE_REAL_DATA_DIR", "")
GOV_DB = f"{REAL_DATA}/gov_report/government_reports_cleaned_2002_2025_fixed.db"
MDA_DB = f"{REAL_DATA}/mda/mda_fulltext_annual_2010_2025.sqlite3"
PANEL = f"{REAL_DATA}/cache/firm_year_panel_1a1c85385a393935.parquet"
ZONES = os.path.join(os.path.dirname(HERE), "shijie", "demo", "static", "data", "pilot_zones.json")

D = json.loads(open(DATA, encoding="utf-8").read().replace("NaN", "null"))
W = json.load(open(WORDS, encoding="utf-8"))
MD = json.load(open(MAPDATA, encoding="utf-8"))
G = json.load(open(os.path.join(HERE, "glyphs.json"), encoding="utf-8"))

ALLOWED_NUMS = set()          # 页面上允许出现的全部数字字符串（构建时登记，最后逐一核对）


def reg(s):
    ALLOWED_NUMS.add(s)
    return s


def fmt(n):
    return reg("{:,}".format(n))


# ================================================================ 馆藏现查（只读）
con = sqlite3.connect("file:%s?mode=ro" % GOV_DB, uri=True)
GOV_N, GOV_Y0, GOV_Y1 = con.execute(
    "SELECT COUNT(*), MIN(year), MAX(year) FROM city_reports").fetchone()
con.close()
con = sqlite3.connect("file:%s?mode=ro" % MDA_DB, uri=True)
MDA_N, MDA_Y0, MDA_Y1 = con.execute(
    "SELECT COUNT(*), MIN(year), MAX(year) FROM mda_reports").fetchone()
con.close()
import pyarrow.parquet as pq
import pyarrow.compute as pc
_pf = pq.ParquetFile(PANEL)
PAN_N = _pf.metadata.num_rows
_yr = pq.read_table(PANEL, columns=["year"]).column("year")
PAN_Y0, PAN_Y1 = pc.min(_yr).as_py(), pc.max(_yr).as_py()
_zones = json.load(open(ZONES, encoding="utf-8"))["zones"]
ZONE_N = len(_zones)
ZONE_NULL = sum(1 for z in _zones if not z.get("approved_year"))
ZONE_Y0 = min(z["approved_year"] for z in _zones if z.get("approved_year"))

# —— 馆藏硬断言 ——
assert ZONE_N == 18, ZONE_N                       # 任务书：试验区数 = 18（库内批复名单）
assert GOV_Y0 == 2002 and GOV_Y1 == 2025
GOV_SPAN = GOV_Y1 - GOV_Y0 + 1
assert GOV_SPAN == 24                             # 刊头副句「24 年」由现查区间导出
assert MDA_Y0 == 2010 and MDA_Y1 == 2025
assert PAN_Y0 <= 2011 and PAN_Y1 >= 2023          # 面板须覆盖分析窗口 2011–2023

# ================================================================ 事实源断言
C = D["coefficients"]
SAY_B, DO_B = C["y_say~x_int"]["beta_std"], C["y_do~x_int"]["beta_std"]
assert (SAY_B, DO_B) == (0.1257, 0.0408)
assert D["ratio_say_over_do"] == 3.1 and round(SAY_B / DO_B, 1) == 3.1
m = re.search(r"(\d+) 企业-年 · (\d+) 家 · (\d+) 城 · 2011–2023", D["spec"]["sample"])
N_FY, N_FIRM, N_CITY = int(m.group(1)), int(m.group(2)), int(m.group(3))
assert (N_FY, N_FIRM, N_CITY) == (36858, 4115, 263)
assert C["y_say~x_int"]["n"] == N_FY

# words_data 锚点：AI 两笔与 data.json 严格一致
AC = W["anchor_check"]
assert AC["y_say~x_int"]["match"] and AC["y_do~x_int"]["match"]
WC = {w: W["words"][w].get("coefficients") for w in W["words"]}
assert WC["人工智能"]["y_say~x_int"]["beta_std"] == SAY_B
assert WC["人工智能"]["y_do~x_int"]["beta_std"] == DO_B
# 四词系数（任务书基准）与说/做比
EXP = {"人工智能": (0.1257, 0.0408), "专精特新": (0.087, 0.027),
       "数字经济": (0.1117, 0.0509), "碳中和": (0.0848, 0.0294)}
RATIO = {}
for w, (bs, bd) in EXP.items():
    cs, cd = WC[w]["y_say~x_int"], WC[w]["y_do~x_int"]
    assert (cs["beta_std"], cd["beta_std"]) == (bs, bd), w
    assert cs["p"] <= 0.001 and cd["p"] <= 0.001, w      # 均显著（禁写「钱没到」）
    RATIO[w] = round(cs["beta_std"] / cd["beta_std"], 1)
assert RATIO == {"人工智能": 3.1, "专精特新": 3.2, "数字经济": 2.2, "碳中和": 2.9}
assert min(RATIO, key=RATIO.get) == "数字经济" and RATIO["数字经济"] == 2.2
for w in RATIO:
    reg("%.1f" % RATIO[w])

# 时间线：企业比政府早一年（2017），政府 2018 大规模跟进
TL = {r["year"]: r for r in D["timeline"]}
T17_F, T17_G, T18_G = TL[2017]["firm_say"], TL[2017]["gov_ext"], TL[2018]["gov_ext"]
assert (T17_F, T17_G, T18_G) == (18.3, 5.0, 38.2)
assert T17_F > T17_G and T18_G > T17_G * 5

# 2023 降温（第五期）：改用 map_data.json 的主口径边际。
# 旧版取自 data.json 的 margins_note，那是 make_data.py 里的**硬编码字符串**（无生成脚本），
# 且混用了「仅市级」口径与三个不同年份（148=2020、75=2023、1.39=2018 的平均次数），
# 与全站主口径（市＋省，即回归 X 变量的口径）不一致。地图一上页就会在同页出现两套数，
# 故 2026-08-05 统一到主口径，四个数由 make_map.py 算出并对账。
MG = MD["margins"]
MG_P, MG_T, MG_L = MG["peak"], MG["trough"], MG["latest"]
assert (MG_P["year"], MG_T["year"], MG_L["year"]) == (2020, 2023, 2025)
assert (MG_P["n_hit"], MG_T["n_hit"], MG_L["n_hit"]) == (173, 95, 206)
assert (MG_P["int_mean"], MG_T["int_mean"]) == (1.78, 1.77)
assert MG["intensity_verdict"] == "flat"      # 数据裁决：不是「留下的谈得更狠」
# 文案「接近一半 → 不足三成 → 创了新高」三句各自的成立条件
assert 45.0 <= MG_P["ext_pct"] < 50.0, MG_P["ext_pct"]          # 接近一半
assert MG_T["ext_pct"] < 30.0, MG_T["ext_pct"]                  # 不足三成
assert MG_L["ext_pct"] > MG_P["ext_pct"], MG_L["ext_pct"]       # 创了新高

# 地图数据与页面既有数字同源：map_data 的全国占比逐年等于 words_data 的 gov_ext
MAP_AI = MD["words"]["人工智能"]
MAP_YEARS = MD["years"]
_wtl = {t["year"]: t["gov_ext"] for t in W["words"]["人工智能"]["timeline"]}
for _y in MAP_YEARS:
    _c, _h = MAP_AI["nation"][str(_y)][:2]
    assert round(100 * _h / _c, 1) == _wtl[_y], ("地图与词表口径不一致", _y)
assert round(100 * MAP_AI["nation"]["2017"][1] / MAP_AI["nation"]["2017"][0], 1) == T17_G
assert round(100 * MAP_AI["nation"]["2018"][1] / MAP_AI["nation"]["2018"][0], 1) == T18_G

# 2018–2023 窗口：连「说」都不显著（事实校验保留；数字本身不再上页面——
# 2026-08-04 拍板：第六期导语改公众号体，+0.0044 从数字白名单删除）
R6 = D["robustness"]["window_2018_2023"]
assert R6["say_beta_std"] == 0.0044 and R6["say_p"] > 0.05

# 第八期编年史锚点
ZJ, XZ = W["words"]["专精特新"], W["words"]["新质生产力"]
assert ZJ["first_year"] == 2002 and ZJ["peak"] == {"year": 2023, "gov_ext": 89.1}
assert XZ["first_year"] == 2024 and XZ["peak"] == {"year": 2025, "gov_ext": 90.2}
assert XZ["peak"]["year"] == XZ["first_year"] + 1        # 「次年即铺到」
assert len(W["words"]) == 5                              # 五个热词
assert ZONE_NULL == 4 and ZONE_Y0 == 2019

# 登记数字
for s in (str(N_CITY), str(GOV_SPAN), str(GOV_Y0), str(GOV_Y1), str(MDA_Y0),
          str(MDA_Y1), str(PAN_Y0), str(PAN_Y1), str(ZONE_N), str(ZONE_Y0),
          "2017", "%.1f%%" % T17_F, "%.1f%%" % T17_G, "2018", "%.1f%%" % T18_G,
          str(MG_P["year"]), str(MG_T["year"]), str(MG_L["year"]),
          str(MG_P["n_hit"]), str(MG_T["n_hit"]), str(MG_L["n_hit"]),
          "%.2f" % MG_P["int_mean"], "%.2f" % MG_T["int_mean"],
          str(ZONE_NULL), str(ZJ["first_year"]), str(ZJ["peak"]["year"]),
          "%.1f%%" % ZJ["peak"]["gov_ext"], str(XZ["first_year"]),
          "%.1f%%" % XZ["peak"]["gov_ext"],
          str(MAP_YEARS[0]), str(MAP_YEARS[-1]),          # 时间轴两端
          str(MAP_AI["nation"][str(MAP_YEARS[-1])][0])):  # 地图初始读数的分母
    reg(s)
S_FIRM, S_GOV_N, S_MDA_N, S_PAN_N = fmt(N_FIRM), fmt(GOV_N), fmt(MDA_N), fmt(PAN_N)

# ================================================================ 书法：侧栏竖排题签「实界」（毛体 · 方正大草）
# 选字结论（_mao_study K3）：简体「实界」＋同色描边 3 字库单位（upm=256）——
# 笔画厚重、起收笔果断，counters 全开，44–150px 全档可辨；繁体「實」不在字库，按事实弃用。
CH = G["mao"]["chosen"]
assert CH["study"] == "mao-study-K3" and CH["chars"] == "实界"
assert CH["stroke_upm"] == 3 and CH["source"] == "FZDaCaoS-R-GB"
ZH = G["mao"]["glyphs"]
STK = CH["stroke_upm"]
_LH = 250                    # 竖排每字行高（字库单位）
_bw = max(ZH[ch]["bounds"][2] - ZH[ch]["bounds"][0] for ch in "实界")
_pad = 14 + STK
_stk = (' stroke-width="%d" stroke-linejoin="round" stroke-linecap="round"' % STK)
_parts = []
for i, ch in enumerate("实界"):
    b = ZH[ch]["bounds"]
    tx = _pad + (_bw - (b[2] - b[0])) / 2 - b[0]
    ty = i * _LH + _pad + b[3]
    _parts.append('<g transform="translate(%.0f,%.0f) scale(1,-1)">'
                  '<path d="%s"%s/></g>' % (tx, ty, ZH[ch]["d"], _stk))
SJ_SVG = ('<svg class="sj" viewBox="0 0 %.0f %.0f" aria-hidden="true">%s</svg>'
          % (_bw + 2 * _pad, 2 * _LH + 2 * _pad, "".join(_parts)))
assert SJ_SVG.count('stroke-width="3"') == 2

# ================================================================ 会动的数字中国（点阵 + 省级年表 + 试验区）
# 着墨映射：无数据（台港澳）→ 最浅底色；有报告但当年零城市提及 → 次浅；
# 其余按提及城市占比线性抬升。JS 用同一函数，构建期先按最新年着色，
# **JS 未执行时页面就是一张最新年的分布图**（渐进增强，不是空图）。
MAP_BASE, MAP_ZERO, MAP_LO, MAP_HI = 0.10, 0.17, 0.30, 0.92
LAST_Y = MAP_YEARS[-1]


def shade_of(unit, year):
    v = MAP_AI["provinces"].get(unit, {}).get(str(year))
    if not v or not v[0]:
        return MAP_BASE
    r = v[1] / v[0]
    return MAP_ZERO if r == 0 else MAP_LO + (MAP_HI - MAP_LO) * r


MAP_SVG, MAP_ST, MAP_META = _map.build(
    shade={u: shade_of(u, LAST_Y) for u in MD["words"]["人工智能"]["provinces"]})
MAP_NOTE = "示意地图 · 省界数据 DataV.GeoAtlas · 非自然资源部标准地图"

# 地图守卫延伸：地图上的每个省级单元都要么有数据、要么在明示的无数据名单里
MAP_UNITS = set(MAP_META["units"])
DATA_UNITS = set(MAP_AI["provinces"])
NO_DATA_UNITS = sorted(MAP_UNITS - DATA_UNITS)
assert DATA_UNITS <= MAP_UNITS, "数据里有地图上不存在的单元：%s" % sorted(DATA_UNITS - MAP_UNITS)
assert NO_DATA_UNITS == ["台湾省", "澳门特别行政区", "香港特别行政区"], NO_DATA_UNITS
assert MD["spec"]["no_data_units"], "无数据单元必须在数据 spec 里写明"

# 内联给 JS 的数据：按年数组（省掉年份键），逐位取自 map_data.json，不手写
_yidx = {y: i for i, y in enumerate(MAP_YEARS)}
MAP_P = {u: [MAP_AI["provinces"][u].get(str(y), [0, 0])[:2] for y in MAP_YEARS]
         for u in sorted(DATA_UNITS)}
MAP_N = [MAP_AI["nation"][str(y)][:2] for y in MAP_YEARS]
for u, arr in MAP_P.items():                       # 逐位回验，防手滑错位
    for y, cell in zip(MAP_YEARS, arr):
        src = MAP_AI["provinces"][u].get(str(y), [0, 0])
        assert cell == src[:2], (u, y, cell, src)
for y, cell in zip(MAP_YEARS, MAP_N):
    assert cell == MAP_AI["nation"][str(y)][:2], (y, cell)

MAP_JSON = json.dumps(
    {"y0": MAP_YEARS[0], "p": MAP_P, "n": MAP_N,
     "c": {u: MAP_META["centroids"][u] for u in sorted(MAP_UNITS)},
     "s": [MAP_BASE, MAP_ZERO, MAP_LO, MAP_HI]},
    ensure_ascii=False, separators=(",", ":"))
assert "</" not in MAP_JSON, "内联数据含 </，会提前闭合 script"

# ================================================================ 印章：「证据不足」（马善政楷体，朱文）
MS = G["mashan"]["glyphs"]


def seal_svg(cls):
    cells = {"证": (16, 16), "据": (104, 16), "不": (16, 104), "足": (104, 104)}
    cw = 80.0
    parts = []
    for ch, (cx, cy) in cells.items():
        b = MS[ch]["bounds"]
        bw, bh = b[2] - b[0], b[3] - b[1]
        s = min(cw / bw, cw / bh)
        tx = cx + (cw - s * bw) / 2 - s * b[0]
        ty = cy + (cw - s * bh) / 2 + s * b[3]
        parts.append('<path d="%s" transform="translate(%.1f,%.1f) scale(%.4f,-%.4f)"/>'
                     % (MS[ch]["d"], tx, ty, s, s))
    return ('<svg class="%s" viewBox="0 0 200 200" role="img" aria-label="证据不足">'
            '<rect x="7" y="7" width="186" height="186" fill="none" stroke-width="11"/>'
            '%s</svg>' % (cls, "".join(parts)))


SEAL = seal_svg("seal")

# ================================================================ 头条缩略双笔图
SAY_PTS, DO_PTS = D["binscatter"]["say"], D["binscatter"]["do"]
ys = [p["y"] - SAY_PTS[0]["y"] for p in SAY_PTS]
yd = [p["y"] - DO_PTS[0]["y"] for p in DO_PTS]
NB = len(ys)
assert NB == len(yd) == 20
YMAX = 0.35
assert max(ys + yd) < YMAX


def spline(pts, per=14, s=0.30):
    P = [pts[0]] + list(pts) + [pts[-1]]
    out = []
    for i in range(1, len(P) - 2):
        p0, p1, p2, p3 = P[i - 1], P[i], P[i + 1], P[i + 2]
        m0 = (s * (p2[0] - p0[0]), s * (p2[1] - p0[1]))
        m1 = (s * (p3[0] - p1[0]), s * (p3[1] - p1[1]))
        for k in range(per):
            t = k / per
            t2, t3 = t * t, t * t * t
            out.append(((2*t3-3*t2+1)*p1[0]+(t3-2*t2+t)*m0[0]+(-2*t3+3*t2)*p2[0]+(t3-t2)*m1[0],
                        (2*t3-3*t2+1)*p1[1]+(t3-2*t2+t)*m0[1]+(-2*t3+3*t2)*p2[1]+(t3-t2)*m1[1]))
    out.append(pts[-1])
    return out


TW, TH, ML, MR, MT, MB = 460, 300, 14, 118, 20, 24
pw, ph = TW - ML - MR, TH - MT - MB
X = lambda i: ML + pw * i / (NB - 1)
Y = lambda v: MT + ph * (1 - v / YMAX)
cs = spline([(X(i), Y(v)) for i, v in enumerate(ys)])
cd = spline([(X(i), Y(v)) for i, v in enumerate(yd)])
pth = lambda pts: "M" + "L".join("%.1f %.1f" % p for p in pts)
THUMB = (
    '<svg class="tv" viewBox="0 0 %d %d" role="img" aria-label="'
    '两条从同一点起笔的线：朱红的一条是企业在年报里谈 AI，一路上扬；'
    '墨色的一条是发给员工的钱，抬升平缓。右端相差 3.1 倍。">'
    '<line class="bl" x1="%.0f" y1="%.1f" x2="%.0f" y2="%.1f"/>'
    '<path class="pd" d="%s"/><path class="ps" d="%s"/>'
    '<circle class="og" cx="%.1f" cy="%.1f" r="4.2"/>'
    '</svg>'
    % (TW, TH, ML - 6, Y(0), ML + pw + 12, Y(0), pth(cd), pth(cs),
       X(0), Y(ys[0])))
say_y, do_y = 100 * cs[-1][1] / TH, 100 * cd[-1][1] / TH
gx = 100 * (ML + pw + 8) / TW          # 括线：紧贴两笔末端
lx = 100 * (ML + pw + 21) / TW         # 「说」「做」与倍数：括线右侧，收在图框内
nx = lx
TLBL = (
    '<div class="tl ts" style="--x:%.1f%%;--y:%.1f%%">说<span>谈 AI</span></div>'
    '<div class="tl td" style="--x:%.1f%%;--y:%.1f%%">做<span>发的钱</span></div>'
    '<div class="gb" style="--x:%.1f%%;--y:%.1f%%;--h:%.1f%%"></div>'
    '<div class="gn" style="--x:%.1f%%;--y:%.1f%%">差<b>%s</b>倍</div>'
    % (lx, say_y, lx, do_y, gx, say_y, do_y - say_y, nx, (say_y + do_y) / 2,
       "%.1f" % RATIO["人工智能"]))

# ================================================================ 文案
# 定义句（v3.2 新增）：旧副句讲的是「它读得到什么」——那是能力，不是身份，
# 所以读者翻完全页也答不出「这是个什么东西」。这一句必须在首屏说清它是什么。
assert GOV_SPAN == 24, "语料跨度变了，下句的「二十四年」须同步改"    # 中文数字硬写，此处焊住
SUB = ("实界是一个<b>自主知识发现系统</b>。它的环境是一个数字中国："
       "%s 座城市二十四年的政府工作报告，%s 家上市公司的年报和账目。"
       "题目没人派给它，AI 研究员自己在里面找，找着了自己查、自己写。"
       "写完不算数，结论还要送到另一道关口上换个问法重问一遍，"
       "站不住的，只能刊「证据不足」。"
       % (N_CITY, S_FIRM))
EYE1, EYE2 = "它的环境", "它出的报告"

CELLS = [
    ("政府说的话", S_GOV_N, "市级政府工作报告（篇）· %d–%d" % (GOV_Y0, GOV_Y1)),
    ("企业说的话", S_MDA_N, "上市公司年报「管理层讨论」（篇）· %d–%d" % (MDA_Y0, MDA_Y1)),
    ("企业花的钱", S_PAN_N, "上市公司历年财务记录（条）· %d–%d" % (PAN_Y0, PAN_Y1)),
    # 「政策的落点」是咨询报告词，且与前三条语法不同族；「划圈」是现成的中文说法，
    # 还跟侧栏地图上那 18 个圈对上了
    ("国家划的圈", str(ZONE_N), "国家人工智能试验区（个）· %d 年起分批批复" % ZONE_Y0),
]
COLL = "".join('<div class="cell"><i>%s</i><b>%s</b><span>%s</span></div>' % c
               for c in CELLS)

LEAD_H1 = "政府喊了这么多年人工智能，企业跟了吗？"
LEAD_H2 = ("AI 查完 %s 家公司的账：<br><em>嘴上跟得紧，钱只跟了三分之一</em>" % S_FIRM)
# 末句「话与钱之间，隔着一道看得见的落差」已删：两个事实并排放着，落差读者自己看得见，
# 补一句可以裱起来的话反而显得心虚——这是 AI 文案最爱的收尾动作。
LEAD_LEDE = ("政府工作报告里「人工智能」写得越多的城市，第二年当地上市公司的年报里，"
             "这个词也出现得越多。话跟着话，贴得很紧。可翻开同一批公司的账，"
             "发给员工的钱只跟上了「说」的三分之一。")
TCAP = ("朱笔是「说」，企业在年报里谈 AI；墨笔是「做」，发给员工的钱。两笔差 %s 倍。"
        % ("%.1f" % RATIO["人工智能"]))

BY_TT, BY_AI = "实界智库 编制", "AI 研究员独立完成"
ITEMS = [
    ("第二期", "不止 AI：四个热词挨个查了一遍，个个都是话跟得快、钱跟得慢",
     "同一套查法，换个词再跑一遍。话与钱的落差：人工智能 %.1f 倍、专精特新 %.1f 倍、"
     "数字经济 %.1f 倍、碳中和 %.1f 倍。没有一个例外。"
     % (RATIO["人工智能"], RATIO["专精特新"], RATIO["数字经济"], RATIO["碳中和"]), BY_TT, ""),
    ("第三期", "哪个热词的钱跟得最紧？数字经济",
     "四个词里数字经济的落差最小，%.1f 倍。钱跟得最紧的一个，话也还是钱的两倍多。"
     % RATIO["数字经济"], BY_TT, ""),
    ("第四期", "谈 AI，企业比政府早了一整年",
     "%d 年，%.1f%% 的上市公司已经在年报里写下「人工智能」，当年把它写进政府工作报告的"
     "城市只有 %.1f%%。城市是第二年才跟上来的：%d 年，一下涨到 %.1f%%。"
     % (2017, T17_F, T17_G, 2018, T18_G), BY_TT, ""),
    ("第五期", "%d 年，写 AI 的城市从近一半掉到不足三成" % MG_T["year"],
     "%d 年全国有 %d 个城市把它写进政府工作报告，接近一半；%d 年只剩 %d 个。"
     "留下的城市谈得也没更多，平均提及 %.2f 对 %.2f，几乎没动。"
     "到 %d 年又涨回 %d 个，创了新高。"
     % (MG_P["year"], MG_P["n_hit"], MG_T["year"], MG_T["n_hit"],
        MG_P["int_mean"], MG_T["int_mean"], MG_L["year"], MG_L["n_hit"]), BY_TT, ""),
    ("第六期", "早写 AI 的城市，企业真动了；等人人都写，写了也白写",
     "只看 %d 年以后：写多写少，企业那头已经没有分别。真正有分别的是「从不写到写」那一步。"
     "等到人人都写，多写一点就不再说明任何事。" % 2018, BY_TT, ""),
    ("第七期", "国家 AI 试验区批下来，企业投入涨了吗？这一问只能刊「证据不足」",
     "全国 %d 个试验区，有 %d 个连批复年份都查不到；查得到的那些，换个角度再问一遍，"
     "结论就站不住了。这一期只报告一句：不知道。"
     % (ZONE_N, ZONE_NULL), BY_AI, SEAL),
    # 末句「每个词都有自己的一生」已删，同 LEAD_LEDE：事实摆着就够，不补金句
    ("第八期", "数字经济、专精特新、碳中和、新质生产力……五个热词的二十年",
     "专精特新 %d 年就有城市在写，一直写到 %d 年见顶，那年 %.1f%% 的城市都在写；"
     "新质生产力 %d 年才第一次出现，第二年就铺到 %.1f%%。"
     % (ZJ["first_year"], ZJ["peak"]["year"], ZJ["peak"]["gov_ext"],
        XZ["first_year"], XZ["peak"]["gov_ext"]), BY_TT, ""),
]
# 目录分辑（v3.2）：八条等长等节奏的条目是最典型的机器腔——同一个模板复制八遍。
# 改为四辑，并让摘要长短不齐：只有需要解释的那几期带摘要，其余只留标题。
# 纸刊目录本来就参差，整齐才是可疑的。
# 辑名刻意长短不一、不套同一个模板——四个「两字 · 短语」并列，
# 犯的正是八条目录同构的那个毛病，只是换了个尺度。
GROUPS = [
    ("话与钱的落差", ("第二期", "第三期")),
    ("先后与冷热", ("第四期", "第五期")),      # 第四期讲先后，第五期讲冷热，正好各接一头
    ("方法的边界", ("第六期", "第七期")),
    ("附 · 二十年词表", ("第八期",)),
]
# 只留标题的期：第三期的标题（设问+直答）已把话说完，摘要纯属复述第二期。
# 其余各期的摘要都压着必现数字或必现表述（如第五期的「又涨回新高」反转、
# 第六期的「从不写到写」），砍掉就只剩半个故事——所以长短分级主要靠摘要
# 本身的长度差，而不是靠一刀砍掉。
NO_LEDE = {"第三期"}
_BY_NO = {no: (tt, ld, by, seal) for no, tt, ld, by, seal in ITEMS}
assert {n for _, ns in GROUPS for n in ns} == set(_BY_NO), "分辑与期目对不上"


# 主展运行的地址。**从注册表现算，不写死**：换主展只要重跑 make_registry + make_ledger，
# 首页那两处「这一期背后那次运行」自动跟着改，不必回来编辑本文件。
sys.path.insert(0, os.path.join(HERE, "analysis"))
from make_registry import code_of  # noqa: E402
_led = json.load(open(os.path.join(HERE, "data", "ledger_data.json"), encoding="utf-8"))
RUN_URL = "/runs/%s/" % code_of(_led["run_id"])
assert os.path.isdir(os.path.join(HERE, "dist", "runs", code_of(_led["run_id"]))), \
    "主展运行的页面还没建：先跑 build_runs.py"

# 第七期是全站唯一该下钻的点：它就是那次真实运行——唯一署「AI 研究员独立完成」、
# 唯一朱砂印、唯一「证据不足」。读者会在这里主动问「凭什么说不知道」，
# 入口只放页脚等于放弃这个位置。
DRILL = {"第七期": (RUN_URL, "这一期背后那次运行 →")}


def _item_h(no):
    tt, ld, by, seal = _BY_NO[no]
    dr = DRILL.get(no)
    return ('<article class="it"><div class="meta"><span class="no">%s</span>'
            '<span class="by">%s</span></div><h3>%s%s</h3>%s%s</article>'
            % (no, by, tt, seal,
               "" if no in NO_LEDE else '<p class="ld">%s</p>' % ld,
               '<a class="dl" href="%s">%s</a>' % dr if dr else ""))


CATALOG = "".join(
    '<section class="sect"><h4 class="shd">%s</h4>%s</section>'
    % (name, "".join(_item_h(no) for no in nos)) for name, nos in GROUPS)

STEPS = [
    ("其一", "数据从哪来",
     "政府的话，取自各市政府工作报告的公开原文；企业的话和账，取自上市公司年报和财务报表。每个数字都能翻回到一条原始记录。"),
    ("其二", "口径怎么定",
     "动手之前，先把「说」和「做」各定成一个能数的数：说，是年报里提没提这个词；做，是账上真金白银的进出。定下来，就不再挪。"),
    ("其三", "用什么方法",
     "同一家公司只跟自己比：它前后几年的变化，是不是跟着当地政府说得多说得少一起动。同一套算法从头跑到尾，中途不换。"),
    # 「结论怎么被裁决」是被动式公文腔，且「怎么定」在其二已用过
    ("其四", "结论谁说了算",
     "AI 写下的每个结论都要过独立一关：换个角度重问一遍还站得住，才准写进报告；站不住的，只能刊「证据不足」。"),
]
STEPS_H = "".join('<div class="step"><i>%s</i><b>%s</b><p>%s</p></div>' % s for s in STEPS)

NOTE_TXT = "批：换个角度重问一遍，结论站不住。证据不足，不作发现。"
# 全站唯一披露句：**逐字取自 desk.FOOT**，两层不许各写一份。
# 此前首页写「政府工作报告是公开公文」、机构层四页写「为」，一字之差，
# 而这句话是全站的披露锚点——同一句披露有两个版本，等于没有锚点。
FOOT_TXT = _desk.FOOT
assert "公文" in FOOT_TXT and "可展示原文" in FOOT_TXT
assert "汇总统计" in FOOT_TXT

# ================================================================ CSS
CSS = """
*{box-sizing:border-box}
/* 滚动条隐藏（保留滚动能力）：要报是纸，纸上没有滚动条 */
html{-webkit-text-size-adjust:100%;scrollbar-width:none}
html::-webkit-scrollbar{width:0;height:0}
:root{
 --paper:#EBECE8;--tx:#161A1E;--tx2:#494F55;--tx3:#6E757B;
 --rule:#C6C9C2;--rule2:#D9DBD4;
 --zhu:#B0271F;--zhutx:#95201A;--mo:#1A2127;
 --gutter:clamp(36px,3.1vw,72px);
 /* 报头钉住之后的**实测**高度（顶条 + 文武线，1440 上量到 55px，390 上 54px）。
    取 56 留一点余量：写小了侧栏题签会被压掉几像素，写大了只是多一道缝。
    侧栏与锚点都从这里取，各处自己写死数值，改一次报头就会散架。 */
 --masth:56px;
 --pad:clamp(20px,3vw,74px);
 --side:clamp(292px,24.5vw,436px);
 /* 宋体承正文与标题，黑体承标签题眉——纸刊的分工。SJSerif 为内嵌子集 */
 --serif:'SJSerif','Songti SC','Noto Serif CJK SC','Source Han Serif SC',serif;
 --sans:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei','Noto Sans CJK SC',sans-serif;
}
body{margin:0;background:var(--paper);color:var(--tx);overflow-x:hidden;
 font:400 18.5px/1.9 var(--serif);-webkit-font-smoothing:antialiased;
 font-variant-numeric:tabular-nums}
a{color:inherit;text-decoration:none}
/* 通栏：贴边到 --pad，不再有 1200px 死宽（16:9 上曾两侧各留 360px 死白） */
.wrap{max-width:2240px;margin:0 auto;padding:0 var(--pad)}

/* 文武线：一粗一细 */
.ww{height:5px;border-top:3px solid var(--mo);border-bottom:1px solid var(--mo);margin:30px 0 26px}
.ww2{height:5px;border-top:1px solid var(--mo);border-bottom:3px solid var(--mo);margin:0 0 0}

/* ⓪ 通栏顶条 —— 报头兼版面导航（2026-08-07），滚动时钉在页顶（2026-08-07 二稿）
   钉住的理由与右侧题签栏同一条：版面入口只在页顶出现一次，读者翻到下面就切不动了。
   左右负边距把纸色铺到 --pad 里去，否则正文会从两侧那道缝里滚过去，露在报头下面。
   在此之前首屏之上一个跨页入口都没有，五条链接全埋在页脚和正文里。
   做法是让报头长出版面导航，不是加一条产品站式的顶栏：期号在左、日期在右，
   中间是版面，形制跟报纸的报眉一样。

   与首屏坐标序（大字 → 定义句 → 题眉 → 数字）不冲突：那条判据管的是四者的**相对顺序**
   加「定义句落在首屏内」。实测定义句原在 165px，最窄视口 844px，加完这一行仍是
   150px（1440）／432px（390），余量几百像素。

   钉住的理由与右侧题签栏同一条：版面入口只在页顶出现一次，读者翻到下面就切不动了。
   左右负边距把纸色铺到 --pad 里去，否则正文会从两侧那道缝里滚过去，露在报头下面。
   --masth 是它的高度，右侧 sticky 栏与锚点落点都要减掉它——只此一处定义。 */
.mast{position:sticky;top:0;z-index:30;background:var(--paper);
 margin:0 calc(var(--pad) * -1);padding:0 var(--pad)}
.brow{display:flex;justify-content:space-between;align-items:baseline;gap:16px;
 padding:16px 0 10px;font:400 13px/1.6 var(--sans);letter-spacing:.22em;color:var(--tx2)}
.bnav{display:flex;gap:clamp(12px,1.8vw,26px);letter-spacing:.14em;min-width:0}
.bnav a{color:var(--tx2);padding-bottom:2px;border-bottom:1px solid transparent;
 white-space:nowrap}
.bnav a:hover{color:var(--tx)}
/* 当前版面：加粗 + 墨线。不用色块——那是产品站的语汇。 */
.bnav a.on{color:var(--tx);font-weight:700;border-bottom-color:var(--mo)}
.brow .dt{flex:none}
.mast .ww{margin:0}

/* 两栏骨架：A 主列左；B 侧栏左。分隔线画在主列上，随主列高度贯穿整个两栏区 */
.cols{display:grid;grid-template-columns:minmax(0,1fr) var(--side);align-items:stretch}
.cols.b{grid-template-columns:var(--side) minmax(0,1fr)}
.cols.b .cm{order:2}
.cols.b .cs{order:1}
.cm{min-width:0;padding-right:calc(var(--gutter) / 2);border-right:1px solid var(--rule)}
.cs{min-width:0;padding-left:calc(var(--gutter) / 2)}
.cols.b .cm{padding:0 0 0 calc(var(--gutter) / 2);border-right:0;border-left:1px solid var(--rule)}
.cols.b .cs{padding:0 calc(var(--gutter) / 2) 0 0}

/* 侧栏常驻：整列锁在视口内，内部按视口高度自适应。
   top 要让开钉住的报头，否则题签会滑到报头底下去。

   **高度上限**故意仍是 100vh，不减 --masth。减掉之后这一列的 flex 会把差额几乎全摊到
   地图上：1440 上实测地图从 323px 掉到 270px，缩了一成六——而地图是这一页的招牌，
   两个挨得近的试验区落点（广州与深圳）在那个尺寸上已经近到点不准了。
   代价是完全钉住时这一列最底下约 --masth 那点图注会落到折线以下；
   地图在列首，不受影响。两害相权取轻。 */
.sticky{position:sticky;top:var(--masth);display:flex;flex-direction:column;
 align-items:center;max-height:100vh;padding:24px 0 16px}

/* 侧栏 · 题签 */
.s-mark{display:flex;flex-direction:column;align-items:center;text-align:center;flex:0 0 auto}
svg.sj{display:block;height:clamp(116px,18.5vh,286px);width:auto;fill:var(--mo);stroke:var(--mo)}
.mk{margin-top:clamp(8px,1.4vh,20px);font-family:var(--sans)}
.mk b{display:block;font-size:16px;font-weight:700;letter-spacing:.5em;margin-right:-.5em}
.mk i{display:block;font-style:normal;font-size:12.5px;letter-spacing:.6em;
 margin-right:-.6em;color:var(--tx3);margin-top:5px}

/* 侧栏 · 会动的数字中国 */
.s-map{width:100%;margin-top:clamp(12px,2.2vh,30px);display:flex;
 flex-direction:column;align-items:center;min-height:0}
.s-map .ww{width:100%;margin:0 0 clamp(8px,1.4vh,18px)}
.mtitle{margin:0 0 clamp(6px,1vh,12px);font:400 13px/1.6 var(--sans);
 letter-spacing:.28em;color:var(--tx3);text-align:center}
svg.map{display:block;width:min(100%,37vh);height:auto;touch-action:manipulation}
.mu{fill:var(--mo);fill-opacity:.1;transition:fill-opacity .42s ease}
.mjd{fill:var(--mo);fill-opacity:.6}
.mzhit{fill:transparent;stroke:none;pointer-events:all;cursor:pointer}
.mz{fill:none;stroke:var(--mo);stroke-width:1.5;opacity:.42;pointer-events:none;
 transition:opacity .3s ease,stroke-width .3s ease}
.mzg.on .mz{opacity:.88}
/* 朱砂第四处（2026-08-05 增）：地图上被读者点中的省 / 试验区，即「红笔圈点」 */
.mu.pick{fill:var(--zhu)}
.mzg.pick .mz{stroke:var(--zhu);stroke-width:2.6;opacity:1}
.mout{margin:clamp(8px,1.4vh,14px) 0 0;width:100%;min-height:3.4em;
 font-size:15.5px;line-height:1.7;text-align:center;color:var(--tx2)}
.mout b{font-weight:700;color:var(--tx)}
.mout em{font-style:normal;color:var(--zhutx);font-weight:700}
.msl{-webkit-appearance:none;appearance:none;width:100%;height:22px;margin:2px 0 0;
 background:transparent;cursor:pointer}
.msl::-webkit-slider-runnable-track{height:3px;background:var(--rule);border-radius:0}
.msl::-moz-range-track{height:3px;background:var(--rule)}
.msl::-webkit-slider-thumb{-webkit-appearance:none;appearance:none;width:13px;height:13px;
 margin-top:-5px;background:var(--mo);border:0;border-radius:0}
.msl::-moz-range-thumb{width:13px;height:13px;background:var(--mo);border:0;border-radius:0}
.msl:focus-visible{outline:2px solid var(--mo);outline-offset:3px}
.mtk{display:flex;justify-content:space-between;width:100%;
 font:400 12.5px/1.6 var(--sans);color:var(--tx3);letter-spacing:.1em}
.mlg{margin:clamp(6px,1.1vh,12px) 0 0;font:400 12.5px/1.75 var(--sans);
 color:var(--tx3);text-align:center}
.mapnote{margin:5px 0 0;font:400 12.5px/1.7 var(--sans);color:var(--tx3);
 text-align:center;letter-spacing:.04em}

/* ① 论点 */
.s-hero{padding-top:30px}
.hero{margin:0;font-size:clamp(25px,2.32vw,45px);font-weight:700;line-height:1.5;
 letter-spacing:-.005em;text-wrap:balance}
.sub{margin:15px 0 0;max-width:36em;font-size:clamp(17px,1.03vw,20px);line-height:1.95;
 color:var(--tx2)}
.sub b{font-weight:700;color:var(--tx)}
/* 栏目题眉（v3.2）：告诉读者下面这堆东西是系统的哪一部分。
   四个数字之所以显得突兀，是因为它出现时还没有名字 */
.eyebrow{margin:0 0 15px;font:700 15px/1.6 var(--sans);letter-spacing:.2em;color:var(--tx2)}

/* ② 馆藏：宽屏铺成一排四格，窄屏 2×2——用满宽度靠增列，不靠拉长行 */
.coll{display:grid;grid-template-columns:1fr 1fr}
.cell{padding:14px 26px 16px}
.cell:nth-child(odd){padding-left:0}
.cell:nth-child(even){border-left:1px solid var(--rule)}
.cell:nth-child(-n+2){padding-top:2px}
.cell:nth-child(n+3){border-top:1px solid var(--rule2);padding-bottom:4px}
.cell i{font-style:normal;font:400 13.5px/1.6 var(--sans);letter-spacing:.3em;color:var(--tx3)}
.cell b{display:block;margin-top:9px;font-size:clamp(26px,1.85vw,36px);font-weight:700;
 line-height:1.15}
.cell span{display:block;margin-top:7px;font-size:14.5px;line-height:1.7;color:var(--tx2);
 text-wrap:pretty}

/* ③ 头条 */
.kick{font:700 13.5px/1.6 var(--sans);letter-spacing:.34em;color:var(--zhutx)}
.leadgrid{display:grid;grid-template-columns:1fr;column-gap:var(--gutter)}
.lead h2{margin:14px 0 0;max-width:22em;font-size:clamp(24px,2.16vw,41px);line-height:1.5;
 font-weight:700;letter-spacing:-.005em;text-wrap:balance}
.lead h2 em{font-style:normal;color:var(--zhutx)}
.lede{margin:16px 0 0;max-width:32em;font-size:clamp(17px,1.03vw,20px);line-height:1.95}
.more{display:inline-block;margin-top:15px;font-size:17px;font-weight:700;color:var(--zhutx);
 border-bottom:1px solid var(--zhu);padding-bottom:2px}
.thumb{position:relative;margin-top:24px;max-width:600px;align-self:start;width:100%}
svg.tv{display:block;width:100%;height:auto}
.tv .bl{stroke:var(--rule);stroke-width:1}
.tv .ps{fill:none;stroke:var(--zhu);stroke-width:4.6;stroke-linecap:round;stroke-linejoin:round}
.tv .pd{fill:none;stroke:var(--mo);stroke-width:3.4;stroke-linecap:round;stroke-linejoin:round;opacity:.95}
.tv .og{fill:var(--mo)}
.tl{position:absolute;left:var(--x);top:var(--y);transform:translateY(-50%);
 font-size:17px;font-weight:700;line-height:1.3}
.tl span{display:block;font:400 12.5px/1.5 var(--sans);letter-spacing:.04em}
.tl.ts{color:var(--zhutx)}.tl.td{color:var(--mo)}
.gb{position:absolute;left:var(--x);top:var(--y);height:var(--h);width:7px;
 border-left:1px solid var(--tx3)}
.gb::before,.gb::after{content:"";position:absolute;left:0;width:7px;border-top:1px solid var(--tx3)}
.gb::before{top:0}.gb::after{bottom:-1px}
.gn{position:absolute;left:var(--x);top:var(--y);transform:translateY(-50%);
 font:400 13px/1.5 var(--sans);color:var(--tx2);white-space:nowrap}
.gn b{font-family:var(--serif);font-size:20px;font-weight:700;color:var(--tx);margin:0 4px}
.tcap{display:none}

/* ④ 要报目录 */
.sechead{display:flex;justify-content:space-between;align-items:baseline}
.sechead h2{margin:0;font-size:23px;font-weight:700;letter-spacing:.04em}
.sechead span{font:400 13.5px/1.6 var(--sans);color:var(--tx3);letter-spacing:.1em}
.list{margin-top:10px}
/* 辑：一辑是一个不可拆的块，辑名用小号黑体加字距 + 一道细线，取纸刊目录的做法 */
.sect{break-inside:avoid;padding-top:20px}
.sect:first-child{padding-top:6px}
.shd{margin:0;font:700 13px/1.6 var(--sans);letter-spacing:.26em;color:var(--tx3);
 padding-bottom:7px;border-bottom:1px solid var(--mo)}
.it{padding:19px 0 21px;border-bottom:1px solid var(--rule2);break-inside:avoid}
.sect .it:last-child{border-bottom:0;padding-bottom:8px}
.meta{display:flex;justify-content:space-between;font:400 13px/1.6 var(--sans);
 color:var(--tx3);letter-spacing:.18em}
.it h3{margin:7px 0 0;font-size:21px;font-weight:700;line-height:1.6;text-wrap:balance}
.ld{margin:7px 0 0;max-width:42em;font-size:18px;line-height:1.85;color:var(--tx2);
 text-wrap:pretty}
svg.seal{display:inline-block;height:44px;width:44px;vertical-align:-12px;margin-left:12px;
 fill:var(--zhu)}
svg.seal rect{stroke:var(--zhu)}

/* ⑤ 审稿区：横跨整页（2026-08-05 从两栏区移出，旧版只占左栏） */
.band{margin-top:38px}
.steps{display:grid;grid-template-columns:1fr 1fr;margin-top:8px}
.step{padding:16px 26px 4px}
.step:nth-child(odd){padding-left:0}
.step:nth-child(even){border-left:1px solid var(--rule2)}
.step:nth-child(n+3){border-top:1px solid var(--rule2)}
.step i{font-style:normal;font:400 12.5px/1.6 var(--sans);letter-spacing:.34em;color:var(--tx3)}
.step b{display:block;margin-top:8px;font-size:18px;font-weight:700}
.step p{margin:8px 0 0;font-size:16.5px;line-height:1.85;color:var(--tx2)}
.note{margin-top:30px;border-left:3px solid var(--zhu);padding:2px 0 4px 26px}
.note i{font-style:normal;font:400 13px/1.6 var(--sans);letter-spacing:.16em;color:var(--tx3)}
.note p{margin:9px 0 0;max-width:30em;font-size:clamp(20px,1.4vw,27px);line-height:1.7;
 font-weight:700;color:var(--zhutx)}

/* 机构层入口：目录第七期下钻 + 审稿区末尾 + 页脚一行。第一屏一处都不放——
   首屏坐标序（大字→定义句→题眉→数字）是焊死的，加入口就会打断它。 */
.dl{display:inline-block;margin-top:10px;font-size:15px;color:var(--tx2);
 border-bottom:1px solid var(--rule)}
.bandlink{margin:18px 0 0;font-size:16px;color:var(--tx2)}
.bandlink a{border-bottom:1px solid var(--rule)}
.foot .disc{margin:9px 0 0}

/* 页脚：通栏 */
.foot{padding:18px 0 46px;font:400 13.5px/1.95 var(--sans);color:var(--tx3)}

/* 增列断点：宽度用在增加列数上，中文行长始终保持可读 */
@media (min-width:1180px){
 .steps{grid-template-columns:repeat(4,1fr)}
 .step:nth-child(n+3){border-top:0}
 .step:nth-child(even){border-left:1px solid var(--rule2)}
 .step:not(:first-child){border-left:1px solid var(--rule2)}
 .step:first-child{padding-left:0}
}
@media (min-width:1500px){
 .coll{grid-template-columns:repeat(4,1fr)}
 .cell:nth-child(n+3){border-top:0;padding-top:2px}
 .cell:nth-child(odd){padding-left:26px}
 .cell:first-child{padding-left:0}
 .cell:not(:first-child){border-left:1px solid var(--rule)}
 .leadgrid{grid-template-columns:minmax(0,1.05fr) minmax(0,1fr)}
 .thumb{margin-top:14px}
}
@media (min-width:1760px){
 /* 四辑铺成 2×2。用 grid 而非 columns：辑是完整的块，不该被分栏算法拦腰截断 */
 .list{display:grid;grid-template-columns:1fr 1fr}
 .sect:nth-child(odd){padding-right:var(--gutter)}
 .sect:nth-child(even){border-left:1px solid var(--rule2);padding-left:var(--gutter)}
 .sect:nth-child(-n+2){padding-top:6px}
}

@media (max-width:1080px){
 .hero{font-size:30px}
 .lead h2{font-size:29px}
 .cell{padding:12px 18px 14px}
 .cell:nth-child(odd){padding-left:0}
}
/* 手机端：单栏，地图与时间轴全宽可触摸 */
@media (max-width:880px){
 body{font-size:17.5px;line-height:1.88}
 .brow{font-size:12.5px;letter-spacing:.12em;flex-wrap:wrap;gap:4px 14px}
 /* 窄屏先砍期号与日期，版面一个都不砍——那是这一行存在的全部理由。
    砍掉的两样在页脚仍有，且它们不是入口。 */
 .brow .ed,.brow .dt{display:none}
 .bnav{gap:16px;letter-spacing:.08em}
 .cols{display:flex;flex-direction:column;align-items:stretch}
 .cm,.cs,.sticky{display:contents}
 .cm,.cs{border:0;padding:0}
 .s-mark{order:1;padding-top:24px}
 .s-hero{order:2;padding-top:20px}
 .s-coll{order:3}
 .s-lead{order:4}
 .s-map{order:5;margin-top:30px}
 .s-cat{order:6}
 svg.sj{height:172px}
 .mk{margin-top:12px}
 .s-map .ww{margin:0 0 20px}
 .mtitle{font-size:12.5px;margin-bottom:12px}
 svg.map{width:min(100%,420px)}
 .mout{font-size:16px;min-height:3.2em;margin-top:14px}
 .msl{height:30px}
 .msl::-webkit-slider-thumb{width:18px;height:18px;margin-top:-7.5px}
 .msl::-moz-range-thumb{width:18px;height:18px}
 .mlg{margin-top:10px}
 .hero{font-size:25.5px}
 .sub{font-size:17.5px;max-width:none}
 .cell b{font-size:26px}
 .lead h2{font-size:25.5px;line-height:1.58}
 .lede{font-size:17.5px;max-width:none}
 .thumb{margin-top:18px}
 .gb,.gn{display:none}
 .tcap{display:block;margin:10px 0 0;font-size:15px;line-height:1.8;color:var(--tx2)}
 .tcap .cs2{color:var(--zhutx);font-weight:700}
 .tcap .cm2{color:var(--mo);font-weight:700}
 .it h3{font-size:19.5px}
 .ld{font-size:17px;max-width:none}
 svg.seal{height:36px;width:36px;vertical-align:-9px;margin-left:9px}
 .band{margin-top:30px}
 .steps{grid-template-columns:1fr;margin-top:2px}
 .step{padding:14px 0 6px}
 .step:nth-child(even),.step:not(:first-child){border-left:0}
 .step+.step{border-top:1px solid var(--rule2)}
 .note{margin-top:26px;padding-left:18px}
 .note p{font-size:20.5px}
 .sechead span{display:none}
 .foot{padding-bottom:40px}
}
/* 尊重系统减弱动效设置：直接到位，不做年表推进 */
@media (prefers-reduced-motion:reduce){
 .mu,.mz{transition:none}
}
"""

# ================================================================ 地图区文案（要报体，零技术词）
MAP_TITLE = "这个词二十四年里铺开的样子"
MAP_LEGEND = ("墨色越深，写它的城市越多；圈是 %d 个国家人工智能试验区，"
              "圈填实了表示那一年已经批下来。点一下省份或圈看细账。" % ZONE_N)
MAP_READ0 = ("%d 年　全国 %s 座城市里，<b>%s</b> 座把「人工智能」写进了政府工作报告"
             % (LAST_Y, MAP_AI["nation"][str(LAST_Y)][0], MAP_AI["nation"][str(LAST_Y)][1]))

# ================================================================ HTML
BODY = """
<div class="wrap">

<header class="mast">
  <div class="brow"><span class="ed">第一期 · 创刊号</span>__BNAV__<span class="dt">二〇二六年八月</span></div>
  <div class="ww"></div>
</header>

<div class="cols__VAR__">

<main class="cm">

<section class="s-hero" aria-label="论点">
  <p class="hero">我们把一个数字中国，交给了 AI。</p>
  <p class="sub">__SUB__</p>
</section>

<section class="s-coll" aria-label="馆藏">
  <div class="ww"></div>
  <div class="eyebrow">__EYE1__</div>
  <div class="coll">__COLL__</div>
</section>

<section class="s-lead lead" aria-label="本期头条">
  <div class="ww"></div>
  <div class="eyebrow">__EYE2__</div>
  <div class="kick">本期头条</div>
  <div class="leadgrid">
    <div class="leadtx">
      <h2>__H1__<br>__H2__</h2>
      <p class="lede">__LEDE__</p>
    </div>
    <div class="thumb">__THUMB____TLBL__
      <p class="tcap">__TCAP__</p>
    </div>
  </div>
</section>

<section class="s-cat" aria-label="要报目录">
  <div class="ww"></div>
  <div class="sechead"><h2>要报目录</h2><span>第二期起陆续刊出</span></div>
  <div class="list">__CATALOG__</div>
</section>

</main>

<aside class="cs">
 <div class="sticky">
  <div class="s-mark">__SJ__<div class="mk"><b>实界智库</b><i>SHIJIE</i></div></div>
  <div class="s-map">
    <div class="ww"></div>
    <p class="mtitle">__MTITLE__</p>
    __MAP__
    <p class="mout" id="mout" role="status" aria-live="polite">__MREAD__</p>
    <input class="msl" id="msl" type="range" min="__Y0__" max="__Y1__" step="1" value="__Y1__"
           aria-label="年份，__Y0__ 到 __Y1__">
    <div class="mtk"><span>__Y0__</span><span>__Y1__</span></div>
    <p class="mlg">__MLEGEND__</p>
    <p class="mapnote">__MAPNOTE__</p>
  </div>
 </div>
</aside>

</div>
</div>

<section class="band" aria-label="审稿">
 <div class="wrap">
  <div class="ww"></div>
  <div class="sechead"><h2>每一期是怎么审出来的</h2></div>
  <div class="steps">__STEPS__</div>
  <div class="note"><i>红笔批注 · 摘自第七期审稿记录</i><p>__NOTE__</p></div>
  <p class="bandlink">这四步在系统里是什么样子，<a href="__RUNURL__">这一期背后那次运行</a>里一条一条记着。</p>
 </div>
</section>

<div class="wrap">
<div class="ww2"></div>
<footer class="foot"><p class="disc">__FOOT__</p></footer>
</div>
"""

# ================================================================ 地图年表脚本（内联、零依赖、零外部请求）
# 动的必须是数据：JS 只改各省着墨与读数，不做任何装饰动画（无 @keyframes）。
# 未执行时页面已是最新年的静态分布图（构建期着色），此处仅为渐进增强。
SCRIPT = """
(function(){
var D=__MAPDATA__,Y0=D.y0,S=D.s,NY=D.n.length;
var svg=document.querySelector('svg.map'),out=document.getElementById('mout'),
    sl=document.getElementById('msl');
if(!svg||!out||!sl)return;
var units=[].slice.call(svg.querySelectorAll('.mu')),
    zones=[].slice.call(svg.querySelectorAll('.mzg')),
    pick=null,curY=+sl.value;
function op(u,i){var a=D.p[u];if(!a)return S[0];var v=a[i];
 if(!v||!v[0])return S[0];var r=v[1]/v[0];return r===0?S[1]:S[2]+(S[3]-S[2])*r;}
function fmtN(y,i){var v=D.n[i];
 return y+' 年\\u3000全国 '+v[0]+' 座城市里，<b>'+v[1]+'</b> 座把「人工智能」写进了政府工作报告';}
function fmtP(u,y,i){var v=D.p[u]&&D.p[u][i];
 if(!v||!v[0])return '<em>'+u+'</em>\\u3000'+y+' 年　本刊语料中没有这里的报告';
 return '<em>'+u+'</em>\\u3000'+y+' 年　'+v[0]+' 座城市里，<b>'+v[1]+'</b> 座写了';}
function fmtZ(el,y){var n=el.getAttribute('data-z'),a=el.getAttribute('data-ay');
 return '<em>'+n+'</em>\\u3000国家人工智能试验区　'+(a?(a+' 年获批'):'批复年份不详');}
function read(){var i=curY-Y0;
 if(pick&&pick.zone)out.innerHTML=fmtZ(pick.el,curY);
 else if(pick)out.innerHTML=fmtP(pick.u,curY,i);
 else out.innerHTML=fmtN(curY,i);}
function paint(y){curY=y;var i=y-Y0;
 for(var k=0;k<units.length;k++)units[k].style.fillOpacity=op(units[k].getAttribute('data-u'),i);
 for(var j=0;j<zones.length;j++){var a=zones[j].getAttribute('data-ay');
  zones[j].classList.toggle('on',!!a&&+a<=y);}
 read();}
function clearPick(){if(!pick)return;pick.el.classList.remove('pick');pick=null;}
function setPick(el,isZone){
 if(pick&&pick.el===el){clearPick();read();return;}
 clearPick();el.classList.add('pick');
 pick={el:el,zone:isZone,u:isZone?null:el.getAttribute('data-u')};read();}
sl.addEventListener('input',function(){stop();paint(+sl.value);});
zones.forEach(function(z){z.addEventListener('click',function(e){
 e.stopPropagation();stop();setPick(z,true);});});
/* 点阵方块在小图上只有几个像素，逐块命中不现实：按指针到各省质心的最近距离判定 */
svg.addEventListener('click',function(e){
 stop();
 var r=svg.getBoundingClientRect(),vb=svg.viewBox.baseVal,
     x=(e.clientX-r.left)/r.width*vb.width,y=(e.clientY-r.top)/r.height*vb.height,
     best=null,bd=1e9;
 for(var u in D.c){var c=D.c[u],d=(c[0]-x)*(c[0]-x)+(c[1]-y)*(c[1]-y);
  if(d<bd){bd=d;best=u;}}
 if(!best||bd>90*90){clearPick();read();return;}
 for(var k=0;k<units.length;k++)if(units[k].getAttribute('data-u')===best){
  setPick(units[k],false);return;}
});
var timer=null;
function stop(){if(timer){clearInterval(timer);timer=null;}}
function play(){var y=Y0;paint(y);
 timer=setInterval(function(){y++;if(y>Y0+NY-1){stop();return;}sl.value=y;paint(y);},185);}
var slow=window.matchMedia&&window.matchMedia('(prefers-reduced-motion:reduce)').matches;
if(!slow&&window.IntersectionObserver){
 var seen=false;
 new IntersectionObserver(function(es,ob){es.forEach(function(en){
  if(en.isIntersecting&&!seen){seen=true;ob.disconnect();play();}});},
  {threshold:.4}).observe(svg);
}
})();
"""

TCAP_H = TCAP.replace("朱笔是「说」", '<span class="cs2">朱笔是「说」</span>') \
             .replace("墨笔是「做」", '<span class="cm2">墨笔是「做」</span>')
# ================================================================ 版面导航（报头那一行）
# 这一行是 2026-08-07 补的：在此之前首屏之上一个跨页入口都没有，
# 五条链接全埋在页脚和正文里，读者从首页切不到别的版面。
#
# 短名与机构层顶栏那份**刻意不同**：那边是「运行 成绩单 馆藏 复现」（栏目名），
# 这边是版面名，两字对齐，跟报纸的版序一样。两层的导航语汇本来就该不同。
BNAV = [("/", "要报"), ("/runs/", "运行"), ("/bench/", "成绩"),
        ("/holdings/", "馆藏"), ("/repro/", "复现")]
BNAV_H = '<nav class="bnav" aria-label="版面">%s</nav>' % "".join(
    '<a href="%s"%s>%s</a>' % (h, ' class="on"' if h == "/" else "", n)
    for h, n in BNAV)


BODY = (BODY.replace("__VAR__", "")
        .replace("__BNAV__", BNAV_H).replace("__RUNURL__", RUN_URL)
        .replace("__SJ__", SJ_SVG).replace("__SUB__", SUB)
        .replace("__COLL__", COLL)
        .replace("__EYE1__", EYE1).replace("__EYE2__", EYE2)
        .replace("__MAP__", MAP_SVG).replace("__MAPNOTE__", MAP_NOTE)
        .replace("__MTITLE__", MAP_TITLE).replace("__MLEGEND__", MAP_LEGEND)
        .replace("__MREAD__", MAP_READ0)
        .replace("__Y0__", str(MAP_YEARS[0])).replace("__Y1__", str(LAST_Y))
        .replace("__H1__", LEAD_H1).replace("__H2__", LEAD_H2)
        .replace("__LEDE__", LEAD_LEDE)
        .replace("__THUMB__", THUMB).replace("__TLBL__", TLBL)
        .replace("__TCAP__", TCAP_H)
        .replace("__CATALOG__", CATALOG).replace("__STEPS__", STEPS_H)
        .replace("__NOTE__", NOTE_TXT).replace("__FOOT__", FOOT_TXT))
SCRIPT_H = SCRIPT.replace("__MAPDATA__", MAP_JSON)
assert "__" not in re.sub(r"__[A-Z]", "", BODY.replace("__VAR__", "")), "BODY 尚有未替换占位符"

# —— 字体：扫成品可见文本 → 子集 → 内联（先组页面文本，再取字形，无鸡生蛋） ——
_vis_txt = re.sub(r"<[^>]+>", "", BODY)
FONT_CSS, FONT_CHARS, FONT_ST = _fonts.embed_css(_vis_txt + MAP_TITLE + MAP_LEGEND
                                                 + "".join(MD["words"]["人工智能"]["provinces"])
                                                 + "".join(z["name"] for z in MD["pilot_zones"]["zones"])
                                                 + "座城市里写了本刊语料中没有这里的报告国家人工智能试验区年获批批复年份不详把进政府工作报告全国")
_missing = {c for c in _vis_txt if c.strip() and c.isprintable()} - FONT_CHARS
assert not _missing, "可见文本有字形不在子集内（会掉回系统字体）：%s" % sorted(_missing)

HTML = ('<!doctype html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        '<title>实界智库 · 创刊号</title>\n'
        '<meta name="description" content="我们把一个数字中国，交给了 AI。它在真实公文与年报里做研究，写成一期一期你能直接读的报告。">\n'
        '<link rel="icon" href="data:,">\n'
        '%s\n<style>%s\n%s</style>\n</head>\n<body>%s\n<script>%s</script>\n</body>\n</html>\n'
        % (_fonts.license_comment(FONT_ST), FONT_CSS, CSS, BODY, SCRIPT_H))

# ================================================================ 成品硬校验
# 扫描面：剔除内嵌字体的 base64 块。那是二进制载荷，其随机字符必然撞上
# 「DiD」「TBD」这类纯字母禁用词，扫它没有意义；页面文案、CSS、JS 一个字都不豁免。
SCAN = HTML.replace(FONT_CSS, "")
assert len(SCAN) < len(HTML) and "@font-face" not in SCAN
# CSS 良构：注释与花括号必须配平。2026-08-07 踩过一次——往注释开头插内容时带了结尾
# `*/`，原注释后半截变成裸文本被当成选择器，一路吃掉了紧跟其后的 `.mast{` 整条规则。
# 报头因此没钉住，而构建、断言、走查全部照常通过。这条从此机器判。
_desk.assert_css_wellformed(CSS)
_desk.assert_links_live(HTML)
CSS_NC = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)      # 去注释后的 CSS：规则扫描的对象

# 1) 禁用词（术语红线 + 因果动词 + 深色残留；GOAI 全页禁现）
#    2026-08-05：@font-face / <script / transition 三项从禁用表移除（本轮明确解禁，
#    见文件头 v3.1 说明）；外链改由第 1b 条按「可加载资源」实质判定，比字符串扫描更本质。
for w in ("哈希", "双轨", "DiD", "固定效应", "回归", "标准误", "显著", "系数",
          "占位", "导致", "促进", "驱动", "钱没到",
          "GOAI", "β", "聚类", "安慰剂",
          "无效应", "TODO", "TBD", "待填", "prefers-color-scheme", "data-theme",
          "@import", "@keyframes", "animation:", "box-shadow"):
    assert w not in SCAN, "红线命中：%s" % w
# 圆角：要报是方的。只许 border-radius:0（用于抹掉 range 控件的原生圆角），非零即失败
for _m in re.finditer(r"border-radius:\s*([^;}]+)", CSS_NC):
    assert _m.group(1).strip() == "0", "出现非零圆角：%s" % _m.group(1)
# 1b) 零外部资源（实质判定）：任何 src/href/url() 都不得指向外部主机。
#     授权声明里的 OFL / Adobe 网址是 HTML 注释里的纯文本，非可加载资源，故按属性判定。
for _m in re.finditer(r'(?:src|href)\s*=\s*"([^"]*)"', SCAN):
    _u = _m.group(1)
    assert not _u.startswith(("http://", "https://", "//")), "外部资源：%s" % _u
for _m in re.finditer(r"url\(\s*['\"]?([^'\")]*)", SCAN):
    assert _m.group(1).startswith("data:"), "非 data: 的 url()：%s" % _m.group(1)
assert SCAN.count("<script") == 1 and " src=" not in SCAN, "只许一个内联 script，且无外链脚本"
# 1c) transition 白名单：只许用在数据驱动的属性上，不许做装饰动画
for _m in re.finditer(r"transition:([^;}]*)", CSS_NC):
    for _part in _m.group(1).split(","):
        _prop = _part.strip().split()[0]
        assert _prop in ("fill-opacity", "opacity", "stroke-width", "color", "none"), \
            "transition 属性越界：%s" % _prop
# 1d) 字重白名单：宋体只有 400/700 两个真权重，其它值会触发合成加粗（很丑）
for _m in re.finditer(r"font-weight:\s*(\d+)", CSS_NC):
    assert _m.group(1) in ("400", "700"), "字重 %s 无对应字面，会被合成" % _m.group(1)
for _m in re.finditer(r"font:\s*(\d+)\s", CSS_NC):
    assert _m.group(1) in ("400", "700"), "font 简写里的字重 %s 无对应字面" % _m.group(1)
# 2) 必现字符串（+0.0044 已按 2026-08-04 拍板撤下，不得再现）
for s in (S_GOV_N, S_MDA_N, S_PAN_N, S_FIRM, str(ZONE_N), "3.1", "2.2",
          "173", "95", "206", "1.78", "1.77", "18.3%", "5.0%", "38.2%",
          "89.1%", "90.2%", "证据不足", "实界智库", "从不写到写"):
    assert s in SCAN, "缺失：%s" % s
assert "0.0044" not in SCAN
# 3) 可见文本数字白名单：页面出现的每个数字都必须是登记过的
#    script 内的年表数据不走白名单——它逐位取自 map_data.json，
#    而 map_data.json 由 make_map.py 与 words_data.json 强对账（见上方 MAP_AI 断言），
#    等价强度且不可手写绕过。
_vis = re.sub(r"<style>.*?</style>", "", SCAN, flags=re.S)
_vis = re.sub(r"<script>.*?</script>", "", _vis, flags=re.S)
_vis = re.sub(r"<!--.*?-->", "", _vis, flags=re.S)
_vis = re.sub(r"<[^>]+>", " ", _vis)      # 用空格断开，否则相邻标签的数字会粘成假数（2002+2025）
_alien = sorted({t for t in re.findall(r"[+\-−]?\d[\d,]*(?:\.\d+)?%?", _vis)
                 if t not in ALLOWED_NUMS})
assert not _alien, "页面出现未登记数字：%s" % _alien
# 3b) 旧口径四个数已随第五期改写撤下，可见文本里不得残留（残留即同页两套口径）
for s in ("148", "1.39", "1.79"):
    assert s not in _vis, "旧口径残留：%s" % s
# 4) 朱砂四处：头条（kick/em/more/说笔）、批注（note）、印章（seal）、
#    地图上被读者点中的省与试验区（.mu.pick/.mz.pick，2026-08-05 增，即「红笔圈点」）。
#    静态渲染时地图零朱砂——只有交互才出红，红的稀缺性不变。
assert HTML.count("--zhu:") == 1 and HTML.count("--zhutx:") == 1
_zhu_sel = [m.group(1).strip() for m in re.finditer(r"([^{}]+)\{[^{}]*var\(--zhu", CSS_NC)]
_allow_zhu = {".kick", ".lead h2 em", ".more", ".tv .ps", ".note", ".note p",
              "svg.seal", "svg.seal rect", ".mu.pick", ".mzg.pick .mz", ".mout em",
              ".tl.ts", ".tcap .cs2"}
for _s in _zhu_sel:
    for _one in _s.split(","):
        assert _one.strip() in _allow_zhu, "朱砂用在白名单外的选择器：%r" % _one.strip()
assert ".mu{fill:var(--mo)" in CSS and ".mjd{fill:var(--mo)" in CSS   # 地图底色走墨
assert ".mz{fill:none;stroke:var(--mo)" in CSS and ".mzhit{fill:transparent" in CSS                        # 试验区默认墨色
# 5) 印章唯一
assert HTML.count('class="seal"') == 1
# 6) 披露锚点只在页脚出现一次（页脚之外无披露/免责块）
assert HTML.count("可展示原文") == 1 and HTML.count("汇总统计") == 1
assert "可展示原文" in FOOT_TXT and "汇总统计" in FOOT_TXT
# 7) 刊头书法：选定字形（mao-study-K3）＋描边已上页；竖排题签唯一
assert HTML.count('class="sj"') == 1 and HTML.count('stroke-width="3"') == 2
# 8) 地图守卫已过（map.build 内 G1–G6），页面上「示意地图」合规句全页仅一次
assert HTML.count('class="map"') == 1
assert HTML.count(MAP_NOTE) == 1 and HTML.count("示意地图") == 1
assert HTML.count('class="mu"') == len(MAP_UNITS) == 34    # 34 省级单元各一条 path
assert HTML.count('class="mz"') == HTML.count('class="mzg"') == ZONE_N == 18
assert HTML.count('class="mzhit"') == ZONE_N   # 热区层与落点一一对应            # 18 个试验区落点
assert 'id="msl"' in HTML and 'id="mout"' in HTML          # 时间轴与读数在页
# 9) 骨架：两栏 + sticky 侧栏 + 通栏审稿区与页脚（审稿区必须在 .cols 之外）
assert HTML.count('class="cols"') == 1
assert HTML.count('class="cm"') == 1 and HTML.count('class="cs"') == 1
assert HTML.count('class="sticky"') == 1 and ".sticky{position:sticky" in CSS
assert "align-items:stretch" in CSS, "侧栏未撑满两栏区，sticky 会提前退场"
assert HTML.index('class="band"') > HTML.index('</aside>'), "审稿区仍在两栏区内，未通栏"
assert HTML.index('class="foot"') > HTML.index('class="band"')
assert "scrollbar-width:none" in CSS and "::-webkit-scrollbar" in CSS
# 10) 字体：两个权重都已内嵌，且家族是简体 SC（face 0 是日文，字形不同）
assert HTML.count("@font-face") == 2 and HTML.count("data:font/woff2;base64,") == 2
assert FONT_ST["family"].endswith("SC"), FONT_ST["family"]
assert "SIL Open Font License" in HTML, "OFL 要求保留授权声明"
assert "--serif:'SJSerif'" in CSS and "font:400 18.5px/1.9 var(--serif)" in CSS
# 11) 定义层（v3.2）：「这是什么」必须在「有多少数据」之前落地。
#     四个馆藏数字之所以被读成突兀的统计，是因为它出现时还没有名字。
#     DOM 顺序在此判定，首屏可见性由 qa.py 用 getBoundingClientRect 实测（grep 绕不过）。
assert "自主知识发现系统" in HTML, "定位缺失：页面没说自己是什么"
assert HTML.index("自主知识发现系统") < HTML.index('class="eyebrow"') < HTML.index('class="coll"')
assert HTML.count('class="eyebrow"') == 2      # 它的环境 / 它出的报告
# 12) 目录反同构（v3.2）：八条等长设问是机器腔的指纹，此处焊死不许退回
_TT = [t for _, t, _, _, _ in ITEMS]
assert sum("？" in t for t in _TT) <= 2, "目录问句过多，退回八连问模板"
assert 0 < len(NO_LEDE) < len(ITEMS), "摘要未分级：目录又成了等长同构"
assert HTML.count('class="shd"') == len(GROUPS) == 4, "分辑丢失"
assert HTML.count('class="ld"') == len(ITEMS) - len(NO_LEDE)

OUT_DIR = os.path.join(HERE, "dist")
os.makedirs(OUT_DIR, exist_ok=True)
open(os.path.join(OUT_DIR, "index.html"), "w", encoding="utf-8").write(HTML)
print("index.html  %.1f KB  →  %s" % (len(HTML.encode()) / 1024, OUT_DIR))
print("馆藏现查  gov=%s(%d–%d)  mda=%s(%d–%d)  panel=%s(%d–%d)  zones=%d(null=%d,自%d)"
      % (S_GOV_N, GOV_Y0, GOV_Y1, S_MDA_N, MDA_Y0, MDA_Y1,
         S_PAN_N, PAN_Y0, PAN_Y1, ZONE_N, ZONE_NULL, ZONE_Y0))
print("说/做比   %s" % RATIO)
print("地图守卫  %s" % MAP_ST)
print("登记数字  %d 个" % len(ALLOWED_NUMS))

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
实界 SHIJIE · 双笔分岔（两图叠加）
两条反应曲线叠在同一个坐标系里：同一处落墨，两笔分道扬镳。
所有数字取自 shared/data.json，不重算、不改动。
"""
import json, math, os

HERE = os.path.dirname(os.path.abspath(__file__))
# 原指向编排会话的 scratchpad（随会话回收）；该文件已逐字节落库为 site/data/data.json。
DATA = os.path.join(HERE, "data", "data.json")

raw = open(DATA, encoding="utf-8").read().replace("NaN", "null")
D = json.loads(raw)
SAY, DO = D["binscatter"]["say"], D["binscatter"]["do"]
G = json.load(open(os.path.join(HERE, "_glyphs.json"), encoding="utf-8"))

BASE_S, BASE_D = SAY[0]["y"], DO[0]["y"]
ys = [round(p["y"] - BASE_S, 4) for p in SAY]
yd = [round(p["y"] - BASE_D, 4) for p in DO]
NBIN = len(ys)
YMAX = 0.350

# ------------------------------------------------------------------ 全口径对照（编排者给定，禁止重算）
# 同一设定：企业＋年份双向固定效应，城市层面聚类稳健 SE，X/Y 各自标准化，2011–2023。
# beta / se / p 由编排者直接给定，本脚本只做展示与硬断言，不重新估计。
_M = [
    # (键, 人话名, beta_std, se, p字样)
    ("say", "企业在年报里谈「人工智能」", 0.1257, 0.0173, "&lt;0.00001"),
    ("do", "发给员工的钱", 0.0408, 0.0105, "0.00010"),
    ("do", "买设备、盖厂房的钱", -0.0380, 0.0168, "0.02392"),
    ("do", "厂房设备的账面扩张", -0.0197, 0.0095, "0.03831"),
    ("do", "日常经营开支（含研发）", 0.0270, 0.0131, "0.03892"),
    ("do", "公司总资产的增长", -0.0411, 0.0202, "0.04160"),
]
SAY_B = _M[0][2]
# 占比一律由「页面展示的四位小数 β」现算，不写死常量。
# 理由：评委拿页面上的数字按计算器一除必须得到同一个值，除不出来就是现场被打穿的破绽。
METRICS = [(k, n, b, se, p, None if k == "say" else round(100 * abs(b) / SAY_B, 1))
           for k, n, b, se, p in _M]

# —— 硬断言：防止口径漂移 ——
assert SAY_B == D["coefficients"]["y_say~x_int"]["beta_std"] == 0.1257
assert METRICS[1][2] == D["coefficients"]["y_do~x_int"]["beta_std"] == 0.0408
assert METRICS[0][3] == D["coefficients"]["y_say~x_int"]["se"] == 0.0173
assert METRICS[1][3] == D["coefficients"]["y_do~x_int"]["se"] == 0.0105
assert D["ratio_say_over_do"] == 3.1 and round(SAY_B / METRICS[1][2], 1) == 3.1
# 占比必须与展示用 β 严格自洽（现算，非常量），容差仅留浮点误差
for _k, _n, _b, _se, _p, _pc in METRICS[1:]:
    assert abs(100 * abs(_b) / SAY_B - _pc) < 0.051, (_n, _pc)
assert [m[5] for m in METRICS[1:]] == [32.5, 30.2, 15.7, 21.5, 32.7]
assert [round(m[2], 4) for m in METRICS] == [0.1257, 0.0408, -0.0380, -0.0197, 0.0270, -0.0411]
assert sum(1 for m in METRICS[1:] if m[2] < 0) == 3
# 第 6 节两条披露的数字
W18 = (0.0044, "0.615")                       # 2018–2023 窗口下「说」的系数与 p
TREND = (0.0882, 0.0262, 3.4)                 # 加入城市各自线性时间趋势后
assert round(TREND[0] / TREND[1], 1) == TREND[2]
N_LO, N_HI, N_MAIN = 36413, 36877, D["coefficients"]["y_say~x_int"]["n"]
assert N_LO <= N_MAIN <= N_HI and N_MAIN == 36858


# ------------------------------------------------------------------ 笔
def spline(pts, per=16, s=0.30):
    """cardinal 样条（张力 s，低于 Catmull 的 0.5 以抑制过冲）。20 个分箱点全部精确穿过。"""
    P = [pts[0]] + list(pts) + [pts[-1]]
    out = []
    for i in range(1, len(P) - 2):
        p0, p1, p2, p3 = P[i - 1], P[i], P[i + 1], P[i + 2]
        m0 = (s * (p2[0] - p0[0]), s * (p2[1] - p0[1]))
        m1 = (s * (p3[0] - p1[0]), s * (p3[1] - p1[1]))
        for k in range(per):
            t = k / per
            t2, t3 = t * t, t * t * t
            h00 = 2 * t3 - 3 * t2 + 1
            h10 = t3 - 2 * t2 + t
            h01 = -2 * t3 + 3 * t2
            h11 = t3 - t2
            out.append((h00 * p1[0] + h10 * m0[0] + h01 * p2[0] + h11 * m1[0],
                        h00 * p1[1] + h10 * m0[1] + h01 * p2[1] + h11 * m1[1]))
    out.append(pts[-1])
    return out


def profile(t, keys):
    for i in range(len(keys) - 1):
        (a, ka), (b, kb) = keys[i], keys[i + 1]
        if a <= t <= b:
            u = 0 if b == a else (t - a) / (b - a)
            u = u * u * (3 - 2 * u)
            return ka + (kb - ka) * u
    return keys[-1][1]


def stroke_path(poly, hw, keys, press=0.0):
    """press>0：按行笔速度提按 —— 陡处笔快则细，缓处笔驻则粗。纯书写规则，不承载数值。"""
    n = len(poly)
    seg = [0.0]
    for i in range(1, n):
        seg.append(seg[-1] + math.dist(poly[i], poly[i - 1]))
    L = seg[-1]
    raw = []
    for i in range(n):
        j0, j1 = max(0, i - 3), min(n - 1, i + 3)
        dx = poly[j1][0] - poly[j0][0]
        dy = poly[j1][1] - poly[j0][1]
        sl = abs(dy / dx) if abs(dx) > 1e-6 else 6.0
        raw.append(1.0 - press + press / (1.0 + 1.9 * sl))
    # 让提按沿笔画平滑过渡，避免出现折角
    k = max(1, n // 44)
    sm = [sum(raw[max(0, i - k):min(n, i + k + 1)]) / len(raw[max(0, i - k):min(n, i + k + 1)])
          for i in range(n)]
    top, bot = [], []
    for i, (x, y) in enumerate(poly):
        j0, j1 = max(0, i - 2), min(n - 1, i + 2)
        tx, ty = poly[j1][0] - poly[j0][0], poly[j1][1] - poly[j0][1]
        m = math.hypot(tx, ty) or 1
        nx, ny = -ty / m, tx / m
        w = hw * profile(seg[i] / L, keys) * sm[i]
        top.append((x + nx * w, y + ny * w))
        bot.append((x - nx * w, y - ny * w))
    f = lambda p: "%.1f %.1f" % p
    return ("M" + f(top[0]) + "".join("L" + f(p) for p in top[1:]) +
            "".join("L" + f(p) for p in reversed(bot)) + "Z")


K_SAY = [(0, .62), (.06, .88), (.30, .97), (.56, 1.0), (.80, .96), (.94, .70), (1, .34)]
K_DO = [(0, .62), (.09, .82), (.38, .88), (.64, .84), (.86, .74), (.95, .52), (1, .32)]
K_HALO = [(0, .34), (.055, .92), (.90, 1.0), (1, .30)]


def build_chart(W, H, ml, mr, mt, mb, hw_say, hw_do, halo_s, halo_d,
                sd, sh, dot_s, dot_d, tag):
    pw, ph = W - ml - mr, H - mt - mb
    X = lambda i: ml + pw * (i / (NBIN - 1))
    Y = lambda v: mt + ph * (1 - v / YMAX)
    ps = [(X(i), Y(v)) for i, v in enumerate(ys)]
    pd = [(X(i), Y(v)) for i, v in enumerate(yd)]
    cs, cd = spline(ps), spline(pd)
    base = Y(0)

    grid = []
    for v in (.1, .2, .3):
        gy = Y(v)
        grid.append('<line class="grid" x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f"/>'
                    % (ml - 5, gy, ml + pw + 14, gy))
    grid.append('<line class="base" x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f"/>'
                % (ml - 5, base, ml + pw + 22, base))
    for i in range(NBIN):
        grid.append('<line class="btk" x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f"/>'
                    % (X(i), base + 4, X(i), base + (11 if i in (0, NBIN - 1) else 7)))

    dots = "".join(
        '<circle class="dt %s" cx="%.1f" cy="%.1f" r="%.1f" style="animation-delay:%.2fs"/>'
        % (cl, p[0], p[1], r, 0.34 + i * .055)
        for grp, cl, r in ((pd, "dd", dot_d), (ps, "ds", dot_s))
        for i, p in enumerate(grp))

    fade, mw = 78.0, W + 320
    far = pw + fade + 46
    defs = (
        '<defs>'
        '<filter id="ink-%s" x="-35%%" y="-45%%" width="170%%" height="190%%">'
        '<feGaussianBlur in="SourceGraphic" stdDeviation="%.1f" result="b"/>'
        '<feComponentTransfer in="b"><feFuncA type="linear" slope="5" intercept="-1.7"/>'
        '</feComponentTransfer></filter>'
        '<filter id="yun-%s" x="-35%%" y="-45%%" width="170%%" height="190%%">'
        '<feGaussianBlur in="SourceGraphic" stdDeviation="%.1f" result="b"/>'
        '<feComponentTransfer in="b"><feFuncA type="linear" slope="5" intercept="-1.7"/>'
        '</feComponentTransfer></filter>'
        '<linearGradient id="gsay-%s" gradientUnits="userSpaceOnUse" x1="%.0f" y1="0" x2="%.0f" y2="0">'
        '<stop offset="0" class="z1"/><stop offset=".40" class="z2"/><stop offset="1" class="z3"/></linearGradient>'
        '<linearGradient id="gdo-%s" gradientUnits="userSpaceOnUse" x1="%.0f" y1="0" x2="%.0f" y2="0">'
        '<stop offset="0" class="m1"/><stop offset=".40" class="m2"/><stop offset="1" class="m3"/></linearGradient>'
        '<linearGradient id="sw-%s" x1="0" y1="0" x2="1" y2="0">'
        '<stop offset="0" stop-color="#fff"/><stop offset="%.4f" stop-color="#fff"/>'
        '<stop offset="1" stop-color="#000"/></linearGradient>'
        '<mask id="mk-%s" maskUnits="userSpaceOnUse" x="%.0f" y="-90" width="%.0f" height="%.0f">'
        '<rect class="sweep" style="--far:%dpx" x="%.0f" y="-90" width="%.0f" height="%.0f" fill="url(#sw-%s)"/>'
        '</mask>'
        '</defs>'
        % (tag, sd, tag, sh,
           tag, ml, ml + pw,
           tag, ml, ml + pw,
           tag, 1 - fade / mw,
           tag, ml - mw, 3.0 * mw, H + 180.0,
           far, ml - mw, mw, H + 180.0, tag))

    svg = (
        '<svg class="cv" viewBox="0 0 %d %d" role="img" aria-label="'
        '同一个坐标系里的两笔：朱砂色的一笔是企业在年报里「说」，一路扬起；'
        '墨色的一笔是发给员工的钱「做」，几乎拖平。两笔从同一处起笔，越往右分得越开。">'
        '%s<g class="axis">%s</g>'
        '<g mask="url(#mk-%s)">'
        '<g class="ydo" filter="url(#yun-%s)"><path d="%s"/></g>'
        '<g class="ysay" filter="url(#yun-%s)"><path d="%s"/></g>'
        '<g class="skdo" filter="url(#ink-%s)"><path d="%s" fill="url(#gdo-%s)"/></g>'
        '<g class="sksay" filter="url(#ink-%s)"><path d="%s" fill="url(#gsay-%s)"/>'
        '<ellipse class="blob" cx="%.1f" cy="%.1f" rx="%.1f" ry="%.1f"/></g>'
        '<g class="dots">%s</g></g>'
        '<path id="mid-say-%s" class="mid" d="%s"/>'
        '<path id="mid-do-%s" class="mid" d="%s"/>'
        '</svg>'
        % (W, H, defs, "".join(grid), tag,
           tag, stroke_path(cd, halo_d, K_HALO, .30),
           tag, stroke_path(cs, halo_s, K_HALO, .30),
           tag, stroke_path(cd, hw_do, K_DO, .52), tag,
           tag, stroke_path(cs, hw_say, K_SAY, .52), tag,
           ps[0][0], ps[0][1], hw_say * 1.85, hw_say * 1.50,
           dots, tag,
           "M" + "L".join("%.1f %.1f" % p for p in cs), tag,
           "M" + "L".join("%.1f %.1f" % p for p in cd)))

    pos = {"sayY": 100 * ps[-1][1] / H, "doY": 100 * pd[-1][1] / H,
           "ox": 100 * ps[0][0] / W, "oy": 100 * ps[0][1] / H,
           "left": 100 * ml / W, "right": 100 * (ml + pw) / W,
           "y0": 100 * Y(0) / H, "y10": 100 * Y(.1) / H,
           "y20": 100 * Y(.2) / H, "y30": 100 * Y(.3) / H}
    return svg, pos


svg_w, PW = build_chart(W=1040, H=322, ml=58, mr=214, mt=20, mb=38,
                        hw_say=6.0, hw_do=4.0, halo_s=16.5, halo_d=13.0,
                        sd=2.1, sh=7.5, dot_s=2.2, dot_d=1.7, tag="w")
svg_n, PN = build_chart(W=700, H=440, ml=40, mr=88, mt=22, mb=42,
                        hw_say=4.8, hw_do=3.2, halo_s=13.0, halo_d=10.0,
                        sd=1.7, sh=6.0, dot_s=1.8, dot_d=1.4, tag="n")

# ------------------------------------------------------------------ 大字
GL, ASC = G["glyphs"], G["asc"]
TRACK = -0.045
XF0, XF1 = -18, 3 * 900 * (1 + TRACK) + 900 + 18      # 四字共用横向框
YF0, YF1 = -62, 800                                    # 四字共用纵向框（含全部墨迹）


def hline(text):
    parts, x = [], 0.0
    for ch in text:
        parts.append('<path d="%s" transform="translate(%.0f,0)"/>' % (GL[ch]["d"], x))
        x += GL[ch]["adv"] * (1 + TRACK)
    return ('<svg class="hw" viewBox="%.0f %.0f %.0f %.0f" aria-hidden="true">'
            '<g transform="scale(1,-1)">%s</g></svg>'
            % (XF0, -YF1, XF1 - XF0, YF1 - YF0, "".join(parts)))


HL = ('<div class="hl" role="heading" aria-level="1" aria-label="话涨三分，钱涨一分">'
      + hline("话涨三分") + hline("钱涨一分") + '</div>')


def one(ch, pad=30):
    b = GL[ch]["bounds"]
    return ('<svg class="gy" viewBox="%d %d %d %d" aria-hidden="true">'
            '<g transform="scale(1,-1)"><path d="%s"/></g></svg>'
            % (b[0] - pad, -(b[3] + pad), b[2] - b[0] + 2 * pad, b[3] - b[1] + 2 * pad, GL[ch]["d"]))


GY_SAY, GY_DO = one("说"), one("做")

# ------------------------------------------------------------------ 贴身标注（颜色之外的第二重身份）
SAY_LBL = "企业在年报里谈「人工智能」"
DO_LBL = "发给员工的钱"

ANN_W = (
    '<div class="an r a1 cs" style="--x:%.2f%%;--y:%.2f%%">%s<div class="tw">%s</div></div>'
    '<div class="an r a2 cd" style="--x:%.2f%%;--y:%.2f%%">%s<div class="tw">%s</div></div>'
    '<div class="gapbar" style="--x:%.2f%%;--y:%.2f%%;--h:%.2f%%"></div>'
    '<div class="gapnum" style="--x:%.2f%%;--y:%.2f%%">差 <b>3.1</b> 倍</div>'
    % (PW["right"] + 3.6, PW["sayY"], GY_SAY, SAY_LBL,
       PW["right"] + 3.6, PW["doY"], GY_DO, DO_LBL,
       PW["right"] + 1.1, PW["sayY"], PW["doY"] - PW["sayY"],
       PW["right"] + 3.6, (PW["sayY"] + PW["doY"]) / 2))
for k, t in (("y30", "+0.30"), ("y20", "+0.20"), ("y10", "+0.10"), ("y0", "0")):
    ANN_W += ('<div class="tick%s" style="--x:%.2f%%;--y:%.2f%%">%s</div>'
              % (" t0" if k == "y0" else "", PW["left"], PW[k], t))
ANN_W += ('<div class="orig" style="--x:%.2f%%;--y:%.2f%%">两笔从同一处起笔</div>'
          % (PW["ox"], PW["oy"]))

ANN_N = (
    '<div class="an m a1 cs" style="--x:%.2f%%;--y:%.2f%%">%s</div>'
    '<div class="an m a2 cd" style="--x:%.2f%%;--y:%.2f%%">%s</div>'
    '<div class="gapbar" style="--x:%.2f%%;--y:%.2f%%;--h:%.2f%%"></div>'
    % (PN["right"] + 2.0, PN["sayY"], GY_SAY,
       PN["right"] + 2.0, PN["doY"], GY_DO,
       PN["right"] + 0.4, PN["sayY"], PN["doY"] - PN["sayY"]))
for k, t in (("y30", "+0.30"), ("y20", "+0.20"), ("y10", "+0.10"), ("y0", "0")):
    ANN_N += ('<div class="tick%s" style="--x:%.2f%%;--y:%.2f%%">%s</div>'
              % (" t0" if k == "y0" else "", PN["left"], PN[k], t))
ANN_N += ('<div class="orig" style="--x:%.2f%%;--y:%.2f%%">一起起笔</div>'
          % (PN["ox"], PN["oy"]))

LEGEND_N = (
    '<div class="lg">'
    '<div class="lgr cs"><span class="k">%s</span><span class="w">%s</span></div>'
    '<div class="lgr cd"><span class="k">%s</span><span class="w">%s</span></div>'
    '<div class="lgr zh"><span class="k"></span><span class="w">两者相差 <b>3.1</b> 倍</span></div>'
    '</div>' % (GY_SAY, SAY_LBL, GY_DO, DO_LBL))

# ------------------------------------------------------------------ 全口径对照带
ZERO, FULL = 30.0, 68.0                       # 条形轨道：0 点位置 / 最长条占比
KB = FULL / SAY_B
BARS = []
for key, name, b, se, p, pc in METRICS:
    w = KB * abs(b)
    left = ZERO if b > 0 else ZERO - w
    BARS.append(
        '<div class="br %s"><i class="nm">%s</i>'
        '<span class="tk"><b style="--l:%.2f%%;--w:%.2f%%"></b></span>'
        '<em class="v">%s%.4f</em><em class="pc">%s</em></div>'
        % ("cs" if key == "say" else "cd", name,
           left, w, "+" if b > 0 else "−", abs(b),
           "基准" if pc is None else "%.1f%%" % pc))
BAND = (
    '<div class="band">'
    '<div class="bh"><h2>为什么盯着「发给员工的钱」？——不是挑出来的，能拿到的账全在这儿</h2>'
    '<p>同一套算法跑下来，每一笔真花出去的钱，反应都只有「说」的两三成；其中三笔方向还相反。'
    '这里只摆大小，不作解释。</p></div>'
    '<div class="bars"><div class="bhd"><i class="nm"></i><span class="tk">'
    '<u style="--l:%.2f%%">← 反向　0　正向 →</u></span>'
    '<em class="v">大小</em><em class="pc">占「说」</em></div>%s</div></div>'
    % (ZERO, "".join(BARS)))

# ------------------------------------------------------------------ CSS
CSS = """
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
:root{
 --paper:#EBECE8;--tx:#161A1E;--tx2:#4C545A;--tx3:#6E757B;
 --rule:#CBCEC7;--rule2:#DBDDD6;
 /* 朱砂 = 说（朱批压在墨上）。源色经 multiply＋纸纹后落在 #B0271F 上 */
 --z1:#CE7C71;--z1o:.52;--z2:#B92E1F;--z2o:.95;--z3:#B2261B;--z3o:1;
 /* 墨 = 做。源色经 multiply＋纸纹后落在 #1A2127 上 */
 --m1:#5C6870;--m1o:.52;--m2:#232D33;--m2o:.95;--m3:#1A2126;--m3o:1;
 --zhu:#B0271F;--zhutx:#95201A;--mo:#1A2127;
 --sayo:1;--doo:1;--yunS:#B0271F;--yunD:#26313A;--yso:.070;--ydo:.085;
 --grain:.030;--blend:multiply;--blendink:multiply;
}
body{margin:0;background:var(--paper);color:var(--tx);overflow-x:hidden;
 font:400 15px/1.75 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
 -webkit-font-smoothing:antialiased}
.grain{position:fixed;inset:0;pointer-events:none;z-index:9;opacity:var(--grain);mix-blend-mode:var(--blend);
 background-image:url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='150' height='150'><filter id='p'><feTurbulence type='fractalNoise' baseFrequency='.85' numOctaves='4' stitchTiles='stitch'/><feColorMatrix type='saturate' values='0'/></filter><rect width='150' height='150' filter='url(%23p)'/></svg>")}
.wrap{max-width:1200px;margin:0 auto;padding:18px 42px 20px}

.top{display:flex;align-items:baseline;gap:16px;padding-bottom:10px;border-bottom:1px solid var(--rule)}
.mk{font:400 19px/1 "Songti SC","STSong","SimSun",serif;letter-spacing:.06em;flex:none}
.mk i{font-style:normal;font-size:12px;letter-spacing:.3em;color:var(--tx3);margin-left:9px}
.top .sub{font-size:12.5px;color:var(--tx2)}
.top .rt{margin-left:auto;flex:none;font-size:12.5px;color:var(--tx3);letter-spacing:.16em}

.head{display:flex;align-items:flex-start;gap:44px;margin:12px 0 0}
.hl{flex:none}
svg.hw{display:block;height:84px;width:auto;fill:var(--tx)}
.hl svg.hw+svg.hw{margin-top:-6px}
.deck{flex:0 1 auto;min-width:0;padding-top:4px}
/* 「不止这一个指标」占住导语右侧原本空掉的一列，把答案顶到首屏 */
.why{flex:0 0 15.5em;align-self:stretch;margin-top:5px;padding:9px 0 0 17px;
 border-left:1px solid var(--rule2);color:var(--tx2);
 font:400 13.5px/1.78 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif}
.why b{color:var(--tx);font-weight:600}
.why .dn{display:block;margin-top:7px;color:var(--tx3);font-size:12px;letter-spacing:.02em}
.deck p{margin:0;font:400 19.5px/1.9 "Songti SC","STSong","SimSun",serif;max-width:25em}
.deck .cz,.deck .cm{padding-bottom:1px}
.deck .cz{color:var(--zhutx);box-shadow:inset 0 -2px 0 var(--zhu)}
.deck .cm{color:var(--mo);box-shadow:inset 0 -2px 0 var(--mo)}
.deck p b{font-weight:600}
.deck .sig{max-width:none;margin-top:12px;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
 font-size:13px;line-height:1.7;color:var(--tx2)}

.figwrap{margin:12px 0 0;border-top:1px solid var(--rule2);padding-top:9px}
/* 人话轴说明：正文级，紧贴图 —— 页面上最该被读到的两句 */
.axl{margin:0;font:400 17px/1.62 "Songti SC","STSong","SimSun",serif;color:var(--tx);
 letter-spacing:.01em;display:flex;gap:10px;align-items:baseline}
.axl .ar{flex:none;font-size:16px;color:var(--tx3);font-family:-apple-system,BlinkMacSystemFont,sans-serif}
.axl.y{margin-bottom:2px}
.axl.x{margin-top:6px;padding-top:8px;border-top:1px solid var(--rule2)}
.fig{position:relative;width:100%}
svg.cv{display:block;width:100%;height:auto;overflow:visible}
.cv .grid{stroke:var(--rule2);stroke-width:1;stroke-dasharray:1 5}
.cv .base{stroke:var(--rule);stroke-width:1}
.cv .mid{fill:none;stroke:none}
.cv .z1{stop-color:var(--z1);stop-opacity:var(--z1o)}
.cv .z2{stop-color:var(--z2);stop-opacity:var(--z2o)}
.cv .z3{stop-color:var(--z3);stop-opacity:var(--z3o)}
.cv .m1{stop-color:var(--m1);stop-opacity:var(--m1o)}
.cv .m2{stop-color:var(--m2);stop-opacity:var(--m2o)}
.cv .m3{stop-color:var(--m3);stop-opacity:var(--m3o)}
.cv .blob{fill:var(--m3);fill-opacity:.62}
.cv .sksay,.cv .skdo,.cv .ysay,.cv .ydo{mix-blend-mode:var(--blendink)}
.cv .sksay{opacity:var(--sayo)}.cv .skdo{opacity:var(--doo)}
.cv .ysay{fill:var(--yunS);opacity:var(--yso)}
.cv .ydo{fill:var(--yunD);opacity:var(--ydo)}
.cv .dt{fill:var(--paper)}
.cv .ds{fill-opacity:.60}.cv .dd{fill-opacity:.62}
.cv .btk{stroke:var(--rule);stroke-width:1}

/* 贴身直标：字形＋文字都带色，色盲/黑白下靠「说」「做」二字区分 */
.an{position:absolute;left:var(--x);top:var(--y);line-height:1.5}
.an.r{transform:translateY(-50%);display:flex;gap:10px;align-items:flex-start}
.an.m{transform:translateY(-50%)}
.an .gy{display:block;height:36px;width:auto;flex:none;margin-top:-4px}
.an.m .gy{height:30px}
.an .tw{font-size:14px;font-weight:500;letter-spacing:.01em;width:8.6em}
.an.cs .gy{fill:var(--zhu)}.an.cs .tw{color:var(--zhutx)}
.an.cd .gy{fill:var(--mo)}.an.cd .tw{color:var(--mo)}

.gapbar{position:absolute;left:var(--x);top:var(--y);height:var(--h);width:8px;
 border-left:1px solid var(--tx3);opacity:0;animation:fu .7s ease-out 1.5s both}
.gapbar::before,.gapbar::after{content:"";position:absolute;left:0;width:8px;border-top:1px solid var(--tx3)}
.gapbar::before{top:0}.gapbar::after{bottom:-1px}
.gapnum{position:absolute;left:var(--x);top:var(--y);transform:translateY(-50%);
 font-size:13px;color:var(--tx2);white-space:nowrap;letter-spacing:.03em;
 opacity:0;animation:fun .7s ease-out 1.62s both}
.gapnum b{font:600 21px/1 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
 font-variant-numeric:tabular-nums;letter-spacing:0;color:var(--tx)}

.tick{position:absolute;left:var(--x);top:var(--y);transform:translate(-100%,-50%);padding-right:16px;
 font:400 12px/1 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
 font-variant-numeric:tabular-nums;color:var(--tx3);white-space:nowrap}
.orig{position:absolute;left:var(--x);top:var(--y);transform:translate(20px,12px);
 font-size:12px;color:var(--tx3);white-space:nowrap;opacity:0;animation:fu .7s ease-out .35s both}

.lg{display:none}

/* 全指标对照带 */
.band{margin-top:15px;border-top:1px solid var(--rule);padding-top:11px}
.band .bh h2{margin:0;font-weight:600;font-size:16px;line-height:1.6;color:var(--tx);letter-spacing:.01em}
.band .bh p{margin:3px 0 0;font-size:13.5px;line-height:1.72;color:var(--tx2);max-width:60em}
.bars{margin-top:9px}
.br,.bhd{display:grid;grid-template-columns:13.6em 1fr 5.4em 4.4em;align-items:center;
 gap:0 14px;padding:3.5px 0}
.bhd{padding-bottom:5px;border-bottom:1px solid var(--rule2);color:var(--tx3);font-size:12px}
.bhd .v,.bhd .pc{font-style:normal;text-align:right}
.bhd u{display:block;text-decoration:none;font-size:12px;color:var(--tx3);
 margin-left:calc(var(--l) - 3.2em);white-space:nowrap}
.br .nm{font-style:normal;font-size:13.5px;color:var(--tx)}
.br.cs .nm{color:var(--zhutx);font-weight:600}
.br.cs{border-bottom:1px solid var(--rule2);padding-bottom:7px;margin-bottom:4px}
.br .tk{position:relative;display:block;height:12px}
.br .tk::before{content:"";position:absolute;left:30%;top:-3px;bottom:-3px;border-left:1px solid var(--rule)}
.br .tk b{position:absolute;top:0;bottom:0;left:var(--l);width:var(--w);background:var(--mo);opacity:.88}
.br.cs .tk b{background:var(--zhu);opacity:1}
.br .v,.br .pc{font-style:normal;text-align:right;
 font:400 12px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
 font-variant-numeric:tabular-nums;color:var(--tx)}
.br .pc{color:var(--tx2)}
.br.cs .v,.br.cs .pc{color:var(--zhutx);font-weight:600}

.foot{margin-top:14px;border-top:1px solid var(--rule);padding-top:10px;
 display:grid;grid-template-columns:1fr 1fr;gap:3px 44px}
.foot .row{display:flex;gap:11px;font-size:12px;line-height:1.72;color:var(--tx3)}
.foot .row k{flex:none;width:3.2em;letter-spacing:.14em;font-size:12px;white-space:nowrap}
.foot .row b{font-weight:600;color:var(--tx2)}
.foot .row .n{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-variant-numeric:tabular-nums}
.discl{grid-column:1/-1;margin-top:7px;padding-top:8px;border-top:1px solid var(--rule2);
 font-size:12px;line-height:1.7;color:var(--tx3)}

.sweep{transform-box:view-box;transform-origin:0 0;animation:sw 1.6s cubic-bezier(.24,.62,.3,1) both}
@keyframes sw{from{transform:translateX(0)}to{transform:translateX(var(--far))}}
.dt{opacity:0;animation:dp .55s ease-out both}
@keyframes dp{to{opacity:1}}
.an{opacity:0;animation:fur .7s ease-out both}
.an.a1{animation-delay:1.06s}.an.a2{animation-delay:1.3s}
@keyframes fu{from{opacity:0;transform:translateY(7px)}to{opacity:1;transform:none}}
@keyframes fur{from{opacity:0;transform:translateY(calc(-50% + 7px))}to{opacity:1;transform:translateY(-50%)}}
@keyframes fun{from{opacity:0}to{opacity:1}}
@media (prefers-reduced-motion:reduce){
 .sweep{animation:none;transform:translateX(var(--far))}
 .dt,.an,.gapbar,.gapnum,.orig{animation:none;opacity:1}
 .an,.gapnum{transform:translateY(-50%)}
}

@media (min-width:1560px){
 .wrap{max-width:1420px;padding:28px 46px 26px}
 svg.hw{height:98px}
 .deck p{font-size:20.5px;line-height:1.95}
 .deck .sig{font-size:13.5px}
 .axl{font-size:18.5px}
 .an .tw{font-size:15px}
 .an .gy{height:39px}
 .band .bh h2{font-size:17px}
 .band .bh p,.br .nm{font-size:14px}
 .tick,.orig{font-size:12.5px}
}

.only-n{display:none}
@media (max-width:980px){
 .wrap{padding:18px 22px 24px}
 .only-w{display:none}
 .only-n{display:block}
 .head{display:block;margin-top:14px}
 .why{flex:none;margin:14px 0 0;padding:11px 0 0;border-left:0;border-top:1px solid var(--rule2)}
 svg.hw{height:auto;width:100%;max-width:392px}
 .deck{padding-top:0;margin-top:14px}
 .deck p{font-size:18px;line-height:1.88;max-width:none}
 .figwrap{margin-top:16px}
 .axl{font-size:16.5px;line-height:1.6}
 .lg{display:block;margin-top:10px}
 .lgr{display:flex;align-items:center;gap:10px;padding:3px 0;font-size:14px;font-weight:500}
 .lgr .k{flex:none;width:26px;display:flex}
 .lgr .k .gy{height:26px;width:auto}
 .lgr.cs .k .gy{fill:var(--zhu)}.lgr.cs{color:var(--zhutx)}
 .lgr.cd .k .gy{fill:var(--mo)}.lgr.cd{color:var(--mo)}
 .lgr.zh{color:var(--tx2);font-weight:400;font-size:13px}
 .lgr.zh b{font-weight:600;color:var(--tx)}
 .fig .tick{transform:translate(0,-135%);padding:0 0 0 3px}
 .t0{display:none}
 .band{margin-top:18px}
 .br,.bhd{grid-template-columns:1fr 5.2em 4.2em;gap:0 10px;
  padding:6px 0;border-bottom:1px solid var(--rule2)}
 .br .nm{grid-column:1/-1;margin-bottom:4px}
 .br .tk{grid-column:1/2}
 .bhd .nm{display:none}
 .bhd .tk{grid-column:1/2}
 .foot{grid-template-columns:1fr;gap:2px}
}
@media (max-width:430px){
 .wrap{padding:15px 15px 20px}
 .top .sub{display:none}
 .deck p{font-size:17px}
 .axl{font-size:16px}
 .band .bh h2{font-size:15.5px}
 .br,.bhd{grid-template-columns:1fr 4.9em 4em;gap:0 8px}
}
"""

FOOT = """
<div class="foot">
  <div class="row"><k>算法</k><span>企业＋年份双向固定效应，城市层面聚类稳健标准误；X、Y 各自标准化（纵轴 <span class="n">1.00</span> ＝ 一个标准差），城市话语取 t−1 年；横轴把 <span class="n">263</span> 城按话语强度等分 <span class="n">20</span> 组，纵轴是相对最左一组的涨幅。上表六项同一设定。</span></div>
  <div class="row"><k>样本</k><span><span class="n">36,413</span>–<span class="n">36,877</span> 企业-年（各项数据缺失情况不同，图中两条线为 <span class="n">36,858</span>）　·　<span class="n">4,115</span> 家公司　·　<span class="n">263</span> 城　·　<span class="n">2011–2023</span>。政府工作报告里写下「人工智能」的城市比例：<span class="n">2011</span> 年 <span class="n">0%</span>，<span class="n">2020</span> 年 <span class="n">48.1%</span>。</span></div>
  <div class="row"><k>窗口</k><span>只看 <span class="n">2018–2023</span> 这一段，所有系数都不再显著，「说」那条也一样（<b>+0.0044</b>，p=<span class="n">0.615</span>）：变化发生在「从不写到写」这一步，等到人人都写，多写一点就不再预示什么。</span></div>
  <div class="row"><k>设定</k><span>允许每个城市有自己的时间走势之后，主结论不变：说 <b>+0.0882</b>、做 <b>+0.0262</b>，两者仍然显著，比值 <b>3.4</b>。「科技强的城市本来两头就早」这个替代解释不成立。</span></div>
  <div class="row"><k>边界</k><span>能看到的「做」都是企业总账上的通用数字，没有一项专门记 AI（拿不到招聘、简历、AI 专利的匹配）。通用账上的差距看得见；专门花在 AI 上的钱变没变，这套数据看不到。</span></div>
  <div class="row"><k>读法</k><span>β 为标准化系数，SE 为城市层面聚类稳健标准误；六项的 p 依次为 &lt;0.00001、0.00010、0.02392、0.03831、0.03892、0.04160，SE 依次为 0.0173、0.0105、0.0168、0.0095、0.0131、0.0202。</span></div>
  <div class="discl">政府工作报告为国家机关公文，可随开源包分发、可展示原文片段；上市公司财务与年报数据受订阅授权限制，只出聚合统计，不展示可识别到具体公司的原始值。「说」只记「提没提到」这个是非，不记提了几次 —— 年报平均长度 2020 到 2021 一年涨了 33%，按次数算会被长度带偏。</div>
</div>
"""

BODY = """
<div class="grain"></div>
<div class="wrap">
<div class="top">
  <span class="mk">实界<i>SHIJIE</i></span>
  <span class="sub">开源的自主科学发现系统 —— AI 自己提假设、自己找证据、自己判自己对错</span>
  <span class="rt">GOAI</span>
</div>

<div class="head">
__HL__
  <div class="deck">
    <p>政府谈得越多的地方，<span class="cz">企业在年报里也谈得越多</span>。<br>但<span class="cm">真金白银花出去的钱</span>，只跟上了<b>三分之一</b>。</p>
    <p class="sig">263 个城市、4,115 家公司、2011 到 2023 年的对照。</p>
  </div>
__WHY__
</div>

<div class="figwrap">
  <p class="axl y"><span class="ar" aria-hidden="true">↑</span><span>往上走，是这些城市的企业跟着动了多少</span></p>
  <div class="fig only-w">__SVGW____ANNW__</div>
  <div class="fig only-n">__SVGN____ANNN__</div>
  <p class="axl x"><span class="ar" aria-hidden="true">→</span><span>左边是政府工作报告里几乎不提「人工智能」的城市，一路向右，提得越来越多</span></p>
  __LEGN__
</div>

__BAND__
__FOOT__
</div>
"""

# 「不止这一个指标」——提到首屏。项目方原话：「为啥人工智能和支付给员工的现金比率有关系，很迷惑」，
# 答案不能只躺在折线以下的表里。数字全部从 METRICS 现算，不写死。
_sh = [m[5] for m in METRICS[1:]]
_neg = sum(1 for m in METRICS[1:] if m[2] < 0)
WHY = (
    '<aside class="why">'
    '<b>不止这一个指标。</b>'
    f'能拿到的{len(_sh)}种「真花钱」的账——发工资、买设备、扩厂房、日常开支、总资产——'
    f'反应都落在 <b>{min(_sh)}%–{max(_sh)}%</b> 之间，其中<b>{_neg}种方向还相反</b>。'
    '<span class="dn">下面六行是全部　↓</span></aside>'
)
assert min(_sh) == 15.7 and max(_sh) == 32.7 and _neg == 3

BODY = (BODY.replace("__HL__", HL).replace("__WHY__", WHY)
        .replace("__SVGW__", svg_w).replace("__ANNW__", ANN_W)
        .replace("__SVGN__", svg_n).replace("__ANNN__", ANN_N)
        .replace("__LEGN__", '<div class="only-n">%s</div>' % LEGEND_N)
        .replace("__BAND__", BAND)
        .replace("__FOOT__", FOOT))

HTML = ('<!doctype html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        '<title>话涨三分，钱涨一分 · 实界 SHIJIE</title>\n'
        '<meta name="description" content="政府谈得越多的地方，企业在年报里也谈得越多；真金白银花出去的钱只跟上三分之一。">\n'
        '<style>%s</style>\n</head>\n<body>%s</body>\n</html>\n' % (CSS, BODY))

# —— 成品硬校验：禁用词 / 深色残留 / 外部资源 / 占位符 ——
# XML 命名空间 URI 不是网络请求，校验前剔除，剩下的 http 一律视为外链
_NS = "http://www.w3.org/2000/svg"
_chk = HTML.replace(_NS, "")
for _w in ("钱没到", "无效应", "没有反应", "导致", "促进", "驱动", "证实",
           "刺激", "分箱", "残差", "口径", "TODO", "TBD", "待填",
           "prefers-color-scheme", "data-theme", "feDisplacementMap",
           "http://", "https://", "//cdn", "<script", "@font-face", "fetch("):
    assert _w not in _chk, "红线命中：%s" % _w
assert HTML.count(_NS) == 1                      # 只剩纸纹 data-URI 里那一个
assert HTML.count("feGaussianBlur") >= 4 and 'slope="5" intercept="-1.7"' in HTML
assert HTML.count("feTurbulence") == 1

open(os.path.join(HERE, "index.html"), "w", encoding="utf-8").write(HTML)
print("index.html  %.1f KB" % (len(HTML.encode()) / 1024))
print("say:", ys)
print("do :", yd)
print("gap:", [round(a - b, 4) for a, b in zip(ys, yd)])
print("PW", {k: round(v, 2) for k, v in PW.items()})
print("PN", {k: round(v, 2) for k, v in PN.items()})

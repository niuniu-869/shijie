#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""毛体刊头选字研究 → _shots/mao-study.png
候选：简体「实界」现行（无描边）＋ 描边 2/3/4/5（字库单位，upm=256）；
繁体「實界」：FZDaCaoS-R-GB 的 cmap 为 GB 简体字符集（8096 字），无 U+5BE6「實」，
机器上其余四款手写字库亦无——此候选按事实标注为不可用，不伪造。
每候选三种呈现：横排大（刊头 104px 高）、竖排（侧栏题签）、64px 小样。
字库不入仓库；再生成需设环境变量 SHIJIE_MAO_FONT，缺省报错退出（不静默）。
"""
import json, os, sys
from fontTools.ttLib import TTFont
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.boundsPen import BoundsPen

HERE = os.path.dirname(os.path.abspath(__file__))

def _need(var, hint):
    p = os.environ.get(var, "").strip()
    if not p:
        sys.exit("缺环境变量 %s：%s（不做静默回退）" % (var, hint))
    if not os.path.exists(p):
        sys.exit("环境变量 %s=%s 指向的路径不存在" % (var, p))
    return p

MAO = _need("SHIJIE_MAO_FONT",
            "FZDaCao-Mao.ttf（方正大草·毛泽东书法体）的绝对路径；11MB 商用字库，不入仓库")

f = TTFont(MAO)
cmap = f.getBestCmap()
assert ord("實") not in cmap          # 事实：字库无繁体實
gs = f.getGlyphSet()
GL = {}
for ch in "实界":
    g = gs[cmap[ord(ch)]]
    pen = SVGPathPen(gs, ntos=lambda v: str(round(v)))
    g.draw(pen)
    bp = BoundsPen(gs)
    g.draw(bp)
    GL[ch] = {"d": pen.getCommands(), "adv": g.width,
              "bounds": [round(v) for v in bp.bounds]}

INK = "#1A2127"
TRACK = -0.20


def horiz_svg(stroke, height):
    xo = [0.0, GL["实"]["adv"] * (1 + TRACK)]
    bx0 = min(xo[i] + GL[ch]["bounds"][0] for i, ch in enumerate("实界"))
    bx1 = max(xo[i] + GL[ch]["bounds"][2] for i, ch in enumerate("实界"))
    by0 = min(GL[ch]["bounds"][1] for ch in "实界")
    by1 = max(GL[ch]["bounds"][3] for ch in "实界")
    pad = 10 + stroke
    st = ('' if not stroke else
          ' stroke="%s" stroke-width="%g" stroke-linejoin="round" stroke-linecap="round"'
          % (INK, stroke))
    paths = "".join('<path d="%s" transform="translate(%.0f,0)"%s/>'
                    % (GL[ch]["d"], xo[i], st) for i, ch in enumerate("实界"))
    return ('<svg style="height:%dpx;width:auto;display:block;fill:%s" '
            'viewBox="%.0f %.0f %.0f %.0f"><g transform="scale(1,-1)">%s</g></svg>'
            % (height, INK, bx0 - pad, -(by1 + pad),
               bx1 - bx0 + 2 * pad, by1 - by0 + 2 * pad, paths))


def vert_svg(stroke, height):
    # 竖排题签：两字上下叠，各自按 bounds 水平居中
    LH = 250                                  # 每字行高（字库单位）
    bw = max(GL[ch]["bounds"][2] - GL[ch]["bounds"][0] for ch in "实界")
    pad = 14 + stroke
    st = ('' if not stroke else
          ' stroke="%s" stroke-width="%g" stroke-linejoin="round" stroke-linecap="round"'
          % (INK, stroke))
    parts, w = [], bw + 2 * pad
    for i, ch in enumerate("实界"):
        b = GL[ch]["bounds"]
        tx = pad + (bw - (b[2] - b[0])) / 2 - b[0]
        ty = i * LH + pad + b[3]              # 字顶对齐行顶
        parts.append('<g transform="translate(%.0f,%.0f) scale(1,-1)">'
                     '<path d="%s"%s/></g>' % (tx, ty, GL[ch]["d"], st))
    h = 2 * LH + 2 * pad
    return ('<svg style="height:%dpx;width:auto;display:block;fill:%s" '
            'viewBox="0 0 %.0f %.0f">%s</svg>' % (height, INK, w, h, "".join(parts)))


ROWS = [
    ("K1", "简体「实界」· 现行（无描边）", 0),
    ("K2", "简体「实界」· 描边 2（字库单位）", 2),
    ("K3", "简体「实界」· 描边 3", 3),
    ("K4", "简体「实界」· 描边 4", 4),
    ("K5", "简体「实界」· 描边 5", 5),
]

rows_html = []
for kid, label, st in ROWS:
    rows_html.append(
        '<div class="row"><div class="lab"><b>%s</b>%s</div>'
        '<div class="c big">%s</div><div class="c">%s</div>'
        '<div class="c sm"><span>64px</span>%s</div></div>'
        % (kid, label, horiz_svg(st, 104), vert_svg(st, 150), horiz_svg(st, 64)))

K6 = ('<div class="row k6"><div class="lab"><b>K6</b>繁体「實界」· 不可用</div>'
      '<div class="note">字库事实：FZDaCao-Mao.ttf（FZDaCaoS-R-GB）为 GB 简体字符集，'
      'cmap 共 8,096 字，<b>无 U+5BE6「實」</b>（國/學/馬 等繁体同缺）；'
      '本机另四款手写字库（LiuJianMaoCao / LongCang / MaShanZheng / ZhiMangXing）亦无此字。'
      '毛泽东手迹「实事求是」原件确用繁体「實」，但在指定字库内无法成对取出，'
      '跨字库拼「實」+「界」会两种笔性打架——此路按事实关闭，不伪造。</div></div>')

HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><style>
body{margin:0;background:#EBECE8;color:#161A1E;width:1500px;
 font:400 15px/1.7 "PingFang SC","Noto Sans CJK SC",sans-serif}
.wrap{padding:34px 44px 40px}
h1{font-size:21px;margin:0 0 4px;letter-spacing:.08em}
.sub{color:#6E757B;font-size:13.5px;margin:0 0 18px}
.hd,.row{display:grid;grid-template-columns:240px 560px 260px 1fr;gap:0 30px;
 align-items:center}
.hd{color:#6E757B;font-size:13px;letter-spacing:.14em;border-bottom:1px solid #C6C9C2;
 padding-bottom:6px}
.row{border-bottom:1px solid #D9DBD4;padding:16px 0}
.lab b{display:block;font-size:17px;margin-bottom:2px}
.lab{font-size:13.5px;color:#494F55}
.c{display:flex;align-items:center;gap:14px}
.sm span{color:#6E757B;font-size:12px}
.k6{grid-template-columns:240px 1fr}
.note{font-size:14.5px;color:#494F55;max-width:64em}
</style></head><body><div class="wrap">
<h1>毛体刊头选字 · 对比样片</h1>
<p class="sub">字库 FZDaCaoS-R-GB（毛泽东书法体 · 方正大草）· upm 256 · 字距 −0.20 · 纸 #EBECE8 / 墨 #1A2127</p>
<div class="hd"><span>候选</span><span>横排 · 刊头 104px</span><span>竖排 · 侧栏题签</span><span>小样 64px</span></div>
%s%s
</div></body></html>""" % ("".join(rows_html), K6)

os.makedirs(os.path.join(HERE, "_shots"), exist_ok=True)
out = os.path.join(HERE, "_shots", "mao-study.html")
open(out, "w", encoding="utf-8").write(HTML)

from playwright.sync_api import sync_playwright
with sync_playwright() as pw:
    br = pw.chromium.launch(args=["--force-color-profile=srgb"])
    pg = br.new_page(viewport={"width": 1500, "height": 900}, device_scale_factor=2)
    pg.goto("file://" + out)
    pg.wait_for_timeout(300)
    pg.screenshot(path=os.path.join(HERE, "_shots", "mao-study.png"), full_page=True)
    br.close()
print("mao-study.png done")

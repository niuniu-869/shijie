#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""f1 门户用字提取：
「实界」← 方正大草（毛泽东书法体，FZDaCaoS-R-GB）——刊头书法
「证据不足」← MaShanZheng 楷体（印章用，小尺寸要认得出）
（zhimang 行书保留提取，供比对回退）
零字体依赖：全部抽成 SVG path 内嵌。
字库不入仓库（FZDaCao-Mao.ttf 为 11MB 商用字库、授权口径未定；两款 OFL 字库不随库分发）。
再生成需设环境变量 SHIJIE_MAO_FONT 与 SHIJIE_GLYPH_FONTS_DIR，缺省报错退出。
"""
import json, os, sys
from fontTools.ttLib import TTFont
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.boundsPen import BoundsPen


def _need(var, hint):
    p = os.environ.get(var, "").strip()
    if not p:
        sys.exit("缺环境变量 %s：%s（不做静默回退）" % (var, hint))
    if not os.path.exists(p):
        sys.exit("环境变量 %s=%s 指向的路径不存在" % (var, p))
    return p

MAO = _need("SHIJIE_MAO_FONT",
            "FZDaCao-Mao.ttf（方正大草·毛泽东书法体）的绝对路径")
FONTS = _need("SHIJIE_GLYPH_FONTS_DIR",
              "含 ZhiMangXing-Regular.ttf / MaShanZheng-Regular.ttf 的目录（Google Fonts OFL）")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "glyphs.json")

WANT = {
    "mao": (MAO, "实界"),
    "zhimang": (os.path.join(FONTS, "ZhiMangXing-Regular.ttf"), "实界"),
    "mashan": (os.path.join(FONTS, "MaShanZheng-Regular.ttf"), "证据不足"),
}


def extract(path, chars):
    f = TTFont(path)
    cmap = f.getBestCmap()
    gs = f.getGlyphSet()
    out = {"upm": f["head"].unitsPerEm, "asc": f["hhea"].ascent,
           "desc": f["hhea"].descent, "glyphs": {}}
    for ch in chars:
        g = gs[cmap[ord(ch)]]
        pen = SVGPathPen(gs, ntos=lambda v: str(round(v)))
        g.draw(pen)
        bp = BoundsPen(gs)
        g.draw(bp)
        out["glyphs"][ch] = {"d": pen.getCommands(), "adv": g.width,
                             "bounds": [round(v) for v in bp.bounds]}
    return out


def main():
    data = {k: extract(p, cs) for k, (p, cs) in WANT.items()}
    # 刊头选字结论（_mao_study.py 对比样片 K1–K6，2026-08-04）：
    # 简体「实界」＋同色描边 3 字库单位（upm 256）。繁体「實」U+5BE6 不在
    # FZDaCaoS-R-GB 的 cmap（GB 简体字符集，8096 字），机内其余字库亦无，按事实弃用。
    from fontTools.ttLib import TTFont
    assert ord("實") not in TTFont(MAO).getBestCmap()
    data["mao"]["chosen"] = {
        "study": "mao-study-K3", "chars": "实界", "stroke_upm": 3,
        "source": "FZDaCaoS-R-GB",
        "note": "字库无繁体實(U+5BE6)，K6 按事实关闭；描边 3 厚而不糊，44–150px 全档可辨",
    }
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    for k, v in data.items():
        for ch, g in v["glyphs"].items():
            print(k, ch, "adv", g["adv"], "bounds", g["bounds"], "bytes", len(g["d"]))


if __name__ == "__main__":
    main()

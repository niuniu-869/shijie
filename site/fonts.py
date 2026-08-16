#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""思源宋体子集内嵌（构建期生成 @font-face，零外部请求）。

2026-08-05 立：v3 原用系统黑体栈。用户要求换衬线后实测发现——求是网自身网页
正文其实也是黑体（font: 18px/2 "PingFang SC"…"Microsoft YaHei"），真正用宋的是
《求是》纸刊与党政公文标准（标题小标宋、正文书宋/仿宋）。本项目做的是**刊物**，
故按纸刊字体制度走：**标题与正文用宋，标签与题眉用黑**——这也是纸刊的分工。

为什么内嵌而不是写系统字体栈：系统宋体栈在 Windows 上会落到 SimSun，18px 正文
笔画发虚、字重不足，三个平台观感差异极大，评委用什么机器看是抽奖。页面是静态
刊物、文字固定，子集化后每权重 70–80KB，一次加载，观感三平台一致。

字库：Noto Serif CJK（= 思源宋体），本机 /usr/share/fonts/opentype/noto/。
**必须取 ttc 的 SC face（index 2）**——face 0 是 JP，汉字字形与简体不同（实/数/经）。
授权：SIL Open Font License 1.1，允许子集化与嵌入分发，要求保留版权声明；
声明由本模块从字库 name 表读出后写进产物 HTML 注释，不手抄。
"""
import base64
import hashlib
import os
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "_fontcache")
TTC = "/usr/share/fonts/opentype/noto/NotoSerifCJK-%s.ttc"
SC_FACE = 2                       # 0=JP 1=KR 2=SC 3=TC 4=HK，必须 SC
WEIGHTS = {"Regular": 400, "Bold": 700}

# 兜底字符集：ASCII 可打印 + 常用中文标点。构建期任何文案微调都不会立刻缺字，
# 拉丁与标点字形很小，对体积影响可忽略。
BASE_CHARS = (
    "".join(chr(c) for c in range(0x20, 0x7F))
    + "　、。〈〉《》「」『』【】〔〕・…‥‐‑–—―‘’“”′″※¥£€"
    + "，．：；！？（）［］｛｝％＋－＝／＼｜＠＃＆＊～"
    + "→←↑↓↔⋯○●◆■□▲△▸▾√×±≈≥≤°"
)


def _face_meta(weight):
    """从字库 name 表读家族名与授权声明，不手抄。"""
    from fontTools.ttLib import TTCollection
    with TTCollection(TTC % weight, lazy=True) as coll:
        n = coll[SC_FACE]["name"]
        fam = n.getDebugName(1)
        assert fam and fam.endswith("SC"), "取到的不是 SC face：%r" % fam
        return {"family": fam,
                "copyright": (n.getDebugName(0) or "").strip(),
                "license": (n.getDebugName(13) or "").strip(),
                "license_url": (n.getDebugName(14) or "").strip()}


def _subset(chars, weight):
    """pyftsubset → woff2，按 (字符集, 权重) 缓存。"""
    key = hashlib.sha256(("%s|%s" % (weight, "".join(sorted(chars)))).encode()).hexdigest()[:16]
    os.makedirs(CACHE, exist_ok=True)
    out = os.path.join(CACHE, "NotoSerifSC-%s-%s.woff2" % (weight, key))
    if not os.path.isfile(out):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8", delete=False) as fh:
            fh.write("".join(sorted(chars)))
            txt = fh.name
        try:
            subprocess.run(
                ["pyftsubset", TTC % weight, "--font-number=%d" % SC_FACE,
                 "--text-file=%s" % txt, "--output-file=%s" % out, "--flavor=woff2",
                 "--layout-features=", "--no-hinting", "--desubroutinize",
                 "--drop-tables+=DSIG", "--name-IDs=", "--notdef-outline"],
                check=True, capture_output=True)
        finally:
            os.unlink(txt)
    return open(out, "rb").read()


def embed_css(text, family="SJSerif"):
    """把 text 用到的全部字形做成内联 @font-face。返回 (css, 字符集, 统计)。"""
    chars = {c for c in (set(text) | set(BASE_CHARS)) if c.isprintable() and c != " "}
    css, total, meta = [], 0, None
    for w, wt in WEIGHTS.items():
        blob = _subset(chars, w)
        total += len(blob)
        meta = meta or _face_meta(w)
        css.append(
            "@font-face{font-family:'%s';font-style:normal;font-weight:%d;"
            "font-display:block;src:url(data:font/woff2;base64,%s) format('woff2')}"
            % (family, wt, base64.b64encode(blob).decode()))
    stats = {"chars": len(chars), "woff2_kb": round(total / 1024, 1),
             "inline_kb": round(sum(len(c) for c in css) / 1024, 1), **meta}
    return "\n".join(css), chars, stats


def license_comment(stats):
    """产物 HTML 顶部的授权声明（OFL 要求保留），内容取自字库自身 name 表。"""
    return ("<!--\n  正文与标题字体：%s（思源宋体）子集内嵌。\n  %s\n  %s\n  %s\n-->"
            % (stats["family"], stats["copyright"], stats["license"], stats["license_url"]))


if __name__ == "__main__":
    import json
    import re
    import sys
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "dist", "index.html")
    h = open(src, encoding="utf-8").read()
    h = re.sub(r"<style>.*?</style>", "", h, flags=re.S)
    _, _, st = embed_css(re.sub(r"<[^>]+>", "", h))
    print(json.dumps(st, ensure_ascii=False, indent=1))

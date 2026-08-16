#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实界智库 · 声明式图表层（`docs/design/chart-spec-v1.md` 的可执行部分）。

**这一层存在的理由是给以后的 Agent 用。** 图表不写死在各个 build 脚本里，而是先声明成
一份 JSON 规格，再由本模块渲成内联 HTML。系统里的 Agent 哪天要自己出一张图，
吐一份同样形状的规格就行，不必碰任何页面代码，也绕不开下面这套校验。

    spec = {"mark": "bar", "title": "它做过哪几类动作",
            "items": [{"label": "查数据", "value": 22, "source": "type_counts.QUERY"}]}
    ch = render(spec, facts=ledger_data)      # facts 是事实源那份 dict
    BODY += ch.html                           # 图
    ALLOWED |= ch.numbers                     # 图上的数字自动登记进白名单

—— 不可规避之处：溯源 ——

每一个数据点**必须带 `source`**，那是它在事实源里的路径。`render(spec, facts=…)` 会
逐个把路径解出来跟 `value` 比，对不上就构建失败。所以图上的数不可能是手写的：
它要么解得出、跟事实源一个字不差，要么这一页根本构建不出来。

`ch.numbers` 只收**数据派生**的那些文本节点（`class="cv"`），不收图题和图注里的数字——
那两处是编者自己写的话，照旧走各 build 脚本的白名单逐条登记。否则「自动登记」就成了
「随便写个数都能上页」。

—— 为什么几乎不用 SVG ——

站里三条机器断言（最小字号 ≥12.5px、可见文本零拉丁标识符、数字白名单）扫的都是
**HTML 文本**。把标签塞进 SVG `<text>`，这三条会一起失效；而且 SVG 里的字随 viewBox
缩放，390 视口上必然掉到 12.5px 以下。所以本模块的纪律是：

    文字一律是 HTML，SVG 只画标记。

七种标记里只有 `slope` 真的需要 SVG（要画斜线），其余六种是 HTML + CSS 的定位与网格。

—— 继承的形制约束（全部由 desk.py 的断言强制，这里先自觉守住）——

    无卡片：不许四边 border 简写，不许非零圆角 → 标记一律是**方块与线**，没有圆点
    字重：只许 400/700         动效：transition 只许落在 opacity/background 一类属性上
    色板：墨 var(--mo) / 三档灰 / 朱砂 var(--zhu)，朱砂稀缺，只给「要看的那一个」
    零外部资源：无字库、无图片、无脚本 URL

本模块**不 import 站点里的任何东西**，engine 侧可以直接拿去用。
"""
import json
import re

__all__ = ["render", "CSS", "MARKS", "ZHU_SELECTORS", "Chart", "SpecError"]

# 与 desk.NUM_RE 同一条（此处不 import desk：本模块要能被 engine 侧独立引用）
NUM_RE = r"[+\-−]?\d[\d,]*(?:\.\d+)?%?"
CV_RE = re.compile(r'<(?:em|i|b|span)\s+class="cv"[^>]*>(.*?)</(?:em|i|b|span)>', re.S)

MARKS = ("bar", "dotplot", "dotrange", "slope", "swimlane", "chain", "coverage", "strip")

# 本层用到朱砂的全部选择器，供各 build 脚本的朱砂白名单并进去。
# **从 CSS 现算，不手抄**：抄漏了表现为构建期报「朱砂用在白名单外的选择器」，
# 而报出来的位置在别的文件里，查起来找不到北。定义在文件末尾（CSS 之后）。
ZHU_SELECTORS = set()


class SpecError(ValueError):
    """规格不合法。分开一个类型，方便 Agent 侧把「图画错了」跟别的错分开处理。"""


class Chart(object):
    __slots__ = ("html", "numbers", "mark")

    def __init__(self, html, numbers, mark):
        self.html = html
        self.numbers = numbers
        self.mark = mark


# ================================================================ 溯源
def resolve(facts, path):
    """按点分路径取值：`type_counts.QUERY`、`estimate.ci.0`、`arms.2.n_tasks`。"""
    cur = facts
    for part in path.split("."):
        if isinstance(cur, (list, tuple)):
            if not part.lstrip("-").isdigit():
                raise SpecError("溯源路径 %s：%s 段要下标，拿到的是列表" % (path, part))
            idx = int(part)
            if not -len(cur) <= idx < len(cur):
                raise SpecError("溯源路径 %s：下标 %d 越界（长 %d）" % (path, idx, len(cur)))
            cur = cur[idx]
        elif isinstance(cur, dict):
            if part not in cur:
                raise SpecError("溯源路径 %s 断在 %s（可选：%s）"
                                % (path, part, sorted(cur)[:8]))
            cur = cur[part]
        else:
            raise SpecError("溯源路径 %s 在 %s 处走到了标量 %r" % (path, part, cur))
    return cur


def _same(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(b)))
    return a == b


def _trace(item, field, facts, where):
    """取 item[field]，并按 item['source'] 跟事实源核对。

    source 可以是字符串（只管 value 一个字段）或 dict（逐字段给路径）。
    facts 为 None 时跳过核对——只给单元测试和 Agent 侧预览用；
    **站点构建一律传 facts**，各 build 脚本另有断言守住这一点。
    """
    if field not in item:
        raise SpecError("%s 缺字段 %s" % (where, field))
    v = item[field]
    if facts is None:
        return v
    src = item.get("source")
    if src is None:
        raise SpecError("%s 没有 source：图上的数必须能溯回事实源" % where)
    path = src.get(field) if isinstance(src, dict) else (src if field == "value" else None)
    if path is None:
        raise SpecError("%s 的 source 没给字段 %s 的路径" % (where, field))
    got = resolve(facts, path)
    if not _same(v, got):
        raise SpecError("%s 的 %s 与事实源不符：规格写 %r，%s 是 %r"
                        % (where, field, v, path, got))
    return v


# ================================================================ 格式与小工具
def _fmt(v, spec):
    f = spec.get("fmt", "{:g}")
    s = f.format(v)
    # 负号统一成正文用的减号：ASCII 连字符在宋体里又短又高，跟数字不齐。
    return s.replace("-", "−")


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _cv(text):
    """数据派生的可见数字节点。只有它里面的数字会被自动登记进白名单。"""
    return '<em class="cv">%s</em>' % esc(text)


def _numbers_in(html):
    out = set()
    for m in CV_RE.finditer(html):
        txt = re.sub(r"<[^>]+>", " ", m.group(1))
        out |= set(re.findall(NUM_RE, txt))
    return out


def _pct(x):
    """夹到 [0,100] 再格式化。浮点误差会算出 100.00000000000001%，CSS 不报错但会溢出。"""
    return "%.4f" % max(0.0, min(100.0, x))


def _frame(spec, inner, mark, extra_cls=""):
    """图题 / 图体 / 图注 的统一外框。

    图题用 `<b>` 不用 `<h*>`：图是正文里的一件东西，不该在页面大纲里另起一级；
    正文页的目次是按 `<h2>` 生成的，图题一进去目次就乱了。
    """
    t = spec.get("title")
    n = spec.get("note")
    head = ('<b class="ct">%s</b>' % esc(t)) if t else ""
    foot = ('<p class="cn">%s</p>' % esc(n)) if n else ""
    return ('<figure class="ch %s%s">%s%s%s</figure>'
            % (mark, (" " + extra_cls) if extra_cls else "", head, inner, foot))


def _items(spec, facts, key="items"):
    its = spec.get(key)
    if not isinstance(its, list) or not its:
        raise SpecError("%s 的 %s 必须是非空列表" % (spec.get("mark"), key))
    return its


def _accent(spec, item):
    """朱砂只给「要看的那一个」。规格里显式点名，不按数值大小自动挑。"""
    ac = spec.get("accent") or ()
    return item.get("label") in ac or bool(item.get("accent"))


# ================================================================ 一 · bar 行内条形
# 沿用正文页六项表的形制：单边细线、无框、无斑马纹。类目多、只有一个量时用它。
def _bar(spec, facts):
    its = _items(spec, facts)
    vals = [_trace(it, "value", facts, "bar[%d]" % i) for i, it in enumerate(its)]
    top = max([abs(v) for v in vals] + [0.0]) or 1.0
    head = ""
    if spec.get("head"):
        h = spec["head"]
        head = ('<div class="bhd"><i class="nm">%s</i><span class="trk"></span>'
                '<em class="v">%s</em></div>' % (esc(h[0]), esc(h[1])))
    rows = []
    for it, v in zip(its, vals):
        cls = " ac" if _accent(spec, it) else (" zero" if v == 0 else "")
        rows.append('<div class="br%s"><i class="nm">%s</i>'
                    '<span class="trk"><b class="mk" style="--w:%s%%"></b></span>'
                    '%s</div>'
                    % (cls, esc(it["label"]), _pct(100.0 * abs(v) / top),
                       '<span class="v">%s</span>' % _cv(_fmt(v, spec))))
    return _frame(spec, '<div class="bars">%s%s</div>' % (head, "".join(rows)), "bar")


# ================================================================ 二 · dotplot 点阵小倍数
# 几条线 × 几个指标时用它。每个指标一格，格内共用一根轴，方块落在各自位置上。
# 臂间比较专用：`require_n` 打开后，每一项**必须**带上自己的样本量并显示出来——
# 成绩单那条「臂间数字必须与其样本量同现」的红线由它在渲染层兜住。
def _dotplot(spec, facts):
    panels = spec.get("panels")
    if not isinstance(panels, list) or not panels:
        raise SpecError("dotplot 要 panels")
    need_n = bool(spec.get("require_n"))
    out = []
    for pi, p in enumerate(panels):
        its = _items(p, facts)
        vals = []
        for i, it in enumerate(its):
            v = _trace(it, "value", facts, "dotplot[%d][%d]" % (pi, i))
            if need_n:
                _trace(it, "n", facts, "dotplot[%d][%d] 的样本量" % (pi, i))
            vals.append(v)
        # lo/hi 显式给 None 与整个不给是一回事：调用点常从一张表里铺出 panels，
        # 有些指标有天然上下界（比例 0–1），有些没有，那几项自然写成 None。
        lo = p["lo"] if p.get("lo") is not None else min(vals + [0.0])
        hi = p["hi"] if p.get("hi") is not None else max(vals + [0.0])
        if hi <= lo:
            hi = lo + 1.0
        rows = []
        for it, v in zip(its, vals):
            x = _pct(100.0 * (v - lo) / (hi - lo))
            nlab = (' <i class="n">%s 道题</i>' % _cv("%d" % it["n"])) if need_n else ""
            rows.append('<div class="dr%s"><i class="nm">%s%s</i>'
                        '<span class="ax"><b class="mk" style="--x:%s%%"></b></span>'
                        '<span class="v">%s</span></div>'
                        % (" ac" if _accent(spec, it) else "",
                           esc(it["label"]), nlab, x, _cv(_fmt(v, spec))))
        cap = ('<i class="pt">%s</i>' % esc(p["title"])) if p.get("title") else ""
        ends = ('<div class="ends"><span>%s</span><span>%s</span></div>'
                % (_cv(_fmt(lo, spec)), _cv(_fmt(hi, spec))))
        out.append('<div class="pn">%s%s%s</div>' % (cap, "".join(rows), ends))
    return _frame(spec, '<div class="pns">%s</div>' % "".join(out), "dotplot")


# ================================================================ 三 · dotrange 点估计与区间
# 一个数，加上它的不确定范围。零线单独画一条——「区间压着零」是这张图唯一要说的事。
def _dotrange(spec, facts):
    its = _items(spec, facts)
    trip = []
    for i, it in enumerate(its):
        w = "dotrange[%d]" % i
        trip.append((it, _trace(it, "value", facts, w),
                     _trace(it, "lo", facts, w), _trace(it, "hi", facts, w)))
    lo = min([t[2] for t in trip] + ([0.0] if spec.get("zero", True) else []))
    hi = max([t[3] for t in trip] + ([0.0] if spec.get("zero", True) else []))
    pad = (hi - lo) * 0.12 or 1.0
    lo, hi = lo - pad, hi + pad
    span = hi - lo

    def px(v):
        return _pct(100.0 * (v - lo) / span)

    rows = []
    for it, v, a, b in trip:
        rows.append(
            '<div class="rr%s"><i class="nm">%s</i>'
            '<span class="ax"><u class="rg" style="--a:%s%%;--b:%s%%"></u>'
            '<b class="mk" style="--x:%s%%"></b></span>'
            '<span class="v">%s</span></div>'
            % (" ac" if _accent(spec, it) else "", esc(it["label"]),
               px(a), _pct(100.0 * (b - a) / span), px(v), _cv(_fmt(v, spec))))
    # 零线走**覆盖层**，不直接定位在行上。
    # 直接定位要写成 calc(var(--x) * (100% − 9em) / 100%)，而 CSS 的 calc 不许除以百分比，
    # 那一句会被整条丢掉——线不出现，页面照样构建成功，是最难查的一类失效。
    # 覆盖层与行共用同一套网格列，百分比因此直接落在轴那一列里，不需要任何 calc。
    zero = ""
    if spec.get("zero", True) and lo < 0 < hi:
        zero = ('<div class="ovl"><span class="ovt">'
                '<u class="z0" style="left:%s%%"></u>'
                '<i class="zl" style="left:%s%%">%s</i></span></div>'
                % (px(0), px(0), _cv("0")))
    ends = ('<div class="ends"><span>%s</span><span>%s</span></div>'
            % (_cv(_fmt(lo, spec)), _cv(_fmt(hi, spec))))
    return _frame(spec, '<div class="rgs">%s%s%s</div>'
                  % (zero, "".join(rows), ends), "dotrange")


# ================================================================ 四 · slope 斜率图
# 两个时点/两批之间谁涨谁跌。**七种标记里唯一真需要 SVG 的一种**（要画斜线）。
# 文字仍在 HTML：左右两端的名字与读数是 SVG 外面的两列。
def _slope(spec, facts):
    its = _items(spec, facts)
    pairs = []
    for i, it in enumerate(its):
        w = "slope[%d]" % i
        pairs.append((it, _trace(it, "a", facts, w), _trace(it, "b", facts, w)))
    vs = [v for _, a, b in pairs for v in (a, b)]
    lo, hi = min(vs), max(vs)
    pad = (hi - lo) * 0.15 or 1.0
    lo, hi = lo - pad, hi + pad
    H, W = 210.0, 100.0

    def y(v):
        return H - (v - lo) / (hi - lo) * H

    lines, la, lb = [], [], []
    for it, a, b in pairs:
        ac = _accent(spec, it)
        lines.append('<line class="sl%s" x1="0" y1="%.2f" x2="%.2f" y2="%.2f"/>'
                     % (" ac" if ac else "", y(a), W, y(b)))
        lines.append('<rect class="sm%s" x="-2.4" y="%.2f" width="4.8" height="4.8"/>'
                     % (" ac" if ac else "", y(a) - 2.4))
        lines.append('<rect class="sm%s" x="%.2f" y="%.2f" width="4.8" height="4.8"/>'
                     % (" ac" if ac else "", W - 2.4, y(b) - 2.4))
        cls = " ac" if ac else ""
        la.append('<i class="%s" style="--y:%s%%">%s<span>%s</span></i>'
                  % ("le" + cls, _pct(100.0 * y(a) / H), esc(it["label"]),
                     _cv(_fmt(a, spec))))
        lb.append('<i class="%s" style="--y:%s%%"><span>%s</span></i>'
                  % ("le" + cls, _pct(100.0 * y(b) / H), _cv(_fmt(b, spec))))
    svg = ('<svg class="sp" viewBox="0 0 %g %g" preserveAspectRatio="none"'
           ' aria-hidden="true">%s</svg>' % (W, H, "".join(lines)))
    heads = ('<div class="shd"><span>%s</span><span>%s</span></div>'
             % (esc(spec.get("left_label", "")), esc(spec.get("right_label", ""))))
    body = ('%s<div class="sgrid"><div class="lft">%s</div>%s'
            '<div class="rgt">%s</div></div>'
            % (heads, "".join(la), svg, "".join(lb)))
    return _frame(spec, body, "slope")


# ================================================================ 五 · swimlane 事件泳道
# 一条序列按类别摊成几条泳道：一眼看出「哪一段在原地打转」。
# `spans` 是背景区间标注——运行实录那句「前 19 步在摸这个库有什么」就是靠它变成图的。
def _swimlane(spec, facts):
    n = int(spec.get("n") or 0)
    if n < 2:
        raise SpecError("swimlane 要 n ≥ 2")
    lanes = spec.get("lanes")
    if not isinstance(lanes, list) or not lanes:
        raise SpecError("swimlane 要 lanes")
    keys = [l["key"] for l in lanes]
    if len(set(keys)) != len(keys):
        raise SpecError("swimlane 的 lane key 有重复：%s" % keys)
    evs = spec.get("events") or []
    if facts is not None:
        p = spec.get("events_source")
        if not p:
            raise SpecError("swimlane 没有 events_source：事件序列必须能溯回事实源")
        got = resolve(facts, p)
        if len(got) != len(evs):
            raise SpecError("swimlane 事件数与事实源不符：规格 %d 条，%s 是 %d 条"
                            % (len(evs), p, len(got)))
    seen = set()
    marks = {k: [] for k in keys}
    for e in evs:
        k = e["lane"]
        if k not in marks:
            raise SpecError("swimlane 事件落在未声明的泳道 %s" % k)
        x = int(e["x"])
        if not 0 <= x < n:
            raise SpecError("swimlane 事件位置 %d 越界（共 %d）" % (x, n))
        seen.add(x)
        marks[k].append('<b class="mk" style="--x:%s%%" data-x="%d"></b>'
                        % (_pct(100.0 * x / (n - 1)), x))
    miss = sorted(set(range(n)) - seen)
    if miss:
        raise SpecError("swimlane 有 %d 个位置没有事件（如 %s）；序列必须铺满，"
                        "缺口会被读成「这几步没记账」" % (len(miss), miss[:6]))
    # 区间标注与游标同样走覆盖层（理由见 dotrange 的零线）。
    spans = []
    for s in spec.get("spans") or ():
        a, b = int(s["from"]), int(s["to"])
        spans.append('<u class="sn" style="left:%s%%;width:%s%%"></u>'
                     % (_pct(100.0 * a / (n - 1)), _pct(100.0 * (b - a) / (n - 1))))
        if s.get("label"):
            spans.append('<i class="snl" style="left:%s%%">%s</i>'
                         % (_pct(100.0 * a / (n - 1)), esc(s["label"])))
    rows = []
    for l in lanes:
        cnt = len(marks[l["key"]])
        rows.append('<div class="lane%s"><i class="nm">%s</i>'
                    '<span class="trk">%s</span><span class="v">%s</span></div>'
                    % (" zero" if not cnt else "", esc(l["label"]),
                       "".join(marks[l["key"]]), _cv("%d" % cnt)))
    # 游标由页内脚本推着走（回放到第几步，它就落在第几步）。构建期一律停在第 0 步，
    # 脚本没跑起来时它就停在那儿——不预先摆到中间冒充「正在播」。
    cur = ('<u class="cur" id="%s" style="left:0%%"></u>' % esc(spec["cursor_id"])) \
        if spec.get("cursor_id") else ""
    ovl = ('<div class="ovl"><span class="ovt">%s%s</span></div>'
           % ("".join(spans), cur)) if (spans or cur) else ""
    ends = ('<div class="ends"><span>%s</span><span>%s</span></div>'
            % (esc(spec.get("first_label", "")), esc(spec.get("last_label", ""))))
    return _frame(spec, '<div class="lns">%s%s%s</div>'
                  % (ovl, "".join(rows), ends), "swimlane")


# ================================================================ 六 · chain 链环
# 定长序列的逐环状态。校验页用它把「浏览器现算」变成看得见的一格一格：
# 每核过一条，对应那一格转朱砂。状态由页内脚本写 data-ok，构建期一格都不许预先点亮。
def _chain(spec, facts):
    n = int(spec.get("n") or 0)
    if n < 1:
        raise SpecError("chain 要 n ≥ 1")
    if facts is not None:
        p = spec.get("n_source")
        if not p:
            raise SpecError("chain 没有 n_source：环数必须能溯回事实源")
        got = resolve(facts, p)
        if not _same(n, got):
            raise SpecError("chain 环数与事实源不符：规格 %d，%s 是 %r" % (n, p, got))
    box = ' id="%s"' % esc(spec["box_id"]) if spec.get("box_id") else ""
    links = "".join('<b class="lnk" data-i="%d" data-ok=""></b>' % i for i in range(n))
    st = ('<p class="cst" id="%s">%s</p>'
          % (esc(spec["status_id"]), esc(spec.get("status_init", "")))) \
        if spec.get("status_id") else ""
    return _frame(spec, '<div class="lnks"%s>%s</div>%s' % (box, links, st), "chain")


# ================================================================ 七 · coverage 覆盖格
# 二维（库 × 年）有没有、有多少。馆藏页用它一眼交代「哪几年是空的」。
def _coverage(spec, facts):
    cols = spec.get("cols")
    rows = spec.get("rows")
    if not cols or not rows:
        raise SpecError("coverage 要 cols 与 rows")
    nc = len(cols)
    out = []
    for ri, r in enumerate(rows):
        cells = r.get("cells")
        if len(cells) != nc:
            raise SpecError("coverage 第 %d 行 %d 格，列头 %d 个" % (ri, len(cells), nc))
        if facts is not None:
            p = (r.get("source") or {}).get("cells") if isinstance(r.get("source"), dict) \
                else r.get("source")
            if not p:
                raise SpecError("coverage 第 %d 行没有 source" % ri)
            got = resolve(facts, p)
            if list(got) != list(cells):
                raise SpecError("coverage 第 %d 行与事实源不符（%s）" % (ri, p))
        cs = []
        for v in cells:
            v = float(v)
            cs.append('<b class="%s" style="--v:%.3f"></b>'
                      % ("hot" if v >= 1.0 and r.get("hot") else "", max(0.0, min(1.0, v))))
        cs = "".join(cs)
        note = ('<span class="v">%s</span>' % _cv(r["value"])) if r.get("value") else ""
        out.append('<div class="cr"><i class="nm">%s</i><span class="cells">%s</span>%s</div>'
                   % (esc(r["label"]), cs, note))
    ends = ('<div class="ends"><span>%s</span><span>%s</span></div>'
            % (_cv(str(cols[0])), _cv(str(cols[-1]))))
    return _frame(spec, '<div class="cvr">%s%s</div>' % ("".join(out), ends), "coverage")


# ================================================================ 八 · strip 一维散点带
# 一堆数摊成一排刻度，其中一根标出来。「把名单打乱重算两百次，真实那次落在哪」
# 这句话除了摆出这两百根刻度，没有别的办法讲清楚。
#
# **本标记会自己算真实值的位次并显示出来**，不接受规格里手写位次：
# 「落在中间」还是「落在尾巴上」是这张图唯一要回答的事，让它由数据算，
# 免得图里两百根刻度堆在左边、图注却写着「不够特别」。
#
# 位次口径必须由 `tail` 显式指定，不给默认值。这不是吹毛求疵——同一堆数按
# 「比它更低的有几个」数出来是 7，按「绝对值比它更大的有几个」数出来是 21，
# 两个数都对，但页面上只要出现另一套，就是同页两套口径。
#
# 给了 `p` 与 `p_source` 时，本标记会**用自己数出来的尾部反推那个 p**，
# 对不上即构建失败：图上画的和账本里记的必须是同一次计算，
# 而不是「看起来差不多」。判据取自引擎 `shijie/metrics/diagnostics.py` 的
# `p_value = min(1, 2 × min(单侧尾部))`，单侧尾部 = (计数 + 1) / (n + 1)。
TAILS = {"low": "比真实那一次更低", "high": "比真实那一次更高",
         "abs": "比真实那一次离零更远"}


def _tail_count(vals, act, tail):
    if tail == "low":
        return sum(1 for v in vals if v <= act)
    if tail == "high":
        return sum(1 for v in vals if v >= act)
    return sum(1 for v in vals if abs(v) >= abs(act))


def _strip(spec, facts):
    vals = spec.get("values")
    if not isinstance(vals, list) or len(vals) < 2:
        raise SpecError("strip 的 values 至少两个")
    if facts is not None:
        p = spec.get("values_source")
        if not p:
            raise SpecError("strip 没有 values_source")
        got = list(resolve(facts, p))
        if len(got) != len(vals) or any(not _same(a, b) for a, b in zip(vals, got)):
            raise SpecError("strip 的 values 与事实源 %s 不符" % p)
    act = spec.get("actual")
    if act is not None and facts is not None:
        ap = spec.get("actual_source")
        if not ap:
            raise SpecError("strip 有 actual 却没有 actual_source")
        if not _same(act, resolve(facts, ap)):
            raise SpecError("strip 的 actual 与事实源 %s 不符" % ap)
    lo, hi = min(vals + ([act] if act is not None else [])), \
        max(vals + ([act] if act is not None else []))
    pad = (hi - lo) * 0.06 or 1.0
    lo, hi = lo - pad, hi + pad

    def px(v):
        return _pct(100.0 * (v - lo) / (hi - lo))

    ticks = "".join('<b class="tk" style="--x:%s%%"></b>' % px(v) for v in vals)
    act_h, rank_h = "", ""
    if act is not None:
        ticks += '<b class="mk ac" style="--x:%s%%"></b>' % px(act)
        tail = spec.get("tail")
        if tail not in TAILS:
            raise SpecError("strip 有 actual 就必须指定 tail（%s 三选一）"
                            % "、".join(TAILS))
        cnt = _tail_count(vals, act, tail)
        n = len(vals)
        # 反推账本里那个 p：对不上说明图与账本讲的不是同一次计算
        if spec.get("p") is not None:
            if facts is not None and not spec.get("p_source"):
                raise SpecError("strip 给了 p 却没给 p_source")
            if facts is not None and not _same(spec["p"], resolve(facts, spec["p_source"])):
                raise SpecError("strip 的 p 与事实源 %s 不符" % spec["p_source"])
            back = min(1.0, 2.0 * (cnt + 1) / (n + 1))
            if abs(back - spec["p"]) > 1e-9:
                raise SpecError(
                    "strip 数出来的尾部反推不出账本里那个数：%s 侧 %d/%d 反推 %.6f，"
                    "账本是 %.6f。图和账本讲的不是同一次计算，先查口径别改图。"
                    % (tail, cnt, n, back, spec["p"]))
        act_h = ('<i class="al" style="--x:%s%%">%s</i>'
                 % (px(act), esc(spec.get("actual_label", "真实那一次"))))
        rank_h = ('<p class="rk">%s 次里，只有 %s 次算出的数%s。</p>'
                  % (_cv("%d" % n), _cv("%d" % cnt), TAILS[tail]))
    ends = ('<div class="ends"><span>%s</span><span>%s</span></div>'
            % (_cv(_fmt(lo, spec)), _cv(_fmt(hi, spec))))
    return _frame(spec, '<div class="stp">%s%s%s</div>%s'
                  % (act_h, ticks, ends, rank_h), "strip")


_RENDER = {"bar": _bar, "dotplot": _dotplot, "dotrange": _dotrange, "slope": _slope,
           "swimlane": _swimlane, "chain": _chain, "coverage": _coverage, "strip": _strip}
assert set(_RENDER) == set(MARKS)


# ================================================================ 入口
def render(spec, facts=None):
    """规格 → Chart(html, numbers, mark)。

    spec 可以是 dict 或 JSON 字符串（Agent 侧多半直接给字符串）。
    facts 是事实源那份 dict；给了就逐点溯源核对，**站点构建一律要给**。
    """
    if isinstance(spec, (str, bytes)):
        spec = json.loads(spec)
    if not isinstance(spec, dict):
        raise SpecError("规格要是一个对象，拿到的是 %s" % type(spec).__name__)
    mark = spec.get("mark")
    if mark not in _RENDER:
        # 不静默跳过：认不出的标记就是画不出来，让它当场失败，别在页面上留个空洞。
        raise SpecError("认不出的图形 %r，本层只有：%s" % (mark, "、".join(MARKS)))
    html = _RENDER[mark](spec, facts)
    return Chart(html, _numbers_in(html), mark)


# ================================================================ 样式
# 继承机构层档案体：墨与三档灰、朱砂稀缺、无卡片无圆角、字重只 400/700。
# 标记一律是**方块与线**，不是圆点——`border-radius` 在 desk.assert_no_card 里只许为 0，
# 而这一档的形制本来也是活字与文武线，圆点是另一套语言。
CSS = """
/* ── 图：统一外框 ───────────────────────────────── */
.ch{margin:22px 0 0;padding:0}
.ch .ct{display:block;font:700 15px/1.7 var(--sans);letter-spacing:.06em;color:var(--tx)}
.ch .cn{margin:10px 0 0;font:400 14px/1.8 var(--sans);color:var(--tx3);max-width:40em}
.ch .ends{display:flex;justify-content:space-between;margin-top:6px;
 font:400 12.5px/1.6 var(--sans);color:var(--tx3);letter-spacing:.08em}
.ch .nm{font-style:normal;font-size:16px;line-height:1.5;color:var(--tx)}
.ch .v{font-family:var(--mono);font-variant-numeric:tabular-nums;font-size:14.5px;
 color:var(--tx);text-align:right}
.ch .cv{font-style:normal}
.ch .mk{background:var(--mo)}
.ch .ac .nm,.ch .ac .cv{color:var(--zhutx)}
.ch .ac .mk{background:var(--zhu)}

/* ── 一 bar：行内条形 ───────────────────────────── */
.ch.bar .bars{margin-top:12px}
.ch.bar .br,.ch.bar .bhd{display:grid;grid-template-columns:12em minmax(0,1fr) 3.6em;
 gap:0 16px;align-items:center;padding:7px 0}
.ch.bar .bhd{padding-bottom:7px;border-bottom:1px solid var(--rule2);color:var(--tx3);
 font-family:var(--sans);font-size:13.5px}
.ch.bar .br{border-bottom:1px solid var(--rule2)}
.ch.bar .br:last-child{border-bottom:0}
.ch.bar .trk{position:relative;display:block;height:12px}
.ch.bar .trk .mk{position:absolute;top:0;bottom:0;left:0;width:var(--w);opacity:.55}
.ch.bar .br.zero .nm,.ch.bar .br.zero .v{color:var(--tx3)}

/* ── 二 dotplot：点阵小倍数 ─────────────────────── */
.ch.dotplot .pns{display:grid;gap:26px 34px;margin-top:14px;
 grid-template-columns:repeat(auto-fit,minmax(19em,1fr))}
.ch.dotplot .pt{display:block;font-style:normal;font:400 13.5px/1.7 var(--sans);
 letter-spacing:.1em;color:var(--tx2);padding-bottom:8px;border-bottom:1px solid var(--rule)}
.ch.dotplot .dr{display:grid;grid-template-columns:minmax(0,1fr) 7.4em 3.4em;
 gap:0 12px;align-items:center;padding:8px 0;border-bottom:1px solid var(--rule2)}
.ch.dotplot .dr:last-of-type{border-bottom:0}
.ch.dotplot .nm{font-size:14.5px;line-height:1.5}
.ch.dotplot .n{display:block;font-style:normal;font:400 12.5px/1.5 var(--sans);
 color:var(--tx3)}
.ch.dotplot .ax{position:relative;display:block;height:13px;border-bottom:1px solid var(--rule)}
.ch.dotplot .ax .mk{position:absolute;bottom:-3.5px;left:var(--x);
 width:7px;height:7px;margin-left:-3.5px}
.ch.dotplot .v{font-size:13.5px}

/* ── 覆盖层：跨行的竖线与区间底纹 ─────────────────
   零线、区间标注、回放游标都要**横向对齐轨道列、纵向跨过所有行**。
   直接定位得写 calc(var(--x) * (100% − 9em) / 100%)，而 calc 不许除以百分比，
   那一句会被整条丢掉：线不出现，构建照样成功。所以改成一层与行**共用同一套网格列**
   的覆盖层，把标记放进它的第二列，百分比于是直接落在轨道上，一处 calc 都不需要。
   --cl / --cr 是那一行左右两列的宽度，各 mark 自己定义。 */
.ch .ovl{position:absolute;top:0;bottom:22px;left:0;right:0;display:grid;
 grid-template-columns:var(--cl) minmax(0,1fr) var(--cr);gap:0 var(--cg);
 pointer-events:none;z-index:0}
.ch .ovt{grid-column:2;position:relative;display:block}

/* ── 三 dotrange：点估计与区间 ──────────────────── */
.ch.dotrange .rgs{position:relative;margin-top:14px;--cl:9em;--cr:5.6em;--cg:16px}
.ch.dotrange .rr{display:grid;grid-template-columns:var(--cl) minmax(0,1fr) var(--cr);
 gap:0 var(--cg);align-items:center;padding:11px 0;position:relative;z-index:1}
.ch.dotrange .ax{position:relative;display:block;height:15px}
.ch.dotrange .rg{position:absolute;top:7px;height:1px;left:var(--a);width:var(--b);
 background:var(--tx2)}
.ch.dotrange .ax .mk{position:absolute;top:3.5px;left:var(--x);
 width:8px;height:8px;margin-left:-4px}
.ch.dotrange .z0{position:absolute;top:0;bottom:0;width:1px;background:var(--rule)}
.ch.dotrange .zl{position:absolute;bottom:-20px;font-style:normal;
 font:400 12.5px/1.6 var(--sans);color:var(--tx3);transform:translateX(-50%)}
.ch.dotrange .ends{position:relative;z-index:1;margin-top:22px}

/* ── 四 slope：斜率图（唯一用 SVG 的一种） ────────── */
.ch.slope .shd{display:flex;justify-content:space-between;margin-top:12px;
 padding-bottom:8px;border-bottom:1px solid var(--rule);
 font:400 13px/1.6 var(--sans);letter-spacing:.1em;color:var(--tx3)}
.ch.slope .sgrid{display:grid;grid-template-columns:11em minmax(0,1fr) 4.2em;
 gap:0 14px;align-items:stretch;margin-top:10px}
.ch.slope .sp{display:block;width:100%;height:210px}
.ch.slope .sl{stroke:var(--tx2);stroke-width:1;fill:none;vector-effect:non-scaling-stroke}
.ch.slope .sl.ac{stroke:var(--zhu);stroke-width:2}
.ch.slope .sm{fill:var(--tx2)}
.ch.slope .sm.ac{fill:var(--zhu)}
.ch.slope .lft,.ch.slope .rgt{position:relative;height:210px}
.ch.slope .le{position:absolute;top:var(--y);left:0;right:0;font-style:normal;
 font:400 14px/1.4 var(--sans);color:var(--tx2);transform:translateY(-50%)}
.ch.slope .lft .le{text-align:right}
.ch.slope .le.ac{color:var(--zhutx)}
.ch.slope .le span{font-family:var(--mono);font-variant-numeric:tabular-nums;
 font-size:13px;margin-left:8px}
.ch.slope .rgt .le span{margin:0}

/* ── 五 swimlane：事件泳道 ─────────────────────── */
.ch.swimlane .lns{position:relative;margin-top:26px;--cl:8.4em;--cr:2.6em;--cg:14px}
.ch.swimlane .lane{display:grid;grid-template-columns:var(--cl) minmax(0,1fr) var(--cr);
 gap:0 var(--cg);align-items:center;padding:5px 0}
.ch.swimlane .nm{font-size:14.5px}
.ch.swimlane .lane.zero .nm,.ch.swimlane .lane.zero .v{color:var(--tx3)}
.ch.swimlane .trk{position:relative;display:block;height:14px;
 border-bottom:1px solid var(--rule2)}
.ch.swimlane .trk .mk{position:absolute;bottom:0;left:var(--x);
 width:5px;height:9px;margin-left:-2.5px}
.ch.swimlane .v{font-size:13.5px}
.ch.swimlane .sn{position:absolute;top:0;bottom:0;background:var(--tx3);opacity:.12}
.ch.swimlane .snl{position:absolute;top:-21px;font-style:normal;
 font:400 12.5px/1.6 var(--sans);color:var(--tx3);white-space:nowrap}
.ch.swimlane .cur{position:absolute;top:0;bottom:0;width:1px;background:var(--zhu);z-index:2}
.ch.swimlane .lane,.ch.swimlane .ends{position:relative;z-index:1}

/* ── 六 chain：链环 ────────────────────────────── */
.ch.chain .lnks{display:flex;flex-wrap:wrap;gap:4px;margin-top:14px}
.ch.chain .lnk{width:13px;height:13px;background:var(--rule);
 transition:background .18s linear}
.ch.chain .lnk[data-ok='1']{background:var(--zhu)}
.ch.chain .lnk[data-ok='0']{background:var(--tx)}
.ch.chain .cst{margin:14px 0 0;font-size:17px;line-height:1.8;color:var(--tx2)}

/* ── 七 coverage：覆盖格 ───────────────────────── */
.ch.coverage .cvr{margin-top:14px}
.ch.coverage .cr{display:grid;grid-template-columns:10em minmax(0,1fr) 4.6em;
 gap:0 14px;align-items:center;padding:6px 0}
.ch.coverage .nm{font-size:14.5px}
.ch.coverage .cells{display:flex;gap:2px}
.ch.coverage .cells b{flex:1 1 0;height:15px;min-width:2px;background:var(--mo);
 opacity:var(--v)}
.ch.coverage .cells b.hot{background:var(--zhu)}
.ch.coverage .v{font-size:13.5px}

/* ── 八 strip：一维散点带 ──────────────────────── */
.ch.strip .stp{position:relative;height:52px;margin-top:30px;
 border-bottom:1px solid var(--rule)}
.ch.strip .tk{position:absolute;bottom:0;left:var(--x);width:1px;height:24px;
 background:var(--tx2);opacity:.42}
.ch.strip .mk{position:absolute;bottom:0;left:var(--x);width:2px;height:40px;
 margin-left:-1px}
.ch.strip .al{position:absolute;bottom:44px;left:var(--x);font-style:normal;
 font:400 12.5px/1.4 var(--sans);color:var(--zhutx);white-space:nowrap;
 transform:translateX(-50%)}
.ch.strip .ends{margin-top:6px}
.ch.strip .rk{margin:12px 0 0;font-size:17px;line-height:1.8;color:var(--tx2)}
.ch.strip .rk .cv{font-family:var(--mono);font-variant-numeric:tabular-nums}

@media (max-width:720px){
 .ch .ct{font-size:14.5px}
 .ch.bar .br,.ch.bar .bhd{grid-template-columns:7.6em minmax(0,1fr) 3.2em;gap:0 10px}
 .ch.dotplot .pns{grid-template-columns:1fr;gap:22px}
 .ch.dotplot .dr{grid-template-columns:minmax(0,1fr) 5.6em 3.2em;gap:0 8px}
 /* 覆盖层与行共用 --cl/--cr/--cg，窄屏只要改这三个变量，两边自动跟着走。 */
 .ch.dotrange .rgs{--cl:6.4em;--cr:5em;--cg:10px}
 .ch.slope .sgrid{grid-template-columns:7.4em minmax(0,1fr) 3.6em;gap:0 8px}
 .ch.slope .le{font-size:13px}
 .ch.swimlane .lns{--cl:6em;--cr:2.4em;--cg:10px}
 .ch.coverage .cr{grid-template-columns:6.6em minmax(0,1fr) 4em;gap:0 10px}
}
"""


def zhu_selectors(css):
    """CSS 里所有用到朱砂的选择器，逐条拆开。

    判据与各 build 脚本那条朱砂白名单断言**同一条正则**，两边不可能理解不一致。
    注意 `var(--zhutx)` 也以 `var(--zhu` 开头，同样算进来——朱砂纪律管的是这个颜色族。
    """
    out = set()
    nc = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for m in re.finditer(r"([^{}]+)\{[^{}]*var\(--zhu", nc):
        for one in m.group(1).strip().split(","):
            one = one.strip()
            if one and not one.startswith("@"):
                out.add(one)
    return out


ZHU_SELECTORS |= zhu_selectors(CSS)


if __name__ == "__main__":
    # 自检：七种标记各渲一张，并证明溯源判定真的拦得住手写的数。
    facts = {"type_counts": {"QUERY": 22, "VERIFY": 8, "EXEC": 0},
             "estimate": {"beta": -0.004836, "ci": [-0.011341, 0.001669]},
             "n_events": 4, "evs": [0, 1, 2, 3],
             "g": {"a": -0.30, "b": -0.40}, "cov": [1, 1, 0.4]}
    specs = [
        {"mark": "bar", "title": "它做过哪几类动作", "fmt": "{:.0f}",
         "items": [{"label": "查数据", "value": 22, "source": "type_counts.QUERY"},
                   {"label": "做检查", "value": 8, "source": "type_counts.VERIFY"},
                   {"label": "跑自己写的代码", "value": 0, "source": "type_counts.EXEC"}]},
        {"mark": "dotplot", "require_n": True, "fmt": "{:.2f}",
         "panels": [{"title": "说有其实没有", "lo": 0, "hi": 1,
                     "items": [{"label": "实界", "value": 22, "n": 8,
                                "source": {"value": "type_counts.QUERY",
                                           "n": "type_counts.VERIFY"}}]}]},
        {"mark": "dotrange", "fmt": "{:.4f}",
         "items": [{"label": "第二版设定", "value": -0.004836,
                    "lo": -0.011341, "hi": 0.001669,
                    "source": {"value": "estimate.beta", "lo": "estimate.ci.0",
                               "hi": "estimate.ci.1"}}]},
        {"mark": "slope", "left_label": "头一批", "right_label": "第二批", "fmt": "{:.2f}",
         "items": [{"label": "实界", "a": -0.30, "b": -0.40,
                    "source": {"a": "g.a", "b": "g.b"}}]},
        {"mark": "swimlane", "n": 4, "events_source": "evs",
         "lanes": [{"key": "Q", "label": "查数据"}, {"key": "V", "label": "做检查"}],
         "events": [{"x": 0, "lane": "Q"}, {"x": 1, "lane": "Q"},
                    {"x": 2, "lane": "V"}, {"x": 3, "lane": "V"}],
         "spans": [{"from": 0, "to": 1, "label": "在摸库"}]},
        {"mark": "chain", "n": 4, "n_source": "n_events"},
        {"mark": "coverage", "cols": [2002, 2003, 2004],
         "rows": [{"label": "政府工作报告", "cells": [1, 1, 0.4], "source": "cov"}]},
    ]
    for s in specs:
        c = render(s, facts)
        print("%-9s  %5d 字节  数字 %s" % (c.mark, len(c.html), sorted(c.numbers)))
    # 溯源必须拦得住手写的数
    bad = dict(specs[0])
    bad["items"] = [{"label": "查数据", "value": 99, "source": "type_counts.QUERY"}]
    try:
        render(bad, facts)
        raise SystemExit("溯源判定没拦住手写的数——这一层白做了")
    except SpecError as e:
        print("溯源拦截  %s" % e)
    # 认不出的标记必须当场失败，不许静默留个空洞
    try:
        render({"mark": "piechart", "items": []}, facts)
        raise SystemExit("认不出的标记被静默放过了")
    except SpecError as e:
        print("未知标记  %s" % e)
    print("七种标记自检通过")

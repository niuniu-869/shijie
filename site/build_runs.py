#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实界智库 · 机构层运行总目与逐次运行的四页（→ dist/runs/）。

    /runs/                       总目：全库每一次运行都在这张表上
    /runs/<登记号>/              这一次运行：档案头 + 全程概览 + 三个去处
    /runs/<登记号>/log/          过程：逐条回放、它在摸什么、做过哪几类动作
    /runs/<登记号>/result/       结果：算出来的数、它做过的检查、裁决
    /runs/<登记号>/check/        校验：整本账在读者自己的浏览器里重算一遍

用法：
    python3 site/build_runs.py                 全库 106 条，共 425 页
    python3 site/build_runs.py --only <登记号>  只出这一条的四页（迭代用，总目仍会重出）

—— 页面只认 schema，不认某一条运行（2026-08-07 接口化）——

在这一版之前，本文件把主展那一条运行**焊死在模块级全局量**上（D/EV/N/VD/PB/EST…），
叙事文案按它一条的故事写死，另有六处断言直接断言它的取值。表现是：注册表里 106 条
运行只有一条点得进去，放开第二条就崩在 `IndexError` 上——不是数据不齐，是页面在替
数据讲故事。

现在页面按契约 `docs/design/api-schema-v1.md` 的 RunDetail 渲染，数据源是
`site/data/ledger/<登记号>.json`（make_ledger.py --all 逐条产出）。契约第一条是
**缺数照实**，落到页面上就是：

    没有 placebo 明细（脚本轨）        →  「打乱重算两百次」整节不画
    没有四道关诊断（对答案的那些）      →  换成「它做过的检查」，不拿别的框套
    没有提出假设这一步（批次轨参照臂）  →  摸索段照实写「这条没有立题这一步」
    一条账本装着一批任务（批次轨）      →  逐成员分列，绝不合成一个分数

**署名分层是红线**：脚本轨、不带模型的参照算法，页面上一个字都不许写成
「AI 研究员自己做的」。这一层由 `byline()` 一处出，`_assert_byline()` 兜底。

—— 事实源 ——

    site/data/registry.json        全库清点（make_registry.py）
    site/data/ledger/<登记号>.json  逐条运行的账本现算（make_ledger.py --all）

页面不硬编码任何计数、指纹或结论。图一律经 `charts.py` 声明式渲染，
每个数据点带 source，构建期逐个回事实源核对，对不上即构建失败。
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "analysis"))
import charts  # noqa: E402
import desk  # noqa: E402
import fonts as _fonts  # noqa: E402
import make_ledger as _ml  # noqa: E402  （字段人话、中文数字：与账本复述同一套说法）
import make_registry as _mr  # noqa: E402  （登记号复算）

DATA = os.path.join(HERE, "data")
LEDGER_DIR = os.path.join(DATA, "ledger")
REG = json.load(open(os.path.join(DATA, "registry.json"), encoding="utf-8"))
GLYPHS = json.load(open(os.path.join(HERE, "glyphs.json"), encoding="utf-8"))
SJ = desk.masthead_glyph(GLYPHS)

BY_CODE = {e["code"]: e for e in REG["entries"]}
assert len(BY_CODE) == len(REG["entries"]), "登记号撞号"
# 主展：首页第七期下钻的那一条，也是 build_home / build_repro / qa.py 读的那一份。
# 它在本文件里**只影响两处措辞**（封面的「要报第七期」与它的 desc），其余一视同仁。
MAIN_CODE = _mr.code_of(json.load(
    open(os.path.join(DATA, "ledger_data.json"), encoding="utf-8"))["run_id"])
assert MAIN_CODE in BY_CODE


# ================================================================ 组页
def _split_num(s):
    """登记号这类串在白名单里的实际形态。

    `desk.NUM_RE` 允许负号打头，所以 `2026-0802-072987` 在可见文本里会被切成
    `2026` / `-0802` / `-072987` 三个 token，而不是一个。登记号是从 run_id 现算的，
    逐个登记名正言顺；但**必须按它真正被切成的形状登记**，凭直觉写整串是登不上的。
    """
    return re.findall(desk.NUM_RE, s)


class Page(object):
    """一页的累加器：数字白名单、图、CSS、脚本。"""

    def __init__(self, subdir, current, crumbs, toc_sections, views=()):
        self.subdir = subdir
        self.current = current
        self.crumbs = crumbs
        self.views = views
        self.toc_sections = toc_sections
        self.allowed = set()
        self.css = ""
        self.script = ""
        self.zhu = set(charts.ZHU_SELECTORS) | ZHU_PAGE
        # 内联数据块与它渲染出来的文本。**按页各存一份，不放模块级全局**：
        # 全局那一份会被上一页留下的值污染，表现为总目页去扫过程页的事件文案，
        # 报一堆跟本页无关的未登记数字。
        self.rd_json = ""
        self.ev_text = ""

    def rd(self, payload, ev_text=""):
        """内联数据块（<script type="application/json">）。不参与字形子集与文案扫描。"""
        self.rd_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        assert "</script" not in self.rd_json
        self.ev_text = ev_text
        return '<script type="application/json" id="rd">%s</script>' % self.rd_json

    def reg(self, *ss):
        for s in ss:
            self.allowed.add(str(s))
        return ss[0] if len(ss) == 1 else None

    def n_(self, v, fmt="{:,}"):
        return self.reg(fmt.format(v))

    def code(self, c):
        """登记号：等宽显示，并按它真正被切成的 token 登记。"""
        self.reg(*_split_num(c))
        return '<span class="cd">%s</span>' % c

    def tx(self, text):
        """账本原文照录的整段（题目原文、事件文案）：其中的数字随文登记。

        **只给逐字来自事实源的文本用**。页面自己组的句子一律逐个 `n_()` 登记——
        对那些句子放开随文登记，等于把「页面上不许有手写死数」这条守卫关掉。
        """
        self.reg(*re.findall(desk.NUM_RE, text))
        return text

    def chart(self, spec, facts):
        ch = charts.render(spec, facts)
        self.allowed |= ch.numbers
        return ch.html

    def emit(self, title, desc, eye, h1, lede, body, tail=""):
        toc = desk.toc(self.toc_sections, current=self.current, back=("/", "← 回要报"))
        head = ('<div class="eyebrow">%s</div>\n<h1>%s</h1>\n<p class="lede">%s</p>'
                % (eye, h1, lede)) if eye else ""
        # 顶栏在 .pg 之外：它要横贯整个视口，进了 880px 的正文列就缩成一条窄带。
        full = ('%s\n<div class="pg">\n%s\n<div class="wrap">\n%s\n%s\n'
                '<div class="ww2"></div>\n%s\n</div>\n</div>%s'
                % (desk.deskbar(SJ, self.current, self.crumbs, self.views), toc, head, body,
                   desk.footer(self.current), tail))
        css = desk.CSS + charts.CSS + PAGE_CSS + self.css
        html, scan, st = desk.page(title=title, description=desc, body=full,
                                   css=css, fonts_mod=_fonts, script=self.script)
        self._check(html, scan, css, st)
        desk.write(self.subdir, html)
        return html

    def _check(self, html, scan, css, st):
        # 禁用词的扫描面：成品全文减去两块二进制/数值载荷——内嵌字体 base64（desk.page
        # 已剔除）与内联账本原文。43 KB 的浮点堆里必然出现 `0.0044` 这种串，扫它命中的是
        # 巧合不是口径漂移，而账本原文根本不渲染。
        # **但渲染出来的每一个字不豁免**：事件流文案虽然装在数据块里，仍拼回来一起扫。
        scan_copy = scan
        if self.rd_json and self.rd_json in scan:
            scan_copy = scan.replace(self.rd_json, " ") + self.ev_text
        # 第三块载荷：图上标记的内联坐标。一张两百根刻度的图会写出两百个
        # `style="left:21.3900%"`，其中必然有几个内含 `1.39`、`0.0044` 这种串——
        # 那是旧口径守卫表里的数字，命中的却是坐标里的巧合，不是口径漂移。
        # **只抹掉内联样式里的数字，不整块跳过**：`box-shadow` 一类的构建卫生守卫
        # 仍要在内联样式里查得到，整块跳过等于把那条也放行了。
        scan_copy = re.sub(r'style="([^"]*)"',
                           lambda m: 'style="%s"' % re.sub(r"[\d.]+", "#", m.group(1)),
                           scan_copy)
        desk.scan_no_banned(scan_copy, "pub")
        desk.scan_no_external(scan)
        desk.scan_no_f1_path(scan)
        desk.assert_links_live(scan)
        desk.assert_no_jargon(desk.visible_text(html) + " " + self.ev_text)
        desk.assert_css_wellformed(css)
        desk.assert_no_card(css)
        desk.assert_font_weights(css)
        desk.assert_transition_whitelist(css)
        desk.assert_numbers(html + "<p>" + self.ev_text + "</p>", self.allowed, source="")
        # 朱砂稀缺：只许落在登记过的选择器上
        for sel in re.finditer(r"([^{}]+)\{[^{}]*var\(--zhu", desk.css_rules(css)):
            for one in sel.group(1).strip().split(","):
                one = one.strip()
                assert one in self.zhu, "朱砂用在白名单外的选择器：%r" % one
        assert html.count('id="notes"') == 1 and html.count('class="foot"') == 1
        assert html.count('class="dbar"') == 1, "顶栏必须唯一"
        assert html.count("@font-face") == 2 and "SIL Open Font License" in html
        assert st["family"].endswith("SC")
        left = re.findall(r"__[A-Z][A-Z0-9]*__", html)
        assert not left, "未替换占位符：%s" % sorted(set(left))


# ================================================================ 页面级 CSS
PAGE_CSS = """
.eyebrow{margin:34px 0 0;font:700 15px/1.6 var(--sans);letter-spacing:.2em;color:var(--tx2)}
h1{margin:10px 0 0}
.lk{border-bottom:1px solid var(--rule)}
.qz{margin:20px 0 0;padding-left:16px;border-left:2px solid var(--rule);
 font-size:17.5px;line-height:1.9;color:var(--tx2);max-width:40em}
.qz i{font-style:normal;display:block;font:400 12.5px/1.6 var(--sans);
 letter-spacing:.28em;color:var(--tx3);margin-bottom:6px}
.cd{font-family:var(--mono);font-variant-numeric:tabular-nums;letter-spacing:.02em}

/* 档案头：登记号那一栏。无卡片，靠上下两条线与字号分层。 */
.arch{display:grid;grid-template-columns:repeat(auto-fit,minmax(9.5em,1fr));
 gap:20px 26px;margin-top:22px;padding:18px 0;
 border-top:1px solid var(--mo);border-bottom:1px solid var(--rule)}
.arch div{min-width:0}
.arch i{display:block;font-style:normal;font:400 12.5px/1.6 var(--sans);
 letter-spacing:.18em;color:var(--tx3)}
.arch b{display:block;margin-top:5px;font-size:19px;font-weight:400;line-height:1.5;
 word-break:break-all}
.arch b.zh{color:var(--zhutx);font-weight:700}

/* 三个去处：不是卡片，是三条带上边线的横栏 */
.ways{margin-top:8px}
.ways a{display:grid;grid-template-columns:5.6em minmax(0,1fr) 1.6em;gap:0 18px;
 align-items:baseline;padding:16px 0;border-top:1px solid var(--rule)}
.ways a:last-child{border-bottom:1px solid var(--rule)}
.ways b{font-size:21px;font-weight:700}
.ways span{font-size:16.5px;line-height:1.7;color:var(--tx2)}
.ways em{font-style:normal;text-align:right;color:var(--tx3)}
.ways a:hover b{color:var(--zhutx)}

/* 总目表 */
.rl{margin-top:16px}
.rl .rh,.rl .rr{display:grid;grid-template-columns:10.4em 7.6em 5.8em minmax(0,1fr);
 gap:0 16px;align-items:baseline;padding:9px 0;border-bottom:1px solid var(--rule2)}
.rl .rh{color:var(--tx3);font:400 13px/1.6 var(--sans);letter-spacing:.1em;
 border-bottom:1px solid var(--rule)}
.rl .rr:last-child{border-bottom:0}
.rl .cd{font-size:15px}
.rl .dt,.rl .st{font:400 14.5px/1.6 var(--sans);color:var(--tx2)}
.rl .st{text-align:right;font-family:var(--mono)}
.rl .vd{font-size:15.5px;color:var(--tx2)}
.rl a .cd{border-bottom:1px solid var(--rule)}
.rl a:hover .cd{color:var(--zhutx)}
.rl .rr.op .vd{color:var(--tx3)}

/* 回放控制条：sticky 落点要减掉顶栏，否则它会压在顶栏底下 */
.s-replay{position:relative}
.rbar{position:sticky;top:var(--barh);z-index:3;background:var(--paper);
 padding:12px 0 14px;border-bottom:1px solid var(--rule)}
.rgrid{display:grid;grid-template-columns:minmax(0,1fr) 19.5em;gap:0 26px;align-items:center}
.rsl{-webkit-appearance:none;appearance:none;width:100%;height:22px;margin:0;
 background:transparent;cursor:pointer;display:block}
.rsl::-webkit-slider-runnable-track{height:3px;background:var(--rule);border-radius:0}
.rsl::-moz-range-track{height:3px;background:var(--rule)}
.rsl::-webkit-slider-thumb{-webkit-appearance:none;appearance:none;width:13px;height:13px;
 margin-top:-5px;background:var(--mo);border:0;border-radius:0}
.rsl::-moz-range-thumb{width:13px;height:13px;background:var(--mo);border:0;border-radius:0}
.rsl:focus-visible{outline:2px solid var(--mo);outline-offset:3px}
.rtk{display:flex;justify-content:space-between;font:400 12.5px/1.6 var(--sans);
 color:var(--tx3);letter-spacing:.1em}
.rd{font:400 13.5px/1.75 var(--sans);color:var(--tx2)}
.rd div{display:flex;gap:8px}
.rd i{flex:none;font-style:normal;width:3.2em;color:var(--tx3);white-space:nowrap}
.rd b{font-weight:400;color:var(--tx);min-width:0;overflow-wrap:anywhere}

/* 事件流 */
.evl{margin-top:6px}
.ev{display:grid;grid-template-columns:4.6em 6.4em minmax(0,1fr);gap:2px 14px;
 padding:9px 0;border-bottom:1px solid var(--rule2);align-items:baseline}
.ev.off{display:none}
.ev.bad{border-left:2px solid var(--tx3);padding-left:10px;margin-left:-12px}
.ev .mn{font-style:normal;font-size:14px;color:var(--tx3);white-space:nowrap;
 font-family:var(--mono)}
.ev .evk{font-style:normal;font-family:var(--sans);font-size:14px;color:var(--tx2)}
.ev .es{grid-column:3;font-weight:400;font-size:17px;line-height:1.65}
.ev .ed{grid-column:3;font:400 14.5px/1.75 var(--sans);color:var(--tx3)}

/* 校验 */
.vfy{margin-top:16px}
.vst{margin:14px 0 0;font-size:19px;line-height:1.8;font-weight:700}
.vst.ok b{color:var(--zhutx)}

/* 检查项判定：**必须自成一行**。跟在问句后面连排会读成一句话——
   「获批之前两边的走势是不是本来就一样过了」，判定词被吞进问句里。 */
.jd{display:block;margin-top:5px;font-family:var(--sans);font-size:13.5px;
 letter-spacing:.16em;font-weight:700;color:var(--tx)}
.jd::before{content:"";display:inline-block;width:14px;height:1px;
 background:var(--mo);vertical-align:middle;margin-right:8px}
.vd2{margin-top:20px;font-size:23px;line-height:1.85;font-weight:700}
.vd2 b{font-weight:700;color:var(--zhutx)}

@media (max-width:720px){
 .rgrid{grid-template-columns:1fr;gap:10px}
 .ev{grid-template-columns:2.4em minmax(0,1fr)}
 .ev .es,.ev .ed{grid-column:1/-1}
 .ev .evk{grid-column:2}
 .vd2{font-size:20px}
 .ways a{grid-template-columns:4.4em minmax(0,1fr);gap:0 12px}
 .ways em{display:none}
 .rl .rh,.rl .rr{grid-template-columns:9.4em 1fr;gap:2px 12px}
 .rl .st{text-align:left;grid-row:2}
 .rl .vd{grid-column:1/-1}
}
"""

ZHU_PAGE = {"h1 em", ".toc a:hover", ".vst.ok b", ".vd2 b", ".arch b.zh",
            ".ways a:hover b", ".rl a:hover .cd"}

# ================================================================ 泳道分组
# 17 类事件摊成 6 条泳道。17 条太稀（多数只有一格），6 条才看得出「前十九步全在查数据」
# 这个形状——而那正是这张图唯一要说的事。分组必须**盖满 17 类且不重不漏**，
# 下面那条断言焊住它：环境哪天加一类事件，这里不改就构建失败，不会静默漏画。
LANES = [
    ("领题", ["RUN_START", "TASK_ISSUED"]),
    ("查数据", ["QUERY"]),
    ("立假设", ["PROPOSE", "REGISTER", "SPEC"]),
    ("算", ["ESTIMATE", "EXEC"]),
    ("做检查", ["VERIFY"]),
    ("收尾", ["FINALIZE", "COMPILE", "VERDICT", "SCORE", "ARCHIVE", "RUN_END",
              "FEEDBACK", "REVISE"]),
]
_flat = [t for _, ts in LANES for t in ts]
assert len(_flat) == len(set(_flat)), "泳道分组有重复"
LANE_OF = {t: i for i, (_, ts) in enumerate(LANES) for t in ts}


# ================================================================ 一次运行
class Run(object):
    """一次运行的数据与由它派生的一切。**页面函数只从这里取数**。

    在这一版之前这些量是模块级全局，页面因此只能服务一条运行。
    """

    def __init__(self, code):
        self.code = code
        self.e = BY_CODE[code]
        path = os.path.join(LEDGER_DIR, code + ".json")
        assert os.path.isfile(path), \
            "缺 %s：先跑 site/analysis/make_ledger.py --all" % os.path.relpath(path, HERE)
        self.D = json.load(open(path, encoding="utf-8"))
        D = self.D
        self.EV = D["events"]
        self.N = D["n_events"]
        self.VD = D["verdict"]
        self.PB = D["probe"]
        self.EST = D["estimate"]
        self.DG = D["diag_detail"] or {}
        self.base = "/runs/%s/" % code
        # 同一次运行的四个面。顶栏面包屑末段就地摊开成这几项，当前那一项加粗不给链接——
        # 在此之前从「结果」要去「过程」得先退回封面，那是这套页面最明显的一处别扭。
        self.views = [(self.base, "封面"), (self.base + "log/", "过程"),
                      (self.base + "result/", "结果"), (self.base + "check/", "校验")]

        self.track = self.e["track"]
        self.model = (D["meta"] or {}).get("model_id")
        self.is_batch = self.VD.get("track") == "batch"
        self.n_members = self.VD.get("n_members") or 1
        # 读的是真实上市公司账目，还是出题时造出来的练习数据。**按 run.yaml 实载判**，
        # 不按轨别猜：全库只有主展那一条挂了真实数据连接器，另外 17 条真实模型运行
        # 跑的都是造出来的数。这条判错就是把练习数据说成真账目。
        self.real_data = bool((D["meta"] or {}).get("connector"))
        self.value = self.VD.get("value")
        self.diagnostics = self.VD.get("diagnostics") or {}
        self.truth = self.VD.get("truth_track")

        # —— 逐条对账（每一条运行都要过，不是只对主展）——
        assert len(D["raw_lines"]) == self.N == len(self.EV)
        assert [x["seq"] for x in self.EV] == list(range(self.N))
        assert sum(D["type_counts"].values()) == self.N
        assert sorted(_flat) == sorted(D["event_types"]), "泳道分组没盖满环境的事件类型"
        assert self.e["n_events"] == self.N, "注册表与账本的条数对不上"
        # 登记号必须能从 run_id 复算——这是永久链接的地基，不能只信注册表里那一份
        assert _mr.code_of(D["run_id"]) == code, "登记号复算不一致"
        for _bad in ("</script", "<!--"):
            assert _bad not in "\n".join(D["raw_lines"]), "账本原文含 %r，不能内联" % _bad

        # —— 过程页与校验页共用的内联事件流 ——
        js = []
        for i, ev in enumerate(self.EV):
            prev = self.EV[i - 1] if i else None
            item = {"s": ev["seq"], "t": ev["cn"], "m": ev["summary"], "d": ev["detail"]}
            if len(ev["specs"]) > (len(prev["specs"]) if prev else 0):
                item["sp"] = D["spec_cn"].get(ev["specs"][-1], ev["specs"][-1])
            if len(ev["checks"]) > (len(prev["checks"]) if prev else 0):
                _c = ev["checks"][-1]
                item["ck"] = [D["check_short"].get(_c[0], _c[0]), _c[1]]
            if ev["calls"] > (prev["calls"] if prev else 0):
                item["cl"] = 1
            if ev["errors"] > (prev["errors"] if prev else 0):
                item["er"] = 1
                item["b"] = 1
            js.append(item)
        assert sum(1 for x in js if x.get("cl")) == self.EV[-1]["calls"]
        assert sum(1 for x in js if x.get("er")) == self.EV[-1]["errors"]
        assert [x["m"] for x in js] == [e["summary"] for e in self.EV]
        self.js_ev = js
        self.ev_text = "\n".join(x["m"] + " " + x["d"] + " " + x["t"] for x in js)
        # 算法设定的中文名同样要过拉丁守卫：漏一个就有一串 `s_0001_f948f8` 上页
        for x in js:
            assert not desk.LATIN_RE.findall(x.get("sp") or ""), \
                "算法设定没有中文名：%r" % x.get("sp")

    # —— 叙事分流。这几个函数是「页面不替某一条运行讲故事」的落点 ——
    def byline(self):
        """谁做的。**署名分层红线**：脚本轨与不带模型的参照算法不许写成研究员自主。"""
        if self.model == "scripted":
            who = "预设脚本"
        elif self.model in (None, "not_used"):
            who = "不带模型的算法"
        else:
            who = "AI 研究员自己"
        return who + ("，成批跑" if self.is_batch else "")

    def is_agent(self):
        """这一条是不是模型自主在跑（决定一切「它自己拿主意」类措辞）。"""
        return self.model not in (None, "scripted", "not_used")

    def said(self):
        """这次运行自己交出来的那句话。批次轨没有「一句」，返回 None。"""
        return None if self.is_batch else _ml.DRAFT_VERDICT_CN.get(str(self.value))

    def verdict_cn(self):
        """档案头「最后交出什么」那一格。"""
        if self.is_batch:
            return "这一批 %d 个任务各自裁决" % self.n_members
        return self.e["verdict_cn"] or "没跑到裁决那一步"

    def probe_errors(self):
        """摸索段里问错的次数。零报错的运行返回 0。"""
        pb = self.PB
        if not pb:
            return 0
        return sum(1 for r in (json.loads(x) for x in self.D["raw_lines"])
                   if r["seq"] < pb["propose_seq"] and r["actor"] == "actor"
                   and (r["payload"].get("status") in ("error", "rejected")))


def _assert_byline(r, html):
    """署名分层的兜底：脚本轨的页面上不许出现研究员自主类措辞。

    这条不看代码走了哪个分支，看**成品页面的可见文本**——分支写对了但模板里
    另有一处写死「AI 研究员自己做的」，只有这样判才拦得住。
    """
    if r.is_agent():
        return
    vis = desk.visible_text(html)
    for w in ("AI 研究员自己", "它自己拿主意", "没人插手"):
        assert w not in vis, "非自主轨的页面出现自主署名措辞：%s（%s）" % (w, r.code)


def swimlane_spec(r, cursor_id=None, title=None, note=None):
    spans = []
    if r.PB and r.PB["n_events"] > 0:
        spans = [{"from": 0, "to": r.PB["last_seq"],
                  "label": "前 %d 步在摸这个库有什么" % r.PB["propose_actor_step"]}]
    return {
        "mark": "swimlane", "n": r.N, "title": title, "note": note,
        "events_source": "events",
        "lanes": [{"key": str(i), "label": nm} for i, (nm, _) in enumerate(LANES)],
        "events": [{"x": e["seq"], "lane": str(LANE_OF[e["event"]])} for e in r.EV],
        "spans": spans,
        "first_label": "第 1 步", "last_label": "第 %d 步" % r.N,
        "cursor_id": cursor_id,
    }


def crumbs_of(r):
    return [("/runs/", "运行实录"), (r.base, '<span class="cd">%s</span>' % r.code)]


def notes_html(notes):
    return "".join('<div class="nrow"><i>%s</i><p>%s</p></div>' % n for n in notes)


# ================================================================ 页一 · /runs/ 总目
# 分组顺序＝可读性顺序：真实模型跑的在前（这是这套东西要证明的事），
# 其余两轨在后并各自说明它们是什么。**三组都全列全可点**——
# 上一版这里只列真实轨 18 条，还写着「其余不开页面」，现在 106 条各有各的四页。
TRACK_GROUPS = [
    ("real", "真实模型自己跑的",
     "题目发下去之后没人插手：要查哪些数、用什么算法、做不做检查，都是它自己拿主意。"),
    ("scripted", "照剧本走的",
     "不是研究，是拿写死的脚本验管道通不通：题发得下去吗、账记得上吗、裁决拦得住吗。"),
    ("batch", "成批跑的",
     "一条账本装着一批任务，各自提假设、各自裁决、各自计分。几条参照线的比对结果汇在"
     "<a class=\"lk\" href=\"/bench/\">成绩单</a>那一页上。"),
]


def page_index():
    secs = [("一", "全库清点", "s1")]
    for i, (_t, name, _d) in enumerate(TRACK_GROUPS):
        secs.append((desk.SECTION_NUM[i + 1], name, "s%d" % (i + 2)))
    secs.append((desk.SECTION_NUM[len(TRACK_GROUPS) + 1], "研究说明", "notes"))
    p = Page("runs", "/runs/", crumbs=[(None, "运行实录")], toc_sections=secs)
    c = REG["counts"]
    p.reg(REG["n_runs"], c["real"], c["scripted"], c["batch"])
    p.reg(1, 2, 3, 4, 5)

    lede = ("每一次运行都留了一份账，一次没删。到目前为止清点到 %s 次：真实模型自己跑的 %s 次，"
            "照剧本走的 %s 次，成批跑的 %s 次。每一次都占一个自己的号，点号进那一次的实录。"
            % (p.n_(REG["n_runs"]), p.n_(c["real"]), p.n_(c["scripted"]), p.n_(c["batch"])))

    tracks = p.chart({
        "mark": "bar", "fmt": "{:.0f}",
        "title": "三条轨各跑了多少次",
        "note": "照剧本走的那些是环境自检，用来验管道通不通，不是研究。",
        "head": ("哪一轨", "次数"),
        "accent": ["真实模型自己跑的"],
        "items": [
            {"label": "真实模型自己跑的", "value": c["real"], "source": "counts.real"},
            {"label": "照剧本走的", "value": c["scripted"], "source": "counts.scripted"},
            {"label": "成批跑的", "value": c["batch"], "source": "counts.batch"},
        ]}, REG)

    open_tx = ("<p>号是按这次运行本身算出来的，只要这次运行还在，这个号就不会变，"
               "也不会被别的运行拿去用。</p>")

    blocks = []
    for gi, (track, name, desc) in enumerate(TRACK_GROUPS):
        rows_src = sorted((e for e in REG["entries"] if e["track"] == track),
                          key=lambda e: e["run_id"])
        rows = []
        for e in rows_src:
            cd = p.code(e["code"])
            # 日期那一列同样有数字（「2026 年 7 月 22 日」切出三个 token），一并登记。
            # 它们跟登记号一样来自 run_id，不是手写的。
            p.reg(e["n_events"], *re.findall(desk.NUM_RE, e["date_cn"]))
            if e["verdict_cn"]:
                vd = e["verdict_cn"]
            elif e["track"] == "batch":
                vd = "这一批 %s 个任务各自裁决" % p.n_(e["n_members"])
            else:
                vd = "没跑到裁决那一步"
            rows.append('<div class="rr"><a href="/runs/%s/">%s</a>'
                        '<span class="dt">%s</span>'
                        '<span class="st">%s 步</span><span class="vd">%s</span></div>'
                        % (e["code"], cd, e["date_cn"], p.n_(e["n_events"]), vd))
        p.n_(len(rows_src))
        blocks.append(
            '<div class="ww"></div>\n<section id="s%d" aria-label="%s">\n'
            '  <div class="sh"><i>%s</i><h2>%s</h2></div>\n'
            '  <p>%s 共 %s 次。</p>\n'
            '  <div class="rl"><div class="rh"><span>登记号</span><span>哪一天</span>'
            '<span>走了多少步</span><span>最后交出什么</span></div>%s</div>\n</section>'
            % (gi + 2, name, desk.SECTION_NUM[gi + 1], name, desc,
               p.n_(len(rows_src)), "".join(rows)))

    notes = [
        ("怎么清点的", "把账本目录整个扫一遍，有账本的都算进来，按账本第一条记的是哪个模型分轨。"
         "不按目录名猜。"),
        ("号怎么来的", "从这次运行的名字算出来的一串数，年、月日，再加六位。同一次运行永远是同一个号。"),
        ("成批那些的裁决", "一条账本装着一批任务，每个任务各自裁决——没有「这一批的一个裁决」"
         "这回事，所以这一列写的是任务数，不合成一个结论。"),
        ("没入表的", "有 %s 个目录里没有账本，没有算进来。" % p.n_(len(REG["skipped"]))),
    ]
    body = """
<div class="ww"></div>
<section id="s1" aria-label="全库清点">
  <div class="sh"><i>一</i><h2>全库清点</h2></div>
  __TRACKS__
  __OPENTX__
</section>
__BLOCKS__

<div class="notes" id="notes">
  <div class="sh"><i>%s</i><h2>研究说明</h2></div>
  __NOTES__
</div>
""" % desk.SECTION_NUM[len(TRACK_GROUPS) + 1]
    body = (body.replace("__TRACKS__", tracks).replace("__OPENTX__", open_tx)
            .replace("__BLOCKS__", "\n".join(blocks))
            .replace("__NOTES__", notes_html(notes)))
    return p.emit(title="运行实录 · 实界智库",
                  desc="它跑过的每一次运行都在这张表上，每一次占一个自己的号。",
                  eye="运行实录", h1="它跑过的每一次，都在这张表上",
                  lede=lede, body=body)


# ================================================================ 页二 · /runs/<号>/ 封面
def page_cover(r):
    p = Page("runs/%s" % r.code, r.base, views=r.views,
             crumbs=[("/runs/", "运行实录"), (None, '<span class="cd">%s</span>' % r.code)],
             toc_sections=[("一", "领到的题目", "s1"), ("二", "全程", "s2"),
                           ("三", "三个去处", "s3"), ("四", "研究说明", "notes")])
    p.reg(*_split_num(r.code))
    p.reg(1, 2, 3, 4)
    p.n_(r.N)
    p.reg(r.N)          # 标题里的「这 N 步」不带千分位，与正文那一份是同一个数
    p.reg(r.D["budget"]["max_steps"], r.D["budget"]["max_revisions"])
    # 档案头那一行的日期同样有数字，跟登记号一样是从 run_id 现算的，不是手写的
    p.reg(*re.findall(desk.NUM_RE, r.e["date_cn"]))

    arch = [("登记号", '<span class="cd">%s</span>' % r.code, ""),
            ("哪一天", r.e["date_cn"], ""),
            ("谁做的", r.byline(), ""),
            ("走了多少步", "%s 步" % p.n_(r.N), ""),
            ("最后交出什么", p.tx(r.verdict_cn()), " zh")]
    arch_h = "".join('<div><i>%s</i><b class="%s">%s</b></div>' % (k, cls.strip(), v)
                     for k, v, cls in arch)

    overview = p.chart(swimlane_spec(
        r, title="这 %d 步都花在哪儿了" % r.N,
        note="每一根竖线是一步。灰底那一段是它还没说出要验什么之前的摸索。"
             if r.PB and r.PB["n_events"] else "每一根竖线是一步。"), r.D)

    if r.is_agent():
        who_tx = "AI 研究员自己做的，不是照着剧本走。用的是 DeepSeek 这个模型。"
        if r.is_batch:
            who_tx += "这一条账记的是一批题，不是一道。"
    elif r.model == "scripted":
        who_tx = ("照预设脚本走的，不是模型自己在跑。这一轨是拿来验管道通不通的，"
                  "不是研究。")
    else:
        who_tx = "不带模型的参照算法跑的，按写死的步骤走，中途不会改主意。"

    data_tx = ("真实上市公司的历年账目，不是造出来的数据。" if r.real_data
               else "出题时造出来的练习数据，不是真实公司的账目。")
    if r.code == MAIN_CODE:
        # 「要报第七期」是这一条运行在刊物层的位置，不是它的账本事实，所以只有它有这一句。
        out_tx = "一句「看不出变化」。要报第七期因此登的是「证据不足」。"
    elif r.is_batch:
        out_tx = ("这一批 %s 个任务各自裁决、各自计分，汇总在"
                  "<a class=\"lk\" href=\"/bench/\">成绩单</a>那一页。" % p.n_(r.n_members))
    elif r.said() and r.said() != r.verdict_cn():
        out_tx = "一句「%s」。裁决登的是「%s」。" % (r.said(), r.verdict_cn())
    elif r.said():
        out_tx = "一句「%s」，裁决也照这个登。" % r.said()
    else:
        out_tx = "没跑到裁决那一步。"

    meta_rows = [
        ("这是谁做的", who_tx),
        ("给它的条件", "最多走 %s 步，稿子最多改 %s 次。%s"
         % (p.n_(r.D["budget"]["max_steps"]), p.n_(r.D["budget"]["max_revisions"]),
            "题目发下去之后没人插手。" if r.is_agent() else "步骤在开跑前就定死了。")),
        ("它读的是什么", data_tx),
        ("最后交出什么", out_tx),
    ]
    meta_h = "".join('<div class="fieldrow"><dt>%s</dt><dd>%s</dd></div>' % row
                     for row in meta_rows)

    if r.PB and r.PB["n_events"] > 0:
        p.reg(r.PB["propose_actor_step"], r.PB["n_events"])
        span_tx = ("<p>它头 %d 步一直在试这个库里到底有什么，走到第 %d 步才头一回说出"
                   "自己要验什么。\n     下面这张图里，灰底那一段就是那 %d 步。</p>"
                   % (r.PB["n_events"], r.PB["propose_actor_step"], r.PB["n_events"]))
    elif r.PB:
        span_tx = "<p>它一开跑就说出了要验什么，中间没有先摸库那一段。</p>"
    else:
        span_tx = ("<p>这条运行里没有「提出假设」这一步——它按写死的步骤直接开算，"
                   "不自己立题。</p>")

    if r.is_batch:
        res_tx = "这一批每个任务各自的裁决与得分"
    elif "placebo" in r.DG:
        res_tx = "它算出来的那个数、四道关的结果，以及把名单打乱重算两百次是什么样"
    elif r.diagnostics:
        res_tx = "它算出来的那个数，和四道关的结果"
    else:
        res_tx = "它算出来的那个数，和对着标准答案判下来的结果"

    ways = ('<div class="ways">'
            '<a href="%slog/"><b>过程</b><span>这 %s 步逐条走一遍，'
            '看它走到每一步时手上已经有什么</span><em>→</em></a>'
            '<a href="%sresult/"><b>结果</b><span>%s</span><em>→</em></a>'
            '<a href="%scheck/"><b>校验</b><span>整本账在你自己的浏览器里重算一遍，'
            '改动其中一个字它就过不去</span><em>→</em></a>'
            '</div>' % (r.base, p.n_(r.N), r.base, res_tx, r.base))

    notes = [
        ("这一页是复述", "账本原文是机器写的，带着一串串字段名和指纹。这几页把它翻成了人话，"
         "步数、次数、结论一个没动，措辞是我们转述的。原样的账本在仓库里。"),
        ("数据", ("跑的是真实上市公司账目，不是造出来的数。" if r.real_data
                  else "跑的是出题时造出来的练习数据，不是真实公司账目。")
         + "用的哪一份、什么配置，账本第一条就记着。"),
        ("研究员", "题目发下去之后没人插手。要查哪些数、用什么算法、做不做检查，都是它自己拿主意。"
         "环境这边只管给数和记账，越了规矩就拦下来。" if r.is_agent()
         else "这一条不是模型自己拿主意的，走法在开跑前就写死了。"
              "环境这边一样只管给数和记账，越了规矩照样拦。"),
        ("授权", "本页不出现任何一家公司的原始记录，只有汇总后的统计。"),
    ]
    body = """
<div class="arch">__ARCH__</div>

<div class="ww"></div>
<section id="s1" aria-label="领到的题目">
  <div class="sh"><i>一</i><h2>领到的题目</h2></div>
  <div class="qz"><i>原题</i>__Q__</div>
  <div class="meta">__META__</div>
</section>

<div class="ww"></div>
<section id="s2" aria-label="全程">
  <div class="sh"><i>二</i><h2>全程</h2></div>
  __SPAN__
  __OVERVIEW__
</section>

<div class="ww"></div>
<section id="s3" aria-label="三个去处">
  <div class="sh"><i>三</i><h2>往下看</h2></div>
  __WAYS__
</section>

<div class="notes" id="notes">
  <div class="sh"><i>四</i><h2>研究说明</h2></div>
  __NOTES__
</div>
"""
    body = (body.replace("__ARCH__", arch_h).replace("__Q__", p.tx(r.D["question"]))
            .replace("__META__", meta_h).replace("__OVERVIEW__", overview)
            .replace("__WAYS__", ways).replace("__SPAN__", span_tx)
            .replace("__NOTES__", notes_html(notes)))

    if r.code == MAIN_CODE:
        desc = "要报第七期背后那一次运行的全部 %d 条账本记录。" % r.N
        lede = ("它做的每一步都记在账上，谁都能自己核一遍。"
                "下面是要报第七期背后那一次运行，%s 步，一步没删。" % p.n_(r.N))
    else:
        desc = "这一次运行的全部 %d 条账本记录。" % r.N
        lede = ("它做的每一步都记在账上，谁都能自己核一遍。"
                "下面这一次走了 %s 步，一步没删。" % p.n_(r.N))
    if r.is_batch:
        h1 = "一批研究，从领题到<em>各自交卷</em>"
    elif r.value == "null":
        h1 = "一次研究，从领题到<em>不知道</em>"
    elif r.value == "cannot_identify":
        h1 = "一次研究，从领题到<em>答不了</em>"
    else:
        h1 = "一次研究，从领题到<em>下结论</em>"
    html = p.emit(title="第 %s 号运行 · 实界智库" % r.code, desc=desc,
                  eye="运行实录", h1=h1, lede=lede, body=body)
    _assert_byline(r, html)
    return html


# ================================================================ 页三 · /runs/<号>/log/ 过程
REPLAY_JS = r"""
(function(){
var RD=JSON.parse(document.getElementById('rd').textContent);
var EV=RD.ev,N=RD.n;
/* 增量渲染：每一步 append 一个节点，已渲染的节点从不重建。
   每帧 innerHTML 重建会让「节点身份存活率」掉到 0，走查那一条就是冲它去的。 */
var list=document.getElementById('evl'),sl=document.getElementById('rsl'),
    cur0=document.getElementById('swc'),
    F={acct:document.getElementById('r-acct'),call:document.getElementById('r-call'),
       spec:document.getElementById('r-spec'),chk:document.getElementById('r-chk')};
var nodes=[list.firstElementChild],cur=0,timer=null;
function mk(e){
 var d=document.createElement('div');
 d.className='ev'+(e.b?' bad':'');
 d.setAttribute('data-seq',e.s);
 d.innerHTML='<i class="mn">第 '+(e.s+1)+' 步</i><i class="evk">'+e.t+'</i>'
   +'<b class="es">'+e.m+'</b>'+(e.d?'<span class="ed">'+e.d+'</span>':'');
 return d;
}
/* 读数由事件流自己一步步累加，不读任何算好的状态——算好了再送等于让页面抄答案。 */
function state(k){
 var sp=[],ck=[],cl=0,er=0;
 for(var i=0;i<=k;i++){var e=EV[i];
  if(e.sp)sp.push(e.sp); if(e.ck)ck.push(e.ck);
  if(e.cl)cl++; if(e.er)er++;}
 return {sp:sp,ck:ck,cl:cl,er:er};
}
function readout(k){
 var s=state(k);
 F.acct.textContent='走到第 '+(k+1)+' 步 / 共 '+N+' 步';
 F.call.textContent='动手 '+s.cl+' 次，'+s.er+' 次没成';
 F.spec.textContent=s.sp.length
   ?('定了 '+s.sp.length+' 版：'+s.sp.join('、'))
   :'还没定算法';
 F.chk.textContent=s.ck.length?s.ck.map(function(c){
   return c[0]+' '+(c[1]?'过了':'没过');}).join('、')
   :'还没做检查';
 /* 泳道游标跟着走：图和事件流讲的是同一步 */
 if(cur0)cur0.style.left=(N>1?(k/(N-1)*100):0)+'%';
}
function show(k){
 while(nodes.length<=k){nodes.push(list.appendChild(mk(EV[nodes.length])));}
 for(var i=0;i<nodes.length;i++)nodes[i].classList.toggle('off',i>k);
 cur=k; readout(k);
}
function stop(){if(timer){clearInterval(timer);timer=null;}}
function play(){show(0);
 timer=setInterval(function(){if(cur>=N-1){stop();return;}
  sl.value=cur+1;show(cur+1);},130);}
sl.addEventListener('input',function(){stop();show(+sl.value);});
readout(0);
var slow=window.matchMedia&&window.matchMedia('(prefers-reduced-motion:reduce)').matches;
if(!slow&&window.IntersectionObserver){
 var seen=false;
 new IntersectionObserver(function(es,ob){es.forEach(function(en){
  if(en.isIntersecting&&!seen){seen=true;ob.disconnect();play();}});},
  {threshold:.25}).observe(document.getElementById('replay'));
}
})();
"""


def probe_html(r, p):
    """「它在摸这个库里有什么」。全部由 probe 段现算，没有则照实说没有。"""
    pb = r.PB
    if not pb:
        return ("<p>这条运行没有「提出假设」那一步，也就没有先摸库这一段——"
                "它按写死的步骤直接开算。</p>")
    if pb["n_events"] == 0:
        return ("<p>它一开跑就说出了要验什么，中间没有摸索这一段：题目和走法在开跑前"
                "就定死了。</p>")
    p.reg(pb["propose_actor_step"], pb["n_events"])
    out = ["<p>它走到第 %d 步才头一回说出自己要验什么。在那之前的 %d 步，"
           "全花在试这个库里到底有什么。</p>"
           % (pb["propose_actor_step"], pb["n_events"])]

    bits = []
    if len(pb["list_data_seqs"]) > 1:
        p.reg(len(pb["list_data_seqs"]))
        bits.append("同一个问题连问了 %d 遍，问的是「这个库里有哪些表」，"
                    "回来的当然也是同一份答案。" % len(pb["list_data_seqs"]))
    re_ = pb["repeat_error"]
    if re_ and re_["times"] > 1:
        p.reg(re_["times"])
        fs = _ml._err_fields(re_["message"])
        what = ("要一列叫%s的数" % _ml.cn_fields(fs)) if fs else "犯同一个错"
        bits.append("接着它去%s，库里没有。这个错它原样犯了 %d 次。" % (what, re_["times"]))
    fe = pb["field_error"]
    if fe:
        fs = _ml._err_fields(fe["message"])
        if fs:
            tail = ""
            # 只有报错真带着可用字段清单时才说「整列退了回来」——不带的那种，
            # 环境并没有把列名退回去，照说就是替它编了一件没发生的事。
            m = re.search(r"本连接器可用字段: ([^']+)", fe["message"])
            if m:
                n_avail = len([x for x in m.group(1).split(",") if x.strip()])
                p.reg(n_avail)
                tail = "，环境把手上有的 %d 列名字整列退了回来，没让它猜" % n_avail
            bits.append("后来它一次问了%s个不存在的东西（%s）%s。"
                        % (_ml.num_cn(len(fs)), _ml.cn_fields(fs), tail))
    if bits:
        out.append("<p>%s</p>" % "".join(bits))

    nerr = r.probe_errors()
    if nerr:
        out.append("<p>它在摸这个库有什么，问错了%s次，账本一次没替它遮。</p>"
                   % _ml.num_cn(nerr))
    else:
        out.append("<p>它在摸这个库有什么，这几步一次没踩坑——问过的每一样库里都有。</p>")
    return "".join(out)


def page_log(r):
    p = Page("runs/%s/log" % r.code, r.base + "log/", views=r.views,
             crumbs=crumbs_of(r),
             toc_sections=[("一", "逐条回放", "s1"), ("二", "它在摸什么", "s2"),
                           ("三", "做过哪几类动作", "s3"), ("四", "研究说明", "notes")])
    p.script = REPLAY_JS
    p.reg(*_split_num(r.code))
    p.reg(0, 1, 2, 3, 4, "00")
    p.n_(r.N)
    p.reg(r.N, r.N - 1)
    for e in r.EV:
        p.tx(e["summary"] + " " + e["detail"])

    lane = p.chart(swimlane_spec(
        r, cursor_id="swc", title="这一步走到哪儿了",
        note="朱红那条竖线跟着下面的轴走。"), r.D)

    _e0 = r.js_ev[0]
    static_ev = ('<div class="ev" data-seq="0"><i class="mn">第 1 步</i>'
                 '<i class="evk">%s</i><b class="es">%s</b></div>'
                 % (_e0["t"], _e0["m"]))

    TC, CN = r.D["type_counts"], r.D["event_cn"]
    types = p.chart({
        "mark": "bar", "fmt": "{:.0f}",
        "title": "这一次它做出了哪几类动作",
        "note": "环境认 %d 种，这次做出 %d 种。没做过的照样列着，写 0，不拿别的运行来凑。"
                % (len(r.D["event_types"]), r.D["types_present"]),
        "head": ("它做的事", "次数"),
        "items": [{"label": CN[t], "value": TC[t], "source": "type_counts.%s" % t}
                  for t in r.D["event_types"]]}, r.D)
    p.reg(len(r.D["event_types"]), r.D["types_present"], len(r.D["types_absent"]))

    absent = set(r.D["types_absent"])
    fb_head = ("<p>「被退回」和「改稿」是给两种情况准备的：算出了像样的结果却没交检查，"
               "退回去补；结论整理不出来，打回重写。")
    if {"FEEDBACK", "REVISE"} <= absent:
        tail = "这一次两样都没碰上——%s，整理也一次过。" % (
            "它的结论是「%s」" % r.said() if r.said() else "这一批都走到了裁决")
        # 「真实模型跑的这一批里一次没有」是**全库事实**，由 LIB 现算，不是写死的说法
        if r.track == "real" and LIB["real_with_fb"] == 0 and LIB["scripted_with_fb"] > 0:
            tail += "照剧本走的那些运行里这两样都出现过，真人模型跑的这一批里一次没有。"
    elif absent & {"FEEDBACK", "REVISE"}:
        only = "被退回" if "REVISE" in absent else "改稿"
        tail = "这一次只碰上了「%s」那一种。" % only
    else:
        tail = "这一次两样都碰上了：结论被退回去补过，稿子也改过。"
    fb_tx = fb_head + tail + "</p>"

    notes = [
        ("这一页是复述", "账本原文是机器写的，带着一串串字段名和指纹。这一页把它翻成了人话，"
         "步数、次数、结论一个没动，措辞是我们转述的。原样的账本在仓库里。"),
        ("回放", "靠这一页自带的脚本推进。脚本没跑起来时只显示第一步，账本本身仍然完整在页。"),
        ("要核账的", "整本账能不能对得上，在<a class=\"lk\" href=\"%scheck/\">校验</a>那一页，"
         "由你自己的浏览器现算。" % r.base),
    ]
    body = """
<div class="ww"></div>
<section class="s-replay" id="s1" aria-label="逐条回放">
  <div class="sh"><i>一</i><h2>逐条回放</h2></div>
  <p>下面这条轴会自己走一遍，走完了拖回去看哪一步都行。右边那四行，
     是它走到那一步时手上已经有的东西。</p>
  __LANE__
  <div class="rbar" id="replay">
    <div class="rgrid">
      <div>
        <input class="rsl" id="rsl" type="range" min="0" max="__SMAX__" step="1" value="0"
               aria-label="走到第几步，1 到 __N__">
        <div class="rtk"><span>第 1 步</span><span>第 __N__ 步</span></div>
      </div>
      <div class="rd" role="status" aria-live="polite">
        <div><i>走到哪</i><b id="r-acct">走到第 1 步 / 共 __N__ 步</b></div>
        <div><i>动手</i><b id="r-call">动手 0 次，0 次没成</b></div>
        <div><i>算法</i><b id="r-spec">还没定算法</b></div>
        <div><i>检查</i><b id="r-chk">还没做检查</b></div>
      </div>
    </div>
  </div>
  <div class="evl" id="evl">__EV0__</div>
</section>

<div class="ww"></div>
<section id="s2" aria-label="它在摸什么">
  <div class="sh"><i>二</i><h2>它在摸这个库里有什么</h2></div>
  __PROBE__
</section>

<div class="ww"></div>
<section id="s3" aria-label="做过哪几类动作">
  <div class="sh"><i>三</i><h2>它做过哪几类动作</h2></div>
  __TYPES__
  __FB__
</section>

<div class="notes" id="notes">
  <div class="sh"><i>四</i><h2>研究说明</h2></div>
  __NOTES__
</div>
"""
    body = (body.replace("__LANE__", lane).replace("__EV0__", static_ev)
            .replace("__SMAX__", str(r.N - 1)).replace("__N__", str(r.N))
            .replace("__PROBE__", probe_html(r, p)).replace("__TYPES__", types)
            .replace("__FB__", fb_tx)
            .replace("__NOTES__", notes_html(notes)))
    tail = p.rd({"ev": r.js_ev, "n": r.N}, ev_text=r.ev_text)
    html = p.emit(title="第 %s 号运行 · 过程 · 实界智库" % r.code,
                  desc="这一次运行的 %d 步逐条回放。" % r.N,
                  eye="运行实录 · 过程", h1="这 <em>%d</em> 步，一步没删" % r.N,
                  lede="轴拖到哪一步，下面就停在哪一步；右边四行是它走到那一步时手上已经有的东西。",
                  body=body, tail=tail)
    _assert_byline(r, html)
    return html


# ================================================================ 页四 · /runs/<号>/result/ 结果
# 四道关的说明文字**按任务家族分流**：同一道关在不同题目下查的东西不一样
# （主展那一族查的是试验区批复，另一族查的是某个概念在企业里落没落地），
# 拿一套说法套所有家族就是替数据讲故事。缺家族说法时退回通用说法，不编。
CHECK_NOTE = {
    "real_pilot_did": {
        "pre_trend": "批下来之前，试验区那些城市的企业和别处走得差不多，没有本来就在分头走。",
        "placebo": "把名单和年份随机打乱重算两百次，真实那次落的位置还不够特别。"
                   "下面那张图就是这两百次。",
        "negative_control": "工具连着报了两次错。那个「本来就不该受影响」的指标，它始终没给出来。",
        "multiple_testing": "账本里没有这一项的任何记录。它一次也没试过。",
    },
}
# 四道关的次序＝叙事次序（第一道关…第四道关），不是字典序。账本 JSON 是按 sort_keys
# 写的，照它的顺序列会变成「校正多次比较 / 拿不该受影响的指标试 / 打乱重算 / 看前期走势」，
# 跟正文里「第一道关」「第二道关」的说法对不上。
CHECK_ORDER = ["pre_trend", "placebo", "negative_control", "multiple_testing"]
CHECK_NOTE_ANY = {
    "pre_trend": "看的是政策落地之前，两边的走势本来是不是就在分头走。",
    "placebo": "把名单和时点随机打乱重算，看真实那一次是不是真的特别。",
    "negative_control": "拿一个本来就不该受影响的指标试，用来看这套算法会不会到处都算出效果。",
    "multiple_testing": "算了很多次之后，有没有把碰巧算出来的那次挑出来当发现。",
}


def check_rows_html(r, p):
    """四道关（或它做过的那几道）。判定词由证据现算，分三种，不合成一种。

        做了且有结论  →  过了 / 没过
        张口要了没做成 →  没做成      （工具报错，账本里有请求没结论）
        压根没试过    →  没做
    """
    recorded = {}
    for name, passed in (r.EV[-1]["checks"] or []):
        recorded[name] = bool(passed)
    requested = set(r.D.get("checks_requested") or [])
    known = [k for k in CHECK_ORDER if k in r.D["check_cn"]]
    known += [k for k in r.D["check_cn"] if k not in known]   # 环境哪天加一项也不会漏画
    names = [k for k in known if k in r.diagnostics] or \
            [k for k in known if k in recorded or k in requested]
    rows = []
    for name in names:
        if name in recorded:
            jd = "过了" if recorded[name] else "没过"
        elif name in requested:
            jd = "没做成"
        else:
            jd = "没做"
        note = CHECK_NOTE.get(r.D["family_id"], {}).get(name)
        if not note:
            note = CHECK_NOTE_ANY.get(name, "")
            if jd == "没做":
                note = "账本里没有这一项的任何记录。它一次也没试过。"
            elif jd == "没做成":
                note = "账本里有它张口要做这一项的记录，但工具报错，没做成。"
        rows.append('<div class="fieldrow"><dt>%s<b class="jd">%s</b></dt><dd>%s</dd></div>'
                    % (r.D["check_cn"][name], jd, note))
    return "".join(rows)


def page_result(r):
    p = Page("runs/%s/result" % r.code, r.base + "result/", views=r.views,
             crumbs=crumbs_of(r), toc_sections=[])
    p.reg(*_split_num(r.code))
    p.reg(0, 1, 2, 3, 4, 5)
    p.reg("0.0")

    # [(目次上的短名, 小节标题, 正文 html)]。两者**刻意不同**：目次要短到一行放得下，
    # 小节标题要把话说完（「四道关」vs「它自己给自己设的四道关」）。
    secs = []

    # —— 一 · 点估计与区间。批次轨没有「这一批的一个数」，整节不画 ——
    if r.EST and not r.is_batch:
        _lo, _hi = r.EST["ci"]
        est = p.chart({
            "mark": "dotrange", "fmt": "{:.4f}", "zero": True,
            "title": "它最后算出来的那个数",
            # 图注按这一条自己的区间说话。写死「范围压着零」是主展那一条的事实，
            # 套到区间不跨零的运行上，图注就跟它下面那张图直接对着干。
            "note": ("横线是这个数能落的范围。范围压着零，就是「看不出变化」的意思。"
                     if _lo <= 0 <= _hi else
                     "横线是这个数能落的范围。范围整个在零的一侧，没有压着零。"),
            "items": [{"label": "它算出来的", "value": r.EST["beta"],
                       "lo": r.EST["ci"][0], "hi": r.EST["ci"][1], "accent": True,
                       "source": {"value": "estimate.beta", "lo": "estimate.ci.0",
                                  "hi": "estimate.ci.1"}}]}, r.D)
        p.n_(r.EST["n"])
        lo, hi = r.EST["ci"]
        sign = "负的" if r.EST["beta"] < 0 else ("正的" if r.EST["beta"] > 0 else "零")
        if lo <= 0 <= hi:
            est_tx = ("<p>它拿 %s 条企业年度记录算了这一个数。数是%s，但它能落的范围横跨零点——"
                      "既可能是负的，也可能是正的，还可能就是零。</p>"
                      "<p>所以这一次能说的只有一句：看不出变化。</p>"
                      % (p.n_(r.EST["n"]), sign))
        else:
            est_tx = ("<p>它拿 %s 条企业年度记录算了这一个数。数是%s，"
                      "它能落的范围整个都在零的%s边，没有跨过零点。</p>"
                      % (p.n_(r.EST["n"]), sign, "左" if hi < 0 else "右"))
        secs.append(("它算出了什么", "它算出了什么", est_tx + est))

    # —— 二 · 四道关（有诊断）／它做过的检查（对答案那一轨）——
    if r.is_batch:
        v = r.VD
        sc = v.get("scorecard") or {}
        p.n_(r.n_members)
        dist = {}
        for m in v["members"]:
            key = _ml.DRAFT_VERDICT_CN.get(str(m.get("verdict_value")), "没到裁决")
            dist[key] = dist.get(key, 0) + 1
        rows = "".join(
            '<div class="fieldrow"><dt>%s</dt><dd>%s 个任务</dd></div>' % (k, p.n_(n))
            for k, n in sorted(dist.items(), key=lambda kv: -kv[1]))
        tot = sc.get("score_total")
        tot_tx = ""
        if tot is not None:
            tot_tx = "<p>这一批的总得分是 %s。总分是把每个任务的分加起来，" \
                     "题数不同的两批不能横着比。</p>" % p.n_(tot, "{:g}")
        secs.append(("各自的裁决", "这一批任务各自判成了什么",
                     "<p>这一条账本记的是一批任务，共 %s 个。每个任务各自提假设、"
                     "各自裁决、各自计分——没有「这一批的一个结论」这回事，"
                     "所以下面按裁决分着列。</p>%s%s"
                     % (p.n_(r.n_members), rows, tot_tx)))
    elif r.diagnostics:
        claim = "刊物上那句「换个角度重问一遍还站得住」，在系统里就是下面这四道关。"
        pre_h = ""
        if "pre_trend" in r.DG:
            leads = r.DG["pre_trend"]["leads"]
            pre_h = p.chart({
                "mark": "dotrange", "fmt": "{:.4f}", "zero": True,
                "title": "第一道关：批下来之前，两边是不是本来就在分头走",
                "note": "两个数都贴着零，说明获批之前两边走势差不多。这一关过了。"
                        if r.diagnostics.get("pre_trend") == "pass"
                        else "这几个数离零越远，说明获批之前两边本来就在分头走。",
                "items": [{"label": it["label"], "value": it["value"],
                           "lo": it["value"], "hi": it["value"],
                           "source": {"value": "diag_detail.pre_trend.leads.%d.value" % i,
                                      "lo": "diag_detail.pre_trend.leads.%d.value" % i,
                                      "hi": "diag_detail.pre_trend.leads.%d.value" % i}}
                          for i, it in enumerate(leads)]}, r.D)
        secs.append(("四道关", "它自己给自己设的四道关",
                     "<p>%s</p>%s%s" % (claim, check_rows_html(r, p), pre_h)))
    else:
        # 对答案那一轨：题目在出的时候就写好了标准答案，裁决拿它对一遍。
        # 这一轨没有四道关的诊断，**不拿四道关的框去套**——那会让读者以为它做过。
        done = check_rows_html(r, p) if (r.EV[-1]["checks"] or []) else ""
        head = ("<p>这一条走的是对答案的路子：题目是造出来的，正确答案在出题时就写死了，"
                "裁决拿它对一遍就知道判没判对。它没有四道关那一套诊断。</p>")
        if done:
            head += "<p>它自己做过的检查是这几项：</p>"
        secs.append(("它做过的检查", "它做过的检查", head + done))

    # —— 三 · 打乱重算两百次（只有真做过 placebo 的运行才有）——
    if "placebo" in r.DG:
        pl = r.DG["placebo"]
        # 真实那一次落在打乱堆的哪一侧。**按它与打乱结果中位数的相对位置判**，
        # 不写死——主展那一条落在左尾，全库里有落在右尾的（真实那次比两百次全都高），
        # 照主展写死会让「只有几次比它更靠左」变成「两百次全都比它靠左」那种胡话。
        # 判错也不会静默：charts 会拿账本记的那个数反推尾部，对不上当场构建失败。
        _sorted = sorted(pl["betas"])
        tail = "low" if pl["actual"] <= _sorted[len(_sorted) // 2] else "high"
        side_cn = "更靠左" if tail == "low" else "更靠右"
        # 「两百次」是写在标题与正文里的说法，所以这里焊住它：换成别的次数就得改文案，
        # 而不是让页面继续说「两百次」。
        assert len(pl["betas"]) == 200, "打乱次数不是两百，正文说法要跟着改"
        strip = p.chart({
            "mark": "strip", "fmt": "{:.4f}", "tail": tail,
            "title": "第二道关：把名单和年份随机打乱，重算两百次",
            "note": "每一根细线是打乱之后算出的一个数。朱红那根是真实那一次。",
            "values": pl["betas"], "values_source": "diag_detail.placebo.betas",
            "actual": pl["actual"], "actual_source": "diag_detail.placebo.actual",
            "actual_label": "真实那一次",
            "p": pl["p_value"], "p_source": "diag_detail.placebo.p_value"}, r.D)
        _tail = charts._tail_count(pl["betas"], pl["actual"], tail)
        p.reg(_tail, len(pl["betas"]))
        strip_tx = (
            "<p>这一关的做法是：把「哪些城市是试验区、哪一年获批」整个打乱，重算一遍，"
            "再打乱，再算，一共两百次。打乱之后本来不该算出什么，"
            "如果打乱出来的数经常和真实那次差不多，那真实那次也就没什么特别。</p>")
        if pl.get("passed"):
            strip_tx += ("<p>两百次里只有 %s 次比真实那一次%s，真实那一次确实站得住，"
                         "这一关过了。</p>" % (p.n_(_tail), side_cn))
        else:
            strip_tx += (
                "<p>真实那一次确实偏在%s边，但两百次里还有 %s 次比它%s。"
                "按通行的门槛，这还不够。系统据此判这一关没过——"
                "<b>它没有把一个看着像的结果算成发现</b>。</p>"
                % ("左" if tail == "low" else "右", p.n_(_tail), side_cn))
        secs.append(("打乱重算两百次", "打乱重算两百次", strip_tx + strip))

    # —— 四 · 裁决 ——
    if r.is_batch:
        verdict_tx = ("<p>这一批里每个任务各自判、各自记分，分数汇进"
                      "<a class=\"lk\" href=\"/bench/\">成绩单</a>那一页，"
                      "拿去和几条参照线比。单看这一条账本，比的是它自己这一批做了什么。</p>")
        vt_title = "这一批往哪儿汇"
    elif r.diagnostics:
        _npass = sum(1 for k in r.diagnostics if r.diagnostics[k] == "pass")
        _ntot = sum(1 for k in r.diagnostics if isinstance(r.diagnostics[k], str))
        p.reg(_npass, _ntot, 200)
        p.n_(r.VD.get("score") or 0, "{:g}")
        verdict_tx = (
            "<p>%s道关只过了%s道。换一批算法重算，没有一次得出同方向的结果；"
            "它一开始报备的做法，最后也没完全照做。系统因此不给等级，这一次记 %s 分。</p>"
            '<p class="vd2">这次运行给出的全部信息只有一句：<b>%s</b>。</p>'
            % (_ml.num_cn(_ntot), _ml.num_cn(_npass), p.n_(r.VD.get("score") or 0, "{:g}"),
               r.said() or "没跑到裁决那一步"))
        if r.D["family_id"] == "real_pilot_did":
            verdict_tx += ("<p>算出来的那个数是负的，而且离能下结论还差得远。"
                           "把它读成「试验区没有用」是另一回事，那件事这一次答不了，"
                           "本页也不替它答。</p>")
        vt_title = "它会说不知道" if r.value == "null" else "裁决"
    else:
        tt = r.truth or {}
        ok = tt.get("pass")
        res = "判对了" if ok is True else ("判错了" if ok is False else "没下定论")
        p.n_(r.VD.get("score") or 0, "{:g}")
        verdict_tx = (
            '<p class="vd2">它交出来的是：<b>%s</b>。对着标准答案，%s。</p>'
            "<p>这一条按对答案计分，这一次记 %s 分。它跑的是造出来的题，"
            "不是真实数据上的发现——这一轨存在的意义是验管道，不是出结论。</p>"
            % (r.said() or "没跑到裁决那一步", res,
               p.n_(r.VD.get("score") or 0, "{:g}")))
        vt_title = "对答案的结果"
    secs.append((vt_title, vt_title, verdict_tx))

    notes = [
        ("数从哪儿来", "全部现算自这次运行的账本，页面上没有一个手写的数。"
         "图里每一个点都要能在账本里找到出处，找不到这一页就构建不出来。"),
        ("授权", "本页不出现任何一家公司的原始记录，只有汇总后的统计。"),
    ]
    if "placebo" in r.DG:
        notes.insert(1, ("两百次那张图", "图上数出来的位次，会拿去反推账本里记的那个门槛值，"
                                        "对不上就构建失败——图和账本讲的必须是同一次计算。"))

    p.toc_sections = [(desk.SECTION_NUM[i], label, "s%d" % (i + 1))
                      for i, (label, _t, _h) in enumerate(secs)]
    p.toc_sections.append((desk.SECTION_NUM[len(secs)], "研究说明", "notes"))
    body = ["<div class=\"ww\"></div>"]
    for i, (label, title, html) in enumerate(secs):
        body.append('<section id="s%d" aria-label="%s">\n'
                    '  <div class="sh"><i>%s</i><h2>%s</h2></div>\n%s\n</section>\n'
                    '<div class="ww"></div>'
                    % (i + 1, label, desk.SECTION_NUM[i], title, html))
    body.append('<div class="notes" id="notes">\n  <div class="sh"><i>%s</i>'
                '<h2>研究说明</h2></div>\n%s\n</div>'
                % (desk.SECTION_NUM[len(secs)], notes_html(notes)))

    if r.is_batch:
        h1 = "这一批的结果，<em>一条一条</em>记着"
        lede = "一条账本装着一批任务。下面是这一批里每个任务各自判成了什么。"
    elif r.diagnostics:
        _npass = sum(1 for k in r.diagnostics if r.diagnostics[k] == "pass")
        _ntot = sum(1 for k in r.diagnostics if isinstance(r.diagnostics[k], str))
        h1 = ("它算出来的数，和它<em>不肯</em>下的结论" if r.value == "null"
              else "它算出来的数，和它<em>下</em>的结论")
        lede = ("%s道关只过了%s道。下面是每一道关到底在查什么，以及它查出了什么。"
                % (_ml.num_cn(_ntot), _ml.num_cn(_npass)))
    else:
        h1 = "它算出来的数，和<em>对答案</em>的结果"
        lede = "这一条跑的是造出来的题，答案在出题时就写死了。下面是它交了什么、判成什么。"
    html = p.emit(title="第 %s 号运行 · 结果 · 实界智库" % r.code,
                  desc="它算出来的那个数、它做过的检查，以及最后判成什么。",
                  eye="运行实录 · 结果", h1=h1, lede=lede, body="\n".join(body))
    _assert_byline(r, html)
    return html


# ================================================================ 页五 · /runs/<号>/check/ 校验
# SHA-256 常数表。`crypto.subtle` 只在安全上下文可用，站点跑在明文 http 上，
# 从局域网地址打开时它是 undefined——所以页内另带一份纯 JS 实现兜底。
# 两条路都是在读者自己的机器上算，不是把构建期算好的结果贴上来。
SHA_K = [0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1,
         0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
         0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
         0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
         0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
         0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
         0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
         0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
         0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
         0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
         0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2]
assert len(SHA_K) == 64

CHAIN_JS = r"""
(function(){
/* 每核过一条就点亮链上的一格。构建期一格都不许预先点亮——
   页面发出去时它们全是灰的，颜色是读者的浏览器算出来之后才有的。 */
function light(i,ok){
 var b=document.querySelector('.lnks b[data-i="'+i+'"]');
 if(b)b.setAttribute('data-ok',ok?'1':'0');
}
/* ============ 指纹链现算 ============
   页面用两条路都能算：crypto.subtle 在安全上下文里可用；不可用时（比如从局域网 IP
   走明文 http 打开）落到下面这份纯 JS 实现。两条路都是在读者自己的机器上算，
   不是把构建期算好的结果贴上来。 */
var K=__K__;
function rotr(x,n){return ((x>>>n)|(x<<(32-n)))>>>0;}
function sha256js(b){
 var H=[0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,
        0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19];
 var l=b.length,total=((l+9+63)>>6)<<6,p=new Uint8Array(total);
 p.set(b);p[l]=0x80;
 var dv=new DataView(p.buffer);
 dv.setUint32(total-8,Math.floor(l/536870912));
 dv.setUint32(total-4,(l<<3)>>>0);
 var w=new Uint32Array(64),i,t;
 for(i=0;i<total;i+=64){
  for(t=0;t<16;t++)w[t]=dv.getUint32(i+t*4);
  for(t=16;t<64;t++){
   var x=w[t-15],y=w[t-2];
   var s0=(rotr(x,7)^rotr(x,18)^(x>>>3))>>>0,s1=(rotr(y,17)^rotr(y,19)^(y>>>10))>>>0;
   w[t]=(w[t-16]+s0+w[t-7]+s1)>>>0;}
  var a=H[0],bb=H[1],c=H[2],d=H[3],e=H[4],f=H[5],g=H[6],h=H[7];
  for(t=0;t<64;t++){
   var S1=(rotr(e,6)^rotr(e,11)^rotr(e,25))>>>0,ch=((e&f)^((~e)&g))>>>0,
       t1=(h+S1+ch+K[t]+w[t])>>>0,
       S0=(rotr(a,2)^rotr(a,13)^rotr(a,22))>>>0,
       mj=((a&bb)^(a&c)^(bb&c))>>>0,t2=(S0+mj)>>>0;
   h=g;g=f;f=e;e=(d+t1)>>>0;d=c;c=bb;bb=a;a=(t1+t2)>>>0;}
  H[0]=(H[0]+a)>>>0;H[1]=(H[1]+bb)>>>0;H[2]=(H[2]+c)>>>0;H[3]=(H[3]+d)>>>0;
  H[4]=(H[4]+e)>>>0;H[5]=(H[5]+f)>>>0;H[6]=(H[6]+g)>>>0;H[7]=(H[7]+h)>>>0;}
 var o='';
 for(i=0;i<8;i++)o+=('0000000'+H[i].toString(16)).slice(-8);
 return o;
}
var TE=new TextEncoder();
function digest(str,impl){
 var b=TE.encode(str);
 if(impl!=='js'&&window.crypto&&window.crypto.subtle)
  return window.crypto.subtle.digest('SHA-256',b).then(function(buf){
   var v=new Uint8Array(buf),o='';
   for(var i=0;i<v.length;i++)o+=('0'+v[i].toString(16)).slice(-2);
   return o;});
 return Promise.resolve(sha256js(b));
}
/* 从原始行里切出 payload 原文。账本每行是按 sort_keys 序列化的，"payload" 紧挨着
   紧挨着指纹字段，切出来的那段逐字等于当初拿去算的字节（构建期已逐条验过）。 */
function payloadOf(line){
 var a=line.indexOf('"payload":')+10,b=line.indexOf(',"payload_hash":');
 return line.slice(a,b);
}
function field(line,key){
 var m=line.match(new RegExp('"'+key+'":"([^"]*)"'));return m?m[1]:null;
}
/* 每次调用都从页面里重新读一遍账本，不吃闭包里那份。
   这样「把内联账本改一个字，重算必须报错」才是可测的——若结果来自构建期烤好的常量，
   改数据不会让它变脸，qa.py 的篡改用例立刻抓住。 */
function reverify(impl){
 var box=document.getElementById('vfy'),st=document.getElementById('vst');
 var cur=JSON.parse(document.getElementById('rd').textContent);
 var RAW=cur.raw,N=cur.n;
 var rows=RAW.map(function(l){return JSON.parse(l);});
 var okP=0,okE=0,okL=0,okG=0,bad=null;
 return digest(cur.meta,impl).then(function(h){
  if('sha256:'+h===cur.gen)okG=1; else bad=bad||'创世值';
  var prev=cur.gen,chain=Promise.resolve();
  RAW.forEach(function(line,i){
   chain=chain.then(function(){
    var r=rows[i],pv=prev;
    return digest(payloadOf(line),impl).then(function(ph){
     ph='sha256:'+ph;
     if(ph===r.payload_hash)okP++; else bad=bad||('seq '+r.seq+' 的内容指纹');
     if(r.prev_hash===pv)okL++; else bad=bad||('seq '+r.seq+' 的衔接');
     var mat='{"actor":'+JSON.stringify(r.actor)+',"event":'+JSON.stringify(r.event)
      +',"payload_hash":'+JSON.stringify(ph)+',"prev_hash":'+JSON.stringify(pv)
      +',"run_id":'+JSON.stringify(r.run_id)+',"seq":'+r.seq
      +',"task_id":'+JSON.stringify(r.task_id)+',"ts":'+JSON.stringify(r.ts)+'}';
     return digest(mat,impl).then(function(eh){
      eh='sha256:'+eh;
      var good=(eh===r.entry_hash);
      if(good)okE++; else bad=bad||('seq '+r.seq+' 的条目指纹');
      /* 这一条三项都对，才把那一格点亮；有一项不对就点成墨色 */
      light(i, good && ph===r.payload_hash && r.prev_hash===pv);
      prev=r.entry_hash;});});});});
  return chain;
 }).then(function(){
  var ok=okG===1&&okP===N&&okE===N&&okL===N;
  box.setAttribute('data-ok',ok?'1':'0');
  box.setAttribute('data-payload',okP);box.setAttribute('data-entry',okE);
  box.setAttribute('data-link',okL);box.setAttribute('data-genesis',okG);
  box.setAttribute('data-impl',(impl!=='js'&&window.crypto&&window.crypto.subtle)?'subtle':'js');
  st.className='vst'+(ok?' ok':'');
  st.innerHTML=ok?'这一页打开的时候，整本账已经在你的浏览器里<b>核过一遍</b>，全部对得上。'
                 :'核不上：账上有一条对不上。';
  return ok;
 });
}
window.reverify=reverify;
reverify();
})();
"""
CHAIN_JS = CHAIN_JS.replace("__K__", "[" + ",".join(str(k) for k in SHA_K) + "]")
assert "__K__" not in CHAIN_JS


def page_check(r):
    p = Page("runs/%s/check" % r.code, r.base + "check/", views=r.views,
             crumbs=crumbs_of(r),
             toc_sections=[("一", "这本账怎么串起来的", "s1"),
                           ("二", "在你的浏览器里核一遍", "s2"),
                           ("三", "在自己机器上核", "s3"), ("四", "研究说明", "notes")])
    p.script = CHAIN_JS
    p.reg(*_split_num(r.code))
    p.reg(0, 1, 2, 3, 4)
    p.n_(r.N)
    p.reg(r.N)
    chain = p.chart({
        "mark": "chain", "n": r.N, "n_source": "n_events",
        "title": "整本账 %d 条，一条一格" % r.N,
        "note": "页面发出去的时候这些格子全是灰的。转成朱红是你的浏览器算过之后的事。",
        "box_id": "lnkbox"}, r.D)

    intro = ("<p>账本每一条都带着一个自己的指纹，而且把前一条的指纹一起算了进去。"
             "所以这些条目是串成一串的：中间改掉任何一个字，它后面每一条都会对不上。</p>"
             "<p>第一条前面没有别的条目，它那个位置放的是这次运行的来历——"
             "用什么模型、什么配置、读哪一份数据。这一串因此首尾都是闭的，"
             "没有哪一环是凭空来的。</p>")
    verify_tx = ("<p>整本账已经原样放进这一页里了。下面这句话不是我们写好贴上去的，"
                 "是你打开这一页的时候，你的浏览器自己算出来的。</p>")
    tail_tx = ("<p>把这一页存下来，改掉里面账本的任何一个字再打开，"
               "上面那句话就会变成核不上。这是这一页唯一想证明的事。</p>"
               "<p>想在自己机器上从头核一遍的，办法写在"
               '<a class="lk" href="/repro/">复现说明</a>里。</p>')

    notes = [
        ("怎么算的", "用的是浏览器自带的那套算法；浏览器不给用的时候（比如从局域网地址打开），"
         "页面自带的一份顶上。两条路都在你自己的机器上算。"),
        ("为什么当场算", "贴现成的结果证明不了任何事——改掉数据它也不会变脸。"
         "只有当场算，改一个字才会当场露出来。"),
        ("账本原文", "原样的账本在仓库里，这一页内联的那一份与它逐字节一致。"),
    ]
    body = """
<div class="ww"></div>
<section id="s1" aria-label="这本账怎么串起来的">
  <div class="sh"><i>一</i><h2>这本账是怎么串起来的</h2></div>
  __INTRO__
</section>

<div class="ww"></div>
<section id="s2" aria-label="在你的浏览器里核一遍">
  <div class="sh"><i>二</i><h2>在你的浏览器里核一遍</h2></div>
  __VTX__
  <div class="vfy" id="vfy" data-ok="" data-impl="" data-run="__RUNID__">
    <p class="vst" id="vst">正在你的浏览器里核对……</p>
  </div>
  __CHAIN__
</section>

<div class="ww"></div>
<section id="s3" aria-label="在自己机器上核">
  <div class="sh"><i>三</i><h2>在自己机器上核</h2></div>
  __TAIL__
</section>

<div class="notes" id="notes">
  <div class="sh"><i>四</i><h2>研究说明</h2></div>
  __NOTES__
</div>
"""
    body = (body.replace("__CHAIN__", chain).replace("__INTRO__", intro)
            .replace("__VTX__", verify_tx).replace("__TAIL__", tail_tx)
            .replace("__RUNID__", r.D["run_id"])
            .replace("__NOTES__", notes_html(notes)))
    tail = p.rd({"raw": r.D["raw_lines"], "meta": r.D["meta_canonical"],
                 "gen": r.D["genesis_hash"], "n": r.N})
    return p.emit(title="第 %s 号运行 · 校验 · 实界智库" % r.code,
                  desc="这一次运行的整本账，可在你自己的浏览器里重算一遍。",
                  eye="运行实录 · 校验", h1="这本账，你可以<em>自己核</em>一遍",
                  lede="不用信我们。整本账就在这一页里，你的浏览器打开它的时候会自己算一遍。",
                  body=body, tail=tail)


# ================================================================ 全库事实
# 过程页有一句话说的是**全库**而不是这一条运行（「照剧本走的那些里两样都出现过，
# 真实模型跑的这一批里一次没有」）。它必须由全库现算，不能写死——写死的那天
# 库里多一条带「被退回」的真实轨运行，这句话就变成假的，而没有任何东西会报错。
def library_facts(codes):
    out = {"real_with_fb": 0, "scripted_with_fb": 0}
    for c in codes:
        path = os.path.join(LEDGER_DIR, c + ".json")
        if not os.path.isfile(path):
            continue
        d = json.load(open(path, encoding="utf-8"))
        has = not ({"FEEDBACK", "REVISE"} <= set(d["types_absent"]))
        tr = BY_CODE[c]["track"]
        if has and tr == "real":
            out["real_with_fb"] += 1
        if has and tr == "scripted":
            out["scripted_with_fb"] += 1
    return out


LIB = {"real_with_fb": 0, "scripted_with_fb": 0}


# ================================================================ 主流程
if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="运行总目与逐次运行四页 → site/dist/runs/")
    ap.add_argument("--only", default=None,
                    help="只出这一个登记号的四页（总目仍会重出）")
    a = ap.parse_args()

    codes = [e["code"] for e in REG["entries"]]
    LIB.update(library_facts(codes))
    if a.only:
        assert a.only in BY_CODE, "登记号不在注册表里：%s" % a.only
        codes = [a.only]

    page_index()
    by_track = {}
    for code in codes:
        r = Run(code)
        page_cover(r)
        page_log(r)
        page_result(r)
        page_check(r)
        by_track[r.track] = by_track.get(r.track, 0) + 1

    print()
    print("总目       %d 条运行（真实 %d / 脚本 %d / 批次 %d）"
          % (REG["n_runs"], REG["counts"]["real"], REG["counts"]["scripted"],
             REG["counts"]["batch"]))
    print("详情页     %d 条 × 四页 = %d 页（%s）"
          % (len(codes), len(codes) * 4,
             "，".join("%s %d" % (k, v) for k, v in sorted(by_track.items()))))
    print("图         全部经 charts.py 渲染，每个数据点已回事实源逐个核对")

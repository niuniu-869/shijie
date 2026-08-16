#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实界智库 · 机构层共享层（site-spec-v4-desk.md 第 4/5 节的可执行部分）。

站点自 v4 起分两层：

  刊物层  /                受众＝评委第一落点、领导     体例＝要报，动词＝刊发
  机构层  /run/ /bench/ /holdings/ /repro/   受众＝技术审稿人   体例＝档案，动词＝运行/比对/交代

本模块只放**两层共用**或**机构层四页共用**的东西：三张禁用词表、档案体 CSS、
`.toc` 目次 rail、共享构建断言。四个 build 脚本一律从这里取，不各自硬编码。

长文形制母本是**当初的正文页**：左侧 sticky 竖排目次 + 单声道纵向长文 + 行内条形表。
（那一页 2026-08-07 已整页去掉，形制留在本模块里。）首页那副面孔——两栏 + 侧栏地图
+ 通栏增列——属于刊物层。

—— 禁用词为什么是三张表 ——

    BAD_PUB          技术术语（哈希/回归/固定效应/显著/系数…）
    BAD_ALL_WORDING  措辞禁语（导致/促进/驱动…）+ GOAI
    BAD_ALL_STALE    已撤下的旧口径数字（1.39 / 1.79 / 148 个）

第三张表是**口径守卫不是术语守卫**：那几个数字是 2026-08-05 统一口径时撤下的，
重现即同页两套口径。把它跟技术术语混成一张表再按层放行，就等于把口径守卫也放行了。

**2026-08-06 当轮：三张表现在全站都生效。** 拆表的初衷是「机构层受众是技术审稿人，
放行技术术语」，用户看完实际页面后推翻了这条——受众重新定为「评委随手翻，看不懂就划走」。
拆分保留着（哪天真要做技术审稿人版本可以直接用），但两层现在都走 `BAD_PUBLICATION`，
另加 `assert_no_jargon` 按拉丁串白名单兜底。
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))

# ================================================================ 三张禁用词表
# 表一：技术术语。刊物层受众按「对 AI 的理解停留在 2016 年」校准，这些词一个都不许出现；
# 机构层受众是技术审稿人，账本流里不让写「规格」「检验」反而是装傻。
BAD_PUB = ("哈希", "双轨", "DiD", "固定效应", "回归", "标准误", "显著", "系数",
           "β", "聚类", "安慰剂")

# 表二：措辞禁语。两层都禁，理由不同层却同一条——说/做两个系数都显著为正，
# 「钱没到」是假的；主展 run 的 verdict 是 null，「导致/促进/驱动」是越界。
BAD_ALL_WORDING = ("导致", "促进", "驱动", "钱没到", "无效应", "没有反应", "GOAI")

# 表三：旧口径数字。2026-08-05 第五期统一到主口径（市＋省）后撤下，全站不得重现。
BAD_ALL_STALE = ("1.39", "1.79", "148 个", "0.0044")

# 表四（非分层项）：构建卫生与旧版残留。跟受众分层无关，两层一律禁。
BAD_ALL_BUILD = ("TODO", "TBD", "待填", "占位", "prefers-color-scheme", "data-theme",
                 "@import", "@keyframes", "animation:", "box-shadow")

BAD_ALL = BAD_ALL_WORDING + BAD_ALL_STALE + BAD_ALL_BUILD
BAD_PUBLICATION = BAD_PUB + BAD_ALL          # 刊物层实际生效的全表


def assert_pub_table_covers():
    """BAD_PUB ⊆ 刊物层实际所用表。

    禁用词在 `build_home.py` 里另有一份独立硬编码列表（历史原因，它比本模块早）。
    本函数读它的源码取出实际所用表，断言本模块的 BAD_PUB 是其子集——
    否则「机构层放行技术术语」这个分层动作会在某天变成「刊物层也悄悄放行了」。
    读源码不 import：build_home 一 import 就会去连 $SHIJIE_REAL_DATA_DIR 三个库。
    """
    for fn in ("build_home.py",):
        src = open(os.path.join(HERE, fn), encoding="utf-8").read()
        m = re.search(r"\nfor w in \((.*?)\):\n", src, re.S)
        assert m, "%s 里找不到禁用词循环" % fn
        used = set(re.findall(r'"([^"]+)"', m.group(1)))
        miss = [w for w in BAD_PUB if w not in used]
        assert not miss, "%s 的禁用词表漏了刊物层术语红线：%s" % (fn, miss)


# ================================================================ 共享构建断言
def scan_no_banned(scan, layer):
    """禁用词扫描。layer='pub' 用全表，layer='desk' 放行技术术语、其余照禁。

    scan 是**剔除内嵌字体 base64 之后**的成品全文（页面文案、CSS、JS 一个字不豁免）：
    二进制载荷的随机字符必然撞上 DiD/TBD 这类纯字母词，扫它没有意义。
    """
    assert layer in ("pub", "desk")
    table = BAD_PUBLICATION if layer == "pub" else BAD_ALL
    for w in table:
        assert w not in scan, "禁用词命中（%s 层）：%s" % (layer, w)


def scan_no_external(scan):
    """零外部资源，按属性实质判定（不是字符串扫描——OFL 声明里的网址是注释纯文本）。"""
    for m in re.finditer(r'(?:src|href)\s*=\s*"([^"]*)"', scan):
        u = m.group(1)
        assert not u.startswith(("http://", "https://", "//")), "外部资源：%s" % u
    for m in re.finditer(r"url\(\s*['\"]?([^'\")]*)", scan):
        assert m.group(1).startswith("data:"), "非 data: 的 url()：%s" % m.group(1)


# 页面上允许出现的拉丁串，只有名字，没有标识符。
# DeepSeek 是模型的名字，SHIJIE 是刊名的拼写，AI 已经是中文语境里的常用词。
LATIN_OK = {"DeepSeek", "SHIJIE", "AI"}
LATIN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


def assert_no_jargon(visible):
    """机构层可见文本里不许出现任何拉丁标识符、指纹或命令行。

    2026-08-06 用户当轮推翻了「机构层按技术审稿人校准、放行技术术语」那条分层决定：
    受众重新定为「评委随手翻，看不懂就划走」。术语靠自觉删是删不干净的——
    `sha256:70e7020f4f20…`、`treated_post`、`make replay` 这类东西一处漏网就露馅，
    所以这里按**拉丁串白名单**机器判：表外一个都不许有。
    """
    bad = sorted({t for t in LATIN_RE.findall(visible) if t not in LATIN_OK})
    assert not bad, "可见文本出现拉丁标识符（机构层已改为给外行读）：%s" % bad[:12]
    for pat in ("sha256", "$ ", "0x", "://"):
        assert pat not in visible, "可见文本出现代码痕迹：%s" % pat


def scan_no_f1_path(scan):
    """线上路径不许出现 f1（2026-08-06 用户拍板）。按可跳转属性判定，不扫注释。"""
    for m in re.finditer(r'(?:src|href|action)\s*=\s*"([^"]*)"', scan):
        assert "f1" not in m.group(1), "路径里还有 f1：%s" % m.group(1)


def assert_links_live(scan):
    """页内每一条站内链接都必须落在真实存在的路由上。

    2026-08-07 抓到一条：`/repro/` 正文里留着指向旧 `/run/` 的链接，那条路径已经删了，
    只靠 serve.py 的 302 兜着——页面里不该留这种链接，而且下一次清理跳转它就死了。
    这类链接不会让构建失败、不会让走查失败，只有人点进去才发现。

    判据是**注册表 + 固定六条**，不是「dist 里有没有这个文件」：后者会把「页面还没建」
    和「路径根本不存在」混成一件事，也会让本断言依赖构建顺序。
    """
    reg_path = os.path.join(HERE, "data", "registry.json")
    codes = set()
    if os.path.isfile(reg_path):
        import json as _json
        with open(reg_path, encoding="utf-8") as f:
            codes = {e["code"] for e in _json.load(f)["entries"]}
    fixed = {"/", "/runs/", "/bench/", "/holdings/", "/repro/"}
    bad = []
    for m in re.finditer(r'href="(/[^"#?]*)"', scan):
        u = m.group(1)
        if not u.endswith("/"):
            u += "/"
        if u in fixed:
            continue
        parts = [x for x in u.split("/") if x]
        ok = (len(parts) >= 2 and parts[0] == "runs" and parts[1] in codes
              and (len(parts) == 2 or (len(parts) == 3
                                       and parts[2] in ("log", "result", "check"))))
        if not ok:
            bad.append(m.group(1))
    assert not bad, "页面链到了不存在的路径：%s" % sorted(set(bad))


def assert_css_wellformed(css):
    """CSS 注释与花括号必须配平。

    2026-08-07 踩过一次：往一段注释的开头插新内容时带上了结尾 `*/`，把原注释的后半截
    甩成了裸文本。解析器把那段中文当选择器，一路吃到下一个 `{`——**恰好是紧跟其后的
    `.mast{`**，于是整条规则被吞掉。报头没钉住，而构建、断言、走查全部照常通过。
    肉眼看源码是看不出来的，只有量渲染后的坐标才发现。这条从此机器判。
    """
    assert css.count("/*") == css.count("*/"), \
        "CSS 注释不配平：%d 处开、%d 处闭" % (css.count("/*"), css.count("*/"))
    nc = css_rules(css)
    assert nc.count("{") == nc.count("}"), \
        "CSS 花括号不配平：%d 开、%d 闭" % (nc.count("{"), nc.count("}"))
    # 注释外不许出现连续两个以上非 ASCII 字符却不带 { 的「选择器」——那多半是漏网的注释残渣
    for seg in re.split(r"[{}]", nc):
        head = seg.strip().split("\n")[0].strip()
        if head and not head.startswith(("@", ".", "#", "*", ":", "[")) and \
                sum(1 for c in head if ord(c) > 0x2E80) > 3:
            raise AssertionError("CSS 里有疑似漏网的注释残渣当成了选择器：%r" % head[:60])


def css_rules(css):
    """去注释后的 CSS——规则类断言的扫描对象。"""
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def assert_no_card(css):
    """无卡片纪律要长牙。

    v3 两页四边 `border:` 零处、单边 border 44 处，但「无卡片」在机器上其实只由
    border-radius / box-shadow 两条守着。机构层一上表格最容易长出四周框线的格子，
    故加这条：**CSS 禁四边 `border:` 简写**（`border:0` 是抹控件原生边框，放行），
    只许 border-top/bottom/left/right。圆角同样只许 0。
    """
    nc = css_rules(css)
    for m in re.finditer(r"(?:^|[;{\s])border:\s*([^;}]+)", nc):
        v = m.group(1).strip()
        assert v in ("0", "none"), "出现四边 border 简写（卡片的第一步）：%s" % v
    for m in re.finditer(r"border-radius:\s*([^;}]+)", nc):
        assert m.group(1).strip() == "0", "出现非零圆角：%s" % m.group(1)


def assert_font_weights(css):
    """宋体只有 400/700 两个字面，其余会被合成加粗。"""
    nc = css_rules(css)
    for m in re.finditer(r"font-weight:\s*(\d+)", nc):
        assert m.group(1) in ("400", "700"), "字重 %s 无对应字面" % m.group(1)
    for m in re.finditer(r"font:\s*(\d+)\s", nc):
        assert m.group(1) in ("400", "700"), "font 简写里的字重 %s 无对应字面" % m.group(1)


def assert_transition_whitelist(css):
    """动的只许是数据本身：transition 只许落在数据驱动的属性上。"""
    ok = ("fill-opacity", "opacity", "stroke-width", "color", "background", "none")
    for m in re.finditer(r"transition:([^;}]*)", css_rules(css)):
        for part in m.group(1).split(","):
            p = part.strip().split()
            if not p:
                continue
            assert p[0] in ok, "transition 属性越界：%s" % p[0]


def visible_text(html):
    """成品 HTML → 可见文本。

    剥标签用**空格**替换而非空串：否则 `<span>2002</span><span>2025</span>` 会粘成
    `20022025`，被数字白名单当成一个未登记的假数。
    """
    v = re.sub(r"<style>.*?</style>", " ", html, flags=re.S)
    v = re.sub(r"<script.*?</script>", " ", v, flags=re.S)
    v = re.sub(r"<!--.*?-->", " ", v, flags=re.S)
    return re.sub(r"<[^>]+>", " ", v)


NUM_RE = r"[+\-−]?\d[\d,]*(?:\.\d+)?%?"
TRACED_RE = re.compile(r'<(?:span|i|b|em)\s+class="(?:num|hash)">(.*?)</(?:span|i|b|em)>')
TRACE_MIN = 4


def assert_numbers(html, allowed, source=None):
    """数字白名单 + 溯源判定（v4 第 5 节）。

    v3 的白名单机制在机构层会被哈希、−0.004836…、CI 区间瞬间打爆。**白名单保留**，
    但对 `.num` / `.hash` 节点改用**溯源判定**：其文本必须是事实源（账本原文）的
    **逐字子串**，不等即构建失败。这条比白名单更强——白名单只证明「有人登记过」，
    溯源证明「跟账本一个字不差」。

    判过的 `.num`/`.hash` 节点整块从可见文本里摘掉，再对剩下的数字走白名单。
    **只有长度 ≥ TRACE_MIN 的串才配走溯源**：「1」「42」这种短串在几十 KB 账本里
    必然能找到，放它走溯源等于不检查，一律回到白名单逐个登记出处。
    """
    traced = []
    for m in TRACED_RE.finditer(html):
        t = m.group(1).strip()
        assert len(t) >= TRACE_MIN, "溯源节点「%s」太短，短串请走白名单登记出处" % t
        assert source is not None and t in source, "溯源失败：「%s」不是事实源的逐字子串" % t
        traced.append(t)
    vis = visible_text(TRACED_RE.sub(" ", html))
    alien = sorted({t for t in re.findall(NUM_RE, vis) if t not in allowed})
    if alien:
        ctx = []
        for t in alien:
            # 定位要用 NUM_RE 的匹配位置，不能用 vis.find(t)——找「6」会先撞进「60」里，
            # 报出来的上下文跟真正出问题的地方无关，白白多跑一轮。
            i = next((m.start() for m in re.finditer(NUM_RE, vis) if m.group(0) == t), -1)
            ctx.append("%s ←「…%s…」" % (t, " ".join(vis[max(0, i - 45):i + 45].split())))
        raise AssertionError("页面出现未登记数字：\n  " + "\n  ".join(ctx))
    return len(traced)


# ================================================================ 档案体 CSS（继承 v3 视觉语言）
# 继承不动的：色板纸/墨/朱、思源宋体子集内嵌、文武线、无卡片无阴影无圆角、浅色 only、
# 字重只许 400/700、朱砂稀缺纪律。
# 机构层三处差异（v4 第 4 节）：
#   ① 增系统等宽栈 --mono，**仅用于** seq / 哈希前缀 / 事件名 / 字段名——账本流没有等宽读不了
#   ② 允许表格，但形制写死：沿用正文页六项表的行内条形 + 单边细线，全站继续零 <table>
#   ③ 脚注结构化放行：只许在 .fieldrow dd 内、单条 <40 字，且该页 #notes 仍须存在且唯一
CSS = """
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;scrollbar-width:none}
html::-webkit-scrollbar{width:0;height:0}
:root{
 --paper:#EBECE8;--tx:#161A1E;--tx2:#494F55;--tx3:#6E757B;
 --rule:#C6C9C2;--rule2:#D9DBD4;
 --zhu:#B0271F;--zhutx:#95201A;--mo:#1A2127;
 --serif:'SJSerif','Songti SC','Noto Serif CJK SC','Source Han Serif SC',serif;
 --sans:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei','Noto Sans CJK SC',sans-serif;
 --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace;
 /* 固定顶栏的高度。目次 rail、回放控制条、锚点落点全都要减掉它，
    所以只能有这一处定义——各处自己写死数值，改一次栏高就会散架。 */
 --barh:76px;
}
body{margin:0;background:var(--paper);color:var(--tx);overflow-x:hidden;
 font:400 19px/1.95 var(--serif);-webkit-font-smoothing:antialiased;
 font-variant-numeric:tabular-nums}
a{color:inherit;text-decoration:none}
.wrap{max-width:880px;margin:0 auto;padding:0 clamp(20px,3vw,44px)}
p{margin:14px 0 0}

/* ── 机构层固定顶栏（双壳的机构那一壳）──────────────
   刊物层保留报头，机构层用这一条常驻栏。无卡片纪律照旧：只有下边一条线，
   没有四边框、没有圆角、没有投影。 */
.dbar{position:sticky;top:0;z-index:20;background:var(--paper);
 border-bottom:1px solid var(--mo)}
.dbi{max-width:1280px;margin:0 auto;padding:0 clamp(20px,3vw,44px);
 display:flex;align-items:center;gap:clamp(16px,2.6vw,40px);height:46px}
.dhome{display:flex;align-items:center;gap:10px;flex:none}
.dhome svg.sj{height:22px}
.dhome b{font-size:15.5px;font-weight:700;letter-spacing:.22em;margin-right:-.22em}
.dnv{display:flex;gap:clamp(14px,2vw,28px);flex:1 1 auto;min-width:0;overflow:hidden}
.dnv a{font:400 15px/1.6 var(--sans);letter-spacing:.06em;color:var(--tx2);
 padding:2px 0;border-bottom:2px solid transparent;white-space:nowrap}
.dnv a:hover{color:var(--tx)}
/* 当前栏目：加粗 + 墨色下划线。不用色块也不用底纹——那是产品站的语汇。 */
.dnv a.on{color:var(--tx);font-weight:700;border-bottom-color:var(--mo)}
.dback{flex:none;font:400 13.5px/1.6 var(--sans);color:var(--tx3);white-space:nowrap}
.dback:hover{color:var(--tx2)}
.dcrumb{max-width:1280px;margin:0 auto;padding:0 clamp(20px,3vw,44px) 8px;
 font:400 13px/1.6 var(--sans);color:var(--tx3);letter-spacing:.04em;
 display:flex;flex-wrap:wrap;align-items:baseline;gap:0 7px}
.dcrumb a{color:var(--tx2);border-bottom:1px solid var(--rule)}
.dcrumb i{font-style:normal;color:var(--rule)}
/* 面包屑末段摊开成的视图切换：当前那一项加粗不给链接 */
.dvw a{margin:0 1px}
.dvw b{font-weight:700;color:var(--tx)}
/* 登记号在面包屑里是等宽的：它是编号不是词，跟中文混排时不等宽会歪。 */
.dcrumb .cd{font-family:var(--mono);letter-spacing:0}
/* 锚点落点要躲开顶栏，否则点目次跳过去，小节标题正好压在栏底下看不见。 */
[id]{scroll-margin-top:calc(var(--barh) + 14px)}

/* 骨架：宽屏左侧 sticky 目次 rail + 单声道正文（形制取自正文页，不是首页两栏）。
   窄屏 display:none——目次是长文的辅具，不是导航条。 */
.pg{display:block}
.toc{display:none}
@media (min-width:1360px){
 .pg{display:grid;grid-template-columns:1fr minmax(0,880px) 1fr;align-items:start}
 .pg .wrap{grid-column:2;margin:0}
 .toc{display:block;grid-column:1;position:sticky;top:var(--barh);justify-self:end;
  padding:34px clamp(20px,2.2vw,44px) 0 0;max-width:16em}
 .toc b{display:block;font:400 12.5px/1.6 var(--sans);letter-spacing:.3em;color:var(--tx3);
  padding-bottom:10px;border-bottom:1px solid var(--rule);font-weight:400}
 .toc a{display:block;margin-top:11px;font-size:15.5px;line-height:1.6;color:var(--tx2)}
 .toc a i{font-style:normal;font:400 12.5px/1.6 var(--sans);letter-spacing:.24em;
  color:var(--tx3);margin-right:8px}
 .toc a:hover{color:var(--zhutx)}
}

/* 文武线 */
.ww{height:5px;border-top:3px solid var(--mo);border-bottom:1px solid var(--mo);margin:36px 0 30px}
.ww2{height:5px;border-top:1px solid var(--mo);border-bottom:3px solid var(--mo);margin:40px 0 0}

/* 刊头 */
.brow{display:flex;justify-content:space-between;padding:15px 0 10px;
 font-family:var(--sans);font-size:13.5px;letter-spacing:.18em;color:var(--tx2)}
.brow a{border-bottom:1px solid var(--rule)}
.mast .ww{margin:0 0 22px}
.brand{display:flex;align-items:center;gap:20px}
svg.sj{display:block;height:54px;width:auto;fill:var(--mo);stroke:var(--mo)}
.bt{display:flex;align-items:baseline;gap:14px;border-left:1px solid var(--rule);padding-left:20px}
.bt b{font-size:21px;font-weight:700;letter-spacing:.3em;margin-right:-.3em}
.bt i{font-style:normal;font-family:var(--sans);font-size:13px;letter-spacing:.3em;color:var(--tx3)}

/* 标题区 */
h1{margin:30px 0 0;font-size:34px;line-height:1.6;font-weight:700;letter-spacing:.01em}
h1 em{font-style:normal;color:var(--zhutx)}
.lede{margin:18px 0 0;font-size:20px;line-height:2.0;color:var(--tx2);max-width:37em}

/* 小节头 */
.sh{display:flex;align-items:baseline;gap:14px}
.sh i{font-style:normal;font-family:var(--sans);font-size:13.5px;letter-spacing:.34em;color:var(--tx3)}
.sh h2{margin:0;font-size:24px;font-weight:700;letter-spacing:.04em}
section p{max-width:37em}

/* 等宽：只给编号与账本原值。中文一律不进等宽栈 */
.mn,.hash,.num,.fk{font-family:var(--mono);font-variant-numeric:tabular-nums}
/* 编号、时间戳、长指纹都是不可断的长串，390 视口上一条就能把整页撑出横向溢出。
   断行放在这里统一开，别指望每处调用点记得加。 */
.hash,.num{word-break:break-all;overflow-wrap:anywhere}
.hash{font-size:13.5px;color:var(--tx3);letter-spacing:-.01em}
/* 事件行第二列现在装的是中文动作名（开跑/查数据/交稿），
   既不能进等宽栈也不能斜体——中文斜体是合成出来的，很脏 */
.evk{font-style:normal;font-family:var(--sans);font-size:14px;
 letter-spacing:.02em;color:var(--tx2)}

/* 行内条形表（沿用正文页六项表形制：单边细线、无框、无斑马纹、全站零 <table>） */
.bars{margin-top:14px;font-variant-numeric:tabular-nums}
.br,.bhd{display:grid;align-items:center;gap:0 16px;padding:7px 0}
.bhd{padding-bottom:7px;border-bottom:1px solid var(--rule2);color:var(--tx3);
 font-family:var(--sans);font-size:13.5px}
.br{border-bottom:1px solid var(--rule2)}
.br:last-child{border-bottom:0}
.br .nm{font-style:normal;font-size:17px;line-height:1.5;color:var(--tx)}
.br .trk{position:relative;display:block;height:13px}
.br .trk b{position:absolute;top:0;bottom:0;left:0;width:var(--w);background:var(--mo);opacity:.55}
.br .v,.br .pc,.bhd .v,.bhd .pc{font-style:normal;text-align:right;font-size:15px;color:var(--tx)}
.br .pc{color:var(--tx2)}

/* 字段字典 / 定义行：机构层唯一结构化放行脚注的容器（dd 内单条 <40 字） */
.fieldrow{display:grid;grid-template-columns:12em 1fr;gap:4px 18px;margin-top:10px;
 padding-top:10px;border-top:1px solid var(--rule2)}
.fieldrow:first-of-type{border-top:0}
.fieldrow dt{margin:0;font-family:var(--mono);font-size:14.5px;color:var(--tx2);word-break:break-all}
/* 17px 是刻意的：低于 16.5 就会被 qa.py 的脚注判据算成小字备注块。
   字段说明是正文的一部分，不是脚注，本来也不该缩到小字里去。 */
.fieldrow dd{margin:0;min-width:0;font-size:17px;line-height:1.8;color:var(--tx2)}

/* 研究说明（每页唯一小字收纳节） */
.notes{border-top:1px solid var(--rule);margin-top:36px;padding-top:14px}
.notes .sh h2{font-size:18px}
.nrow{display:flex;gap:16px;margin-top:12px;font-size:15.5px;line-height:1.9;color:var(--tx2)}
.nrow i{flex:none;width:4.6em;font-style:normal;font-family:var(--sans);
 letter-spacing:.12em;color:var(--tx3)}
.nrow p{margin:0;max-width:44em}

/* 页脚：只剩披露句。栏目导航与「回要报」已收归顶栏一处（2026-08-07 二稿）。 */
.foot{padding:16px 0 46px;font:400 13.5px/1.95 var(--sans);color:var(--tx3)}
.foot .disc{margin:10px 0 0}

@media (max-width:720px){
 :root{--barh:68px}
 .wrap{padding:0 20px}
 body{font-size:18px;line-height:1.9}
 /* 390 视口上顶栏放不下「实界智库 + 四栏 + 回要报」。砍的顺序是想清楚的：
    先砍「回要报」（页脚有同一条），再砍机构名的字（留小刊头，认得出是谁家的站），
    四个栏目一个都不砍——那是这条栏存在的全部理由。 */
 .dbi{height:42px;gap:14px;padding:0 20px}
 .dhome b,.dback{display:none}
 .dnv{gap:16px}
 .dnv a{font-size:14.5px}
 .dcrumb{padding:0 20px 7px;font-size:12.5px}
 .brow{font-size:13px;letter-spacing:.1em}
 .brand{gap:14px}
 svg.sj{height:44px}
 .bt{padding-left:14px;gap:10px}
 .bt b{font-size:18px;letter-spacing:.22em;margin-right:-.22em}
 h1{font-size:24.5px;line-height:1.62}
 .lede{font-size:18px}
 .sh h2{font-size:21px}
 .fieldrow{grid-template-columns:1fr;gap:2px}
 .nrow{flex-direction:column;gap:2px;margin-top:14px}
 .nrow i{width:auto}
}
"""


# 机构层四个栏目。顺序按复赛拿分点排（完整账本 / 参照系 / 可运行环境 / 复现说明），
# 不按「网站通常有什么页面」排。
#
# 三元组是 (路径, 全名, 顶栏短名)。顶栏放不下四个四字词——390 视口上一行挤不进去，
# 换行又会把顶栏撑成两层。全名仍用在页脚与目次里，那两处不缺横向空间。
PAGES = [("/runs/", "运行实录", "运行"), ("/bench/", "成绩单", "成绩单"),
         ("/holdings/", "馆藏总目", "馆藏"), ("/repro/", "复现说明", "复现")]


def _under(current, href):
    """current 是不是这个栏目的根页。

    **按相等判，不按前缀判**（2026-08-07 二稿改回来的）。前缀判会让读者在
    `/runs/<号>/result/` 上看到「运行」那一栏亮着，可点它并不回到当前位置，
    而是跳出这次运行回到总目——亮着的东西点下去去了别处，比不亮更糟。
    进到某一次运行之后，层级由面包屑交代，顶栏只说「你在机构层」。
    """
    return bool(current) and current == href


def siblings(current, sep=" · "):
    """同层其余三栏的链接。当前栏只出名字不出链接——链到自己是导航条的老毛病。"""
    out = []
    for href, name, _short in PAGES:
        out.append(name if _under(current, href) else '<a href="%s">%s</a>' % (href, name))
    return sep.join(out)


def toc(sections, current=None, back=None):
    """左侧 sticky 竖排目次（形制取自正文页 `.toc`，窄屏隐藏）。

    sections: [(序号, 标题, 锚点 id), …]

    **只放本页目次，不放栏目导航**（2026-08-07 二稿）。此前这里的尾巴挂着同层四栏
    加一条回要报，而顶栏已经常驻着同一组入口，页脚还有第三份——同一组链接一页三遍，
    措辞还不一样（顶栏短名、这里全名）。有了常驻顶栏，后两份都是冗余。
    `current` 与 `back` 保留在签名里只为不改调用点，已不产生任何输出。
    """
    items = "".join('<a href="#%s"><i>%s</i>%s</a>' % (i, n, t) for n, t, i in sections)
    return ('<nav class="toc" aria-label="本页目次"><b>本 页 目 次</b>%s</nav>' % items)


def footer(current=None):
    """页脚：只留全站唯一披露句。

    栏目导航与「回要报」都已收归顶栏一处（2026-08-07 二稿）。页脚原来那一行是
    第三份重复，且「回要报」在顶栏右上已经有一条——同一个动作两个位置。
    """
    return '<footer class="foot"><p class="disc">%s</p></footer>' % FOOT


def deskbar(sj_svg, current, crumbs=(), views=()):
    """机构层固定顶栏 + 面包屑（2026-08-07 起，站点双壳里的机构层那一壳）。

    刊物层保留报头（期号 · 版面 · 日期），机构层换这一条：小刊头 + 四个栏目 +
    回要报，滚动时常驻。两层视觉语言不同是**故意**的——刊物的动词是刊发，
    机构的动词是运行与查阅，同一套导航会把两边都做拧。

    crumbs: [(href 或 None, 文字), …]。末项一律不给链接（链到当前页是导航条的老毛病）。
    面包屑是登记号能被读者看见的地方——一次运行的过程、结果、校验三页共用一个号，
    没有这一行，读者不知道自己在哪一次运行里面。

    views: [(href, 文字), …]，接在面包屑末尾，当前那一项不给链接。
    这几页是同一次运行的几个面，本该互相切得动；在此之前从「结果」去「过程」
    得先退回封面。**不另起一行**——面包屑最后一段本来就是「你在哪个面」，
    把它就地摊开成全部几个面，比再加一行导航省一行高度，读起来也更顺。
    """
    nav = "".join(
        '<a href="%s"%s>%s</a>' % (href, ' class="on"' if _under(current, href) else "", short)
        for href, _name, short in PAGES)
    cr = ""
    if crumbs:
        parts = []
        for i, (href, text) in enumerate(crumbs):
            last = i == len(crumbs) - 1
            parts.append('<span>%s</span>' % text if last or not href
                         else '<a href="%s">%s</a>' % (href, text))
        if views:
            vs = " · ".join(
                ('<b>%s</b>' % t) if h == current else '<a href="%s">%s</a>' % (h, t)
                for h, t in views)
            parts.append('<span class="dvw">%s</span>' % vs)
        cr = '<div class="dcrumb">%s</div>' % '<i>›</i>'.join(parts)
    return ('<header class="dbar">\n'
            '  <div class="dbi">\n'
            '    <a class="dhome" href="/">%s<b>实界智库</b></a>\n'
            '    <nav class="dnv" aria-label="栏目">%s</nav>\n'
            '    <a class="dback" href="/">← 回要报</a>\n'
            '  </div>\n%s</header>' % (sj_svg, nav, cr))


def masthead(sj_svg, kicker, back=("/", "← 回要报"), date="二〇二六年八月"):
    return ('<header class="mast">\n'
            '  <div class="brow"><a href="%s">%s</a><span>%s</span></div>\n'
            '  <div class="ww"></div>\n'
            '  <div class="brand">%s<div class="bt"><b>实界智库</b><i>%s</i></div></div>\n'
            '</header>' % (back[0], back[1], date, sj_svg, kicker))


# 页脚：两条授权口径**相反**，不许混谈。政府工作报告是国家机关公文，可展示原文；
# 企业数据只出聚合。这一句是全站披露锚点，四页逐字一致。
FOOT = ("政府工作报告为公开公文，可展示原文；上市公司数据只以汇总统计呈现。"
        "实界 SHIJIE · 二〇二六年八月")

SECTION_NUM = ("一", "二", "三", "四", "五", "六", "七", "八")


def masthead_glyph(glyphs):
    """刊头小书法「实界」（毛体 · 方正大草 K3），与刊物层同源同一份 glyphs.json。"""
    ch = glyphs["mao"]["chosen"]
    assert ch["study"] == "mao-study-K3" and ch["chars"] == "实界"
    assert ch["stroke_upm"] == 3 and ch["source"] == "FZDaCaoS-R-GB"
    zh, track, stk = glyphs["mao"]["glyphs"], -0.20, ch["stroke_upm"]
    xo = [0.0]
    for c in "实界"[:-1]:
        xo.append(xo[-1] + zh[c]["adv"] * (1 + track))
    bx0 = min(xo[i] + zh[c]["bounds"][0] for i, c in enumerate("实界"))
    bx1 = max(xo[i] + zh[c]["bounds"][2] for i, c in enumerate("实界"))
    by0 = min(zh[c]["bounds"][1] for c in "实界")
    by1 = max(zh[c]["bounds"][3] for c in "实界")
    pad = 10 + stk
    sw = ' stroke-width="%d" stroke-linejoin="round" stroke-linecap="round"' % stk
    svg = ('<svg class="sj" viewBox="%.0f %.0f %.0f %.0f" aria-hidden="true">'
           '<g transform="scale(1,-1)">%s</g></svg>'
           % (bx0 - pad, -(by1 + pad), bx1 - bx0 + 2 * pad, by1 - by0 + 2 * pad,
              "".join('<path d="%s" transform="translate(%.0f,0)"%s/>'
                      % (zh[c]["d"], xo[i], sw) for i, c in enumerate("实界"))))
    assert svg.count('stroke-width="3"') == 2
    return svg


def page(title, description, body, css, fonts_mod, extra_font_text="", script=""):
    """组页：扫可见文本 → 字体子集 → 内联，返回 (HTML, SCAN, FONT_ST)。

    SCAN 是剔除字体 base64 后的成品全文，交给各类扫描断言。
    """
    # 内联数据块（<script type="application/json">）不参与字形子集：它不渲染，
    # 却会把只出现在账本原文里的字拖进字体，白白撑大产物。
    vis = re.sub(r"<script[^>]*>.*?</script>", " ", body, flags=re.S)
    vis = re.sub(r"<[^>]+>", "", vis)
    font_css, chars, st = fonts_mod.embed_css(vis + extra_font_text)
    missing = {c for c in vis if c.strip() and c.isprintable()} - chars
    assert not missing, "可见文本有字形不在子集内（会掉回系统字体）：%s" % sorted(missing)
    tail = ("\n<script>%s</script>" % script) if script else ""
    html = ('<!doctype html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
            '<title>%s</title>\n'
            '<meta name="description" content="%s">\n'
            '<link rel="icon" href="data:,">\n'
            '%s\n<style>%s\n%s</style>\n</head>\n<body>%s%s\n</body>\n</html>\n'
            % (title, description, fonts_mod.license_comment(st), font_css, css, body, tail))
    scan = html.replace(font_css, "")
    assert len(scan) < len(html) and "@font-face" not in scan
    return html, scan, st


def write(subdir, html):
    out = os.path.join(HERE, "dist", subdir)
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "index.html")
    open(path, "w", encoding="utf-8").write(html)
    print("/%s/  index.html  %.1f KB" % (subdir, len(html.encode()) / 1024))
    return path


if __name__ == "__main__":
    assert_pub_table_covers()
    print("三张禁用词表：BAD_PUB %d 项（仅刊物层）  BAD_ALL_WORDING %d  BAD_ALL_STALE %d"
          % (len(BAD_PUB), len(BAD_ALL_WORDING), len(BAD_ALL_STALE)))
    print("刊物层实际生效 %d 项；机构层生效 %d 项（放行技术术语，措辞与口径守卫不放行）"
          % (len(BAD_PUBLICATION), len(BAD_ALL)))

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实界智库 站点走查（playwright 实测，非 grep）：
对 site/dist 自起本地 http.server（--port，默认 20035）逐页走查
三视口 1920×1080 / 1440×900 / 390×844。

走查面（2026-08-07 更新）：**首页 1 + 机构层 8 = 9 页**走全项——
运行总目、主展运行的封面/过程/结果/校验、成绩单、馆藏总目、复现说明。
另有**脚本轨与批次轨各抽一条运行的四页**走精简项（1440 单视口）：
它们的页面模型与主展分的是不同的案（无打乱明细、无四道关、一本账多个成员），
只测主展等于那两案没人测。全库 424 页的构建期断言在 build_runs.py 里逐页跑过。

 1 外部请求逐条计数（必须 0）    2 横向溢出（必须 0）   3 最小可见字号（≥12.5）
 4 JS 报错 0                     5 禁用词 0（含 GOAI 与已撤下的旧口径数字）
 6 正文页脚注纪律：研究说明与页脚之外，无小字备注块
 7 毛体选定字形（mao-study-K3 描边 3）在页；「示意地图」合规句每页恰一次；地图 SVG 恰一个
 8 内嵌宋体真加载（document.fonts 实测，不是看 CSS 里写了什么）
 9 侧栏 sticky：滚过第一屏后地图仍在视口内（首页 1920/1440）
10 地图年表真在逐年重绘：自动播放期间采样到多个不同着墨指纹——
   「一次渲染终态」会只有 1 个指纹，本项即为不可规避判据（同 shijie-frontend-lessons 一条）
11 地图交互：拖时间轴换年份→读数与着墨都变；点省→出该省细账；
   点试验区→出批复年，批复年不详者如实说不详（18 个落点、4 个不详）
12 截图：三页分屏截满全页 + 首页刊头/地图特写
"""
import argparse, json, os, re, sys, threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(HERE, "dist")
sys.path.insert(0, HERE)
import desk as _desk  # noqa: E402  （必须先 sys.path.insert 才 import 得到同目录模块）

_ap = argparse.ArgumentParser(description="对 site/dist 起本地 http.server 跑 QA")
_ap.add_argument("--port", type=int, default=20035)
_ap.add_argument("--shots", default=os.path.join(HERE, "_shots"),
                 help="截图输出目录（默认 site/_shots，已被 .gitignore 排除，不入库）")
_ap.add_argument("--report", default=None, help="另把机器可读结果写入该 JSON 文件")
_A = _ap.parse_args()

SHOTS = _A.shots
os.makedirs(SHOTS, exist_ok=True)
# 主展运行的登记号从注册表现算：换主展不必回来改这张表。
_REG = json.load(open(os.path.join(HERE, "data", "registry.json"), encoding="utf-8"))
_LEDID = json.load(open(os.path.join(HERE, "data", "ledger_data.json"),
                       encoding="utf-8"))["run_id"]
CODE = next(e["code"] for e in _REG["entries"] if e["run_id"] == _LEDID)
RUNDIR = os.path.join("runs", CODE)
for _p in ("index.html", os.path.join("runs", "index.html"),
           os.path.join(RUNDIR, "index.html"), os.path.join(RUNDIR, "log", "index.html"),
           os.path.join(RUNDIR, "result", "index.html"),
           os.path.join(RUNDIR, "check", "index.html"),
           os.path.join("bench", "index.html"),
           os.path.join("holdings", "index.html"), os.path.join("repro", "index.html")):
    assert os.path.isfile(os.path.join(DIST, _p)), \
        ("site/dist 缺 %s：先跑 build_home.py / build_runs.py / "
         "build_bench.py / build_holdings.py / build_repro.py" % _p)
assert not os.path.isdir(os.path.join(DIST, "b")), \
    "dist/b 又回来了：B 版影子首页 2026-08-07 已删，build_home.py 不该再产出它"

# 总目上每一条运行都必须真的点得进去。**判据是产物存在，不是页面上有链接**——
# 上一版总目里 105 条只有文字没有链接，这条判据当时是「通过」的。
_MISS = [e["code"] for e in _REG["entries"]
         if not os.path.isfile(os.path.join(DIST, "runs", e["code"], "index.html"))]
assert not _MISS, "注册表里有 %d 条运行没建出详情页：%s" % (len(_MISS), _MISS[:5])



def _static_lit(name):
    """构建产物里已经点亮的格数。必须是 0——页面发出去时链环全是灰的。

    这条只能读静态文件，不能问浏览器：浏览器打开时脚本已经跑过，
    问它永远得到「全亮」，那样就测不出「颜色到底是算出来的还是烤好的」。
    """
    f = os.path.join(DIST, "runs", CODE, "check", "index.html")
    html = open(f, encoding="utf-8").read()
    # 只在链环那个容器里数。整篇数会把 CSS 里的 `.lnk[data-ok='1']{…}` 也算进去，
    # 那是选择器不是标记，第一版就是这么误报的。
    m = re.search(r'<div class="lnks"[^>]*>(.*?)</div>', html, re.S)
    assert m, "链环容器不在产物里"
    return len(re.findall(r"""data-ok=["']1["']""", m.group(1)))


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


_srv = ThreadingHTTPServer(("127.0.0.1", _A.port), partial(_Quiet, directory=DIST))
threading.Thread(target=_srv.serve_forever, daemon=True).start()
ORIGIN = "http://127.0.0.1:%d/" % _A.port
# (键, URL, 层)。层决定禁用词用哪张表：刊物层全禁，机构层放行技术术语。
_RB = ORIGIN + "runs/" + CODE + "/"
PAGES = [("home", ORIGIN, "pub"),
         ("runs", ORIGIN + "runs/", "desk"),
         ("cover", _RB, "desk"), ("log", _RB + "log/", "desk"),
         ("result", _RB + "result/", "desk"), ("check", _RB + "check/", "desk"),
         ("bench", ORIGIN + "bench/", "desk"),
         ("holdings", ORIGIN + "holdings/", "desk"),
         ("repro", ORIGIN + "repro/", "desk")]
MAP_PAGES = ("home",)
DESK_PAGES = ("runs", "cover", "log", "result", "check", "bench", "holdings", "repro")

# —— 抽查页：主展之外的运行 ——
# 主展那一条走完整十二项，其余 105 条**各轨抽一条**走精简项（外部请求 / 横向溢出 /
# JS 报错 / 禁用词 / 拉丁标识符 / 最小字号）。全量 424 页逐页开浏览器要跑几十分钟，
# 而构建期的断言体系对 424 页是逐页跑过的；这里补的是构建期看不见的那半边：
# 渲染后的 DOM。**抽的是脚本轨与批次轨**——它们的页面模型跟主展分的是不同的案，
# 只测主展等于没测到那两案。
def _sample(track):
    xs = [e for e in _REG["entries"] if e["track"] == track]
    return xs[len(xs) // 2]["code"] if xs else None


SAMPLES = [(t, _sample(t)) for t in ("scripted", "batch")]
SAMPLE_PAGES = [("sample-%s-%s" % (t, v), "%sruns/%s/%s" % (ORIGIN, c, v), "desk")
                for t, c in SAMPLES if c
                for v in ("", "log/", "result/", "check/")]
LEDGER = os.path.join(HERE, "data", "ledger_data.json")
LD = json.load(open(LEDGER, encoding="utf-8")) if os.path.isfile(LEDGER) else None
VIEWPORTS = [(1920, 1080), (1440, 900), (390, 844)]

# 禁用词：三张表取自 site/desk.py，此处不再各存一份。
#
# **2026-08-06 用户当轮推翻了按层分级**：机构层受众从「技术审稿人」改回
# 「评委随手翻，看不懂就划走」，五个 build 脚本当天就全部改走全表（`scan_no_banned(_, "pub")`），
# 只有这里还留着分级——于是构建期禁的词，走查这一关是放行的，两道闸门口径相反。
# 分级的入口保留在 desk.py（哪天真要做技术审稿人版本可以直接用），但走查跟构建对齐：全站全表。
_desk.assert_pub_table_covers()
BAD_BY_LAYER = {"pub": list(_desk.BAD_PUBLICATION), "desk": list(_desk.BAD_PUBLICATION)}

MAPNOTE = "示意地图 · 省界数据 DataV.GeoAtlas · 非自然资源部标准地图"
ZONES_N, ZONES_UNKNOWN = 18, 4

# 机构层三页的必现串与禁现串（DoD 6 / 7 / 11 的运行时那一半；构建期另有断言）。
# 判据落在**渲染后的可见文本**上，不是源码 grep——写在注释里、藏在 display:none 里
# 都能让 grep 通过，inner_text 不会。
MUST = {
    # DoD 6 两种算法必须同页，且不许出现名次断言
    "bench": ("总分那一列不能横着比", "谁比谁强算不出来", "头一批平均每题",
              "第二批平均每题", "排第", "题里埋的坑，五条线一个都没看出来"),
    # DoD 7 两条方向相反的授权口径各自完整
    "holdings": ("可以展示原文", "不展示可识别到具体公司的原始值",
                 "公文可以给原文，企业数据不可以", "读不到什么"),
    # DoD 11 三件事的结论必须与构建期真跑到的结果一致（命令与输出已不上页）
    "repro": ("一步不差", "不是每次都做得到", "不承诺每次都成", "做不到", "对不上了",
              "照剧本走", "本页也不承诺一样", "提交时给出"),
    # 运行实录四页：认领刊物层说法 + 复述声明，按内容落到各自那一页
    "runs": ("这个号就不会变", "照剧本走的"),
    "cover": ("这一页是复述", "一步没删"),
    "log": ("这一页是复述", "账本一次没替它遮"),
    "result": ("换个角度重问一遍还站得住", "看不出变化", "它没有把一个看着像的结果算成发现"),
    "check": ("改掉里面账本的任何一个字", "不是我们写好贴上去的"),
}
MUST_NOT = {
    "bench": ("最优", "领先", "遥遥", "第一名", "排第一", "稳定优于", "36.5"),
    "holdings": ("董事会秘书", "联系电话"),
    "repro": ("跑出来的跟我们的一样", "结果一致", "完全一致", "位级一致"),
    # 「哈希」「指纹链」全站禁：机构层受众按「评委随手翻」校准
    "runs": ("哈希", "指纹链"),
    "cover": ("哈希", "指纹链"),
    "log": ("哈希", "指纹链"),
    "result": ("哈希", "指纹链", "最优", "领先"),
    "check": ("哈希", "指纹链"),
}

# 静态前置：glyphs.json 选字标记（断言字形来源，防止字库被静默换掉）
_g = json.load(open(os.path.join(HERE, "glyphs.json"), encoding="utf-8"))
_ch = _g["mao"]["chosen"]
assert _ch["study"] == "mao-study-K3" and _ch["chars"] == "实界" \
    and _ch["stroke_upm"] == 3 and _ch["source"] == "FZDaCaoS-R-GB", _ch

MINFONT = r"""
() => {
  const out=[], seen={};
  document.querySelectorAll('*').forEach(el=>{
    const cs=getComputedStyle(el);
    if(cs.display==='none'||cs.visibility==='hidden'||cs.opacity==='0') return;
    if(!el.getClientRects().length) return;
    const has=[...el.childNodes].some(n=>n.nodeType===3&&n.textContent.trim());
    if(!has) return;
    const fs=Math.round(parseFloat(cs.fontSize)*100)/100;
    const k=el.tagName+'.'+el.className+'|'+fs;
    if(seen[k]) return; seen[k]=1;
    out.push({tag:el.tagName, cls:(''+el.className).slice(0,24), fs:fs,
              txt:el.textContent.trim().slice(0,20)});
  });
  return out.sort((a,b)=>a.fs-b.fs);
}
"""

OVERFLOW = r"""
() => {
  let R=-1e9,L=1e9,worst=null;
  document.querySelectorAll('body *').forEach(el=>{
    const cs=getComputedStyle(el);
    if(cs.display==='none'||cs.visibility==='hidden') return;
    const r=el.getBoundingClientRect();
    if(r.width===0&&r.height===0) return;
    if(r.right>R){R=r.right;worst=el.tagName+'.'+el.className;}
    if(r.left<L)L=r.left;});
  return {sw:document.documentElement.scrollWidth,
          cw:document.documentElement.clientWidth,
          sh:document.documentElement.scrollHeight,
          maxRight:Math.round(R), minLeft:Math.round(L), worst:worst};
}
"""

# 正文页脚注纪律：自有文本 ≥40 字且字号 <16.5px 的块，只许在研究说明或页脚里
FOOTNOTE = r"""
() => {
  const bad=[];
  document.querySelectorAll('body *').forEach(el=>{
    const cs=getComputedStyle(el);
    if(cs.display==='none'||cs.visibility==='hidden') return;
    if(!el.getClientRects().length) return;
    const own=[...el.childNodes].filter(n=>n.nodeType===3)
      .map(n=>n.textContent).join('').trim();
    if(own.length<40) return;
    if(parseFloat(cs.fontSize)>=16.5) return;
    if(el.closest('#notes')||el.closest('footer')) return;
    /* 机构层的结构化放行：这三类小字是**机器生成的数据渲染**，不是编者旁白——
         .ev    事件行，内容逐字等于账本现算出来的 summary / detail
         .fk    字段名串，内容逐字等于构建时现查出来的库 schema
         .term  命令与它当场的输出，内容逐字等于构建时真跑的 stdout
       三处各有构建期断言焊住「必须逐字等于事实源」，手写一句评论进去构建就过不去。
       放行的是这三个容器，不是「小字」这个类别本身，不扩散。 */
    if(el.closest('.ev')||el.closest('.fk')||el.closest('.term')) return;
    /* 图注（2026-08-07 加）。它跟上面三类不同——图注是**编者写的话**，不是数据渲染，
       所以不能拿「逐字等于事实源」来焊。它的约束是**结构性**的：必须是某一张图的直系
       子节点，且一张图至多一条。这样它就不可能扩散成满页小字块——想多写一条小字，
       就得先多画一张图，而图本身要过溯源那一关。
       计数上界由下面的 caption_bound 单独判，两条合起来才是完整判据。 */
    if(el.matches('figure.ch > p.cn')) return;
    bad.push({tag:el.tagName, cls:''+el.className,
              fs:parseFloat(cs.fontSize), txt:own.slice(0,30)});
  });
  return bad;
}
"""

# 内嵌宋体是否真的在用：不看 CSS 声明，问渲染引擎
FONTLOAD = r"""
() => {
  const body=getComputedStyle(document.body).fontFamily;
  const loaded=[...document.fonts].map(f=>f.family+'|'+f.weight+'|'+f.status);
  return {bodyFamily:body,
          serifFirst:/^['"]?SJSerif/.test(body.trim()),
          faces:loaded,
          ready:document.fonts.check('700 20px SJSerif')
                && document.fonts.check('400 20px SJSerif')};
}
"""

# 各省当前着墨指纹：用来判断年表是逐年重绘还是一次性终态
FINGERPRINT = r"""
() => [...document.querySelectorAll('svg.map .mu')]
  .map(p => (p.style.fillOpacity||getComputedStyle(p).fillOpacity)).join(',')
"""

# —— 回放采样器（init script，先于页面任何脚本注入） ——
# 为什么不在 Python 侧循环采样：回放是进视口自播的，1920 视口上控制条在首屏内就会起播，
# 等 goto 返回再开始采已经晚了，首采样必然大于 2，判据会变成假失败。
# 从 t=0 就挂在页面里采，采到的是回放真实的成长曲线：
#   单调不减 + 取值数 ≥8 + 首采样 ≤2 + 末采样 == 总条数
# 只查存活率会被「t=0 全渲染 + 显隐」规避；只查计数会被「每帧 innerHTML 重建」规避。
# 两条并用，缺一不可。另在中途扣下一批节点引用，回放结束查 isConnected 判身份存活。
RECORDER = r"""
window.__rec={samples:[],marked:null,markedN:0};
setInterval(function(){
  var l=document.getElementById('evl');
  var n=l?l.querySelectorAll('.ev').length:0;
  window.__rec.samples.push(n);
  if(!window.__rec.marked && n>=12){
    window.__rec.marked=[].slice.call(l.querySelectorAll('.ev'));
    window.__rec.markedN=window.__rec.marked.length;
  }
},100);
"""

SURVIVE = r"""
() => {
  const r=window.__rec;
  if(!r||!r.marked) return {n:0, alive:0, rate:0};
  const alive=r.marked.filter(n=>n.isConnected).length;
  return {n:r.markedN, alive:alive, rate:r.markedN?alive/r.markedN:0};
}
"""

READOUT = r"""
() => ({acct:document.getElementById('r-acct').textContent,
        call:document.getElementById('r-call').textContent,
        spec:document.getElementById('r-spec').textContent,
        check:document.getElementById('r-chk').textContent})
"""

report = {}
with sync_playwright() as pw:
    br = pw.chromium.launch(args=["--force-color-profile=srgb"])
    for name, url, layer in PAGES:
        for vw, vh in VIEWPORTS:
            key = "%s-%dx%d" % (name, vw, vh)
            ctx = br.new_context(viewport={"width": vw, "height": vh},
                                 device_scale_factor=2)
            if name in DESK_PAGES:
                ctx.add_init_script(RECORDER)
            pg = ctx.new_page()
            reqs, errs = [], []
            pg.on("request", lambda r: reqs.append({"url": r.url, "type": r.resource_type}))
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto(url, wait_until="networkidle")
            pg.wait_for_timeout(600)
            ext = [r for r in reqs if not r["url"].startswith(ORIGIN)]
            ov = pg.evaluate(OVERFLOW)
            fonts = pg.evaluate(MINFONT)
            fl = pg.evaluate(FONTLOAD)
            txt = pg.inner_text("body")
            src = pg.content()
            # 脚注纪律只对长文页判：正文页与机构层四页。首页的图例/年份刻度天生是小字标签，
            # 不是备注块，套这条判据是误伤（v3 立这条时的适用范围就是正文页）。
            fn = pg.evaluate(FOOTNOTE) if name in DESK_PAGES else []
            rec = {
                "requests_total": len(reqs),
                "external_requests": len(ext), "external_list": ext,
                "overflow_px": ov["sw"] - ov["cw"],
                "bleed_right_px": ov["maxRight"] - ov["cw"], "minLeft": ov["minLeft"],
                "widest_el": ov["worst"], "scrollH": ov["sh"],
                "js_errors": errs,
                "min_font_px": fonts[0]["fs"] if fonts else None,
                "smallest6": fonts[:6],
                "layer": layer,
                "banned_hits": {w: txt.count(w) for w in BAD_BY_LAYER[layer]
                                if txt.count(w)},
                "footnote_blocks": fn,
                "mapnote_count": txt.count(MAPNOTE),
                "map_svg_count": src.count('class="map"'),
                "sj_glyph_ok": ('class="sj"' in src and src.count('stroke-width="3"') >= 2),
                "font_serif_first": fl["serifFirst"], "font_ready": fl["ready"],
                "font_faces": fl["faces"],
            }

            # —— 地图页专项（首页两版） ——
            if name in MAP_PAGES:
                # 12 首屏定义层：「这是什么」必须先于「有多少数据」落地，且在首屏内。
                #    用 getBoundingClientRect 实测坐标，不是查字符串在不在 HTML 里——
                #    定义句写在页面底部也能让 grep 通过，坐标不会说谎。此处必须在
                #    任何 scrollIntoView 之前测，否则量的是滚动后的位置。
                rec["fold"] = pg.evaluate("""() => {
                    const sub=[...document.querySelectorAll('.sub')]
                        .find(e=>e.textContent.includes('自主知识发现系统'));
                    const hero=document.querySelector('.hero'),
                          cell=document.querySelector('.cell b'),
                          eye=document.querySelector('.eyebrow');
                    if(!sub||!hero||!cell||!eye) return null;
                    const R=e=>Math.round(e.getBoundingClientRect().top);
                    return {scrollY:Math.round(scrollY), vh:innerHeight,
                            heroTop:R(hero), defTop:R(sub),
                            eyeTop:R(eye), cellTop:R(cell)};
                }""")
                # 手机端地图在页面下方，必须先滚到它：年表靠 IntersectionObserver 起播，
                # 且点击用的是视口坐标——不滚过去测的是「没进视口的地图」，会假失败。
                pg.evaluate("()=>document.querySelector('svg.map')"
                            ".scrollIntoView({block:'center'})")
                pg.wait_for_timeout(400)
                rec["zone_marks"] = pg.eval_on_selector_all(".mzg", "e=>e.length")
                rec["zone_unknown"] = pg.eval_on_selector_all(
                    ".mzg", "els=>els.filter(e=>!e.getAttribute('data-ay')).length")
                rec["unit_paths"] = pg.eval_on_selector_all(".mu", "e=>e.length")
                # 10 年表逐年重绘：播放期间采样
                frames = []
                for _ in range(34):
                    frames.append(pg.evaluate(FINGERPRINT))
                    pg.wait_for_timeout(110)
                rec["distinct_frames"] = len(set(frames))
                pg.wait_for_timeout(900)
                rec["read_after_play"] = pg.inner_text("#mout")
                rec["slider_after_play"] = pg.eval_on_selector("#msl", "e=>e.value")
                # 11 交互：换年份
                probe = {}
                for y in ("2006", "2018", "2025"):
                    pg.eval_on_selector("#msl", """(e,v)=>{e.value=v;
                        e.dispatchEvent(new Event('input',{bubbles:true}));}""", y)
                    pg.wait_for_timeout(300)
                    probe[y] = {"read": pg.inner_text("#mout"),
                                "fp": pg.evaluate(FINGERPRINT)}
                rec["year_reads"] = {k: v["read"] for k, v in probe.items()}
                rec["year_frames_distinct"] = len({v["fp"] for v in probe.values()})
                # 点省（挑没有试验区压在上面的省）与点试验区
                box = pg.eval_on_selector("svg.map", """e=>{const r=e.getBoundingClientRect();
                    const vb=e.viewBox.baseVal;
                    return [r.left,r.top,r.width,r.height,vb.width,vb.height];}""")
                cen = pg.evaluate("""() => {const s=[...document.scripts]
                    .map(x=>x.textContent).join('');
                    return JSON.parse(s.match(/var D=(\\{.*?\\}),Y0=/s)[1]).c['甘肃省'];}""")
                pg.mouse.click(box[0] + cen[0] / box[4] * box[2],
                               box[1] + cen[1] / box[5] * box[3])
                pg.wait_for_timeout(280)
                rec["click_province"] = pg.inner_text("#mout")
                rec["picked"] = pg.eval_on_selector_all(".mu.pick", "e=>e.length")
                zs = pg.eval_on_selector_all(".mzg", """els=>els.map(e=>{
                    const c=e.querySelector('.mzhit');
                    return [e.getAttribute('data-z'), e.getAttribute('data-ay'),
                            +c.getAttribute('cx'), +c.getAttribute('cy')];})""")
                unk = [z for z in zs if not z[1]]
                for label, z in (("click_zone_known", [z for z in zs if z[1]][0]),
                                 ("click_zone_unknown", unk[0] if unk else None)):
                    if not z:
                        continue
                    pg.mouse.click(box[0] + z[2] / box[4] * box[2],
                                   box[1] + z[3] / box[5] * box[3])
                    pg.wait_for_timeout(280)
                    rec[label] = pg.inner_text("#mout")
                # 9 sticky：滚过第一屏后地图仍在视口内（手机端不 sticky，跳过）
                if vw >= 1200:
                    track = []
                    for f in (0.12, 0.25, 0.4):
                        pg.evaluate("(f)=>window.scrollTo(0,"
                                    "document.documentElement.scrollHeight*f)", f)
                        pg.wait_for_timeout(240)
                        track.append(pg.evaluate("""() => {
                            const r=document.querySelector('svg.map').getBoundingClientRect();
                            return {y:Math.round(scrollY), top:Math.round(r.top),
                                    visible:r.bottom>0 && r.top<innerHeight};}"""))
                    rec["sticky_track"] = track
                    rec["sticky_always_visible"] = all(t["visible"] for t in track)
                pg.evaluate("()=>window.scrollTo(0,0)")
                pg.wait_for_timeout(300)

            # —— 过程页专项（回放与泳道游标） ——
            if name == "log":
                # 回放靠 IntersectionObserver 起播。1920 视口上控制条在首屏内，加载即起播；
                # 1440/390 上它在折线以下，不滚过去就永远不播，测的是「没进视口的回放」。
                # 采样器从 t=0 就挂着，滚不滚都不影响首采样。
                pg.evaluate("()=>document.getElementById('replay')"
                            ".scrollIntoView({block:'center'})")
                # 回放最长 47×130ms ≈ 6.2 秒，采样器每 100ms 记一次；多等两秒确保走完
                pg.wait_for_timeout(8200)
                rec["samples"] = pg.evaluate("()=>window.__rec.samples")
                rec["survive"] = pg.evaluate(SURVIVE)
                rec["ev_total"] = pg.eval_on_selector_all(".ev", "e=>e.length")
                # 主展 run 的编号已不在正文里（页面改为给外行读），改看机器可读属性
                rec["type_rows"] = pg.eval_on_selector_all(".ch.bar .br", "e=>e.length")
                rec["type_zero"] = pg.eval_on_selector_all(
                    ".ch.bar .br.zero", "els=>els.map(e=>e.querySelector('.v').textContent)")
                # 泳道游标必须跟着回放走：图与事件流讲的得是同一步
                rec["cursor0"] = pg.eval_on_selector("#swc", "e=>e.style.left")
                # DoD 2 拖拽真生效且能回退。顺序刻意含一次倒拖（44 → 19）：
                # 「只会累加不会回退」是这类页面最常见的真 bug，只正着拖测不出来。
                rec["drag"] = {}
                for step in ("19", "44", "19", "32"):
                    pg.eval_on_selector("#rsl", """(e,v)=>{e.value=v;
                        e.dispatchEvent(new Event('input',{bubbles:true}));}""", step)
                    pg.wait_for_timeout(160)
                    rec["drag"].setdefault(step, []).append(pg.evaluate(READOUT))
                    rec.setdefault("drag_visible", {})[step] = pg.eval_on_selector_all(
                        ".ev:not(.off)", "e=>e.length")
                pg.reload(wait_until="networkidle")     # 还原干净状态再截图
                pg.evaluate("()=>document.getElementById('replay')"
                            ".scrollIntoView({block:'center'})")
                pg.wait_for_timeout(8600)


            # —— 校验页专项（链在读者浏览器里现算） ——
            if name == "check":
                # DoD 4 哈希链真被重算。三问：原样能过、强制纯 JS 实现也能过、
                # 把内联账本改一个字必须过不了。第三问是本项不可规避之处——
                # 结果若是构建期烤好的，改数据它不会变脸。
                rec["verify"] = pg.eval_on_selector("#vfy", """e=>({
                    ok:e.dataset.ok, payload:e.dataset.payload, entry:e.dataset.entry,
                    link:e.dataset.link, genesis:e.dataset.genesis, impl:e.dataset.impl})""")
                rec["verify_text"] = pg.inner_text("#vst")
                rec["run_id_on_page"] = pg.eval_on_selector("#vfy", "e=>e.dataset.run")
                # 干净态的点亮数必须**在篡改之前**测。放到篡改之后测到的是 46/47——
                # 那是链环图正确反映了篡改，却会被读成「有一格没点亮」。
                rec["links_total"] = pg.eval_on_selector_all(".lnks b", "e=>e.length")
                rec["links_lit"] = pg.eval_on_selector_all(
                    ".lnks b[data-ok='1']", "e=>e.length")
                rec["links_static"] = _static_lit(name)
                pg.evaluate("()=>window.reverify('js')")
                pg.wait_for_timeout(2600)
                rec["verify_js"] = pg.eval_on_selector(
                    "#vfy", "e=>({ok:e.dataset.ok,payload:e.dataset.payload,impl:e.dataset.impl})")
                rec["tamper_applied"] = pg.evaluate("""() => {
                    const el=document.getElementById('rd'), d=JSON.parse(el.textContent);
                    const before=d.raw[23];
                    d.raw[23]=before.replace('"status":"started"','"status":"startez"');
                    if(d.raw[23]===before) return false;
                    el.textContent=JSON.stringify(d);
                    window.reverify(); return true;}""")
                pg.wait_for_timeout(2600)
                rec["verify_tampered"] = pg.eval_on_selector(
                    "#vfy", "e=>({ok:e.dataset.ok,payload:e.dataset.payload})")
                rec["verify_tampered_text"] = pg.inner_text("#vst")
                # 篡改之后：被改那一条起，链就接不上了，点亮数必须掉下来。
                # 这一条比「干净态全亮」更硬——图若是烤好的，改数据它不会变脸。
                rec["links_lit_tampered"] = pg.eval_on_selector_all(
                    ".lnks b[data-ok='1']", "e=>e.length")
                pg.reload(wait_until="networkidle")
                pg.wait_for_timeout(2600)

            # —— 成绩单 / 馆藏总目 / 复现说明的运行时判据 ——
            if name in DESK_PAGES:
                rec["must"] = {s: (s in txt) for s in MUST[name]}
                rec["must_not"] = {s: txt.count(s) for s in MUST_NOT[name] if s in txt}
                rec["figures"] = pg.eval_on_selector_all("figure.ch", "e=>e.length")
                rec["captions"] = pg.eval_on_selector_all("p.cn", "e=>e.length")
                rec["captions_loose"] = pg.eval_on_selector_all(
                    "p.cn",
                    "els=>els.filter(e=>!e.parentElement.matches('figure.ch')).length")
                # 机构层不许出现任何拉丁标识符（构建期已判，这里在渲染后的 DOM 上复判）
                rec["latin"] = sorted(set(re.findall(r"[A-Za-z][A-Za-z0-9_]*", txt))
                                      - _desk.LATIN_OK)
                # 馆藏页不做数据浏览器：DOM 里不许有任何输入型控件（源码扫描会漏掉
                # 脚本生成的控件，这里问的是渲染完的 DOM）
                rec["inputs"] = pg.evaluate(
                    "()=>document.querySelectorAll('input,select,textarea,form,details')"
                    ".length")
                if name == "holdings":
                    # DoD 7 无个体数据：六位股票代码在渲染后的可见文本里一个都不许有
                    rec["six_digit"] = pg.evaluate(
                        "()=>(document.body.innerText.match(/(?<!\\d)\\d{6}(?!\\d)/g)||[])")
                pg.evaluate("()=>window.scrollTo(0,0)")
                pg.wait_for_timeout(200)

            # —— 截图 ——
            n, y = 0, 0
            while y < ov["sh"]:
                pg.evaluate("(y)=>window.scrollTo(0,y)", y)
                pg.wait_for_timeout(200)
                n += 1
                pg.screenshot(path=os.path.join(SHOTS, "%s-s%d.png" % (key, n)))
                if vw == 390 and n >= 2:
                    break
                y += vh - 60
            rec["shots"] = n
            if vw == 1440:
                pg.evaluate("()=>window.scrollTo(0,0)")
                pg.wait_for_timeout(200)
                if name in MAP_PAGES:
                    pg.locator(".s-mark").screenshot(
                        path=os.path.join(SHOTS, "masthead-%s.png" % name))
                    pg.locator(".s-map").screenshot(
                        path=os.path.join(SHOTS, "map-closeup-%s.png" % name))
            report[key] = rec
            if vw == 1440:
                report[name + "-numbers"] = sorted(set(
                    re.findall(r"[+\-−]?\d[\d,]*(?:\.\d+)?%?", txt)))
            ctx.close()

    # —— 抽查：脚本轨与批次轨各一条的四页（1440 单视口，精简项） ——
    for name, url, layer in SAMPLE_PAGES:
        ctx = br.new_context(viewport={"width": 1440, "height": 900},
                             device_scale_factor=1)
        pg = ctx.new_page()
        reqs, errs = [], []
        pg.on("request", lambda r: reqs.append(r.url))
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(url, wait_until="networkidle")
        pg.wait_for_timeout(700)
        ov = pg.evaluate(OVERFLOW)
        fonts = pg.evaluate(MINFONT)
        txt = pg.inner_text("body")
        report[name] = {
            "external_requests": len([u for u in reqs if not u.startswith(ORIGIN)]),
            "overflow_px": ov["sw"] - ov["cw"], "widest_el": ov["worst"],
            "js_errors": errs,
            "min_font_px": fonts[0]["fs"] if fonts else None,
            "banned_hits": {w: txt.count(w) for w in BAD_BY_LAYER[layer] if txt.count(w)},
            "latin": sorted(set(re.findall(r"[A-Za-z][A-Za-z0-9_]*", txt))
                            - _desk.LATIN_OK),
            # 署名分层红线的运行时那一半：脚本轨的页面上不许出现自主研究的措辞
            "byline_leak": [w for w in ("AI 研究员自己", "它自己拿主意", "没人插手")
                            if w in txt] if "-scripted-" in name else [],
        }
        ctx.close()
    br.close()

print(json.dumps(report, ensure_ascii=False, indent=1))

ok = True


def fail(msg, *a):
    global ok
    ok = False
    print("FAIL", msg, *a)


for name, _, layer in PAGES:
    want_map = 1 if name in MAP_PAGES else 0
    for vw, vh in VIEWPORTS:
        key = "%s-%dx%d" % (name, vw, vh)
        r = report[key]
        if r["external_requests"] != 0: fail("外部请求", key, r["external_list"])
        if r["overflow_px"] != 0: fail("横向溢出", key, r["overflow_px"])
        if r["min_font_px"] is None or r["min_font_px"] < 12.5:
            fail("字号", key, r["min_font_px"], r["smallest6"][:2])
        if r["js_errors"]: fail("JS", key, r["js_errors"])
        if r["banned_hits"]: fail("禁用词", key, r["banned_hits"])
        if r["footnote_blocks"]: fail("脚注纪律", key, r["footnote_blocks"])
        if r["mapnote_count"] != want_map: fail("示意地图句", key, r["mapnote_count"])
        if r["map_svg_count"] != want_map: fail("地图SVG", key, r["map_svg_count"])
        if not r["sj_glyph_ok"]: fail("刊头字形", key)
        if not r["font_serif_first"]: fail("宋体未排在字体栈首位", key, r["font_faces"])
        if not r["font_ready"]: fail("内嵌宋体未真加载", key, r["font_faces"])
        if want_map:
            if r["unit_paths"] != 34: fail("省级单元 path 数", key, r["unit_paths"])
            if r["zone_marks"] != ZONES_N: fail("试验区落点数", key, r["zone_marks"])
            if r["zone_unknown"] != ZONES_UNKNOWN:
                fail("批复年不详数（须如实保留）", key, r["zone_unknown"])
            if r["distinct_frames"] < 5:
                fail("年表未逐年重绘（疑一次渲染终态）", key, r["distinct_frames"])
            if r["year_frames_distinct"] != 3: fail("换年份着墨未变", key)
            if not r["slider_after_play"] == "2025": fail("播放未停在最新年", key)
            if "甘肃省" not in r["click_province"]: fail("点省无细账", key, r["click_province"])
            if r["picked"] != 1: fail("点省未标记", key, r["picked"])
            if "获批" not in r.get("click_zone_known", ""):
                fail("点试验区无批复年", key, r.get("click_zone_known"))
            if "不详" not in r.get("click_zone_unknown", ""):
                fail("批复年不详未如实显示", key, r.get("click_zone_unknown"))
            if vw >= 1200 and not r.get("sticky_always_visible"):
                fail("侧栏 sticky 未常驻", key, r.get("sticky_track"))
            f = r.get("fold")
            if not f:
                fail("首屏定义层元素缺失", key)
            else:
                if not f["heroTop"] < f["defTop"] < f["eyeTop"] < f["cellTop"]:
                    fail("首屏顺序错：应为 大字 → 定义句 → 题眉 → 数字", key, f)
                if f["defTop"] >= f["vh"]:
                    fail("定义句不在首屏内", key, f["defTop"], f["vh"])

        # —— 过程页的不可规避 DoD（回放逐条推进、拖拽能回退、类型计数不掺假） ——
        if name == "log":
            NEV = LD["n_events"]
            s = r["samples"]
            # DoD 1(b) 逐条推进：单调不减 + 取值数 ≥8 + 首采样 ≤2 + 末采样 == 总条数。
            # 只查 (a) 存活率是可规避的——t=0 全渲染再显隐，中途标记的节点全都还连着，
            # 照样 100% PASS。两条并用才焊得住。
            if len(s) < 10:
                fail("回放采样次数不足", key, len(s))
            if any(b < a for a, b in zip(s, s[1:])):
                fail("回放计数回退（非增量渲染）", key, s)
            if len(set(s)) < 8:
                fail("回放取值数不足 8（疑一次渲染终态）", key, sorted(set(s)))
            if s[0] > 2:
                fail("回放首采样 >2（起手就渲染了一片）", key, s[0])
            if s[-1] != NEV:
                fail("回放末采样 ≠ 账本条数", key, s[-1], NEV)
            # DoD 1(a) 节点身份存活率 ≥95%：拦「每帧 innerHTML 重建」
            sv = r["survive"]
            if sv["n"] < 10:
                fail("中途标记的节点太少，存活率不作数", key, sv)
            elif sv["rate"] < 0.95:
                fail("节点身份存活率 <95%（疑每帧重建）", key, sv)
            # DoD 3 主展 run 是真实的
            if r["ev_total"] != NEV:
                fail("事件行数 ≠ 账本条数", key, r["ev_total"], NEV)
            # DoD 5 事件类型计数不掺假：17 行齐全，缺席的显示 0
            if r["type_rows"] != len(LD["event_types"]):
                fail("事件类型对照表行数不对", key, r["type_rows"])
            if sorted(r["type_zero"]) != ["0"] * len(LD["types_absent"]):
                fail("缺席事件类型未显示 0", key, r["type_zero"])
            # DoD 2 拖拽真生效且能回退（含倒拖 44 → 19）
            for step, seen in r["drag"].items():
                want = LD["expected_readout"][step]
                for i, got in enumerate(seen):
                    if got != want:
                        fail("拖到 seq %s 读数对不上（第 %d 次%s）"
                             % (step, i + 1, "，倒拖" if i else ""), key, got, want)
                if len(seen) > 1 and seen[0] != seen[-1]:
                    fail("倒拖回同一处读数不一致", key, step, seen)
            for step, cnt in r.get("drag_visible", {}).items():
                if cnt != int(step) + 1:
                    fail("拖到 seq %s 后可见事件行数不对" % step, key, cnt)

        # —— 校验页的不可规避 DoD（链真被重算，且链环图不是烤好的） ——
        if name == "check":
            NEV = LD["n_events"]
            # DoD 4 哈希链真被重算
            v = r["verify"]
            if v["ok"] != "1" or v["genesis"] != "1":
                fail("浏览器现算未通过", key, v)
            if (v["payload"], v["entry"], v["link"]) != (str(NEV),) * 3:
                fail("现算条数不齐", key, v)
            if "核过一遍" not in r["verify_text"]:
                fail("现算结论未上页", key, r["verify_text"])
            vj = r["verify_js"]
            if vj["ok"] != "1" or vj["impl"] != "js" or vj["payload"] != str(NEV):
                fail("纯 JS 实现路径算不对（明文 http 打开时会走这条）", key, vj)
            if not r["tamper_applied"]:
                fail("篡改用例没生效，本轮等于没测", key)
            vt = r["verify_tampered"]
            if vt["ok"] != "0" or vt["payload"] == str(NEV):
                fail("改了内联账本仍报重算通过（结论疑为构建期烤好的）", key, vt)
            if "核过一遍" in r["verify_tampered_text"]:
                fail("篡改后页面仍声称核过", key, r["verify_tampered_text"])
            if r["run_id_on_page"] != LD["run_id"]:
                fail("页面 run_id ≠ 账本目录名", key, r["run_id_on_page"])
            # 链环图四条并用，缺一条都能被绕过：
            #   格数 == 账本条数        —— 图画的是这本账，不是随便几格
            #   构建产物里零格点亮      —— 颜色不是烤好的
            #   浏览器算完后全亮        —— 颜色真是算出来的
            #   篡改后点亮数掉下来      —— 改数据它会变脸（最硬的一条）
            if r["links_total"] != NEV:
                fail("链环格数 ≠ 账本条数", key, r["links_total"], NEV)
            if r["links_static"] != 0:
                fail("构建产物里已有点亮的链环（结论疑为烤好的）", key, r["links_static"])
            if r["links_lit"] != NEV:
                fail("浏览器算完后链环未全部点亮", key, r["links_lit"], NEV)
            if r["links_lit_tampered"] >= NEV:
                fail("改了内联账本，链环图仍然全亮（图疑为烤好的）",
                     key, r["links_lit_tampered"], NEV)

        if name in DESK_PAGES:
            miss = [s for s, v in r["must"].items() if not v]
            if miss:
                fail("必现串缺失", key, miss)
            if r["must_not"]:
                fail("禁现串出现", key, r["must_not"])
            # 「不做数据浏览器」是馆藏总目那一页的红线。运行实录上的时间轴是同一类控件，
            # 但它拖的是账本步数不是查询条件，两回事，所以这条只对馆藏页判。
            if name == "holdings" and r["inputs"]:
                fail("出现输入型控件（越过不做数据浏览器红线）", key, r["inputs"])
            # 图注的结构性上界：一张图至多一条，且不许有不挂在图上的游离图注。
            # 少了这一条，`figure.ch > p.cn` 那个放行就等于把「小字块」整类放行了。
            if r["captions_loose"]:
                fail("有不挂在图上的图注（脚注纪律的放行只对图注生效）",
                     key, r["captions_loose"])
            if r["captions"] > r["figures"]:
                fail("图注比图多", key, r["captions"], r["figures"])
            if name == "holdings" and r["six_digit"]:
                fail("可见文本出现六位数字（疑股票代码）", key, r["six_digit"][:5])

# —— 抽查页（脚本轨 / 批次轨）——
for name, _u, _l in SAMPLE_PAGES:
    r = report[name]
    if r["external_requests"]: fail("外部请求", name, r["external_requests"])
    if r["overflow_px"]: fail("横向溢出", name, r["overflow_px"], r["widest_el"])
    if r["js_errors"]: fail("JS", name, r["js_errors"])
    if r["banned_hits"]: fail("禁用词", name, r["banned_hits"])
    if r["latin"]: fail("拉丁标识符", name, r["latin"][:8])
    if r["min_font_px"] is None or r["min_font_px"] < 12.5:
        fail("字号", name, r["min_font_px"])
    if r["byline_leak"]:
        fail("脚本轨页面出现自主署名措辞（撞署名分层红线）", name, r["byline_leak"])

print("QA", "PASS" if ok else "FAIL")
_srv.shutdown()
if _A.report:
    with open(_A.report, "w", encoding="utf-8") as fh:
        json.dump({"qa_pass": ok, "pages": report}, fh, ensure_ascii=False, indent=1)
raise SystemExit(0 if ok else 1)

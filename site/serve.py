#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实界智库站点本地预览（默认 20033）。

存在的理由有两个，都不是「起个 http.server 就行」能解决的：

1. **页内链接按线上路径写死**（如首页 → `/runs/`）。目录索引与尾斜杠行为要跟线上一致，
   直接 `python3 -m http.server -d site/dist` 起服务点链接会掉进目录列表。
2. **只暴露该暴露的路径**。dist 里还有 B 版镜像 `/b/`（保留构建能力，不作主页），
   历史上还出现过预览目录里堆满 a/b/c/d1/e1/f1 各版实验稿被一并暴露的情况。
   这里改成**路由白名单**：表里没有的一律 404，不靠「文件恰好不存在」兜底。

路径纪律（2026-08-06 用户拍板）：**线上路径不许出现 `f1`**。那是设计迭代期的实验稿
编号，当初只因页内链接写死才进了白名单，作为对外路径没有意义。已全部改为语义顶层路径，
旧的 `/f1/` 不做重定向——本站从未公开发布过，没有存量外链要照顾。

暴露的路径（外加尾斜杠/无斜杠两种写法）：
    /            → 首页（刊物层）
    /runs/       → 运行总目（机构层）
    /runs/<登记号>/{,log,result,check}  → 逐次运行四页（号取自注册表）
    /bench/      → 成绩单（机构层）
    /holdings/   → 馆藏总目（机构层）
    /repro/      → 复现说明（机构层）
    /api/…       → 接口（mock：构建期 JSON 出数，后端开发中；契约 docs/design/api-schema-v1.md）

用法：
    python3 site/serve.py                 # 0.0.0.0:20033
    python3 site/serve.py --port 20035
    python3 site/serve.py --bind 127.0.0.1
"""
import argparse
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(HERE, "dist")

# 路由白名单：URL 路径 → dist 内的文件。表外一律 404。
#
# 逐次运行那部分**由注册表生成，不写死**：一次运行占 `/runs/<登记号>/` 四条路径，
# 号由 `make_registry.py` 从 run_id 现算。新增运行只要重跑注册表就自动进白名单，
# 不必回来改这张表——那正是「一个实验占一个专属链接」的落点。
#
# 注意这仍然是白名单，不是「dist 里有什么就发什么」：号必须在注册表里。
# 直接把 dist 目录挂出去，历史上曾把 a/b/c/d1/e1 各版实验稿一并挂到公网端口上。
VIEWS = ("log", "result", "check")
_reg_path = os.path.join(HERE, "data", "registry.json")
CODES = []
if os.path.isfile(_reg_path):
    with open(_reg_path, encoding="utf-8") as _f:
        CODES = [e["code"] for e in json.load(_f)["entries"]]

ROUTES = {
    "/": "index.html",
    "/runs/": os.path.join("runs", "index.html"),
    "/bench/": os.path.join("bench", "index.html"),
    "/holdings/": os.path.join("holdings", "index.html"),
    "/repro/": os.path.join("repro", "index.html"),
}
for _c in CODES:
    ROUTES["/runs/%s/" % _c] = os.path.join("runs", _c, "index.html")
    for _v in VIEWS:
        ROUTES["/runs/%s/%s/" % (_c, _v)] = os.path.join("runs", _c, _v, "index.html")

# 注册表里的号才配有路径；号一律纯数字与连字符（可见文本不许有拉丁串，
# 号出现在面包屑里，所以它本身也得是纯数字）。
for _c in CODES:
    assert re.fullmatch(r"\d{4}-\d{4}-\d+", _c), "登记号形状不对：%s" % _c
assert not any("f1" in p for p in ROUTES), "线上路径不许出现 f1（2026-08-06 拍板）"

# 旧路径 → 现在的登记号地址。`/run/` 是写死单页那一版留下的，站点从未公开发布过，
# 本可以直接 404；留一条跳转只是为了让此前发出去的预览链接还能落地。
REDIRECTS = {}
MAIN_CODE = None                            # 主展登记号：详情在 data/ledger_data.json 的那条
_led = os.path.join(HERE, "data", "ledger_data.json")
if os.path.isfile(_led) and CODES:
    sys.path.insert(0, os.path.join(HERE, "analysis"))
    try:
        from make_registry import code_of
        with open(_led, encoding="utf-8") as _f:
            _main = code_of(json.load(_f)["run_id"])
        if _main in CODES:
            MAIN_CODE = _main
            REDIRECTS["/run/"] = "/runs/%s/" % _main
    except Exception:                       # 注册表脚本不在也不该让预览起不来
        pass

# /api/：接口化路线（契约 docs/design/api-schema-v1.md）的 mock 实现——真实后端
# （引擎查询层）开发中，当前由构建期 JSON 文件出数。与页面路由互不干扰：
# /api/ 下未匹配的路径走 JSON 404，不影响页面 404 的既有形态。
_API_META = {"backend": "mock", "backend_status": "in_development"}
CODESET = set(CODES)


class Handler(BaseHTTPRequestHandler):
    server_version = "shijie-preview"

    def do_GET(self):
        self._respond(head_only=False)

    def do_HEAD(self):
        self._respond(head_only=True)

    def _respond(self, head_only):
        path = self.path.split("?", 1)[0].split("#", 1)[0]
        if not path.endswith("/"):
            path += "/"                       # /runs 与 /runs/ 视为同一条
        if path.startswith("/api/"):
            self._api(path, head_only)
            return
        if path in REDIRECTS:
            self._redirect(REDIRECTS[path], head_only)
            return
        target = ROUTES.get(path)
        if target is None:
            self._page(404, "此路径未开放。", head_only)
            return
        full = os.path.join(DIST, target)
        if not os.path.isfile(full):
            # 逐次运行的页面按需开：号在注册表里、页面还没建，是**正常状态**不是故障。
            # 这一档必须与「构建脚本没跑」区分开，两者混成 500 会让人去查根本没坏的构建。
            if path.startswith("/runs/") and path != "/runs/":
                self._page(404, "这一次运行还没有开出页面。", head_only)
                return
            # 不用 send_error：它把 message 写进 HTTP 状态行，状态行只收 latin-1，
            # 中文一进去就 UnicodeEncodeError，连接直接断（客户端看到的是 000 不是 500）。
            self._page(500, "缺构建产物 dist/%s，先跑对应的 build 脚本。" % target,
                       head_only)
            return
        data = open(full, "rb").read()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")   # 改完重建即可刷新看到
        self.end_headers()
        if not head_only:
            self.wfile.write(data)

    def _redirect(self, to, head_only=False):
        self.send_response(302)
        self.send_header("Location", to)
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ---- /api/（mock；契约 docs/design/api-schema-v1.md） ----

    def _api(self, path, head_only):
        if path == "/api/":
            self._json(200, {
                "endpoints": {
                    "/api/": "端点索引 + 后端状态声明",
                    "/api/runs": "全库运行总目",
                    "/api/runs/<code>": "单次运行详情",
                    "/api/runs/<code>/ledger": "该次运行账本原文（raw_lines 段）",
                    "/api/bench": "成绩单（臂级聚合 + 逐运行表）",
                },
                "backend_note": "真实后端（引擎查询层）开发中；当前 /api/ 全部响应由 "
                                "site/serve.py 以构建期 JSON 文件提供（mock），"
                                "与未来真后端按同一契约出数。",
                "contract": "docs/design/api-schema-v1.md",
                "_meta": dict(_API_META),
            }, head_only)
            return
        if path == "/api/runs/":
            self._api_runs(head_only)
            return
        if path == "/api/bench/":
            self._api_file(head_only,
                           os.path.join(HERE, "data", "bench_data.json"),
                           "site/data/bench_data.json",
                           "site/analysis/make_bench.py")
            return
        if path.startswith("/api/runs/"):
            parts = path[len("/api/runs/"):].rstrip("/").split("/")
            if parts[0] and len(parts) <= 2 and (len(parts) == 1 or parts[1] == "ledger"):
                self._api_run(parts[0], parts[1] if len(parts) == 2 else None, head_only)
                return
        self._json(404, {"error": "此接口路径未开放。", "_meta": dict(_API_META)},
                   head_only)

    def _api_runs(self, head_only):
        reg = os.path.join(HERE, "data", "registry.json")
        if not os.path.isfile(reg):
            self._json(500, {"error": "缺 mock 数据源 site/data/registry.json，"
                                      "先跑 site/analysis/make_registry.py 补上。",
                             "_meta": dict(_API_META)}, head_only)
            return
        with open(reg, encoding="utf-8") as f:
            payload = json.load(f)
        for e in payload.get("entries", []):
            e["has_detail"] = self._has_detail(e.get("code"))
        payload["_meta"] = dict(_API_META, source="site/data/registry.json")
        self._json(200, payload, head_only)

    def _api_run(self, code, sub, head_only):
        if code not in CODESET:
            self._json(404, {"error": "登记号 %s 不在注册表。" % code,
                             "code": code, "_meta": dict(_API_META)}, head_only)
            return
        src = self._detail_source(code)
        if src is None:
            self._json(404, {"error": "该运行的详情数据尚未生成。",
                             "remedy": "跑 site/analysis/make_ledger.py（全量模式）生成 "
                                       "site/data/ledger/%s.json 后再取。" % code,
                             "code": code, "_meta": dict(_API_META)}, head_only)
            return
        full, rel = src
        with open(full, encoding="utf-8") as f:
            payload = json.load(f)
        if sub == "ledger":
            payload = {"run_id": payload.get("run_id"), "code": code,
                       "raw_lines": payload.get("raw_lines")}
        payload["_meta"] = dict(_API_META, source=rel)
        self._json(200, payload, head_only)

    def _api_file(self, head_only, full, rel, remedy):
        if not os.path.isfile(full):
            self._json(500, {"error": "缺 mock 数据源 %s，先跑 %s 补上。" % (rel, remedy),
                             "_meta": dict(_API_META)}, head_only)
            return
        with open(full, encoding="utf-8") as f:
            payload = json.load(f)
        payload["_meta"] = dict(_API_META, source=rel)
        self._json(200, payload, head_only)

    @staticmethod
    def _has_detail(code):
        if not code:
            return False
        # data/ledger/ 目录可能还没建（逐 run 详情由 make_ledger.py 全量模式生成）；
        # 主展的详情在 data/ledger_data.json，也算已生成。
        if os.path.isfile(os.path.join(HERE, "data", "ledger", code + ".json")):
            return True
        return code == MAIN_CODE

    @staticmethod
    def _detail_source(code):
        per = os.path.join(HERE, "data", "ledger", code + ".json")
        if os.path.isfile(per):
            return per, "site/data/ledger/%s.json" % code
        if code == MAIN_CODE:
            main = os.path.join(HERE, "data", "ledger_data.json")
            if os.path.isfile(main):
                return main, "site/data/ledger_data.json"
        return None

    def _json(self, code, obj, head_only=False):
        body = json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def _page(self, code, msg, head_only=False):
        body = ("<!doctype html><meta charset=utf-8><title>%d</title>"
                "<body style='font:16px/1.8 system-ui;padding:3em;color:#161A1E;"
                "background:#EBECE8'><p>%s</p><p><a href='/'>← 回首页</a></p>"
                % (code, msg)).encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="实界智库站点本地预览（路由白名单）")
    ap.add_argument("--port", type=int, default=20033)
    ap.add_argument("--bind", default="0.0.0.0")
    a = ap.parse_args()
    # 首页必须在；其余按阶段陆续落地，缺的照实报出来（该路径请求走 500，
    # 不静默 404——404 会被读成「这条路径不存在」，与「还没构建」是两回事）
    for _p in ("/",):
        assert os.path.isfile(os.path.join(DIST, ROUTES[_p])), \
            "缺 dist/%s：先跑 build_home.py" % ROUTES[_p]
    # 固定六条与逐次运行分开报：注册表里 106 条运行 × 4 条路径 = 四百多条，
    # 其中绝大多数本来就没开页面，混在一起报会把「真的缺构建产物」淹掉。
    _fixed = [p for p in ROUTES if not p.startswith("/runs/") or p == "/runs/"]
    _miss = [p for p in _fixed if not os.path.isfile(os.path.join(DIST, ROUTES[p]))]
    _open = sorted({p.split("/")[2] for p in ROUTES
                    if p.startswith("/runs/") and p != "/runs/"
                    and os.path.isfile(os.path.join(DIST, ROUTES[p]))})
    srv = ThreadingHTTPServer((a.bind, a.port), Handler)
    print("实界智库预览  http://%s:%d/" % (a.bind, a.port))
    print("固定路径：%s" % "  ".join(sorted(_fixed)))
    print("运行登记：注册表 %d 条，已开页面 %d 条（%s）"
          % (len(CODES), len(_open), "  ".join(_open) or "无"))
    if REDIRECTS:
        print("旧路径跳转：%s" % "  ".join("%s → %s" % kv for kv in sorted(REDIRECTS.items())))
    if _miss:
        print("尚未构建：%s" % "  ".join(sorted(_miss)))
    print("接口挂载：/api/（mock，后端开发中；契约 docs/design/api-schema-v1.md）")
    print("其余路径一律 404（含 B 版 /b/）")
    srv.serve_forever()

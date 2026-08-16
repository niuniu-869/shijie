#!/usr/bin/env /usr/bin/python3
"""实界 SHIJIE 前端走查：运行时 DOM 度量 + 证据截图。

⚠ 前端呈现层已于 2026-08-04 整体删除、待推倒重做。本脚本作为**走查方法论的载体**保留
（度量思路与具体页面解耦），但其中的路由清单与选择器是按上一版前端写的，重建后需按新
信息架构调整再跑。上一版实现可从 git `5d98725` 取回参考。

必须用系统 python3 运行（仓库 .venv 里没有 playwright）：
    /usr/bin/python3 scripts/walkthrough.py --base-url http://127.0.0.1:30030 --out-dir docs/site_evidence/<date>

度量原则：全部是运行时实测值，不是断言。凡是能被 grep 或"渲染一次终态"满足的检查一律无效。
增量渲染的首要判据是**节点身份存活率**（回放中途给已渲染节点打标记并持有引用，结束查
isConnected 存活比例）——全量 replaceChildren 会让它趋近 0，而"一次性渲染终态"根本不会有
中途节点可标记；`removed/added` 比值只作参考，阈值不适用时如实记录两个数，不许改阈值凑。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

FLAGSHIP_RUN = "run_20260722T204521479730Z_s42_f6de7be0"

ROUTES = [
    ("home", "/"),
    ("run", "/run"),
    ("benchmark", "/benchmark"),
    ("explore", "/explore"),
    ("method", "/method"),
    ("ledger", "/ledger"),
    ("report", f"/report/{FLAGSHIP_RUN}"),
]

VIEWPORTS = [("1920", 1920, 1080), ("1280", 1280, 800), ("390", 390, 844)]
THEMES = ["light", "dark"]
LOCAL_HOSTS = ("127.0.0.1", "localhost")
PLACEHOLDER_STRINGS = ["占位", "placeholder", "Placeholder", "TODO", "Lorem ipsum"]

# 提问器传参走查用的合法参数（值域取自 data/family_schema.json）
RUN_PARAMS = {"concept": "ai", "outcome_layer": "discourse_vs_adoption"}


def git_head(repo: Path) -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"], text=True
        ).strip()
    except Exception:
        return "unknown"


MEASURE_JS = """
() => {
  const doc = document.documentElement;
  const body = document.body;
  const overflowX = Math.max(doc.scrollWidth, body.scrollWidth) - doc.clientWidth;

  let minFont = 999, minFontSample = '', tinyCount = 0;
  const tinySamples = [];
  for (const el of document.querySelectorAll('*')) {
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) continue;
    const direct = Array.from(el.childNodes)
      .filter((n) => n.nodeType === 3)
      .map((n) => n.textContent.trim())
      .join('');
    if (!direct) continue;
    const fs = parseFloat(getComputedStyle(el).fontSize);
    if (!Number.isFinite(fs)) continue;
    if (fs < 12) { tinyCount += 1; if (tinySamples.length < 3) tinySamples.push({fs, t: direct.slice(0,20)}); }
    if (fs < minFont) { minFont = fs; minFontSample = direct.slice(0, 30); }
  }

  const offenders = [];
  for (const el of document.querySelectorAll('*')) {
    const r = el.getBoundingClientRect();
    if (r.right > doc.clientWidth + 1) {
      offenders.push({
        tag: el.tagName.toLowerCase(),
        cls: (el.className && el.className.toString().slice(0, 50)) || '',
        right: Math.round(r.right),
        width: Math.round(r.width),
      });
      if (offenders.length >= 5) break;
    }
  }

  return {
    scrollWidth: Math.max(doc.scrollWidth, body.scrollWidth),
    clientWidth: doc.clientWidth,
    overflowX,
    minFontSize: minFont === 999 ? null : minFont,
    minFontSample,
    fontsBelow12: tinyCount,
    tinySamples,
    offenders,
    bodyTextLength: body.innerText.length,
    resolvedTheme: doc.dataset.theme || 'system',
  };
}
"""

# 注意：提问器 (#composer) 位于 hero <section> 内部，不是独立 section。
# 首屏纪律要量的是「提问器底边」——量 sections[1] 会错量成瀑布流。
HOME_JS = """
() => {
  const bottomOf = (el) => el ? Math.round(el.getBoundingClientRect().bottom + window.scrollY) : null;
  const hero = document.querySelector('section');
  const composer = document.querySelector('#composer');
  const cards = document.querySelectorAll('a[href^="/report/"]');
  // 逐卡合成标注覆盖率：必须每张卡自己带标注，页脚一行不算数。
  const labelled = Array.from(cards).filter((c) => c.innerText.includes('合成面板')).length;
  const text = document.body.innerText;
  return {
    heroBottom: bottomOf(hero),
    composerBottom: bottomOf(composer),
    composerFound: composer !== null,
    viewportHeight: window.innerHeight,
    feedCardCount: cards.length,
    syntheticLabelledCards: labelled,
    hasPlaceholder: PLACEHOLDERS.some((p) => text.includes(p)),
    bodyText: text,
    bodyTextLength: text.length,
  };
}
""".replace("PLACEHOLDERS", json.dumps(PLACEHOLDER_STRINGS))


def measure_page(page, key, path, vp, theme, results, external):
    metrics = page.evaluate(MEASURE_JS)
    metrics.update(
        route=path,
        viewport=vp,
        themeRequested=theme,
        externalRequests=sorted(set(external)),
        externalRequestCount=len(external),
    )
    results["pages"][key] = metrics
    return metrics


def run_static_walk(browser, base_url: str, out_dir: Path, results: dict) -> None:
    """7 路由 × 3 视口 × 2 主题 = 42 次加载。每主题独立 context，避免 init script 累积。"""
    shots_dir = out_dir / "screenshots"
    shots_dir.mkdir(parents=True, exist_ok=True)

    for theme in THEMES:
        for vp_name, vw, vh in VIEWPORTS:
            context = browser.new_context(viewport={"width": vw, "height": vh})
            context.add_init_script(
                f"try{{localStorage.setItem('shijie-theme','{theme}')}}catch(e){{}}"
            )
            page = context.new_page()
            external: list[str] = []
            page.on(
                "request",
                lambda req: external.append(req.url)
                if not any(h in req.url for h in LOCAL_HOSTS) and not req.url.startswith("data:")
                else None,
            )

            for route_name, path in ROUTES:
                key = f"{route_name}_{vp_name}_{theme}"
                before = len(external)
                page.goto(f"{base_url}{path}", wait_until="networkidle", timeout=30000)
                page.wait_for_timeout(700)
                measure_page(page, key, path, f"{vw}x{vh}", theme, results, external[before:])
                # viewport 截图（非 fullPage：fullPage 会重放 CSS 入场动画，节点看起来发灰）。
                # 用 jpeg 控制仓库体积——走查会随每次前端改动反复跑。
                if vp_name in ("1920", "390"):
                    page.screenshot(
                        path=str(shots_dir / f"{key}.jpg"), type="jpeg", quality=82
                    )

            context.close()


def fetch_feed_questions(base_url: str) -> list[str]:
    """取 feed 真实问题句，用于验证首页确实渲染了真数据（DoD §9.2-2）。"""
    try:
        raw = urllib.request.urlopen(f"{base_url}/data/findings_feed.json", timeout=15).read()
        data = json.loads(raw)
        items = data.get("items", data) if isinstance(data, dict) else data
        return [i["question"] for i in items if isinstance(i, dict) and i.get("question")]
    except Exception:
        return []


def run_home_firstscreen(browser, base_url: str, out_dir: Path, results: dict) -> None:
    """首屏纪律（hero+提问器 ≤1 屏）+ 瀑布流分批渲染 + 真实 feed 问题句实测。"""
    questions = fetch_feed_questions(base_url)
    shots_dir = out_dir / "screenshots"

    # 390 档一并跑：首屏纪律只对 1920/1280 适用（requirements §9.2-3），
    # 但逐卡合成标注必须在移动端也可见。
    for vp_name, vw, vh in [("1920", 1920, 1080), ("1280", 1280, 800), ("390", 390, 844)]:
        context = browser.new_context(viewport={"width": vw, "height": vh})
        page = context.new_page()
        page.goto(f"{base_url}/", wait_until="networkidle", timeout=30000)
        page.wait_for_timeout(900)
        initial = page.evaluate(HOME_JS)

        for _ in range(10):
            page.mouse.wheel(0, 4000)
            page.wait_for_timeout(350)
        after = page.evaluate(HOME_JS)

        # 滚回瀑布流首屏并截图——逐卡合成标注要在证据截图里肉眼可见，
        # 光有 DOM 计数不够（首屏截图截不到发现卡）。
        page.evaluate(
            "() => { const f = document.querySelector('#feed'); if (f) f.scrollIntoView({block:'start'}); }"
        )
        page.wait_for_timeout(900)
        page.screenshot(
            path=str(shots_dir / f"feed_cards_{vp_name}.jpg"), type="jpeg", quality=86
        )

        matched = [q for q in questions if q in after["bodyText"]]
        results["home_firstscreen"][vp_name] = {
            "viewport": f"{vw}x{vh}",
            "heroBottom": initial["heroBottom"],
            "composerBottom": initial["composerBottom"],
            "composerFound": initial["composerFound"],
            "viewportHeight": initial["viewportHeight"],
            "firstScreenApplicable": vp_name in ("1920", "1280"),
            "firstScreenOk": (initial["composerBottom"] or 10**9) <= initial["viewportHeight"],
            "feedCardsInitial": initial["feedCardCount"],
            "feedCardsAfterScroll": after["feedCardCount"],
            "lazyRenderWorks": after["feedCardCount"] > initial["feedCardCount"],
            "syntheticLabelledCards": after["syntheticLabelledCards"],
            "syntheticLabelCoverageOk": after["syntheticLabelledCards"] == after["feedCardCount"],
            "feedTotalInData": len(questions),
            "realQuestionsRendered": len(matched),
            "realQuestionsOk": len(matched) >= 3,
            "hasPlaceholder": initial["hasPlaceholder"],
            "bodyTextLength": initial["bodyTextLength"],
        }
        context.close()


def run_incremental_render(browser, base_url: str, results: dict) -> None:
    """run 页增量渲染实测（不可规避指标）。

    旧原生实现每条事件 replaceChildren() 全量重建（removed/added≈1）；
    React reducer + useMemo + 稳定 key 应远小于 0.3。
    同时验证 §9.2 DoD 4：/run?params= 传参渲染任务卡。
    """
    context = browser.new_context(viewport={"width": 1920, "height": 1080})
    page = context.new_page()

    # 走真实用户动线：首页提问器 → 点「让它去研究」→ /run?params=
    # （比手工构造 params 更真实，且顺带验证 DoD §9.2-1 的跳转链路）
    page.goto(f"{base_url}/", wait_until="networkidle", timeout=30000)
    page.wait_for_timeout(900)
    composer_sentence = page.query_selector('[data-testid="composer-sentence"]')
    question_text = composer_sentence.inner_text().strip() if composer_sentence else None
    go = page.query_selector('[data-testid="composer-go"]')
    if go:
        go.click()
        page.wait_for_url("**/run?params=*", timeout=15000)
        page.wait_for_timeout(1500)
    arrived_url = page.url

    task_card = page.query_selector('[data-testid="run-task-card"]')
    task_error = page.query_selector('[data-testid="run-task-error"]')

    page.evaluate(
        """
        () => {
          window.__mut = { added: 0, removed: 0, records: 0 };
          window.__obs = new MutationObserver((list) => {
            for (const r of list) {
              window.__mut.records += 1;
              window.__mut.added += r.addedNodes.length;
              window.__mut.removed += r.removedNodes.length;
            }
          });
          window.__obs.observe(document.body, { childList: true, subtree: true });
        }
        """
    )

    start = page.query_selector('[data-testid="run-start"]')
    clicked = False
    if start:
        start.click()
        clicked = True

    # 等事件流推进；每 2s 采样一次阶段推进情况
    stage_samples = []
    for _ in range(12):
        page.wait_for_timeout(2000)
        stage_samples.append(
            page.evaluate(
                "() => Array.from(document.querySelectorAll('[data-status]')).map(e => e.getAttribute('data-status')).join(',')"
            )
        )

    mut = page.evaluate("() => ({...window.__mut})")
    ratio = (mut["removed"] / mut["added"]) if mut["added"] else None
    distinct_states = len(set(s for s in stage_samples if s))

    results["incremental_render"] = {
        "composerQuestion": question_text,
        "arrivedUrl": arrived_url,
        "paramsAccepted": task_card is not None,
        "paramsErrorShown": task_error is not None,
        "startClicked": clicked,
        "mutationRecords": mut["records"],
        "addedNodes": mut["added"],
        "removedNodes": mut["removed"],
        "removedAddedRatio": ratio,
        "passesRatioUnder_0_3": (ratio is not None and ratio < 0.3),
        "distinctStageSnapshots": distinct_states,
        "stageProgressed": distinct_states >= 3,
        "finalBodyTextLength": page.evaluate("() => document.body.innerText.length"),
    }
    page.screenshot(path=str(Path(results["_out_dir"]) / "screenshots" / "run_live_1920.jpg"), type="jpeg", quality=82)
    context.close()


def run_replay_incremental(browser, base_url: str, results: dict) -> None:
    """回放 1x 的逐条增量渲染实测（requirements §9.2-5 的不可规避指标）。

    为什么必须走回放：LIVE 的 scripted run 22 条事件在 0.00s 内推完，React 一次批处理
    渲染完毕——那样既测不出"逐条推进"，也测不出"增量而非全量重建"。回放 1x 按账本
    时间戳节奏推送，才能真实观察。

    两个不可规避指标：
      1. 「N 个研究事件」计数在过程中出现 ≥8 个不同取值 → 证明逐条推进，不是一次性渲染终态；
      2. MutationObserver removed/added < 0.3 → 证明追加而非 replaceChildren() 全量重建。
    """
    context = browser.new_context(viewport={"width": 1920, "height": 1080})
    page = context.new_page()
    page.goto(f"{base_url}/run", wait_until="networkidle", timeout=30000)
    page.wait_for_timeout(1500)

    # 先跑一次（LIVE 或自动回落回放），产生可回放的历史
    start = page.query_selector('[data-testid="run-start"]')
    if start:
        start.click()
        page.wait_for_timeout(3000)

    # 打开运行设置 → 选 1x → 重新回放
    opened = False
    for name in ["运行设置", "打开运行设置"]:
        btn = page.get_by_role("button", name=name)
        if btn.count() > 0:
            btn.first.click()
            opened = True
            break
    page.wait_for_timeout(600)

    speed_set = False
    speed_btn = page.get_by_role("button", name="1x")
    if speed_btn.count() > 0:
        speed_btn.first.click()
        speed_set = True
        page.wait_for_timeout(300)

    # 挂观察器 + 高频采样器（浏览器内 100ms 采样，避免 Python 往返延迟丢样本）
    page.evaluate(
        """
        () => {
          window.__mut = { added: 0, removed: 0, records: 0 };
          window.__obs = new MutationObserver((list) => {
            for (const r of list) {
              window.__mut.records += 1;
              window.__mut.added += r.addedNodes.length;
              window.__mut.removed += r.removedNodes.length;
            }
          });
          window.__obs.observe(document.body, { childList: true, subtree: true });

          window.__counts = new Set();
          window.__stages = new Set();
          window.__timer = setInterval(() => {
            const m = document.body.innerText.match(/(\\d[\\d,]*)\\s*个研究事件/);
            if (m) window.__counts.add(m[1].replace(/,/g, ''));
            const st = Array.from(document.querySelectorAll('[data-status]'))
              .map((e) => e.getAttribute('data-status')).join(',');
            if (st) window.__stages.add(st);
          }, 100);
        }
        """
    )

    replayed = False
    replay_btn = page.get_by_role("button", name="重新回放")
    if replay_btn.count() > 0 and replay_btn.first.is_enabled():
        replay_btn.first.click()
        replayed = True

    # 回放中途给已渲染的日志行打标记并持有引用；结束后看它们是否还在 DOM 里。
    # 这是比 removed/added 比值更本质的判据：全量 replaceChildren() 会让旧节点全部
    # 断开（survivalRate≈0），"一次性渲染终态"则根本不会有中途节点可标记。
    page.wait_for_timeout(9000)
    page.evaluate(
        """
        () => {
          const rows = document.querySelectorAll('[class*="logLine"]');
          window.__marked = Array.from(rows);
          window.__markedCount = window.__marked.length;
          window.__marked.forEach((el, i) => el.setAttribute('data-walk-mark', String(i)));
        }
        """
    )

    page.wait_for_timeout(16000)

    data = page.evaluate(
        """
        () => {
          clearInterval(window.__timer);
          const marked = window.__marked || [];
          const survived = marked.filter((el) => el.isConnected).length;
          return {
            ...window.__mut,
            distinctCounts: Array.from(window.__counts),
            distinctStages: window.__stages.size,
            markedMidRun: window.__markedCount || 0,
            markedSurvived: survived,
            finalLogRows: document.querySelectorAll('[class*="logLine"]').length,
          };
        }
        """
    )
    ratio = (data["removed"] / data["added"]) if data["added"] else None
    counts = sorted({int(c) for c in data["distinctCounts"]})
    survival = (data["markedSurvived"] / data["markedMidRun"]) if data["markedMidRun"] else None

    results["replay_incremental"] = {
        "settingsOpened": opened,
        "speedSetTo1x": speed_set,
        "replayClicked": replayed,
        "distinctEventCounts": len(counts),
        "eventCountRange": [counts[0], counts[-1]] if counts else None,
        "progressiveOk": len(counts) >= 8,
        "mutationRecords": data["records"],
        "addedNodes": data["added"],
        "removedNodes": data["removed"],
        "removedAddedRatio": ratio,
        "nodesPerEvent": round(data["added"] / len(counts), 2) if counts else None,
        # 节点身份稳定性：中途标记的日志行在回放结束后仍在 DOM 里的比例。
        # 全量重建 → 趋近 0；追加式增量渲染 → 趋近 1。
        "markedMidRun": data["markedMidRun"],
        "markedSurvived": data["markedSurvived"],
        "nodeSurvivalRate": survival,
        "identityStableOk": (survival is not None and survival >= 0.95),
        "finalLogRows": data["finalLogRows"],
        "distinctStageSnapshots": data["distinctStages"],
    }
    context.close()


def run_invalid_params(browser, base_url: str, results: dict) -> None:
    """非法 params 必须给可读错误且不白屏（requirements §3.2）。"""
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    page = context.new_page()
    bad = urllib.parse.quote(json.dumps({"concept": "not_a_real_concept"}, ensure_ascii=False))
    page.goto(f"{base_url}/run?params={bad}", wait_until="networkidle", timeout=30000)
    page.wait_for_timeout(1200)
    err = page.query_selector('[data-testid="run-task-error"]')
    body_len = page.evaluate("() => document.body.innerText.length")
    results["invalid_params"] = {
        "errorShown": err is not None,
        "errorText": err.inner_text().strip()[:120] if err else None,
        "bodyTextLength": body_len,
        "notBlank": body_len > 200,
    }
    context.close()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def run_server_behavior(base_url: str, results: dict) -> None:
    """服务端行为：深链接 200、旧路径 301、静态资源真 404、API 200。"""
    checks = {
        "spa_deeplink_200": (f"/report/{FLAGSHIP_RUN}", 200),
        "findings_301": ("/findings", 301),
        "missing_asset_404": ("/assets/definitely-missing.js", 404),
        "api_families_200": ("/api/families", 200),
        "unknown_route_200_shell": ("/definitely-not-a-route", 200),
    }
    opener = urllib.request.build_opener(NoRedirect())
    out = {}
    for name, (path, expected) in checks.items():
        try:
            code = opener.open(base_url + path, timeout=15).getcode()
        except urllib.error.HTTPError as e:
            code = e.code
        except Exception as e:  # noqa: BLE001
            code = f"ERROR:{e}"
        out[name] = {"path": path, "expected": expected, "actual": code, "ok": code == expected}
    results["server_behavior"] = out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:30030")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--repo", default=".")
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    (out_dir / "screenshots").mkdir(parents=True, exist_ok=True)

    results = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "base_url": args.base_url,
        "git_head": git_head(Path(args.repo)),
        "_out_dir": str(out_dir),
        "pages": {},
        "home_firstscreen": {},
        "incremental_render": {},
        "replay_incremental": {},
        "invalid_params": {},
        "server_behavior": {},
    }

    with sync_playwright() as p:
        browser = p.chromium.launch()
        results["chromium_version"] = browser.version
        run_static_walk(browser, args.base_url, out_dir, results)
        run_home_firstscreen(browser, args.base_url, out_dir, results)
        run_incremental_render(browser, args.base_url, results)
        run_replay_incremental(browser, args.base_url, results)
        run_invalid_params(browser, args.base_url, results)
        browser.close()

    run_server_behavior(args.base_url, results)

    pages = results["pages"]
    results["summary"] = {
        "loads": len(pages),
        "maxOverflowX": max((m["overflowX"] for m in pages.values()), default=None),
        "routesWithOverflow": [k for k, m in pages.items() if m["overflowX"] > 0],
        "minFontSizeAcrossSite": min(
            (m["minFontSize"] for m in pages.values() if m["minFontSize"]), default=None
        ),
        "routesWithTinyFonts": [k for k, m in pages.items() if m["fontsBelow12"] > 0],
        "totalExternalRequests": sum(m["externalRequestCount"] for m in pages.values()),
        "externalRequestUrls": sorted({u for m in pages.values() for u in m["externalRequests"]}),
        "serverBehaviorAllOk": all(c["ok"] for c in results["server_behavior"].values()),
    }
    results.pop("_out_dir", None)

    (out_dir / "metrics.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(json.dumps(
        {
            "summary": results["summary"],
            "firstScreen": results["home_firstscreen"],
            "incremental": results["incremental_render"],
            "replayIncremental": results["replay_incremental"],
            "invalidParams": results["invalid_params"],
            "server": results["server_behavior"],
        },
        ensure_ascii=False,
        indent=2,
    ))
    return 0


if __name__ == "__main__":
    sys.exit(main())

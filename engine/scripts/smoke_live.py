#!/usr/bin/env python3
"""Gate A 冒烟：用真实 DeepSeek 把 dsh 跑完一轮，并把可核查的事实打出来。

回答设计稿第 14 节列的三个未知数里的两个（往返延迟、账本体积），
外加 DoD 9 需要的材料（真实 provider request id 与 token usage）。

用法：
    .venv/bin/python engine/scripts/smoke_live.py [--prompt ...] [--keep]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DSH_ROOT = Path(os.environ.get("DSH_ROOT", str(REPO_ROOT.parent / "dsh")))
SDK_SRC = DSH_ROOT / "python" / "sdk" / "src"
RUNTIME_BIN = DSH_ROOT / "packages" / "examples" / "jsonrpc-demo" / "lib" / "bin.js"
EXPECTED_PRODUCTION_TOOLS = {
    "bash",
    "read",
    "write",
    "edit",
    "list_data",
    "query_panel",
    "read_documents",
    "skill",
}

sys.path.insert(0, str(SDK_SRC))

from deepseek_harness import DeepSeekHarness  # noqa: E402


def load_env(path: Path) -> None:
    """读 .env 但不覆盖已有环境变量。"""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--prompt",
        default=(
            "先调用一次 query_panel：unit=firm_year，variables=[roa]，"
            "year_range=[2020,2020]，filters={}。拿到结果后只用一句话概括。"
        ),
    )
    parser.add_argument("--model", default="deepseek-v4-flash")
    parser.add_argument(
        "--config",
        default="shijie.cordis.yml",
        help="engine/configs/ 下的组合文件名；smoke.cordis.yml 是未申报工具基线",
    )
    parser.add_argument("--session-root", default=None)
    parser.add_argument("--keep", action="store_true", help="保留会话目录")
    args = parser.parse_args()

    load_env(REPO_ROOT / ".env")
    if not os.environ.get("DEEPSEEK_API_KEY"):
        print("缺 DEEPSEEK_API_KEY", file=sys.stderr)
        return 2

    session_root = Path(args.session_root) if args.session_root else REPO_ROOT / "engine" / ".smoke-sessions"
    if session_root.exists() and not args.keep:
        shutil.rmtree(session_root)
    session_root.mkdir(parents=True, exist_ok=True)

    config_path = REPO_ROOT / "engine" / "configs" / args.config
    started = time.monotonic()

    with DeepSeekHarness(
        model=args.model,
        cordis=str(config_path),
        session_root=str(session_root),
        cwd=str(REPO_ROOT),
        launch_args_override=("node", str(RUNTIME_BIN)),
        request_timeout_seconds=300.0,
    ) as harness:
        boot_seconds = time.monotonic() - started
        turn_started = time.monotonic()
        result = harness.run(args.prompt)
        turn_seconds = time.monotonic() - turn_started

    print(f"启动耗时      {boot_seconds:.2f}s")
    print(f"一轮往返      {turn_seconds:.2f}s")
    print(f"session_id    {result.session_id}")
    print(f"session_root  {result.session_root}")
    print(f"最终回复      {result.final_response[:200]!r}")

    headers = [
        event
        for event in result.events
        if event.get("type") == "request/header"
    ]
    runtime_tools: set[str] = set()
    has_skill_catalog = False
    if headers:
        header = headers[0].get("data", {}).get("header", {})
        runtime_tools = {
            str(tool.get("name", "?"))
            for tool in header.get("tools", [])
        }
        has_skill_catalog = "<available_skills>" in str(header.get("system", ""))
    print(f"运行时工具    {', '.join(sorted(runtime_tools)) or '未找到'}")
    print(f"skill 目录   {'已进入 system' if has_skill_catalog else '未进入 system'}")

    # 事件类型取值数是 DoD 4 的判据，这里先量一遍基线。
    kinds = Counter(str(event.get("type", "?")) for event in result.events)
    print(f"事件条数      {len(result.events)}，类型取值数 {len(kinds)}")
    for kind, count in kinds.most_common():
        print(f"  {kind:32s} {count}")

    # 真实性材料：provider request id 与 token usage（DoD 9）。
    usage_hits: list[dict] = []
    for event in result.events:
        blob = json.dumps(event, ensure_ascii=False)
        if '"usage"' in blob or "requestId" in blob or "request_id" in blob:
            usage_hits.append(event)
    print(f"含 usage/requestId 的事件 {len(usage_hits)} 条")
    for event in usage_hits[:3]:
        print("  ", json.dumps(event, ensure_ascii=False)[:400])

    logs = sorted(session_root.rglob("*.jsonl"))
    print(f"规范日志文件 {len(logs)} 个")
    for log in logs:
        size = log.stat().st_size
        lines = sum(1 for _ in log.open(encoding="utf-8"))
        print(f"  {log.relative_to(session_root)}  {size} 字节 / {lines} 行 / {size / max(lines, 1):.0f} 字节每行")
        first = log.open(encoding="utf-8").readline()
        print(f"    首行: {first[:220]}")
    if args.config == "shijie.cordis.yml":
        if runtime_tools != EXPECTED_PRODUCTION_TOOLS:
            print("规范组合工具面不符合预期", file=sys.stderr)
            return 1
        if not has_skill_catalog:
            print("规范组合未在 request/header.system 渲染 skill 目录", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

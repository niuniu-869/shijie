#!/usr/bin/env python3
"""Run one paid discovery smoke and persist auditable web-search evidence.

The orchestrator owns the API key and cost. This script never loads ``.env``;
``DEEPSEEK_API_KEY`` must be explicitly present in the launching environment.

Usage:
    .venv/bin/python engine/scripts/smoke_web.py \
        --config engine/configs/discovery.cordis.yml --query "一句中文查询"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DSH_ROOT = Path(os.environ.get("DSH_ROOT", str(REPO_ROOT.parent / "dsh")))
SDK_SRC = DSH_ROOT / "python" / "sdk" / "src"
RUNTIME_BIN = DSH_ROOT / "packages" / "examples" / "jsonrpc-demo" / "lib" / "bin.js"
EXPECTED_DISCOVERY_TOOLS = {
    "bash",
    "read",
    "write",
    "edit",
    "list_data",
    "query_panel",
    "read_documents",
    "skill",
    "web_search",
    "web_fetch",
}
MODEL_INPUT_FORBIDDEN = ("track", "truth", "dgp", "oracle")

sys.path.insert(0, str(SDK_SRC))

from deepseek_harness import DeepSeekHarness  # noqa: E402


def _canonical_sha256(value: dict[str, Any]) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _iso_time(value: Any) -> str:
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value / 1000, tz=UTC).isoformat()
    return datetime.now(UTC).isoformat()


def _parse_arguments(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
    raise ValueError(f"web_search arguments 不是对象：{value!r}")


def _web_search_calls(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    for event in events:
        if event.get("type") != "tool/call":
            continue
        data = event.get("data")
        if not isinstance(data, dict) or data.get("name") != "web_search":
            continue
        call_id = data.get("callId")
        if not isinstance(call_id, str) or not call_id:
            raise ValueError("web_search tool/call 缺少 callId")
        calls.append(
            {
                "call_id": call_id,
                "seq": event.get("seq"),
                "arguments": _parse_arguments(data.get("arguments")),
            }
        )
    return calls


def _result_call_id(data: dict[str, Any]) -> str | None:
    message = data.get("message")
    if not isinstance(message, dict):
        return None
    source = message.get("source")
    if not isinstance(source, dict):
        return None
    call_id = source.get("callId")
    return call_id if isinstance(call_id, str) else None


def _structured_sources(
    events: list[dict[str, Any]],
    call_id: str,
) -> tuple[list[dict[str, Any]], Any]:
    for event in events:
        if event.get("type") != "tool/result":
            continue
        data = event.get("data")
        if not isinstance(data, dict) or _result_call_id(data) != call_id:
            continue
        meta = data.get("meta")
        sources = meta.get("sources") if isinstance(meta, dict) else None
        if not isinstance(sources, list) or not all(
            isinstance(source, dict) and isinstance(source.get("url"), str)
            for source in sources
        ):
            raise ValueError("web_search tool/result 缺少结构化 meta.sources")
        return sources, event.get("time")
    raise ValueError(f"找不到 web_search callId={call_id} 的 tool/result")


def _session_log(session_root: Path, session_id: str) -> Path:
    matches = [
        path
        for path in session_root.rglob("session.jsonl")
        if session_id in str(path.parent)
    ]
    if len(matches) != 1:
        raise ValueError(
            f"session_id={session_id} 对应的 session.jsonl 数量为 {len(matches)}"
        )
    return matches[0]


def _write_evidence(
    path: Path,
    *,
    session_id: str,
    call: dict[str, Any],
    sources: list[dict[str, Any]],
    fetched_at: str,
) -> list[dict[str, Any]]:
    records = [
        {
            "session_id": session_id,
            "call_id": call["call_id"],
            "query": call["arguments"].get("query"),
            "url": source["url"],
            "sha256": _canonical_sha256(source),
            "fetched_at": fetched_at,
            "result": source,
        }
        for source in sources
    ]
    path.write_text(
        "".join(
            json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
            for record in records
        ),
        encoding="utf-8",
    )
    return records


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--query", required=True)
    parser.add_argument("--model", default="deepseek-v4-flash")
    parser.add_argument("--session-root", type=Path, default=None)
    args = parser.parse_args()

    if not os.environ.get("DEEPSEEK_API_KEY"):
        print(
            "错误：未设置 DEEPSEEK_API_KEY；smoke_web 不读取 .env，也不降级为假结果。",
            file=sys.stderr,
        )
        return 2

    lowered_query = args.query.lower()
    hits = [word for word in MODEL_INPUT_FORBIDDEN if word in lowered_query]
    if hits:
        print(f"错误：查询含禁止进入模型材料的词：{hits}", file=sys.stderr)
        return 2

    config_path = args.config
    if not config_path.is_absolute():
        config_path = REPO_ROOT / config_path
    config_path = config_path.resolve()
    if not config_path.is_file():
        print(f"错误：配置不存在：{config_path}", file=sys.stderr)
        return 2

    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    session_root = (
        args.session_root.resolve()
        if args.session_root is not None
        else REPO_ROOT / "engine" / ".web-smoke-sessions" / run_id
    )
    session_root.mkdir(parents=True, exist_ok=False)
    prompt = (
        "仅调用一次 web_search，不要调用其他工具。"
        "web_search 的 query 参数必须逐字等于下面查询；"
        "拿到结构化结果后，只用一句话确认结果条数。\n\n"
        f"查询：{args.query}"
    )

    try:
        with DeepSeekHarness(
            model=args.model,
            cordis=str(config_path),
            session_root=str(session_root),
            cwd=str(REPO_ROOT),
            launch_args_override=("node", str(RUNTIME_BIN)),
            request_timeout_seconds=300.0,
        ) as harness:
            result = harness.run(prompt)

        headers = [
            event
            for event in result.events
            if event.get("type") == "request/header"
        ]
        if not headers:
            raise ValueError("会话没有 request/header")
        for event in headers:
            header = event.get("data", {}).get("header", {})
            tools = header.get("tools", []) if isinstance(header, dict) else []
            names = [
                str(tool.get("name", "?"))
                for tool in tools
                if isinstance(tool, dict)
            ]
            print(f"request/header seq={event.get('seq', '?')} tools={names}")
            if set(names) != EXPECTED_DISCOVERY_TOOLS or len(names) != len(
                EXPECTED_DISCOVERY_TOOLS
            ):
                raise ValueError(
                    f"seq={event.get('seq', '?')} 工具面不是规定的 10 个"
                )
            if "<available_skills>" not in str(header.get("system", "")):
                raise ValueError(
                    f"seq={event.get('seq', '?')} system 缺少 <available_skills>"
                )

        calls = _web_search_calls(result.events)
        if len(calls) != 1:
            raise ValueError(f"web_search 实际调用 {len(calls)} 次，要求恰好 1 次")
        call = calls[0]
        sources, result_time = _structured_sources(result.events, call["call_id"])
        fetched_at = _iso_time(result_time)
        session_log = _session_log(session_root, result.session_id)
        evidence_path = session_log.with_name("web-evidence.jsonl")
        records = _write_evidence(
            evidence_path,
            session_id=result.session_id,
            call=call,
            sources=sources,
            fetched_at=fetched_at,
        )

        print(
            "web_search "
            f"seq={call['seq']} arguments="
            f"{json.dumps(call['arguments'], ensure_ascii=False, sort_keys=True)}"
        )
        print(f"结构化结果块 {len(records)} 条")
        for record in records:
            print(
                f"url={record['url']} sha256={record['sha256']} "
                f"fetched_at={record['fetched_at']}"
            )
        print(f"session_jsonl={session_log}")
        print(f"evidence_jsonl={evidence_path}")
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI boundary must report runtime failures.
        print(f"错误：web smoke 失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

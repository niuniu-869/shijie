#!/usr/bin/env python3
"""对一条规范会话日志逐条复跑不可规避 DoD（设计稿第 11 节）。

编排者的验收工具。**不复用引擎代码**——判据只读落库的 JSONL，
这样实现侧无论怎么写，都不能靠改引擎让判据变绿。

用法：
    .venv/bin/python engine/scripts/verify_dod.py <session.jsonl> [--tool-profile research]
    .venv/bin/python engine/scripts/verify_dod.py <session.jsonl> --expect-tools a,b,c

现已实现：DoD 4（事件类型取值数与 chunk 计数）、DoD 8（运行时工具面）、
DoD 9（真实 provider、token usage、正常研究归档与弃权理由）。
DoD 1/2/3（哈希链）在 dsh-shijie-ledger 落地后接入，届时本文件增补，
不另起脚本——判据必须由同一条不可变的验收运行贯穿。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

# 两轨盲测的机械保证：真值禁词一旦出现在发给模型的材料里即失败。
# 与 shijie/actor/loop.py:1273 的 _assert_messages_isolated 共用同一份词表。
BLIND_FORBIDDEN = ("track", "truth", "dgp", "oracle")

# DoD 4 的两条下限。
MIN_EVENT_KINDS = 12
MIN_ASSISTANT_CHUNKS = 1

# 上游 agent-spine 追加的基础工具面；研究工具由 dsh-shijie-tools 独占提供。
UPSTREAM_BASE_TOOLS = {"bash", "read", "write", "edit"}

TOOL_PROFILES = {
    # 研究轨的规定清单 = 上游基础四件 + 公共域服务的 12 个研究工具。
    # 早先这里只写了 8 个（研究接缝打通之前的形状），于是每条 dsh 研究运行
    # 都会把 propose_claim/estimate/finalize_claim 这些**本来就该在**的工具
    # 报成「未申报」——判据比被判的系统旧，等于没判。
    "research": UPSTREAM_BASE_TOOLS | {
        "list_data",
        "query_panel",
        "read_documents",
        "run_python",
        "run_speccurve",
        "run_diagnostics",
        "search_known_findings",
        "propose_claim",
        "register_spec",
        "estimate",
        "finalize_claim",
        "skill",
    },
    "discovery": {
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
    },
}

RESEARCH_STAGES = (
    "propose_claim",
    "register_spec",
    "estimate",
    "finalize_claim",
)
RESEARCH_TOOLS = {
    "query_panel",
    "read_documents",
    "run_python",
    "register_spec",
    "estimate",
    "run_speccurve",
    "run_diagnostics",
    "search_known_findings",
    "propose_claim",
    "finalize_claim",
}
DOMAIN_TOOL_METHODS = {
    "shijie/query": {"list_data", "query_panel", "search_known_findings"},
    "shijie/documents-read": {"read_documents"},
    "shijie/propose": {"propose_claim"},
    "shijie/register": {"propose_claim"},
    "shijie/spec": {"register_spec"},
    "shijie/estimate": {"estimate", "run_speccurve"},
    "shijie/verify": {"run_diagnostics"},
    "shijie/finalize": {"finalize_claim"},
    "shijie/compile": {"finalize_claim"},
    "shijie/archive": {"finalize_claim"},
}
FINAL_EVENT_TYPES = {"shijie/finalize", "shijie/compile", "shijie/archive"}


class Result:
    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []

    def check(self, dod: str, passed: bool, detail: str) -> None:
        self.rows.append((dod, passed, detail))

    def report(self) -> int:
        width = max(len(row[0]) for row in self.rows)
        failed = 0
        for dod, passed, detail in self.rows:
            mark = "PASS" if passed else "FAIL"
            if not passed:
                failed += 1
            print(f"[{mark}] {dod:<{width}}  {detail}")
        print()
        print(f"合计 {len(self.rows)} 条，未通过 {failed} 条")
        return 1 if failed else 0


def load_events(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """读规范日志：首行是 session 头，其余是事件行。"""
    header: dict[str, Any] = {}
    events: list[dict[str, Any]] = []
    for index, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
        if not line.strip():
            continue
        record = json.loads(line)
        if index == 0 and record.get("type") == "session":
            header = record
            continue
        events.append(record)
    return header, events


def check_dod4(events: list[dict[str, Any]], result: Result) -> None:
    kinds = Counter(str(event.get("type", "?")) for event in events)
    chunks = kinds.get("assistant/chunk", 0)
    result.check(
        "DoD 4 事件类型取值数 ≥ 12",
        len(kinds) >= MIN_EVENT_KINDS,
        f"实测 {len(kinds)} 种：{', '.join(sorted(kinds))}",
    )
    result.check(
        "DoD 4 assistant/chunk > 0",
        chunks >= MIN_ASSISTANT_CHUNKS,
        f"实测 {chunks} 条",
    )


def extract_request_headers(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """枚举每条实际发给模型的 request/header，而不是只看稳态快照。"""
    snapshots: list[dict[str, Any]] = []
    for event in events:
        if event.get("type") != "request/header":
            continue
        header = event.get("data", {}).get("header", {})
        tools = header.get("tools") if isinstance(header, dict) else None
        names = [
            str(tool.get("name", "?")) if isinstance(tool, dict) else "?"
            for tool in tools
        ] if isinstance(tools, list) else []
        system = header.get("system") if isinstance(header, dict) else None
        snapshots.append(
            {
                "seq": event.get("seq", "?"),
                "names": names,
                "tools_valid": isinstance(tools, list),
                "system": system,
            }
        )
    return snapshots


def _tool_mismatch_detail(snapshot: dict[str, Any], expected: set[str]) -> str:
    names = snapshot["names"]
    actual = set(names)
    parts = [f"seq={snapshot['seq']} 实测 {len(names)} 个"]
    if not snapshot["tools_valid"]:
        parts.append("tools 字段不是列表")
    duplicates = sorted(name for name, count in Counter(names).items() if count > 1)
    if duplicates:
        parts.append(f"重复 {duplicates}")
    extra = sorted(actual - expected)
    missing = sorted(expected - actual)
    parts.append(f"多出 {extra}")
    parts.append(f"缺少 {missing}")
    return "；".join(parts)


def check_dod8(events: list[dict[str, Any]], expected: set[str], result: Result) -> None:
    headers = extract_request_headers(events)
    if not headers:
        detail = "日志里没有 request/header，无法逐条枚举"
        result.check("DoD 8 不含未申报工具", False, detail)
        result.check("DoD 8 工具面与规定清单完全一致", False, detail)
        result.check("DoD 8 每条 header 含 skill 目录", False, detail)
        return

    undeclared: list[str] = []
    mismatches: list[str] = []
    missing_catalog: list[str] = []
    for header in headers:
        names = header["names"]
        actual = set(names)
        extra = sorted(actual - expected)
        if extra or not header["tools_valid"]:
            problem = f"seq={header['seq']} 多出 {extra}"
            if not header["tools_valid"]:
                problem += "；tools 字段不是列表"
            undeclared.append(problem)
        if (
            not header["tools_valid"]
            or len(names) != len(expected)
            or actual != expected
        ):
            mismatches.append(_tool_mismatch_detail(header, expected))
        if not isinstance(header["system"], str) or "<available_skills>" not in header["system"]:
            missing_catalog.append(f"seq={header['seq']}")

    result.check(
        "DoD 8 不含未申报工具",
        not undeclared,
        (
            f"逐条核对 {len(headers)} 条 request/header，均无越界工具"
            if not undeclared
            else "；".join(undeclared)
        ),
    )
    result.check(
        "DoD 8 工具面与规定清单完全一致",
        not mismatches,
        (
            f"逐条核对 {len(headers)} 条 request/header，全部为 {len(expected)} 个规定工具"
            if not mismatches
            else " | ".join(mismatches)
        ),
    )
    result.check(
        "DoD 8 每条 header 含 skill 目录",
        not missing_catalog,
        (
            f"逐条核对 {len(headers)} 条 request/header，均含 <available_skills>"
            if not missing_catalog
            else f"缺少 <available_skills>：{', '.join(missing_catalog)}"
        ),
    )


def check_dod9(events: list[dict[str, Any]], result: Result) -> None:
    model_id: str | None = None
    provider: str | None = None
    usage: dict[str, Any] | None = None
    for event in events:
        if event.get("type") == "request/header":
            config = event.get("data", {}).get("header", {}).get("config", {})
            model_id = model_id or config.get("model")
            provider = provider or config.get("provider")
        if event.get("type") == "assistant/chunk":
            chunk = event.get("data", {}).get("chunk", {})
            if chunk.get("type") == "usage":
                usage = chunk.get("usage")
    result.check(
        "DoD 9 model_id ≠ scripted",
        bool(model_id) and model_id != "scripted",
        f"provider={provider} model={model_id}",
    )
    tokens = 0
    if usage:
        tokens = int(usage.get("inputTokens", 0)) + int(usage.get("outputTokens", 0))
    result.check(
        "DoD 9 带真实 token usage",
        tokens > 0,
        f"usage={json.dumps(usage, ensure_ascii=False) if usage else '无'}",
    )


def _assistant_tool_names(event: dict[str, Any]) -> list[str]:
    """只读取 assistant 的结构化 tool-call 块，不扫描普通文本。"""
    data = event.get("data", {})
    if not isinstance(data, dict):
        return []

    candidates: list[Any] = []
    if event.get("type") == "assistant/message":
        message = data.get("message", {})
        if isinstance(message, dict) and isinstance(message.get("content"), list):
            candidates.extend(message["content"])
    elif event.get("type") == "assistant/chunk":
        chunk = data.get("chunk", {})
        if isinstance(chunk, dict):
            if chunk.get("type") == "block-end":
                candidates.append(chunk.get("block"))
            elif chunk.get("type") == "tool-call":
                candidates.append(chunk)

    return [
        str(candidate["name"])
        for candidate in candidates
        if isinstance(candidate, dict)
        and candidate.get("type") == "tool-call"
        and isinstance(candidate.get("name"), str)
        and candidate["name"]
    ]


def extract_runtime_tool_calls(events: list[dict[str, Any]]) -> Counter[str]:
    """枚举日志中实际发生的结构化工具调用，不把 schema 或文本当证据。"""
    calls: Counter[str] = Counter()
    for event in events:
        for name in _assistant_tool_names(event):
            calls[name] += 1

        data = event.get("data", {})
        if not isinstance(data, dict):
            continue
        if event.get("type") == "tool/call":
            name = data.get("name")
            if isinstance(name, str) and name:
                calls[name] += 1
            continue

        allowed_methods = DOMAIN_TOOL_METHODS.get(str(event.get("type")))
        method = data.get("method")
        if allowed_methods is not None and method in allowed_methods:
            calls[str(method)] += 1
    return calls


def _is_archived(events: list[dict[str, Any]]) -> bool:
    return any(
        event.get("type") == "shijie/archive"
        and isinstance(event.get("data"), dict)
        and event["data"].get("method") == "finalize_claim"
        for event in events
    )


def _is_forced_archive(events: list[dict[str, Any]]) -> bool:
    for event in events:
        event_type = event.get("type")
        data = event.get("data", {})
        if event_type in {"shijie/forced-abstain", "shijie/forced-abstention"}:
            return True
        if event_type not in FINAL_EVENT_TYPES or not isinstance(data, dict):
            continue
        if data.get("forced") is True or data.get("status") == "forced_abstention":
            return True
        claim = data.get("claim")
        if not isinstance(claim, dict):
            continue
        claim_result = claim.get("result")
        caveats = claim_result.get("caveats", []) if isinstance(claim_result, dict) else []
        if isinstance(caveats, list) and any(
            isinstance(caveat, dict) and caveat.get("type") == "forced_archive"
            for caveat in caveats
        ):
            return True
    return False


def _conclusion_from_record(value: Any) -> tuple[str, Any] | None:
    if not isinstance(value, dict):
        return None
    verdict = value.get("verdict_value")
    if isinstance(verdict, str):
        reason = value.get("cannot_identify_reason")
        nested_result = value.get("result")
        if reason is None and isinstance(nested_result, dict):
            reason = nested_result.get("cannot_identify_reason")
        return verdict, reason

    result = value.get("result")
    if isinstance(result, dict) and isinstance(result.get("verdict_value"), str):
        return result["verdict_value"], result.get("cannot_identify_reason")
    return None


def _final_conclusion(events: list[dict[str, Any]]) -> tuple[str, Any] | None:
    for event in reversed(events):
        if event.get("type") not in FINAL_EVENT_TYPES:
            continue
        data = event.get("data")
        if not isinstance(data, dict):
            continue
        for key in ("claim", "draft", "result"):
            found = _conclusion_from_record(data.get(key))
            if found is not None:
                return found
        found = _conclusion_from_record(data)
        if found is not None:
            return found
    return None


def check_normal_archive(events: list[dict[str, Any]], result: Result) -> None:
    calls = extract_runtime_tool_calls(events)
    missing = [stage for stage in RESEARCH_STAGES if calls[stage] == 0]
    research_calls = sorted(name for name in calls if name in RESEARCH_TOOLS)
    problems: list[str] = []
    if not research_calls:
        problems.append("没有 list_data 之外的研究工具调用")
    if missing:
        problems.append(f"缺少环节：{', '.join(missing)}")
    if not _is_archived(events):
        problems.append("缺少 shijie/archive 正常归档事件")
    if _is_forced_archive(events):
        problems.append("检测到强制弃权归档")
    result.check(
        "DoD 9 正常研究归档",
        not problems,
        (
            f"实际研究工具：{', '.join(research_calls)}；链路完整且已归档"
            if not problems
            else "；".join(problems)
        ),
    )

    conclusion = _final_conclusion(events)
    if conclusion is None or conclusion[0] != "cannot_identify":
        detail = "最终结论不是 cannot_identify，无需弃权理由"
        if conclusion is None:
            detail = "未发现最终结论；弃权理由检查不适用"
        result.check("DoD 9 弃权理由非空", True, detail)
        return

    reason = conclusion[1]
    has_reason = isinstance(reason, str) and bool(reason.strip())
    result.check(
        "DoD 9 弃权理由非空",
        has_reason,
        f"cannot_identify_reason={reason!r}",
    )


def check_blind(events: list[dict[str, Any]], result: Result) -> None:
    """真值隔离：发给模型的材料里不得出现四个禁词。

    只扫 request/header 与 user/message —— 即真正进入模型上下文的部分。
    领域事件是 log-only，不进上下文，不在扫描范围内。
    """
    hits: list[str] = []
    for event in events:
        if event.get("type") not in {"request/header", "request/context", "user/message"}:
            continue
        blob = json.dumps(event, ensure_ascii=False).lower()
        for word in BLIND_FORBIDDEN:
            if word in blob:
                hits.append(f"{event.get('type')}#{event.get('seq')}:{word}")
    result.check(
        "真值隔离 模型上下文不含禁词",
        not hits,
        "干净" if not hits else f"命中 {len(hits)} 处：{hits[:5]}",
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("session_log", type=Path)
    parser.add_argument(
        "--expect-tools",
        default=None,
        help="逗号分隔的规定工具清单；给出时覆盖 --tool-profile",
    )
    parser.add_argument(
        "--tool-profile",
        choices=sorted(TOOL_PROFILES),
        default="research",
        help="组合规定清单；默认 research，discovery 合法包含两个 web 工具",
    )
    args = parser.parse_args()

    if not args.session_log.is_file():
        print(f"日志不存在：{args.session_log}", file=sys.stderr)
        return 2

    header, events = load_events(args.session_log)
    print(f"会话 {header.get('id', '?')}，事件 {len(events)} 条，日志 {args.session_log.stat().st_size} 字节")
    print()

    result = Result()
    check_dod4(events, result)
    expected = (
        set(args.expect_tools.split(","))
        if args.expect_tools
        else TOOL_PROFILES[args.tool_profile]
    )
    check_dod8(events, expected, result)
    check_dod9(events, result)
    check_normal_archive(events, result)
    check_blind(events, result)
    return result.report()


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
VERIFY_DOD = REPO_ROOT / "engine" / "scripts" / "verify_dod.py"
SMOKE_WEB = REPO_ROOT / "engine" / "scripts" / "smoke_web.py"
# smoke_web 在解析参数之前就 import dsh 的 python SDK（deepseek_harness）。
# dsh 不是公开发行包，干净 clone 上 import 阶段就 ModuleNotFoundError，
# 根本走不到「缺 API key 该报什么错」这一步——跳过而不是红。
DSH_SDK_SRC = (
    Path(os.environ.get("DSH_ROOT", str(REPO_ROOT.parent / "dsh")))
    / "python" / "sdk" / "src"
)
EXPECTED_TOOLS = (
    "list_data",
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
)


def _base_events() -> list[dict[str, Any]]:
    return [
        {"type": "session/title", "data": {"title": "fixture"}},
        {"type": "turn/start", "data": {"turn": 1}},
        {
            "type": "user/message",
            "data": {"message": {"role": "user", "content": "请完成研究"}},
        },
        {
            "type": "request/header",
            "data": {
                "header": {
                    "config": {"model": "fixture-model", "provider": "fixture-provider"},
                    "system": "<available_skills>\n</available_skills>",
                    "tools": [{"name": name} for name in EXPECTED_TOOLS],
                }
            },
        },
        {"type": "request/context", "data": {"messages": 1}},
        {"type": "step/start", "data": {"step": 1}},
        {
            "type": "assistant/chunk",
            "data": {
                "chunk": {
                    "type": "usage",
                    "usage": {"inputTokens": 5, "outputTokens": 2},
                }
            },
        },
        {
            "type": "assistant/message",
            "data": {
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool-call",
                            "id": "call-list-data",
                            "name": "list_data",
                            "arguments": "{}",
                        }
                    ],
                }
            },
        },
        {
            "type": "tool/call",
            "data": {
                "callId": "call-list-data",
                "name": "list_data",
                "arguments": {},
            },
        },
        {
            "type": "shijie/query",
            "data": {"method": "list_data", "result_hash": "sha256:fixture"},
        },
        {"type": "tool/result", "data": {"callId": "call-list-data"}},
        {"type": "step/end", "data": {"step": 1}},
        {"type": "turn/end", "data": {"turn": 1}},
        {"type": "agent/inbox/spliced", "data": {"count": 0}},
    ]


def _claim_result(verdict: str, reason: str | None) -> dict[str, Any]:
    return {
        "verdict_value": verdict,
        "cannot_identify_reason": reason,
        "caveats": [],
    }


def _complete_events(
    *,
    verdict: str = "sig_pos",
    reason: str | None = None,
    forced: bool = False,
) -> list[dict[str, Any]]:
    events = _base_events()
    stage_events = (
        ("propose_claim", "shijie/propose"),
        ("register_spec", "shijie/spec"),
        ("estimate", "shijie/estimate"),
        ("finalize_claim", "shijie/finalize"),
    )
    for name, domain_type in stage_events:
        call_id = f"call-{name}"
        events.extend(
            [
                {
                    "type": "assistant/message",
                    "data": {
                        "message": {
                            "role": "assistant",
                            "content": [
                                {
                                    "type": "tool-call",
                                    "id": call_id,
                                    "name": name,
                                    "arguments": "{}",
                                }
                            ],
                        }
                    },
                },
                {
                    "type": "tool/call",
                    "data": {"callId": call_id, "name": name, "arguments": {}},
                },
                {"type": domain_type, "data": {"method": name}},
                {"type": "tool/result", "data": {"callId": call_id}},
            ]
        )

    draft_result = _claim_result(verdict, reason)
    events[-2]["data"]["draft"] = {
        "verdict_value": verdict,
        "result": {"cannot_identify_reason": reason},
    }
    events.extend(
        [
            {
                "type": "shijie/compile",
                "data": {
                    "method": "finalize_claim",
                    "claim": {"result": draft_result},
                    **({"status": "forced_abstention"} if forced else {}),
                },
            },
            {
                "type": "shijie/archive",
                "data": {
                    "method": "finalize_claim",
                    "claim": {"result": draft_result},
                    **({"forced": True} if forced else {}),
                },
            },
        ]
    )
    return events


def _write_session(path: Path, events: list[dict[str, Any]]) -> None:
    records: list[dict[str, Any]] = [
        {"type": "session", "id": path.stem, "createdAt": 0}
    ]
    for seq, event in enumerate(events):
        event_seq = event.get("seq", seq)
        records.append({**event, "seq": event_seq, "time": event_seq})
    path.write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n",
        encoding="utf-8",
    )


def _run_verifier(path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(VERIFY_DOD),
            str(path),
            "--expect-tools",
            ",".join(EXPECTED_TOOLS),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_list_data_only_session_fails_with_missing_research_stages(
    tmp_path: Path,
) -> None:
    session = tmp_path / "empty-session.jsonl"
    _write_session(session, _base_events())

    completed = _run_verifier(session)

    assert completed.returncode == 1
    assert "[FAIL] DoD 9 正常研究归档" in completed.stdout
    assert "没有 list_data 之外的研究工具调用" in completed.stdout
    for stage in ("propose_claim", "register_spec", "estimate", "finalize_claim"):
        assert stage in completed.stdout
    assert "合计 10 条，未通过 1 条" in completed.stdout


def test_complete_research_session_passes_all_checks(tmp_path: Path) -> None:
    session = tmp_path / "complete-session.jsonl"
    _write_session(session, _complete_events())

    completed = _run_verifier(session)

    assert completed.returncode == 0
    assert "[PASS] DoD 9 正常研究归档" in completed.stdout
    assert "[PASS] DoD 9 弃权理由非空" in completed.stdout
    assert "合计 10 条，未通过 0 条" in completed.stdout


def test_tool_name_strings_outside_runtime_fields_do_not_satisfy_chain(
    tmp_path: Path,
) -> None:
    events = _complete_events()
    for event in events:
        data = event.get("data", {})
        if event.get("type") == "assistant/message":
            for item in data.get("message", {}).get("content", []):
                if item.get("type") == "tool-call" and item.get("name") == "estimate":
                    item["name"] = "renamed_tool"
        if event.get("type") == "tool/call" and data.get("name") == "estimate":
            data["name"] = "renamed_tool"
        if event.get("type") == "shijie/estimate":
            data["method"] = "renamed_tool"
    events.append(
        {
            "type": "metadata/note",
            "data": {"text": "estimate 仍作为普通字符串留在文件中"},
        }
    )
    session = tmp_path / "decoy-session.jsonl"
    _write_session(session, events)

    completed = _run_verifier(session)

    assert completed.returncode == 1
    assert "[FAIL] DoD 9 正常研究归档" in completed.stdout
    assert "缺少环节：estimate" in completed.stdout


def test_cannot_identify_without_reason_fails(tmp_path: Path) -> None:
    session = tmp_path / "missing-reason.jsonl"
    _write_session(session, _complete_events(verdict="cannot_identify"))

    completed = _run_verifier(session)

    assert completed.returncode == 1
    assert "[FAIL] DoD 9 弃权理由非空" in completed.stdout
    assert "cannot_identify_reason=None" in completed.stdout


def test_cannot_identify_with_reason_passes(tmp_path: Path) -> None:
    session = tmp_path / "valid-reason.jsonl"
    _write_session(
        session,
        _complete_events(verdict="cannot_identify", reason="confounded"),
    )

    completed = _run_verifier(session)

    assert completed.returncode == 0
    assert "[PASS] DoD 9 弃权理由非空" in completed.stdout
    assert "cannot_identify_reason='confounded'" in completed.stdout


def test_forced_archive_is_not_normal_research_completion(tmp_path: Path) -> None:
    session = tmp_path / "forced-archive.jsonl"
    _write_session(
        session,
        _complete_events(
            verdict="cannot_identify",
            reason="other",
            forced=True,
        ),
    )

    completed = _run_verifier(session)

    assert completed.returncode == 1
    assert "[FAIL] DoD 9 正常研究归档" in completed.stdout
    assert "检测到强制弃权归档" in completed.stdout
    assert "[PASS] DoD 9 弃权理由非空" in completed.stdout


def test_every_request_header_is_checked_with_seq_details(tmp_path: Path) -> None:
    events = _complete_events()
    first_header = next(
        event for event in events if event.get("type") == "request/header"
    )
    steady_header = json.loads(json.dumps(first_header, ensure_ascii=False))
    first_header["seq"] = 7
    first_header["data"]["header"]["tools"] = first_header["data"]["header"][
        "tools"
    ][:5]
    first_header["data"]["header"]["system"] = "启动中"
    steady_header["seq"] = 464
    events.insert(events.index(first_header) + 1, steady_header)
    session = tmp_path / "startup-window.jsonl"
    _write_session(session, events)

    completed = _run_verifier(session)

    assert completed.returncode == 1
    assert "[FAIL] DoD 8 工具面与规定清单完全一致" in completed.stdout
    assert "seq=7 实测 5 个" in completed.stdout
    assert "多出 []" in completed.stdout
    assert "缺少" in completed.stdout
    assert "缺少 <available_skills>：seq=7" in completed.stdout


def test_discovery_profile_allows_declared_web_tools(tmp_path: Path) -> None:
    events = _complete_events()
    header = next(
        event for event in events if event.get("type") == "request/header"
    )
    discovery_tools = {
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
    header["data"]["header"]["tools"] = [
        {"name": name} for name in sorted(discovery_tools)
    ]
    session = tmp_path / "discovery-session.jsonl"
    _write_session(session, events)

    completed = subprocess.run(
        [
            sys.executable,
            str(VERIFY_DOD),
            str(session),
            "--tool-profile",
            "discovery",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert completed.returncode == 0
    assert "[PASS] DoD 8 不含未申报工具" in completed.stdout
    assert "[PASS] DoD 8 工具面与规定清单完全一致" in completed.stdout


def test_research_profile_rejects_web_tools(tmp_path: Path) -> None:
    events = _complete_events()
    header = next(
        event for event in events if event.get("type") == "request/header"
    )
    header["data"]["header"]["tools"].append({"name": "web_search"})
    session = tmp_path / "research-with-web.jsonl"
    _write_session(session, events)

    completed = subprocess.run(
        [sys.executable, str(VERIFY_DOD), str(session), "--tool-profile", "research"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert completed.returncode == 1
    assert "[FAIL] DoD 8 不含未申报工具" in completed.stdout
    assert "web_search" in completed.stdout


def test_smoke_web_requires_explicit_api_key() -> None:
    if not DSH_SDK_SRC.is_dir():
        pytest.skip("需要 dsh 运行时的 python SDK（DSH_ROOT/python/sdk/src 不存在）")
    env = os.environ.copy()
    env.pop("DEEPSEEK_API_KEY", None)

    completed = subprocess.run(
        [
            sys.executable,
            str(SMOKE_WEB),
            "--config",
            "engine/configs/discovery.cordis.yml",
            "--query",
            "测试查询",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert completed.returncode == 2
    assert "未设置 DEEPSEEK_API_KEY" in completed.stderr
    assert "不降级为假结果" in completed.stderr

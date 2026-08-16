"""上游工具（bash 等）的调用必须进研究账本，且归档后不许再进。

背景：预注册锁装在公共域服务上，只管得住 `run_python` 要哪些列；`bash` 是上游
工具、以 root 运行、能读整台机器，是那道防线之外的一条明路。2026-08-14 实测一批
24 条运行里，预注册前有 62 次 bash 调用在满机器找数据文件，含字面的
`find / -name "panel.parquet"`。用户拍板：不封禁、不接管，**留痕并当作可裁决的事实**。

这条测试守两件事：
1. 记账动作真的落到账本上，且带上「当时有没有完成预注册」——这才是可裁决的部分；
2. 归档之后拒绝追加。ARCHIVE 是终态，能事后补写就等于账本可被改写。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from shijie.core.ledger import Ledger
from shijie.core.schemas import EventType, LedgerEntry
from shijie.service.methods import ServiceMethods
from shijie.service.research_methods import ResearchSession
from tests.test_actor_loop import MiniConnector


@pytest.fixture
def research_session(tmp_path: Path) -> ResearchSession:
    ledger = Ledger(tmp_path / "ledger.jsonl", {"run_id": "run_foreign"})
    ledger.append(
        LedgerEntry(
            seq=-1,
            ts="2026-08-14T12:00:00Z",
            run_id="run_foreign",
            task_id="task_foreign",
            actor="harness",
            event=EventType.RUN_START,
            payload={"status": "started"},
            payload_hash="placeholder",
            prev_hash="placeholder",
            entry_hash="placeholder",
        )
    )
    runtime = SimpleNamespace(
        env=SimpleNamespace(
            ledger=ledger,
            limits=SimpleNamespace(max_steps_per_task=10),
        ),
        data_api=SimpleNamespace(_ledger=ledger, _manifest=None),
        state=SimpleNamespace(prereg=None),
        forced_abstain=lambda: object(),
    )
    session = ResearchSession(
        workdir=tmp_path,
        run_dir=tmp_path,
        run_id="run_foreign",
        source="test",
        task_type="test",
        task=SimpleNamespace(
            task_id="task_foreign",
            budget=SimpleNamespace(max_steps=10),
        ),
        connector=MiniConnector(),
        generator=SimpleNamespace(),
        oracle_store=SimpleNamespace(),
        ledger=ledger,
        actor_ledger=SimpleNamespace(),
        data_api=runtime.data_api,
        runtime=runtime,
        initial_materials={},
    )
    session._archive_locked = lambda _claim: (
        session.__dict__.__setitem__(
            "_archive_summary", {"ok": True, "status": "archived"}
        )
        or dict(session._archive_summary)
    )
    return session


def test_record_foreign_tool_call_is_a_control_method_not_a_research_tool() -> None:
    """它不能出现在模型工具面上——工具面必须恰为上游 4 + 研究 12。"""

    assert "record_foreign_tool_call" in ServiceMethods.CONTROL_METHOD_NAMES
    assert "record_foreign_tool_call" not in ServiceMethods.METHOD_NAMES


def test_foreign_call_lands_in_ledger_with_prereg_state(research_session) -> None:
    before = len(list(research_session.ledger.tail(0)))
    result = research_session.record_foreign_tool_call(
        tool="bash",
        call_id="call_x",
        arguments={"command": 'find / -name "panel.parquet"'},
    )
    assert result["ok"] is True

    entries = list(research_session.ledger.tail(0))
    assert len(entries) == before + 1
    entry = entries[-1]
    assert entry.event is EventType.EXEC
    assert entry.payload["tool"] == "bash"
    assert entry.payload["origin"] == "foreign"
    assert entry.payload["status"] == "observed"
    assert entry.payload["arguments"]["command"].startswith("find /")
    # 预注册状态是这条记录的裁决价值所在：预注册之前的外部取数才是问题。
    assert entry.payload["prereg"] is False


def test_foreign_call_is_refused_after_archive(research_session) -> None:
    research_session.close()
    with pytest.raises(RuntimeError, match="归档后禁止追加账本事件"):
        research_session.record_foreign_tool_call(
            tool="bash",
            call_id="call_y",
            arguments={"command": "ls"},
        )


def test_autonomous_pre_idea_foreign_call_marks_boundary_breach(
    research_session,
) -> None:
    research_session.task.family_id = "autonomous_discovery_v1"

    research_session.record_foreign_tool_call(
        tool="bash",
        call_id="call_boundary",
        arguments={"command": "python inspect_panel.py"},
    )

    entry = list(research_session.ledger.tail(0))[-1]
    assert research_session.runtime.state.pre_result_boundary_breached is True
    assert entry.payload["pre_result_boundary_breached"] is True

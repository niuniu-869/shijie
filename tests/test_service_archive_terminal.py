from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import run_task as task_runner
from shijie.actor.model_client import ToolCall
from shijie.core.ledger import Ledger
from shijie.core.schemas import EventType, LedgerEntry
from shijie.service.__main__ import _close_research_session
from shijie.service.methods import ServiceMethods
from shijie.service.research_methods import ResearchSession
from shijie.service.rpc import RpcServer, TERMINATED
from tests.test_actor_loop import MiniConnector


def _entry(event: EventType, payload: dict) -> LedgerEntry:
    return LedgerEntry(
        seq=-1,
        ts="2026-08-13T12:00:00Z",
        run_id="run_terminal",
        task_id="task_terminal",
        actor="actor",
        event=event,
        payload=payload,
        payload_hash="placeholder",
        prev_hash="placeholder",
        entry_hash="placeholder",
    )


def test_close_waits_for_slow_call_then_run_end_is_terminal(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl", {"run_id": "run_terminal"})
    ledger.append(_entry(EventType.RUN_START, {"status": "started"}))
    started = threading.Event()
    release = threading.Event()

    class SlowRuntime:
        def __init__(self) -> None:
            self.env = SimpleNamespace(
                ledger=ledger,
                limits=SimpleNamespace(max_steps_per_task=10),
            )
            self.data_api = SimpleNamespace(_ledger=ledger)
            self.data_api._manifest = SimpleNamespace(marker="before")
            self.state = SimpleNamespace(marker="before")

        def dispatch(self, call: ToolCall):
            self.env.ledger.append(
                _entry(
                    EventType.EXEC,
                    {"tool": call.name, "status": "started"},
                )
            )
            started.set()
            assert release.wait(timeout=5)
            self.state.marker = "mutated"
            self.data_api._manifest.marker = "mutated"
            self.env.ledger.append(
                _entry(
                    EventType.EXEC,
                    {"tool": call.name, "status": "completed"},
                )
            )
            return SimpleNamespace(
                content={"ok": True},
                feedback=None,
                force_abstain=False,
                claim=None,
            )

    runtime = SlowRuntime()
    session = ResearchSession(
        workdir=tmp_path,
        run_dir=tmp_path,
        run_id="run_terminal",
        source="test",
        task_type="test",
        task=SimpleNamespace(
            task_id="task_terminal",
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
    ledger_proxy = session._session_ledger

    def archive_locked(_claim):
        task_runner._append_event(
            ledger,
            run_id="run_terminal",
            task_id="task_terminal",
            actor="harness",
            event=EventType.RUN_END,
            payload={"status": "complete"},
        )
        ledger_proxy.mark_closed()
        session._archive_summary = {"ok": True, "status": "archived"}
        return dict(session._archive_summary)

    session._archive_locked = archive_locked
    session.runtime.forced_abstain = lambda: object()
    methods = ServiceMethods(
        panel_connector=MiniConnector(),
        research_session=session,
    )

    server = RpcServer(methods, state_db=tmp_path / "rpc.sqlite3")
    slow_response: list[dict] = []

    def invoke_slow() -> None:
        slow_response.append(
            server._handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": "rq_slow_archive",
                    "method": "run_python",
                    "params": {
                        "request_id": "rq_slow_archive",
                        "arguments": {"code": "pass", "inputs": {}},
                    },
                }
            )
        )

    slow_thread = threading.Thread(target=invoke_slow)
    slow_thread.start()
    assert started.wait(timeout=5)

    close_response: list[dict] = []
    close_thread = threading.Thread(
        target=lambda: close_response.append(
            server._handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": "rq_close_archive",
                    "method": "close_session",
                    "params": {
                        "request_id": "rq_close_archive",
                        "arguments": {},
                    },
                }
            )
        )
    )
    close_thread.start()
    deadline = threading.Event()
    for _ in range(500):
        if session.archived:
            break
        deadline.wait(0.01)
    assert session.archived
    release.set()
    slow_thread.join(timeout=5)
    close_thread.join(timeout=5)

    assert not slow_thread.is_alive()
    assert not close_thread.is_alive()
    assert close_response[0]["result"]["result"] == {
        "ok": True,
        "status": "archived",
    }
    assert _close_research_session(methods) == {
        "ok": True,
        "status": "archived",
    }
    assert slow_response[0]["error"]["code"] == TERMINATED
    assert (
        slow_response[0]["error"]["data"]["details"]["reason"]
        == "SESSION_CLOSED_DURING_CALL"
    )

    entries = list(ledger.tail(0))
    assert entries[-1].event is EventType.RUN_END
    assert [entry.event for entry in entries] == [
        EventType.RUN_START,
        EventType.RUN_END,
    ]
    assert all(entry.payload.get("tool") != "run_python" for entry in entries)
    assert session.runtime.state.marker == "before"
    assert session.data_api._manifest.marker == "before"
    with pytest.raises(RuntimeError, match="RUN_END"):
        ledger_proxy.append(
            _entry(EventType.EXEC, {"tool": "late", "status": "completed"})
        )


@pytest.mark.parametrize(
    "run_id",
    [
        "run_20260813T110230943348Z_s42_4d326270",
        "run_20260813T110948036251Z_s42_4d326270",
    ],
)
def test_known_historical_service_ledgers_remain_parseable(run_id: str) -> None:
    run_dir = Path("runs") / run_id
    # 这是防回归用例：拿历史落盘账本验证解析器与链校验没被后来的改动写坏。
    # runs/ 是运行产物，不入版本控制，所以只有跑过这两条 run 的工作树才有；
    # 干净 clone 上没有历史账本可校验，跳过而不是红。
    if not (run_dir / "ledger.jsonl").is_file():
        pytest.skip(f"历史 run 未落盘（runs/ 不入库）：{run_id}")
    ledger = Ledger(
        run_dir / "ledger.jsonl",
        task_runner._load_yaml(run_dir / "run.yaml"),
    )

    entries = list(ledger.tail(0))

    assert entries
    assert ledger.verify_chain().ok

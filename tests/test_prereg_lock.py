from __future__ import annotations

import json

import shijie.actor.loop as actor_loop
from scripts.audit_prereg_peek import audit_ledger
from shijie.actor.loop import run_actor
from shijie.core.schemas import EventType, LedgerEntry
from shijie.sandbox.executor import SubprocessExecutor
from tests.test_actor_loop import (
    RecordingScriptedClient,
    _environment,
    _task,
)


X = "treated_post"
Y = "adopt_score_carbon_neutral"
CONTROL = "size"


def _inspect(columns: list[str]) -> dict[str, object]:
    return {
        "name": "run_python",
        "arguments": {
            "code": (
                "import json\n"
                "import pandas as pd\n"
                "panel = pd.read_parquet(inputs['panel.parquet'])\n"
                "print(json.dumps({'columns': list(panel.columns), "
                "'n_rows': len(panel)}, sort_keys=True))\n"
            ),
            "inputs": {"panel_columns": columns},
        },
    }


def test_prereg_lock_controls_real_run_python_panel(tmp_path, monkeypatch) -> None:
    task = _task(max_steps=6).model_copy(
        update={
            "params": {
                "x": X,
                "y": Y,
                "window": {"pre_years": 4, "post_years": 4},
            }
        }
    )
    env = _environment(tmp_path, task)
    env.ledger.append(
        LedgerEntry(
            seq=-1,
            ts=task.issued_at,
            run_id="run_actor",
            task_id=task.task_id,
            actor="harness",
            event=EventType.TASK_ISSUED,
            payload={"task": task.model_dump(mode="json")},
            payload_hash="placeholder",
            prev_hash="placeholder",
            entry_hash="placeholder",
        )
    )
    monkeypatch.setattr(
        actor_loop,
        "SubprocessExecutor",
        lambda: SubprocessExecutor(drop_privileges=False),
    )
    model = RecordingScriptedClient(
        {
            "main": [
                _inspect([X, Y]),
                _inspect([X]),
                _inspect([Y]),
                _inspect([CONTROL]),
                {
                    "name": "propose_claim",
                    "arguments": {
                        "hypothesis": "处理变量与结果变量存在关联",
                        "x": X,
                        "y": Y,
                        "expected_direction": "positive",
                        "planned_design": "panel_fe_ols",
                        "planned_diagnostics": [],
                    },
                },
                _inspect([X, Y]),
            ]
        }
    )

    run_actor(env, task, model, feedback_on=False)

    entries = list(env.ledger.tail(0))
    propose_seq = next(
        entry.seq for entry in entries if entry.event is EventType.PROPOSE
    )
    python_queries = [
        entry
        for entry in entries
        if entry.event is EventType.QUERY
        and entry.payload.get("method") == "fetch_python_panel"
    ]
    pre_queries = [entry for entry in python_queries if entry.seq < propose_seq]
    post_queries = [entry for entry in python_queries if entry.seq > propose_seq]
    rejected = [
        entry
        for entry in entries
        if entry.event is EventType.EXEC
        and entry.payload.get("tool") == "run_python"
        and entry.payload.get("status") == "rejected"
    ]
    completed = [
        entry
        for entry in entries
        if entry.event is EventType.EXEC
        and entry.payload.get("tool") == "run_python"
        and entry.payload.get("status") == "completed"
    ]

    assert len(rejected) == 1
    assert rejected[0].payload["reason"] == "prereg_joint_panel_forbidden"
    assert all(
        not {X, Y} <= set(entry.payload["columns"])
        for entry in pre_queries
    )
    assert len(pre_queries) == 3
    assert any(X in entry.payload["columns"] for entry in pre_queries)
    assert any(Y in entry.payload["columns"] for entry in pre_queries)
    assert any(CONTROL in entry.payload["columns"] for entry in pre_queries)
    assert len(post_queries) == 1
    assert {X, Y} <= set(post_queries[0].payload["columns"])

    returned_columns = [
        set(json.loads(entry.payload["result"]["stdout"])["columns"])
        for entry in completed
    ]
    assert len(returned_columns) == 4
    assert any(X in columns and Y not in columns for columns in returned_columns)
    assert any(Y in columns and X not in columns for columns in returned_columns)
    assert any(CONTROL in columns for columns in returned_columns)
    assert sum({X, Y} <= columns for columns in returned_columns) == 1

    transcript = json.dumps(
        model.message_snapshots,
        ensure_ascii=False,
        default=str,
    )
    assert "prereg_joint_panel_forbidden" in transcript
    assert "请先调用 propose_claim 完成预注册" in transcript

    audit = audit_ledger(tmp_path / "ledger.jsonl")
    assert audit.pre_propose_run_python == 4
    assert audit.joint_xy_slices == 0
    assert audit.unknown_xy_slices == 0


def test_prereg_lock_rejects_caller_panel_override(tmp_path, monkeypatch) -> None:
    task = _task(max_steps=1).model_copy(
        update={
            "params": {
                "x": X,
                "y": Y,
                "window": {"pre_years": 4, "post_years": 4},
            }
        }
    )
    env = _environment(tmp_path / "runtime", task)
    panel = tmp_path / "caller.parquet"
    env.connector.panel[[X, Y]].to_parquet(panel, index=False)
    monkeypatch.setattr(
        actor_loop,
        "SubprocessExecutor",
        lambda: SubprocessExecutor(drop_privileges=False),
    )
    model = RecordingScriptedClient(
        {
            "main": [
                {
                    "name": "run_python",
                    "arguments": {
                        "code": "raise AssertionError('must not execute')",
                        "inputs": {"panel.parquet": str(panel)},
                    },
                }
            ]
        }
    )

    run_actor(env, task, model, feedback_on=False)

    entries = list(env.ledger.tail(0))
    assert any(
        entry.payload.get("reason") == "prereg_joint_panel_forbidden"
        for entry in entries
    )
    assert not any(
        entry.payload.get("method") == "fetch_python_panel"
        for entry in entries
    )
    assert not any(
        entry.payload.get("tool") == "run_python"
        and entry.payload.get("status") == "completed"
        for entry in entries
    )


def test_prereg_lock_rejects_legacy_default_full_panel(tmp_path, monkeypatch) -> None:
    task = _task(max_steps=1).model_copy(
        update={
            "params": {
                "x": X,
                "y": Y,
                "window": {"pre_years": 4, "post_years": 4},
            }
        }
    )
    env = _environment(tmp_path, task)
    monkeypatch.setattr(
        actor_loop,
        "SubprocessExecutor",
        lambda: SubprocessExecutor(drop_privileges=False),
    )
    model = RecordingScriptedClient(
        {
            "main": [
                {
                    "name": "run_python",
                    "arguments": {
                        "code": "raise AssertionError('must not execute')",
                        "inputs": {},
                    },
                }
            ]
        }
    )

    run_actor(env, task, model, feedback_on=False)

    entries = list(env.ledger.tail(0))
    assert any(
        entry.payload.get("reason") == "prereg_joint_panel_forbidden"
        for entry in entries
    )
    assert not any(
        entry.payload.get("method") == "fetch_python_panel"
        for entry in entries
    )

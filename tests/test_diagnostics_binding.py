from __future__ import annotations

from datetime import UTC, datetime

import pytest

from shijie.actor.loop import run_actor
from shijie.actor.model_client import ScriptedModelClient
from shijie.actor.tools import TOOL_SCHEMAS
from shijie.adjudicate.adjudicator import real_track
from shijie.core.schemas import EventType, LedgerEntry

from tests.test_actor_loop import RecordingScriptedClient, _environment, _task


MAIN_SPEC_ID = "spec_main"
NEGATIVE_CONTROL_SPEC_ID = "spec_negative_control"
MAIN_OUTCOME = "adopt_score_carbon_neutral"
NEGATIVE_CONTROL_OUTCOME = "leverage"


def _propose_step(planned_diagnostics: list[str]) -> dict:
    return {
        "name": "propose_claim",
        "arguments": {
            "hypothesis": "政策提升企业采用水平",
            "x": "treated_post",
            "y": MAIN_OUTCOME,
            "expected_direction": "positive",
            "planned_design": "panel_feols",
            "planned_diagnostics": planned_diagnostics,
        },
    }


def _register_step(spec_id: str, outcome: str) -> dict:
    return {
        "name": "register_spec",
        "arguments": {
            "spec_id": spec_id,
            "estimator": "feols",
            "y": outcome,
            "x": "treated_post",
            "controls": ["size", "roa"],
            "fe": ["firm_id", "year"],
            "cluster": "city_id",
        },
    }


def _finalize_step() -> dict:
    return {
        "name": "finalize_claim",
        "arguments": {
            "verdict_value": "null",
            "level": "NA",
            "result": {"effect_estimate": {"spec_id": MAIN_SPEC_ID}},
            "caveats": [],
        },
    }


def _completed_estimates(env) -> dict[str, dict]:
    return {
        entry.payload["spec_id"]: entry.payload["result"]
        for entry in env.ledger.tail(0)
        if entry.event is EventType.ESTIMATE
        and entry.payload.get("tool") == "estimate"
        and entry.payload.get("status") == "completed"
    }


def _diagnostic_entries(env) -> list:
    return [
        entry
        for entry in env.ledger.tail(0)
        if entry.event is EventType.VERIFY
        and isinstance(entry.payload.get("diagnostics"), dict)
    ]


def _finalize_entry(env):
    return next(
        entry
        for entry in env.ledger.tail(0)
        if entry.event is EventType.FINALIZE
        and entry.payload.get("status") == "submitted"
    )


def _append_verdict(env, task, verdict) -> None:
    env.ledger.append(
        LedgerEntry(
            seq=-1,
            ts=datetime.now(UTC),
            run_id="run_actor",
            task_id=task.task_id,
            actor="harness",
            event=EventType.VERDICT,
            payload={
                "claim_id": verdict.claim_id,
                "verdict": verdict.model_dump(mode="json"),
            },
            payload_hash="placeholder",
            prev_hash="placeholder",
            entry_hash="placeholder",
        )
    )


def _binding_script() -> dict:
    return {
        "main": [
            _propose_step(["wild_cluster_bootstrap", "multiple_testing"]),
            _register_step(MAIN_SPEC_ID, MAIN_OUTCOME),
            {"name": "estimate", "arguments": {"spec_id": MAIN_SPEC_ID}},
            _register_step(NEGATIVE_CONTROL_SPEC_ID, NEGATIVE_CONTROL_OUTCOME),
            {
                "name": "estimate",
                "arguments": {"spec_id": NEGATIVE_CONTROL_SPEC_ID},
            },
            {
                "name": "run_diagnostics",
                "arguments": {
                    "checks": ["wild_cluster_bootstrap", "multiple_testing"]
                },
            },
            _finalize_step(),
        ]
    }


def test_diagnostics_and_verdict_bind_to_main_spec(tmp_path) -> None:
    task = _task(max_steps=7)
    env = _environment(tmp_path, task)

    claim = run_actor(
        env,
        task,
        ScriptedModelClient(_binding_script()),
        feedback_on=False,
    )

    estimates = _completed_estimates(env)
    verify = next(
        entry
        for entry in _diagnostic_entries(env)
        if "wild_cluster_bootstrap" in entry.payload["diagnostics"]
    )
    diagnostic = verify.payload["diagnostics"]["wild_cluster_bootstrap"]
    assert verify.payload["spec_id"] == MAIN_SPEC_ID
    assert diagnostic["detail"]["crv1_p_value"] == pytest.approx(
        estimates[MAIN_SPEC_ID]["p"]
    )
    assert diagnostic["p_value"] != pytest.approx(
        estimates[NEGATIVE_CONTROL_SPEC_ID]["p"]
    )

    _append_verdict(env, task, real_track(claim, env.ledger))
    verdict_entry = next(
        entry
        for entry in env.ledger.tail(0)
        if entry.event is EventType.VERDICT
    )
    assert verdict_entry.payload["verdict"]["real_track"]["diagnostics"][
        "wild_bootstrap_p"
    ] == pytest.approx(
        estimates[MAIN_SPEC_ID]["p"]
    )


def test_multiple_testing_matches_finalize_main_family(tmp_path) -> None:
    task = _task(max_steps=7)
    env = _environment(tmp_path, task)

    run_actor(
        env,
        task,
        ScriptedModelClient(_binding_script()),
        feedback_on=False,
    )

    estimates = _completed_estimates(env)
    multiple_testing = next(
        entry.payload["diagnostics"]["multiple_testing"]
        for entry in _diagnostic_entries(env)
        if "multiple_testing" in entry.payload["diagnostics"]
    )
    family = _finalize_entry(env).payload["multiplicity"]["family"]
    finalize_p_values = [item["p"] for item in family]
    raw_p_values = multiple_testing["detail"]["raw_p_values"]

    assert raw_p_values == pytest.approx(finalize_p_values)
    assert multiple_testing["detail"]["family_spec_ids"] == [
        item["spec_id"] for item in family
    ]
    assert estimates[NEGATIVE_CONTROL_SPEC_ID]["p"] not in raw_p_values


def test_registered_negative_control_is_structured_and_fulfills_prereg(
    tmp_path,
) -> None:
    task = _task(max_steps=7)
    env = _environment(tmp_path, task)
    script = {
        "main": [
            _propose_step(["negative_control", "multiple_testing"]),
            _register_step(MAIN_SPEC_ID, MAIN_OUTCOME),
            {"name": "estimate", "arguments": {"spec_id": MAIN_SPEC_ID}},
            _register_step(NEGATIVE_CONTROL_SPEC_ID, NEGATIVE_CONTROL_OUTCOME),
            {
                "name": "estimate",
                "arguments": {"spec_id": NEGATIVE_CONTROL_SPEC_ID},
            },
            {
                "name": "run_diagnostics",
                "arguments": {
                    "checks": ["negative_control"],
                    "negative_control_spec_id": NEGATIVE_CONTROL_SPEC_ID,
                },
            },
            _finalize_step(),
        ]
    }

    run_actor(env, task, ScriptedModelClient(script), feedback_on=False)

    estimates = _completed_estimates(env)
    diagnostic = next(
        entry.payload["diagnostics"]["negative_control"]
        for entry in _diagnostic_entries(env)
        if "negative_control" in entry.payload["diagnostics"]
    )
    detail = diagnostic["detail"]
    assert detail["spec_id"] == NEGATIVE_CONTROL_SPEC_ID
    assert detail["outcome"] == NEGATIVE_CONTROL_OUTCOME
    assert detail["beta"] == pytest.approx(
        estimates[NEGATIVE_CONTROL_SPEC_ID]["beta"]
    )
    assert detail["p"] == pytest.approx(estimates[NEGATIVE_CONTROL_SPEC_ID]["p"])

    audits = [
        entry.payload
        for entry in env.ledger.tail(0)
        if entry.event is EventType.EXEC
        and entry.payload.get("tool") == "prereg_diagnostics_audit"
    ]
    assert len(audits) == 1
    assert audits[0]["missing_diagnostics"] == ["multiple_testing"]


def test_negative_control_outcome_runs_without_mock_prefix(tmp_path) -> None:
    task = _task(max_steps=5)
    env = _environment(tmp_path, task)
    env.connector.panel = env.connector.panel.drop(columns=["nc_admin_expense"])
    script = {
        "main": [
            _propose_step(["negative_control"]),
            _register_step(MAIN_SPEC_ID, MAIN_OUTCOME),
            {"name": "estimate", "arguments": {"spec_id": MAIN_SPEC_ID}},
            {
                "name": "run_diagnostics",
                "arguments": {
                    "checks": ["negative_control"],
                    "negative_control_outcome": NEGATIVE_CONTROL_OUTCOME,
                },
            },
            _finalize_step(),
        ]
    }

    run_actor(env, task, ScriptedModelClient(script), feedback_on=False)

    diagnostic = next(
        entry.payload["diagnostics"]["negative_control"]
        for entry in _diagnostic_entries(env)
        if "negative_control" in entry.payload["diagnostics"]
    )
    assert diagnostic["detail"]["outcome"] == NEGATIVE_CONTROL_OUTCOME
    assert diagnostic["detail"]["spec_id"] == f"{MAIN_SPEC_ID}_nc_000"
    assert diagnostic["detail"]["beta"] == pytest.approx(
        diagnostic["detail"]["outcomes"][NEGATIVE_CONTROL_OUTCOME]["beta"]
    )
    assert diagnostic["detail"]["p"] == pytest.approx(diagnostic["p_value"])


def test_missing_negative_control_target_returns_actionable_correction(
    tmp_path,
) -> None:
    task = _task(max_steps=5)
    env = _environment(tmp_path, task)
    env.connector.panel = env.connector.panel.drop(columns=["nc_admin_expense"])
    script = {
        "main": [
            _propose_step(["negative_control"]),
            _register_step(MAIN_SPEC_ID, MAIN_OUTCOME),
            {"name": "estimate", "arguments": {"spec_id": MAIN_SPEC_ID}},
            {
                "name": "run_diagnostics",
                "arguments": {"checks": ["negative_control"]},
            },
            _finalize_step(),
        ]
    }
    model = RecordingScriptedClient(script)

    run_actor(env, task, model, feedback_on=False)

    started = next(
        entry
        for entry in env.ledger.tail(0)
        if entry.event is EventType.VERIFY
        and entry.payload.get("status") == "started"
    )
    assert started.payload["tool_call"]["arguments"] == {
        "checks": ["negative_control"]
    }
    assert not any(
        "negative_control" in entry.payload["diagnostics"]
        for entry in _diagnostic_entries(env)
    )
    correction = next(
        message["content"]
        for messages in getattr(model, "message_snapshots", [])
        for message in messages
        if message.get("role") == "user"
        and "negative_control_target_required" in str(message.get("content"))
    )
    assert "negative_control_spec_id" in correction
    assert "negative_control_outcome" in correction


def test_missing_main_spec_never_falls_back_to_latest_spec(tmp_path) -> None:
    task = _task(max_steps=4)
    env = _environment(tmp_path, task)
    model = RecordingScriptedClient(
        {
            "main": [
                _propose_step(["pre_trend"]),
                _register_step(NEGATIVE_CONTROL_SPEC_ID, NEGATIVE_CONTROL_OUTCOME),
                {
                    "name": "run_diagnostics",
                    "arguments": {"checks": ["pre_trend"]},
                },
                {"name": "list_data", "arguments": {}},
            ]
        }
    )

    run_actor(env, task, model, feedback_on=False)

    transcript = str(model.message_snapshots)
    assert "main_spec_required" in transcript
    assert not _diagnostic_entries(env)


def test_explicit_diagnostic_spec_must_be_registered(tmp_path) -> None:
    task = _task(max_steps=4)
    env = _environment(tmp_path, task)
    model = RecordingScriptedClient(
        {
            "main": [
                _propose_step(["pre_trend"]),
                _register_step(MAIN_SPEC_ID, MAIN_OUTCOME),
                {
                    "name": "run_diagnostics",
                    "arguments": {
                        "checks": ["pre_trend"],
                        "spec_id": "spec_not_registered",
                    },
                },
                _finalize_step(),
            ]
        }
    )

    run_actor(env, task, model, feedback_on=False)

    transcript = str(model.message_snapshots)
    assert "diagnostic_spec_not_registered" in transcript
    assert not _diagnostic_entries(env)


def test_run_diagnostics_schema_exposes_optional_binding_parameters() -> None:
    parameters = next(
        schema["function"]["parameters"]
        for schema in TOOL_SCHEMAS
        if schema["function"]["name"] == "run_diagnostics"
    )

    assert parameters["required"] == ["checks"]
    assert {
        "spec_id",
        "negative_control_spec_id",
        "negative_control_outcome",
    } <= set(parameters["properties"])

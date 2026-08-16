from __future__ import annotations

from types import SimpleNamespace

import pytest

from shijie.adjudicate.adjudicator import _preregistration_ok
from shijie.actor.loop import _ActorRuntime
from shijie.core.schemas import EventType, LedgerEntry
from shijie.service.methods import InvalidParamsError, ServiceMethods
from shijie.service.rpc import INVALID_PARAMS, RpcServer
from tests.test_actor_loop import MiniConnector, _environment, _task


class RuntimeSession:
    def __init__(self, runtime) -> None:
        self.runtime = runtime
        self.archived = False
        self.step_limit = 20

    def dispatch(self, call):
        return self.runtime.dispatch(call)

    def finish_outcome(self, outcome) -> None:
        assert outcome.claim is None
        assert outcome.force_abstain is False


def _methods(tmp_path) -> tuple[ServiceMethods, object]:
    task = _task(max_steps=20)
    env = _environment(tmp_path, task)
    runtime = _ActorRuntime(
        env,
        task,
        feedback_on=False,
        skills=[],
        skill_warnings=[],
    )
    methods = ServiceMethods(
        panel_connector=env.connector,
        research_session=RuntimeSession(runtime),
    )
    return methods, env.ledger


def _propose(methods: ServiceMethods, planned_diagnostics) -> dict:
    return methods.invoke(
        "propose_claim",
        {
            "hypothesis": "政策提升企业采用水平",
            "x": "treated_post",
            "y": "adopt_score_carbon_neutral",
            "expected_direction": "positive",
            "planned_design": "staggered_did",
            "planned_diagnostics": planned_diagnostics,
        },
    )


def test_planned_diagnostics_string_is_rejected_before_dispatch(tmp_path) -> None:
    methods, ledger = _methods(tmp_path)
    server = RpcServer(methods, state_db=tmp_path / "rpc.sqlite3")

    response = server._handle_request(
        {
            "jsonrpc": "2.0",
            "id": "rq_bad_diagnostics",
            "method": "propose_claim",
            "params": {
                "request_id": "rq_bad_diagnostics",
                "arguments": {
                    "hypothesis": "政策提升企业采用水平",
                    "x": "treated_post",
                    "y": "adopt_score_carbon_neutral",
                    "expected_direction": "positive",
                    "planned_design": "staggered_did",
                    "planned_diagnostics": "negative_control",
                },
            },
        }
    )

    assert response["error"]["code"] == INVALID_PARAMS
    details = response["error"]["data"]["details"]
    assert details == {
        "reason": "INVALID_PLANNED_DIAGNOSTICS",
        "field": "planned_diagnostics",
        "expected": "list[non-empty string]",
    }
    assert not any(
        entry.event in {EventType.PROPOSE, EventType.REGISTER}
        for entry in ledger.tail(0)
    )
    assert methods._steps_used == 0


def test_empty_string_list_item_is_rejected(tmp_path) -> None:
    methods, ledger = _methods(tmp_path)

    with pytest.raises(InvalidParamsError) as caught:
        _propose(methods, ["negative_control", "   "])

    assert caught.value.reason == "INVALID_PLANNED_DIAGNOSTICS"
    assert not any(
        entry.event in {EventType.PROPOSE, EventType.REGISTER}
        for entry in ledger.tail(0)
    )


def test_normal_diagnostic_list_is_preserved_in_ledger(tmp_path) -> None:
    methods, ledger = _methods(tmp_path)
    planned = [
        "negative_control",
        "wild_cluster_bootstrap",
        "multiple_testing",
    ]

    response = _propose(methods, planned)

    assert response["ok"] is True
    proposed = next(
        entry
        for entry in ledger.tail(0)
        if entry.event is EventType.PROPOSE
    )
    assert proposed.payload["claim"]["prereg"]["planned_diagnostics"] == planned


def test_normal_diagnostic_list_can_reach_true_prereg_verdict(tmp_path) -> None:
    task = _task(max_steps=20).model_copy(
        update={"family_id": "auto_enum_v1"}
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
    runtime = _ActorRuntime(
        env,
        task,
        feedback_on=False,
        skills=[],
        skill_warnings=[],
    )
    methods = ServiceMethods(
        panel_connector=env.connector,
        research_session=RuntimeSession(runtime),
    )
    planned = [
        "negative_control",
        "wild_cluster_bootstrap",
        "multiple_testing",
    ]

    _propose(methods, planned)
    prereg = runtime.state.prereg
    assert prereg is not None
    entries = list(env.ledger.tail(0))
    claim = SimpleNamespace(
        prereg=prereg,
        claim_id=runtime.state.claim_id,
        version=1,
        history=list(runtime.state.history),
        result=SimpleNamespace(verdict_value="null"),
    )

    assert _preregistration_ok(claim, entries) is True


@pytest.mark.parametrize(
    ("method", "field", "arguments"),
    [
        (
            "register_spec",
            "controls",
            {
                "estimator": "feols",
                "y": "adopt_score_carbon_neutral",
                "x": "treated_post",
                "controls": "size",
                "fe": ["firm_id", "year"],
                "cluster": "city_id",
            },
        ),
        (
            "run_diagnostics",
            "checks",
            {"checks": "negative_control"},
        ),
        (
            "query_panel",
            "variables",
            {
                "unit": "firm_year",
                "variables": "roa",
                "year_range": [2019, 2020],
                "filters": {},
            },
        ),
    ],
)
def test_other_string_list_fields_reject_scalar_strings(
    tmp_path, method: str, field: str, arguments: dict
) -> None:
    methods, _ledger = _methods(tmp_path)

    with pytest.raises(InvalidParamsError) as caught:
        methods.invoke(method, arguments)

    assert caught.value.reason == f"INVALID_{field.upper()}"


def test_nested_string_list_field_is_rejected_before_dispatch(tmp_path) -> None:
    methods, ledger = _methods(tmp_path)
    _propose(methods, ["pre_trend", "negative_control"])
    before = list(ledger.tail(0))[-1].seq

    with pytest.raises(InvalidParamsError) as caught:
        methods.invoke(
            "finalize_claim",
            {
                "claim_id": "c_305abda46c9d",
                "verdict_value": "conditional",
                "level": "NA",
                "result": {
                    "effect_estimate": None,
                    "conditional_on": "registered sample",
                },
                "caveats": [],
            },
        )

    assert caught.value.reason == "INVALID_RESULT_CONDITIONAL_ON"
    assert list(ledger.tail(0))[-1].seq == before

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json

from shijie.actor import loop as actor_loop
from shijie.actor.loop import _ActorRuntime
from shijie.compile.claim_compiler import ClaimCompiler, CompileError
from shijie.core.ledger import Ledger
from shijie.core.schemas import (
    Claim,
    ClaimDraft,
    DraftResult,
    EventType,
    FiveValue,
    LedgerEntry,
    Level,
    Spec,
)
from tests.test_actor_loop import RecordingScriptedClient, _environment, _task


RUN_META = {"run_id": "run_compile", "seed": 42}
TASK_ID = "task_compile_001"
CLAIM_ID = "claim_compile_001"
SPEC_ID = "spec_main_001"
STARTED_AT = datetime(2026, 8, 1, 9, 0, tzinfo=UTC)


def _entry(
    event: EventType,
    payload: dict[str, object],
    *,
    offset_seconds: int,
) -> LedgerEntry:
    return LedgerEntry(
        seq=-1,
        ts=STARTED_AT + timedelta(seconds=offset_seconds),
        run_id="run_compile",
        task_id=TASK_ID,
        actor="test_actor",
        event=event,
        payload=payload,
        payload_hash="placeholder",
        prev_hash="placeholder",
        entry_hash="placeholder",
    )


def _preregistration() -> dict[str, object]:
    return {
        "hypothesis": "政策提升采用水平",
        "x_concept": "policy",
        "y_concept": "adoption",
        "expected_direction": "positive",
        "planned_design": "staggered_did",
        "planned_main_spec": "firm+year FE, cluster city",
        "planned_diagnostics": ["pre_trend", "placebo"],
        "registered_at_seq": 0,
        "idea": None,
    }


def _spec() -> Spec:
    return Spec(
        spec_id=SPEC_ID,
        claim_id=CLAIM_ID,
        estimator="feols",
        y="adopt_score",
        x="treated_post",
        controls=["size", "roa"],
        fe=["firm_id", "year"],
        cluster="city_id",
        sample_filter="",
        window={"pre_years": 3, "post_years": 3},
        transform={"winsorize": 0.01},
        seed=20260801,
        registered_at_seq=2,
    )


def _estimate(spec_id: str | None = SPEC_ID) -> dict[str, object]:
    return {
        "beta": 0.08,
        "se": 0.02,
        "ci": [0.04, 0.12],
        "p": 0.001,
        "p_adjusted": 0.004,
        "n": 8214,
        "method": "feols_crv1",
        "spec_id": spec_id,
    }


def _draft(
    *,
    verdict_value: FiveValue = FiveValue.SIG_POS,
    level: Level = Level.L2,
    main_spec_id: str | None = SPEC_ID,
) -> ClaimDraft:
    return ClaimDraft(
        claim_id=CLAIM_ID,
        verdict_value=verdict_value,
        level=level,
        result={"effect_estimate": _estimate(main_spec_id)},
        caveats=[],
    )


def _ledger(
    tmp_path,
    *,
    include_pretrend: bool = True,
    include_speccurve: bool = True,
    prereg_mismatch: bool = False,
) -> Ledger:
    ledger = Ledger(tmp_path / "ledger.jsonl", RUN_META)
    proposed = _preregistration()
    registered = _preregistration()
    if prereg_mismatch:
        registered["expected_direction"] = "negative"

    events: list[tuple[EventType, dict[str, object]]] = [
        (
            EventType.PROPOSE,
            {"claim": {"claim_id": CLAIM_ID, "prereg": proposed}},
        ),
        (
            EventType.REGISTER,
            {
                "claim": {
                    "claim_id": CLAIM_ID,
                    "version": 1,
                    "prereg": registered,
                }
            },
        ),
        (EventType.SPEC, {"spec": _spec().model_dump(mode="json")}),
        (
            EventType.ESTIMATE,
            {"claim_id": CLAIM_ID, "spec_id": SPEC_ID, "result": _estimate()},
        ),
    ]
    if include_speccurve:
        events.append(
            (
                EventType.ESTIMATE,
                {
                    "claim_id": CLAIM_ID,
                    "tool": "run_speccurve",
                    "speccurve_ref": "sc_compile_001",
                    "result": {"same_sign_significant_share": 0.75},
                },
            )
        )
    if include_pretrend:
        events.append(
            (
                EventType.VERIFY,
                {
                    "claim_id": CLAIM_ID,
                    "diagnostic": {
                        "diagnostic_id": "d_pretrend_001",
                        "check_name": "pre_trend",
                        "passed": True,
                    },
                },
            )
        )

    for offset, (event, payload) in enumerate(events):
        ledger.append(_entry(event, payload, offset_seconds=offset))
    return ledger


def test_missing_conditional_on(tmp_path) -> None:
    draft = ClaimDraft.model_construct(
        claim_id=CLAIM_ID,
        verdict_value=FiveValue.CONDITIONAL,
        level=Level.L2,
        result=DraftResult(effect_estimate=None, conditional_on=[]),
        caveats=[],
    )

    result = ClaimCompiler().compile(draft, _ledger(tmp_path))

    assert isinstance(result, CompileError)
    assert result.reason == "incomplete_draft"


def test_main_spec_not_in_ledger(tmp_path) -> None:
    result = ClaimCompiler().compile(
        _draft(main_spec_id="spec_missing"),
        _ledger(tmp_path),
    )

    assert isinstance(result, CompileError)
    assert result.reason == "spec_path_mismatch"


def test_l2_without_pretrend(tmp_path) -> None:
    result = ClaimCompiler().compile(
        _draft(level=Level.L2),
        _ledger(tmp_path, include_pretrend=False),
    )

    assert isinstance(result, CompileError)
    assert result.reason == "level_ineligible"


def test_l1_without_speccurve(tmp_path) -> None:
    result = ClaimCompiler().compile(
        _draft(level=Level.L1),
        _ledger(tmp_path, include_speccurve=False),
    )

    assert isinstance(result, CompileError)
    assert result.reason == "level_ineligible"


def test_prereg_hash_mismatch(tmp_path) -> None:
    result = ClaimCompiler().compile(
        _draft(),
        _ledger(tmp_path, prereg_mismatch=True),
    )

    assert isinstance(result, CompileError)
    assert result.reason == "prereg_mismatch"


def test_main_spec_is_not_inferred_from_ledger_order(tmp_path) -> None:
    result = ClaimCompiler().compile(
        _draft(main_spec_id=None),
        _ledger(tmp_path),
    )

    assert isinstance(result, CompileError)
    assert result.reason == "spec_path_mismatch"


def test_happy_compile(tmp_path) -> None:
    result = ClaimCompiler().compile(_draft(), _ledger(tmp_path))

    assert isinstance(result, Claim)
    assert not isinstance(result, CompileError)
    assert result.claim_id == CLAIM_ID
    assert result.task_id == TASK_ID
    assert result.version == 1
    assert result.status == "finalized"
    assert result.prereg.model_dump(mode="json") == _preregistration()
    assert result.spec_path == [SPEC_ID]
    assert result.main_spec_id == SPEC_ID
    assert result.result.verdict_value is FiveValue.SIG_POS
    assert result.level_claimed is Level.L2
    assert result.diagnostics_ref == ["d_pretrend_001"]
    assert result.speccurve_ref == "sc_compile_001"
    assert len(result.history) == 1


def test_spec_path_mismatch_keeps_raw_ledger_detail_and_guides_actor(
    tmp_path,
    monkeypatch,
) -> None:
    estimated_spec_id = "spec_estimated_001"
    unestimated_spec_id = "spec_unestimated_002"
    original_claim_draft = _ActorRuntime._claim_draft

    def mismatched_claim_draft(self, arguments):
        draft = original_claim_draft(self, arguments)
        estimate = draft.result.effect_estimate
        assert estimate is not None
        result = draft.result.model_copy(
            update={
                "effect_estimate": estimate.model_copy(
                    update={"spec_id": unestimated_spec_id}
                )
            }
        )
        return draft.model_copy(update={"result": result})

    monkeypatch.setattr(_ActorRuntime, "_claim_draft", mismatched_claim_draft)
    task = _task(max_steps=6, max_revisions=1)
    env = _environment(tmp_path, task)
    model = RecordingScriptedClient(
        {
            "main": [
                {
                    "name": "propose_claim",
                    "arguments": {
                        "hypothesis": "政策提升企业采用水平",
                        "x": "treated_post",
                        "y": "adopt_score_carbon_neutral",
                        "expected_direction": "positive",
                        "planned_design": "staggered_did",
                    },
                },
                {
                    "name": "register_spec",
                    "arguments": {
                        "spec_id": estimated_spec_id,
                        "estimator": "feols",
                        "y": "adopt_score_carbon_neutral",
                        "x": "treated_post",
                        "controls": ["size", "roa"],
                        "fe": ["firm_id", "year"],
                        "cluster": "city_id",
                    },
                },
                {"name": "estimate", "arguments": {"spec_id": estimated_spec_id}},
                {
                    "name": "register_spec",
                    "arguments": {
                        "spec_id": unestimated_spec_id,
                        "estimator": "feols",
                        "y": "adopt_score_carbon_neutral",
                        "x": "treated_post",
                        "controls": ["size", "roa"],
                        "fe": ["firm_id", "year"],
                        "cluster": "city_id",
                    },
                },
                {
                    "name": "finalize_claim",
                    "arguments": {
                        "verdict_value": "null",
                        "level": "NA",
                        "caveats": [],
                    },
                },
            ],
            "on_feedback": [{"name": "list_data", "arguments": {}}],
        }
    )

    actor_loop.run_actor(env, task, model, feedback_on=True)

    compile_payload = next(
        entry.payload
        for entry in env.ledger.tail(0)
        if entry.event is EventType.COMPILE
        and entry.payload.get("status") == "needs_revision"
    )
    raw_error = compile_payload["compile_errors"][0]
    assert raw_error["reason"] == "spec_path_mismatch"
    assert raw_error["detail"] == {
        "main_spec_id": unestimated_spec_id,
        "spec_path": [estimated_spec_id, unestimated_spec_id],
        "estimated_spec_ids": [estimated_spec_id, estimated_spec_id],
    }

    feedback_message = next(
        message
        for message in model.message_snapshots[-1]
        if message.get("role") == "user"
        and str(message.get("content", "")).startswith("FEEDBACK\n")
    )
    feedback = json.loads(feedback_message["content"].removeprefix("FEEDBACK\n"))
    actor_detail = feedback["compile_errors"][0]["detail"]
    assert unestimated_spec_id in actor_detail
    assert actor_detail != "请根据编译器返回的制度要求修订"


def test_compile_feedback_keeps_sensitive_reason_and_detail_hidden() -> None:
    original_detail = "score=99, pass=true, fail=false"

    safe_error = _ActorRuntime._safe_compile_error(
        CompileError(reason="score_pass_fail", detail=original_detail)
    )

    assert safe_error["reason"] == "compiler_exception"
    assert original_detail not in safe_error["detail"]
    assert safe_error["detail"] == "请根据编译器返回的制度要求修订"

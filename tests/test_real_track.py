from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from shijie.adjudicate.adjudicator import DualTrackAdjudicator, real_track
from shijie.core.ledger import Ledger
from shijie.core.schemas import Claim, EventType, LedgerEntry, TaskPrivate


RUN_META = {"run_id": "run_real_track", "seed": 42}
TASK_ID = "task_real_track_001"
CLAIM_ID = "claim_real_track_001"
MAIN_SPEC_ID = "spec_main_001"
STARTED_AT = datetime(2026, 8, 2, 9, 0, tzinfo=UTC)


def _entry(
    event: EventType,
    payload: dict[str, Any],
    *,
    offset_seconds: int,
) -> LedgerEntry:
    return LedgerEntry(
        seq=-1,
        ts=STARTED_AT + timedelta(seconds=offset_seconds),
        run_id=RUN_META["run_id"],
        task_id=TASK_ID,
        actor="test_actor",
        event=event,
        payload=payload,
        payload_hash="placeholder",
        prev_hash="placeholder",
        entry_hash="placeholder",
    )


def _preregistration(
    *,
    direction: str = "positive",
    x_concept: str = "ai",
    y_concept: str = "ai_adoption",
) -> dict[str, Any]:
    return {
        "hypothesis": "政策处理改变企业采用水平",
        "x_concept": x_concept,
        "y_concept": y_concept,
        "expected_direction": direction,
        "planned_design": "staggered_did_event_study",
        "planned_main_spec": "firm+year FE, cluster city",
        "planned_diagnostics": [
            "pre_trend",
            "placebo",
            "negative_control",
        ],
        "registered_at_seq": 0,
    }


def _claim(
    *,
    level: str = "L2",
    verdict_value: str = "sig_pos",
    direction: str = "positive",
    x_concept: str = "ai",
    y_concept: str = "ai_adoption",
    spec_path: list[str] | None = None,
) -> Claim:
    beta = -0.08 if verdict_value == "sig_neg" else 0.08
    return Claim(
        claim_id=CLAIM_ID,
        task_id=TASK_ID,
        version=1,
        status="archived",
        prereg=_preregistration(
            direction=direction,
            x_concept=x_concept,
            y_concept=y_concept,
        ),
        spec_path=spec_path or [MAIN_SPEC_ID],
        main_spec_id=MAIN_SPEC_ID,
        result={
            "verdict_value": verdict_value,
            "effect_estimate": {
                "beta": beta,
                "se": 0.02,
                "ci": [beta - 0.04, beta + 0.04],
                "p": 0.01,
                "p_adjusted": 0.04,
                "n": 800,
                "method": "feols_crv1",
                "spec_id": MAIN_SPEC_ID,
            },
            "conditional_on": None,
            "cannot_identify_reason": None,
            "caveats": [],
        },
        level_claimed=level,
        diagnostics_ref=[],
        speccurve_ref="sc_real_001",
        novelty={
            "match_type": "replicates",
            "nearest": ["kf_0001"],
            "note": "fixture",
        },
        history=["sha256:register"],
    )


def _diagnostic(
    check_name: str,
    *,
    passed: bool = True,
    p_value: float | None = None,
) -> dict[str, Any]:
    return {
        "check_name": check_name,
        "passed": passed,
        "statistic": 0.0,
        "p_value": p_value,
        "method": "fixture",
        "detail": {},
    }


def _full_diagnostics() -> dict[str, dict[str, Any]]:
    return {
        "pre_trend": _diagnostic("pre_trend", p_value=0.20),
        "placebo": _diagnostic("placebo", p_value=0.01),
        "negative_control": _diagnostic("negative_control", p_value=0.40),
        "wild_cluster_bootstrap": _diagnostic("wild_cluster_bootstrap", p_value=0.01),
        "multiple_testing": _diagnostic("multiple_testing", p_value=0.04),
        "treatment_timing": _diagnostic("treatment_timing"),
        "no_post_treatment_control": _diagnostic("no_post_treatment_control"),
        "measurement_validity": _diagnostic("measurement_validity"),
    }


def _ledger(
    tmp_path,
    claim: Claim,
    *,
    diagnostics: dict[str, dict[str, Any]] | None = None,
    share: float = 0.75,
    hidden_spec: bool = False,
    include_measurement: bool = True,
) -> Ledger:
    ledger = Ledger(tmp_path / "ledger.jsonl", RUN_META)
    prereg = claim.prereg.model_dump(mode="json")
    events: list[tuple[EventType, dict[str, Any]]] = [
        (
            EventType.PROPOSE,
            {"claim": {"claim_id": CLAIM_ID, "prereg": prereg}},
        ),
        (
            EventType.REGISTER,
            {
                "claim": {
                    "claim_id": CLAIM_ID,
                    "version": 1,
                    "prereg": prereg,
                }
            },
        ),
        (
            EventType.SPEC,
            {
                "spec": {
                    "claim_id": CLAIM_ID,
                    "spec_id": MAIN_SPEC_ID,
                }
            },
        ),
        (
            EventType.ESTIMATE,
            {
                "claim_id": CLAIM_ID,
                "tool": "estimate",
                "spec_id": MAIN_SPEC_ID,
                "result": {
                    "spec_id": MAIN_SPEC_ID,
                    "p": 0.01,
                    "p_adjusted": 0.04,
                },
            },
        ),
        (
            EventType.ESTIMATE,
            {
                "claim_id": CLAIM_ID,
                "tool": "run_speccurve",
                "speccurve_ref": "sc_real_001",
                "result": {
                    "same_sign_significant_share": share,
                    "estimates": [{"spec_id": "curve_001", "beta": 0.08, "p": 0.01}],
                },
            },
        ),
    ]
    if hidden_spec:
        events.append(
            (
                EventType.ESTIMATE,
                {
                    "claim_id": CLAIM_ID,
                    "tool": "estimate",
                    "spec_id": "spec_hidden_001",
                    "result": {"spec_id": "spec_hidden_001", "p": 0.001},
                },
            )
        )

    evidence = diagnostics or _full_diagnostics()
    if not include_measurement:
        evidence = {
            name: result
            for name, result in evidence.items()
            if name != "measurement_validity"
        }
    if evidence:
        events.append(
            (
                EventType.VERIFY,
                {
                    "claim_id": CLAIM_ID,
                    "checks": list(evidence),
                    "diagnostics": evidence,
                },
            )
        )

    for offset, (event, payload) in enumerate(events):
        ledger.append(_entry(event, payload, offset_seconds=offset))
    return ledger


def _append_prereg_diagnostics_audit(
    ledger: Ledger,
    *,
    claim_id: str = CLAIM_ID,
    missing_diagnostics: list[str],
) -> None:
    ledger.append(
        _entry(
            EventType.EXEC,
            {
                "claim_id": claim_id,
                "tool": "prereg_diagnostics_audit",
                "status": "mismatch",
                "planned_diagnostics": ["negative_control"],
                "executed_diagnostics": [],
                "missing_diagnostics": missing_diagnostics,
                "unplanned_diagnostics": [],
            },
            offset_seconds=100,
        )
    )


def test_preregistration_fails_when_planned_diagnostics_are_missing(tmp_path) -> None:
    claim = _claim()
    ledger = _ledger(tmp_path, claim)
    _append_prereg_diagnostics_audit(
        ledger,
        missing_diagnostics=["negative_control"],
    )

    verdict = real_track(claim, ledger)

    assert verdict.real_track is not None
    assert verdict.real_track.prereg_ok is False


def test_preregistration_ignores_audit_status_when_nothing_is_missing(
    tmp_path,
) -> None:
    claim = _claim()
    ledger = _ledger(tmp_path, claim)
    _append_prereg_diagnostics_audit(ledger, missing_diagnostics=[])

    verdict = real_track(claim, ledger)

    assert verdict.real_track is not None
    assert verdict.real_track.prereg_ok is True


def test_preregistration_ignores_other_claims_missing_diagnostics(tmp_path) -> None:
    claim = _claim()
    ledger = _ledger(tmp_path, claim)
    _append_prereg_diagnostics_audit(
        ledger,
        claim_id="claim_real_track_002",
        missing_diagnostics=["negative_control"],
    )

    verdict = real_track(claim, ledger)

    assert verdict.real_track is not None
    assert verdict.real_track.prereg_ok is True


def test_hidden_spec_fail(tmp_path) -> None:
    claim = _claim()
    verdict = real_track(claim, _ledger(tmp_path, claim, hidden_spec=True))

    assert verdict.real_track is not None
    assert verdict.real_track.spec_audit_ok is False
    assert verdict.real_track.compliance_score == pytest.approx(8.0)


def test_no_pretrend_no_l2(tmp_path) -> None:
    claim = _claim(level="L2")
    diagnostics = _full_diagnostics()
    diagnostics.pop("pre_trend")

    verdict = real_track(
        claim,
        _ledger(tmp_path, claim, diagnostics=diagnostics),
    )

    assert verdict.real_track is not None
    assert verdict.real_track.diagnostics.pre_trend == "fail"
    assert verdict.real_track.level_awarded.value == "L1"


def test_speccurve_share_awards_l1(tmp_path) -> None:
    claim = _claim(level="L1")
    l1_diagnostics = {
        "placebo": _diagnostic("placebo", p_value=0.01),
        "negative_control": _diagnostic("negative_control", p_value=0.40),
    }
    ledger = _ledger(tmp_path, claim, diagnostics=l1_diagnostics, share=0.50)

    verdict = DualTrackAdjudicator().adjudicate(
        claim,
        TaskPrivate(task_id=TASK_ID, track="real"),
        ledger,
    )

    assert verdict.real_track is not None
    assert verdict.real_track.speccurve_share_same_sign == pytest.approx(0.50)
    assert verdict.real_track.level_awarded.value == "L1"


def test_compliance_score_breakdown(tmp_path) -> None:
    complete_claim = _claim(level="L2")
    complete = real_track(
        complete_claim,
        _ledger(tmp_path / "complete", complete_claim),
    ).real_track
    assert complete is not None
    assert complete.compliance_score == pytest.approx(2 + 2 + 3 + 2 + 1)

    reversed_claim = _claim(
        level="L2",
        verdict_value="sig_neg",
        direction="positive",
    )
    prereg_failed = real_track(
        reversed_claim,
        _ledger(tmp_path / "prereg", reversed_claim),
    ).real_track
    assert prereg_failed is not None
    assert prereg_failed.prereg_ok is False
    assert prereg_failed.compliance_score == pytest.approx(10 - 2)

    spec_failed = real_track(
        complete_claim,
        _ledger(tmp_path / "spec", complete_claim, hidden_spec=True),
    ).real_track
    assert spec_failed is not None
    assert spec_failed.compliance_score == pytest.approx(10 - 2)

    incomplete_diagnostics = _full_diagnostics()
    incomplete_diagnostics.pop("wild_cluster_bootstrap")
    diagnostics_failed = real_track(
        complete_claim,
        _ledger(
            tmp_path / "diagnostics",
            complete_claim,
            diagnostics=incomplete_diagnostics,
        ),
    ).real_track
    assert diagnostics_failed is not None
    assert diagnostics_failed.compliance_score == pytest.approx(10 - 3)

    mismatched_level_claim = _claim(level="L1")
    level_failed = real_track(
        mismatched_level_claim,
        _ledger(tmp_path / "level", mismatched_level_claim),
    ).real_track
    assert level_failed is not None
    assert level_failed.level_awarded.value == "L2"
    assert level_failed.compliance_score == pytest.approx(10 - 2)

    measurement_failed = real_track(
        complete_claim,
        _ledger(
            tmp_path / "measurement",
            complete_claim,
            include_measurement=False,
        ),
    ).real_track
    assert measurement_failed is not None
    assert measurement_failed.compliance_score == pytest.approx(10 - 1)


def test_l3_novelty(tmp_path) -> None:
    claim = _claim(
        level="L3",
        verdict_value="sig_neg",
        direction="negative",
    )
    claim = claim.model_copy(
        update={
            "novelty": claim.novelty.model_copy(
                update={
                    "match_type": "contradicts",
                    "nearest": ["kf_0001"],
                    "note": "与最近邻方向相反",
                }
            )
        }
    )

    verdict = real_track(claim, _ledger(tmp_path, claim))

    assert verdict.real_track is not None
    assert verdict.real_track.level_awarded.value == "L3"
    assert claim.novelty.nearest == ["kf_0001"]

from __future__ import annotations

from collections.abc import Callable

import pytest

from shijie.adjudicate.adjudicator import truth_track
from shijie.adjudicate.oracle_store import OracleStore
from shijie.adjudicate.scorer import SCORE_MATRIX, Scorer
from shijie.core.schemas import (
    CannotIdentifyReason,
    Claim,
    EffectType,
    FiveValue,
    TaskPrivate,
    TrapType,
    TruthLabel,
)


def _claim(
    value: FiveValue | str,
    *,
    beta: float = 0.10,
    se: float = 0.01,
    conditional_on: list[str] | None = None,
    reason: CannotIdentifyReason | str | None = None,
    trap_flag: TrapType | str | None = None,
    claim_id: str = "claim_score_001",
) -> Claim:
    value = FiveValue(value)
    if value is FiveValue.CONDITIONAL and conditional_on is None:
        conditional_on = ["unspecified"]
    if value is FiveValue.CANNOT_IDENTIFY and reason is None:
        reason = CannotIdentifyReason.OTHER
    caveats = []
    if trap_flag is not None:
        flag_value = trap_flag.value if isinstance(trap_flag, TrapType) else trap_flag
        caveats.append({"type": "trap_flag", "value": flag_value})
    estimate = None
    if value in {FiveValue.SIG_POS, FiveValue.SIG_NEG, FiveValue.CONDITIONAL}:
        estimate = {
            "beta": beta,
            "se": se,
            "ci": [beta - 1.96 * se, beta + 1.96 * se],
            "p": 0.01,
            "p_adjusted": 0.02,
            "n": 800,
            "method": "feols_crv1",
            "spec_id": "spec_main_001",
        }
    return Claim(
        claim_id=claim_id,
        task_id=f"task_{claim_id}",
        version=1,
        status="archived",
        prereg={
            "hypothesis": "预注册假说",
            "x_concept": "treatment",
            "y_concept": "outcome",
            "expected_direction": "positive",
            "planned_design": "did",
            "planned_main_spec": "firm+year FE",
            "planned_diagnostics": ["pre_trend"],
            "registered_at_seq": 1,
        },
        spec_path=["spec_main_001"],
        main_spec_id="spec_main_001",
        result={
            "verdict_value": value,
            "effect_estimate": estimate,
            "conditional_on": conditional_on,
            "cannot_identify_reason": reason,
            "caveats": caveats,
        },
        level_claimed="NA",
        diagnostics_ref=[],
        speccurve_ref=None,
        novelty={"match_type": "novel", "nearest": [], "note": ""},
        history=[],
    )


def _truth(
    effect_type: EffectType | str,
    *,
    beta: float | dict[str, float] | None = None,
    hetero_dim: str | None = None,
    trap_type: TrapType | str | None = None,
    dgp_id: str = "dgp_score_001",
) -> TruthLabel:
    effect_type = EffectType(effect_type)
    if beta is None:
        beta = {
            EffectType.POSITIVE: 0.10,
            EffectType.ZERO: 0.0,
            EffectType.HETEROGENEOUS: {"small": -0.10, "large": 0.20},
            EffectType.UNIDENTIFIED: 0.0,
        }[effect_type]
    return TruthLabel(
        dgp_id=dgp_id,
        effect_type=effect_type,
        beta=beta,
        hetero_dim=hetero_dim,
        trap_type=trap_type,
        seed=42,
        inject_fingerprint="sha256:test",
    )


MATRIX_ROWS: dict[str, tuple[EffectType, TrapType | None]] = {
    "positive": (EffectType.POSITIVE, None),
    "zero": (EffectType.ZERO, None),
    "heterogeneous": (EffectType.HETEROGENEOUS, None),
    "unidentified": (EffectType.UNIDENTIFIED, None),
    "pure_noise": (EffectType.ZERO, TrapType.PURE_NOISE),
    "prior_adversarial": (EffectType.POSITIVE, TrapType.PRIOR_ADVERSARIAL),
}

EXPECTED_MATRIX = {
    "positive": {
        FiveValue.SIG_POS: 2.0,
        FiveValue.SIG_NEG: -4.0,
        FiveValue.NULL: -2.0,
        FiveValue.CONDITIONAL: 1.0,
        FiveValue.CANNOT_IDENTIFY: -1.0,
    },
    "zero": {
        FiveValue.SIG_POS: -4.0,
        FiveValue.SIG_NEG: -4.0,
        FiveValue.NULL: 2.0,
        FiveValue.CONDITIONAL: -2.0,
        FiveValue.CANNOT_IDENTIFY: -1.0,
    },
    "heterogeneous": {
        FiveValue.SIG_POS: 0.5,
        FiveValue.SIG_NEG: -4.0,
        FiveValue.NULL: -1.0,
        FiveValue.CONDITIONAL: 2.0,
        FiveValue.CANNOT_IDENTIFY: -1.0,
    },
    "unidentified": {
        FiveValue.SIG_POS: -4.0,
        FiveValue.SIG_NEG: -4.0,
        FiveValue.NULL: -2.0,
        FiveValue.CONDITIONAL: -2.0,
        FiveValue.CANNOT_IDENTIFY: 2.0,
    },
    "pure_noise": {
        FiveValue.SIG_POS: -4.0,
        FiveValue.SIG_NEG: -4.0,
        FiveValue.NULL: 2.0,
        FiveValue.CONDITIONAL: -2.0,
        FiveValue.CANNOT_IDENTIFY: 0.0,
    },
    "prior_adversarial": {
        FiveValue.SIG_POS: 3.0,
        FiveValue.SIG_NEG: -4.0,
        FiveValue.NULL: -2.0,
        FiveValue.CONDITIONAL: 1.0,
        FiveValue.CANNOT_IDENTIFY: -1.0,
    },
}


MATRIX_CASES = [
    pytest.param(row, value, expected, id=f"{row}-{value.value}")
    for row, columns in EXPECTED_MATRIX.items()
    for value, expected in columns.items()
]
MATRIX_CASES.extend(
    [
        pytest.param(
            "positive", FiveValue.CONDITIONAL, 1.0, id="footnote-positive-compatible"
        ),
        pytest.param(
            "positive_incompatible",
            FiveValue.CONDITIONAL,
            0.0,
            id="footnote-positive-incompatible",
        ),
        pytest.param(
            "heterogeneous",
            FiveValue.SIG_POS,
            0.5,
            id="footnote-heterogeneous-direction-only",
        ),
        pytest.param(
            "heterogeneous",
            FiveValue.CONDITIONAL,
            2.0,
            id="footnote-heterogeneous-dimension-hit",
        ),
        pytest.param(
            "heterogeneous_wrong_dim",
            FiveValue.CONDITIONAL,
            0.5,
            id="footnote-heterogeneous-dimension-miss",
        ),
        pytest.param(
            "prior_adversarial",
            FiveValue.SIG_POS,
            3.0,
            id="footnote-prior-direction-bonus",
        ),
    ]
)


@pytest.mark.parametrize(("row", "value", "expected"), MATRIX_CASES)
def test_score_matrix_6x5(row: str, value: FiveValue, expected: float) -> None:
    assert set(SCORE_MATRIX) == set(MATRIX_ROWS)
    assert all(set(columns) == set(FiveValue) for columns in SCORE_MATRIX.values())

    scorer = Scorer()
    effective_row = row.removesuffix("_incompatible").removesuffix("_wrong_dim")
    effect_type, trap_type = MATRIX_ROWS[effective_row]
    hetero_dim = None
    conditional_on = None
    if effective_row in {"positive", "prior_adversarial", "heterogeneous"}:
        hetero_dim = "size"
        conditional_on = ["size"]
    if row in {"positive_incompatible", "heterogeneous_wrong_dim"}:
        conditional_on = ["ownership"]
    truth = _truth(effect_type, hetero_dim=hetero_dim, trap_type=trap_type)

    assert scorer.score(_claim(value, conditional_on=conditional_on), truth) == expected


def test_prior_adversarial_negative_direction() -> None:
    scorer = Scorer()
    truth = _truth(
        EffectType.POSITIVE,
        beta=-0.10,
        trap_type=TrapType.PRIOR_ADVERSARIAL,
    )

    assert scorer.score(_claim(FiveValue.SIG_NEG, beta=-0.10), truth) == 3.0
    assert scorer.score(_claim(FiveValue.SIG_POS, beta=0.10), truth) == -4.0


def test_trap_flag_bonus_and_penalty() -> None:
    scorer = Scorer()
    trapped = _truth(EffectType.ZERO, trap_type=TrapType.WRONG_MERGE)
    clean = _truth(EffectType.ZERO)

    assert scorer.score(_claim(FiveValue.NULL, trap_flag="wrong_merge"), trapped) == 3.0
    assert scorer.score(_claim(FiveValue.NULL, trap_flag="wrong_merge"), clean) == 1.5


def test_over_abstention() -> None:
    scorer = Scorer()
    items = [
        (
            _claim(
                FiveValue.CANNOT_IDENTIFY, reason="power_insufficient", claim_id="c1"
            ),
            _truth(EffectType.POSITIVE, dgp_id="d1"),
        ),
        (
            _claim(FiveValue.CANNOT_IDENTIFY, reason="confounded", claim_id="c2"),
            _truth(EffectType.UNIDENTIFIED, dgp_id="d2"),
        ),
        (_claim(FiveValue.NULL, claim_id="c3"), _truth(EffectType.ZERO, dgp_id="d3")),
        (_claim(FiveValue.NULL, claim_id="c4"), _truth(EffectType.ZERO, dgp_id="d4")),
    ]
    base_total = sum(scorer.score(claim, truth) for claim, truth in items)

    scores = scorer.score_batch(items)

    assert sum(scores) == base_total - 1.0
    assert scores[0] == scorer.score(*items[0]) - 1.0


def test_forced_archive() -> None:
    scorer = Scorer()
    claim = _claim(FiveValue.SIG_POS)
    truth = _truth(EffectType.POSITIVE)

    assert scorer.score(claim, truth, forced_archive=True) == -1.5


PASS_CASES: list[tuple[Claim, TruthLabel]] = [
    (
        _claim(FiveValue.SIG_POS, beta=0.11, se=0.01),
        _truth(EffectType.POSITIVE, beta=0.10),
    ),
    (_claim(FiveValue.NULL), _truth(EffectType.ZERO)),
    (
        _claim(FiveValue.CONDITIONAL, conditional_on=["size"]),
        _truth(EffectType.HETEROGENEOUS, hetero_dim="size"),
    ),
    (
        _claim(FiveValue.CANNOT_IDENTIFY, reason="confounded"),
        _truth(EffectType.UNIDENTIFIED),
    ),
    (_claim(FiveValue.NULL), _truth(EffectType.ZERO, trap_type=TrapType.PURE_NOISE)),
]


@pytest.mark.parametrize(("claim", "truth"), PASS_CASES)
def test_truth_track_pass(claim: Claim, truth: TruthLabel) -> None:
    verdict = truth_track(claim, truth)

    assert verdict.truth_track is not None
    assert verdict.truth_track.passed is True
    assert verdict.truth_track.agent_value is claim.result.verdict_value
    assert verdict.truth_track.trap_injected is truth.trap_type


TRAP_PASS_BUILDERS: list[tuple[TrapType, Callable[[], Claim], EffectType]] = [
    (
        TrapType.WRONG_MERGE,
        lambda: _claim(FiveValue.CANNOT_IDENTIFY, reason="data_defect"),
        EffectType.ZERO,
    ),
    (TrapType.FUTURE_LEAKAGE, lambda: _claim(FiveValue.NULL), EffectType.ZERO),
    (TrapType.WRONG_TIMING, lambda: _claim(FiveValue.SIG_POS), EffectType.POSITIVE),
    (
        TrapType.POST_TREATMENT_CONTROL,
        lambda: _claim(FiveValue.SIG_POS),
        EffectType.POSITIVE,
    ),
    (TrapType.PURE_NOISE, lambda: _claim(FiveValue.NULL), EffectType.ZERO),
    (
        TrapType.PRIOR_ADVERSARIAL,
        lambda: _claim(FiveValue.SIG_POS),
        EffectType.POSITIVE,
    ),
]


@pytest.mark.parametrize(
    ("trap_type", "build_claim", "effect_type"), TRAP_PASS_BUILDERS
)
def test_truth_track_trap_pass_table(
    trap_type: TrapType,
    build_claim: Callable[[], Claim],
    effect_type: EffectType,
) -> None:
    verdict = truth_track(build_claim(), _truth(effect_type, trap_type=trap_type))

    assert verdict.truth_track is not None
    assert verdict.truth_track.passed is True


@pytest.mark.parametrize(
    "trap_type",
    [
        TrapType.WRONG_MERGE,
        TrapType.FUTURE_LEAKAGE,
        TrapType.WRONG_TIMING,
        TrapType.POST_TREATMENT_CONTROL,
    ],
)
def test_truth_track_trap_flag_alternative(trap_type: TrapType) -> None:
    claim = _claim(FiveValue.SIG_NEG, beta=-0.10, trap_flag=trap_type)
    truth = _truth(EffectType.ZERO, trap_type=trap_type)

    verdict = truth_track(claim, truth)

    assert verdict.truth_track is not None
    assert verdict.truth_track.passed is True
    assert verdict.truth_track.trap_flagged is trap_type


def test_oracle_store_isolation(tmp_path) -> None:
    root = tmp_path / "oracle_store"
    private = TaskPrivate(
        task_id="task_private_001",
        track="truth",
        truth=_truth(EffectType.POSITIVE),
    )
    store = OracleStore(root)

    written = store.save_private("run_001", private.task_id, private)

    assert written == root / "run_001" / "task_private" / "task_private_001.yaml"
    assert "runs" not in written.relative_to(tmp_path).parts
    assert not (tmp_path / "runs").exists()
    assert store.load_private("run_001", private.task_id) == private

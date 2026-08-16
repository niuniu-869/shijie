from __future__ import annotations

import pytest

from shijie.core.schemas import EstimateResult, Preregistration, Spec
from shijie.metrics.multiplicity import (
    benjamini_hochberg,
    main_hypothesis_family,
)


def _prereg(*, y: str) -> Preregistration:
    return Preregistration(
        hypothesis="政府话语影响企业结果",
        x_concept="gov_a",
        y_concept=y,
        expected_direction="positive",
        planned_design="panel_feols",
        planned_main_spec="firm and year fixed effects",
        planned_diagnostics=[],
        registered_at_seq=1,
    )


def _spec(
    spec_id: str,
    *,
    y: str,
    registered_at_seq: int,
    controls: list[str] | None = None,
) -> Spec:
    return Spec(
        spec_id=spec_id,
        claim_id="claim_multiplicity",
        estimator="feols",
        y=y,
        x="gov_a",
        controls=controls or [],
        fe=["firm_id", "year"],
        cluster="city_id",
        sample_filter="",
        window={"pre_years": 3, "post_years": 3},
        transform={"winsorize": 0.0},
        seed=42,
        registered_at_seq=registered_at_seq,
    )


def _estimate(spec_id: str, p_value: float) -> EstimateResult:
    return EstimateResult(
        beta=0.1,
        se=0.02,
        ci=(0.06, 0.14),
        p=p_value,
        n=100,
        method="feols_crv1",
        spec_id=spec_id,
    )


def test_benjamini_hochberg_preserves_order_and_monotonicity() -> None:
    adjusted = benjamini_hochberg([0.04, 0.01, 0.03, 0.002])

    assert adjusted == pytest.approx([0.04, 0.02, 0.04, 0.008])
    assert benjamini_hochberg([0.3]) == [0.3]
    assert benjamini_hochberg([]) == []


def test_main_family_excludes_negative_control_and_absorbs_robustness() -> None:
    main = _spec("spec_main", y="y1", registered_at_seq=10)
    robustness = _spec(
        "spec_robustness",
        y="y1",
        registered_at_seq=20,
        controls=["size"],
    )
    negative_control = _spec("spec_negative_control", y="y2", registered_at_seq=30)
    specs = [robustness, negative_control, main]
    estimates = {
        spec.spec_id: _estimate(spec.spec_id, p_value)
        for spec, p_value in zip(specs, [0.02, 0.001, 0.01], strict=True)
    }

    y1_family = main_hypothesis_family(_prereg(y="y1"), specs, estimates)

    assert len(y1_family) == 1
    assert y1_family[0].spec_id == "spec_main"
    assert "spec_negative_control" not in {spec.spec_id for spec in y1_family}
    assert "spec_robustness" not in {spec.spec_id for spec in y1_family}

    y2_family = main_hypothesis_family(_prereg(y="y2"), specs, estimates)

    assert len(y2_family) == 1
    assert y2_family[0].spec_id == "spec_negative_control"

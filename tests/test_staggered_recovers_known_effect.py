from __future__ import annotations

import numpy as np
import pandas as pd

from shijie.core.schemas import Spec
from shijie.metrics.estimate import estimate
from shijie.metrics.staggered import estimate_callaway_santanna


# 0.05 是处理效应 0.5 的 10%，在固定的 0.02 噪声和 75 个聚类下，
# 既能容纳有限样本波动，又远小于异质设计里预先设定的 TWFE 偏差下限 0.12。
RECOVERY_TOLERANCE = 0.05
TWFE_BIAS_FLOOR = 0.12
TEST_BOOTSTRAP_REPS = 39


def _make_panel(
    early_effect: float,
    late_effect: float,
    *,
    noise_sd: float = 0.02,
) -> pd.DataFrame:
    years = np.arange(2010, 2021)
    cohort_by_firm = np.repeat([2014, 2017, 0], [50, 20, 5])
    firm_id = np.repeat(np.arange(len(cohort_by_firm)), len(years))
    year = np.tile(years, len(cohort_by_firm))
    cohort = np.repeat(cohort_by_firm, len(years))
    treated = (cohort > 0) & (year >= cohort)
    treatment_effect = np.where(
        cohort == 2014,
        early_effect,
        np.where(cohort == 2017, late_effect, 0.0),
    )
    rng = np.random.default_rng(20260810)
    noise = rng.normal(0.0, noise_sd, len(firm_id)) if noise_sd else 0.0
    outcome = (
        0.03 * (firm_id % 7)
        + 0.02 * (year - years.min()) ** 2
        + treated * treatment_effect
        + noise
    )
    return pd.DataFrame(
        {
            "firm_id": firm_id,
            "year": year,
            "cohort": cohort,
            "treated": treated.astype(float),
            "outcome": outcome,
            "cluster_id": firm_id,
        }
    )


def _spec(estimator: str) -> Spec:
    return Spec(
        spec_id=f"s_{estimator}",
        claim_id="c_staggered",
        estimator=estimator,
        y="outcome",
        x="treated",
        controls=[],
        fe=["firm_id", "year"],
        cluster="cluster_id",
        cohort="cohort" if estimator != "feols" else None,
        sample_filter="",
        window={"pre_years": 4, "post_years": 10},
        transform={"winsorize": 0.0},
        seed=314159,
        registered_at_seq=1,
    )


def _callaway(panel: pd.DataFrame):
    return estimate_callaway_santanna(
        _spec("callaway_santanna"),
        panel,
        bootstrap_reps=TEST_BOOTSTRAP_REPS,
    )


def test_homogeneous_staggered_effect_is_recovered() -> None:
    panel = _make_panel(0.5, 0.5)

    twfe = estimate(_spec("feols"), panel)
    callaway = estimate(_spec("callaway_santanna"), panel)
    sun_abraham = estimate(_spec("sun_abraham"), panel)

    assert abs(twfe.beta - 0.5) < RECOVERY_TOLERANCE
    assert abs(callaway.beta - 0.5) < RECOVERY_TOLERANCE
    assert abs(sun_abraham.beta - 0.5) < RECOVERY_TOLERANCE
    assert callaway.p_adjusted is None
    assert sun_abraham.p_adjusted is None


def test_heterogeneous_effects_expose_twfe_bias() -> None:
    panel = _make_panel(0.2, 1.0)
    early_treated_observations = 50 * 7
    late_treated_observations = 20 * 4
    weighted_att = (
        early_treated_observations * 0.2 + late_treated_observations * 1.0
    ) / (early_treated_observations + late_treated_observations)

    twfe = estimate(_spec("feols"), panel)
    callaway = _callaway(panel)
    sun_abraham = estimate(_spec("sun_abraham"), panel)

    assert abs(callaway.beta - weighted_att) < RECOVERY_TOLERANCE
    assert abs(sun_abraham.beta - weighted_att) < RECOVERY_TOLERANCE
    assert abs(twfe.beta - weighted_att) > TWFE_BIAS_FLOOR


def test_zero_effect_does_not_create_significance() -> None:
    panel = _make_panel(0.0, 0.0, noise_sd=0.0)

    callaway = _callaway(panel)
    sun_abraham = estimate(_spec("sun_abraham"), panel)

    assert callaway.p > 0.10
    assert sun_abraham.p > 0.10


def test_staggered_estimators_are_seed_reproducible() -> None:
    panel = _make_panel(0.2, 1.0)

    callaway_first = _callaway(panel)
    callaway_second = _callaway(panel)
    sun_first = estimate(_spec("sun_abraham"), panel)
    sun_second = estimate(_spec("sun_abraham"), panel)

    assert callaway_first.beta == callaway_second.beta
    assert callaway_first.se == callaway_second.se
    assert sun_first.beta == sun_second.beta
    assert sun_first.se == sun_second.se

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from shijie.core.schemas import Spec
from shijie.metrics.estimate import estimate
from shijie.metrics.staggered import (
    callaway_santanna_effects,
    sun_abraham_effects,
)


def _panel(cohorts: list[int], years: range = range(2010, 2021)) -> pd.DataFrame:
    firm_id = np.repeat(np.arange(len(cohorts)), len(years))
    year = np.tile(np.asarray(list(years)), len(cohorts))
    cohort = np.repeat(np.asarray(cohorts), len(years))
    treated = (cohort > 0) & (year >= cohort)
    return pd.DataFrame(
        {
            "firm_id": firm_id,
            "year": year,
            "cohort": cohort,
            "treated": treated.astype(float),
            "outcome": treated.astype(float) * 0.4 + firm_id * 0.01 + year * 0.001,
            "cluster_id": firm_id,
        }
    )


def _spec(estimator: str, *, cohort: str | None = "cohort") -> Spec:
    return Spec(
        spec_id="s_validation",
        claim_id="c_validation",
        estimator=estimator,
        y="outcome",
        x="treated",
        controls=[],
        fe=["firm_id", "year"],
        cluster="cluster_id",
        cohort=cohort,
        sample_filter="",
        window={"pre_years": 3, "post_years": 4},
        transform={"winsorize": 0.0},
        seed=7,
        registered_at_seq=1,
    )


@pytest.mark.parametrize("estimator", ["callaway_santanna", "sun_abraham"])
def test_missing_cohort_is_an_error(estimator: str) -> None:
    with pytest.raises(ValueError, match="需要 cohort 字段"):
        estimate(_spec(estimator, cohort=None), _panel([2014, 2017, 0, 0]))


@pytest.mark.parametrize("estimator", ["callaway_santanna", "sun_abraham"])
def test_one_treated_cohort_is_an_error(estimator: str) -> None:
    with pytest.raises(ValueError, match="至少需要两个"):
        estimate(_spec(estimator), _panel([2014, 2014, 0, 0]))


def test_absent_control_is_an_error() -> None:
    panel = _panel([2012, 2012, 2013, 2013], years=range(2014, 2017))

    with pytest.raises(ValueError, match="缺少对照"):
        estimate(_spec("callaway_santanna"), panel)


def test_details_expose_group_time_and_dynamic_effects() -> None:
    panel = _panel([2014] * 8 + [2017] * 6 + [0] * 4)

    callaway = callaway_santanna_effects(_spec("callaway_santanna"), panel)
    sun_abraham = sun_abraham_effects(_spec("sun_abraham"), panel)

    assert {"cohort", "time", "event_time", "att", "weight"} <= set(
        callaway.group_time
    )
    assert {"event_time", "att", "weight", "cohorts"} <= set(callaway.dynamic)
    assert not sun_abraham.group_time.empty
    assert not sun_abraham.dynamic.empty


def test_sun_abraham_last_cohort_reference_is_visible_in_method() -> None:
    panel = _panel([2014] * 8 + [2017] * 6)

    result = estimate(_spec("sun_abraham"), panel)

    assert "lastcohort_notyet" in result.method

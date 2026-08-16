from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from shijie.core.schemas import Spec
from shijie.metrics import diagnostics
from shijie.metrics.diagnostics import (
    multiple_testing,
    negative_control,
    placebo,
    pre_trend,
    wild_cluster_bootstrap,
)
from shijie.metrics.estimate import estimate
from shijie.metrics.estimate import _winsor_fraction
from shijie.metrics.speccurve import run_spec_curve


def make_panel(
    *, beta: float = 0.1, pre_trend_effect: bool = False, seed: int = 42
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    n_firms = 160
    years = np.arange(2015, 2024)
    firm_id = np.repeat(np.arange(n_firms), len(years))
    year = np.tile(years, n_firms)
    ever_treated = firm_id < n_firms // 2
    rel_year = np.where(ever_treated, year - 2019, -1)
    treated_post = ever_treated & (year >= 2019)

    firm_effect = rng.normal(0.0, 0.3, n_firms)[firm_id]
    year_values = rng.normal(0.0, 0.08, len(years))
    year_effect = year_values[year - years.min()]
    control = rng.normal(size=len(firm_id))
    noise = rng.normal(0.0, 0.08, len(firm_id))
    y = firm_effect + year_effect + beta * treated_post + 0.04 * control + noise
    if pre_trend_effect:
        y = y + 0.18 * (rel_year == -2) + 0.12 * (rel_year == -3)

    return pd.DataFrame(
        {
            "firm_id": firm_id,
            "year": year,
            "city_id": firm_id % 40,
            "rel_year": rel_year,
            "treated_post": treated_post.astype(float),
            "control": control,
            "y": y,
            "nc_outcome": firm_effect
            + year_effect
            + rng.normal(0.0, 0.2, len(firm_id)),
        }
    )


def make_spec(**updates: object) -> Spec:
    values: dict[str, object] = {
        "spec_id": "s_metrics_001",
        "claim_id": "c_metrics_001",
        "estimator": "feols",
        "y": "y",
        "x": "treated_post",
        "controls": ["control"],
        "fe": ["firm_id", "year"],
        "cluster": "city_id",
        "sample_filter": "",
        "window": {"pre_years": 4, "post_years": 4},
        "transform": {"winsorize": 0.0},
        "seed": 20260722,
        "registered_at_seq": 1,
    }
    values.update(updates)
    return Spec(**values)


def test_estimate_recovers_beta() -> None:
    panel = make_panel(beta=0.1)
    result = estimate(make_spec(), panel)

    assert result.ci[0] < 0.1 < result.ci[1]
    assert result.p_adjusted is None
    assert result.n == len(panel)
    assert result.method == "feols_crv1"


def test_unknown_filter_col_clear_error() -> None:
    panel = make_panel()
    panel["is_soe"] = panel["firm_id"].mod(2).eq(0).astype(int)
    panel["non_tech"] = panel["firm_id"].mod(3).ne(0).astype(int)
    panel["industry"] = np.where(panel["non_tech"].eq(1), "S", "M")

    with pytest.raises(ValueError) as exc_info:
        estimate(
            make_spec(sample_filter='size_tercile == "large"'),
            panel,
        )

    message = str(exc_info.value)
    assert "过滤列 size_tercile 不存在" in message
    assert "可用子群列: is_soe, non_tech, industry, city_id" in message


@pytest.mark.parametrize("sample_filter", ["", "True", "1 == 1"])
def test_empty_filter_passes(sample_filter: str) -> None:
    panel = make_panel()

    result = estimate(make_spec(sample_filter=sample_filter), panel)

    assert result.n == len(panel)


def test_pre_trend() -> None:
    no_pre_trend = pre_trend(make_panel(), make_spec(estimator="event_study"))
    with_pre_trend = pre_trend(
        make_panel(pre_trend_effect=True), make_spec(estimator="event_study")
    )

    assert no_pre_trend.p_value is not None
    assert no_pre_trend.p_value > 0.10
    assert no_pre_trend.passed
    assert with_pre_trend.p_value is not None
    assert with_pre_trend.p_value < 0.05
    assert not with_pre_trend.passed


def test_pre_trend_without_event_time_is_data_insufficient() -> None:
    result = pre_trend(make_panel().drop(columns="rel_year"), make_spec())

    assert not result.passed
    assert result.p_value is None
    assert "数据不足" in result.detail["reason"]


def test_placebo_quantile() -> None:
    result = placebo(make_panel(beta=0.1), make_spec(), n=40, seed=314159)

    assert result.statistic is not None
    assert result.statistic > 0.95
    assert result.detail["quantile"] == result.statistic
    assert len(result.detail["placebo_betas"]) == 40


def test_negative_control() -> None:
    result = negative_control(make_panel(), make_spec(), ["nc_outcome"])

    assert result.check_name == "negative_control"
    assert set(result.detail["outcomes"]) == {"nc_outcome"}
    assert {"beta", "se", "p"} <= set(result.detail["outcomes"]["nc_outcome"])


def test_speccurve_outputs() -> None:
    result = run_spec_curve(
        make_panel(),
        {
            "base_spec": make_spec(),
            "controls": ["control"],
            "windows": [(4, 4)],
            "fe": [["firm_id", "year"]],
            "clusters": ["city_id"],
            "winsorize": [0.0, 0.01],
            "outcomes": ["y"],
            "max_specs": 20,
        },
        seed=271828,
    )

    assert len(result.estimates) == 4
    assert all(
        isinstance(point.beta, float)
        and isinstance(point.se, float)
        and isinstance(point.p, float)
        for point in result.estimates
    )
    assert 0.0 <= result.same_sign_significant_share <= 1.0
    assert isinstance(result.median_effect, float)
    assert result.figure_png.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(result.figure_png) > 1_000


def test_speccurve_malformed_grid() -> None:
    result = run_spec_curve(
        make_panel(),
        {
            "base_spec": make_spec(),
            "controls": [["control"], ["missing_control"]],
            "windows": "2015_2023",
            "fe": "firm_year",
            "clusters": "firm_id",
            "winsorize": "5",
            "outcomes": "y",
            "cluster": "firm_id",
            "junk": "firm_year",
            "max_specs": 4,
        },
        seed=271828,
    )

    assert result.estimates
    assert len(result.estimates) <= 4
    assert all(set(point.controls) <= {"control"} for point in result.estimates)


def test_downgrade_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(diagnostics, "_wild_bootstrap_available", lambda: False)
    wild_result = wild_cluster_bootstrap(make_spec(), make_panel())

    assert wild_result.method == "crv1_fallback"
    assert wild_result.detail["small_cluster_warning"] is True

    monkeypatch.setattr(diagnostics, "_rwolf_available", lambda: False)
    multiple_result = multiple_testing([0.01, 0.04], method="romano_wolf")

    assert multiple_result.method == "bonferroni_fallback"
    assert multiple_result.detail["adjusted_p_values"] == pytest.approx([0.02, 0.08])


def test_winsor_fraction_accepts_whole_percent_values() -> None:
    assert _winsor_fraction(1.0) == pytest.approx(0.01)
    assert _winsor_fraction(5.0) == pytest.approx(0.05)

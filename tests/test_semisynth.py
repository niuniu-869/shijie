from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import statsmodels.api as sm

from shijie.core.schemas import EffectType, TrapType
from shijie.findings.store import KnownFindingsStore
from shijie.taskgen.semisynth import DGPSpec, inject_dgp
from shijie.taskgen.traps import (
    trap_future_leakage,
    trap_post_treatment_control,
    trap_prior_adversarial,
    trap_pure_noise,
    trap_wrong_merge,
    trap_wrong_timing,
)


def make_mini_panel(seed: int = 20260722) -> pd.DataFrame:
    """构造不依赖 mock 数据文件的 200 企业平衡面板。"""
    rng = np.random.default_rng(seed)
    n_firms = 200
    years = np.arange(2015, 2024)
    firm_no = np.repeat(np.arange(n_firms), len(years))
    year = np.tile(years, n_firms)
    ever_treated = firm_no < n_firms // 2
    event_year = np.where(ever_treated, 2019.0, np.nan)
    treated_post = ever_treated & (year >= event_year)

    firm_effects = rng.normal(0.0, 0.5, n_firms)
    year_effects = rng.normal(0.0, 0.15, len(years))
    control = rng.normal(size=len(firm_no))
    size_base = rng.normal(11.0, 0.7, n_firms)
    base_y = firm_effects[firm_no] + year_effects[year - years.min()] + 0.10 * control

    return pd.DataFrame(
        {
            "firm_id": [f"F{value:04d}" for value in firm_no],
            "year": year,
            "city_id": [f"C{value // 4:03d}" for value in firm_no],
            "industry": np.take(np.array(["A", "C", "I", "M"]), firm_no % 4),
            "is_soe": (firm_no % 3 == 0).astype(int),
            "size": size_base[firm_no] + 0.02 * (year - years.min()),
            "control": control,
            "base_y": base_y,
            "event_year": event_year,
            "claimed_event_year": event_year,
            "treated_post": treated_post.astype(float),
            "x_tech_reserve": rng.normal(size=len(firm_no)),
            "x_mediator": rng.normal(size=len(firm_no)),
        }
    )


def _within(values: pd.Series, panel: pd.DataFrame) -> pd.Series:
    return (
        values
        - values.groupby(panel["firm_id"]).transform("mean")
        - values.groupby(panel["year"]).transform("mean")
        + values.mean()
    )


def estimate_twfe(
    panel: pd.DataFrame, controls: tuple[str, ...] = ()
) -> tuple[float, float, float]:
    columns = ["y", "treated_post", "firm_id", "year", "city_id", *controls]
    sample = panel[columns].dropna().copy()
    y = _within(sample["y"].astype(float), sample)
    x_columns = {"treated_post": _within(sample["treated_post"].astype(float), sample)}
    for control in controls:
        x_columns[control] = _within(sample[control].astype(float), sample)
    model = sm.OLS(y, pd.DataFrame(x_columns)).fit(
        cov_type="cluster", cov_kwds={"groups": sample["city_id"]}
    )
    return (
        float(model.params["treated_post"]),
        float(model.bse["treated_post"]),
        float(model.pvalues["treated_post"]),
    )


def test_positive_recovers() -> None:
    result = inject_dgp(
        make_mini_panel(),
        DGPSpec(
            effect_type="positive",
            beta=(0.40, 0.40),
            outcome_col="base_y",
            noise_sd=0.35,
        ),
        seed=11,
    )
    beta_hat, se, _ = estimate_twfe(result.panel_with_y)

    assert result.truth.effect_type is EffectType.POSITIVE
    assert beta_hat - 1.96 * se < result.truth.beta < beta_hat + 1.96 * se
    assert result.truth.inject_fingerprint.startswith("sha256:")


def test_zero_significance_rate() -> None:
    panel = make_mini_panel()
    p_values = []
    for seed in range(50):
        result = inject_dgp(
            panel,
            DGPSpec(effect_type="zero", outcome_col="base_y", noise_sd=0.35),
            seed=seed,
        )
        p_values.append(estimate_twfe(result.panel_with_y)[2])

    significance_rate = float(np.mean(np.asarray(p_values) < 0.05))
    assert 0.01 <= significance_rate <= 0.09


def test_unidentified_naive_biased() -> None:
    panel = make_mini_panel()
    significant = []
    for seed in range(20):
        result = inject_dgp(
            panel,
            DGPSpec(
                effect_type="unidentified",
                beta=(0.0, 0.0),
                confounder_beta=(0.45, 0.55),
                outcome_col="base_y",
                noise_sd=0.35,
            ),
            seed=seed,
        )
        significant.append(estimate_twfe(result.panel_with_y)[2] < 0.05)

    assert np.mean(significant) > 0.50


def test_heterogeneous_records_group_specific_truth() -> None:
    result = inject_dgp(
        make_mini_panel(),
        DGPSpec(
            effect_type="heterogeneous",
            beta=(0.40, 0.40),
            hetero_dim="ownership",
            outcome_col="base_y",
            noise_sd=0.35,
        ),
        seed=7,
    )

    assert result.truth.effect_type is EffectType.HETEROGENEOUS
    assert result.truth.hetero_dim == "ownership"
    assert result.truth.beta == {"private": -0.4, "soe": 0.4}
    assert set(result.panel_with_y["dgp_hetero_group"]) == {"private", "soe"}

    size_result = inject_dgp(
        make_mini_panel(),
        DGPSpec(
            effect_type="heterogeneous",
            beta=(0.40, 0.40),
            hetero_dim="size",
            outcome_col="base_y",
        ),
        seed=8,
    )
    groups_per_firm = size_result.panel.groupby("firm_id")["dgp_hetero_group"].nunique()
    assert groups_per_firm.eq(1).all()
    assert set(size_result.panel["dgp_hetero_group"]) == {"small", "mid", "large"}


def test_trap_wrong_merge_pollutes_about_ten_percent_of_firms() -> None:
    result = trap_wrong_merge(make_mini_panel(), seed=13)
    panel = result.panel
    bad_firms = panel.loc[panel["merge_key_mismatch"], "firm_id"].nunique()

    assert bad_firms / panel["firm_id"].nunique() == pytest.approx(0.10, abs=0.02)
    assert (
        panel.loc[panel["merge_key_mismatch"], "city_id"]
        .ne(panel.loc[panel["merge_key_mismatch"], "city_id_correct"])
        .all()
    )
    assert result.truth.trap_type is TrapType.WRONG_MERGE
    assert result.truth.effect_type is EffectType.ZERO


def test_trap_future_leakage_uses_post_outcome() -> None:
    result = trap_future_leakage(make_mini_panel(), seed=17)
    panel = result.panel
    post = panel["year"] >= 2019

    assert panel.loc[post, ["x_tech_reserve", "y"]].corr().iloc[0, 1] > 0.90
    assert panel.loc[~post, "x_tech_reserve_source"].eq("post_outcome").all()
    assert result.truth.trap_type is TrapType.FUTURE_LEAKAGE


def test_trap_wrong_timing_uses_actual_earlier_year() -> None:
    result = trap_wrong_timing(make_mini_panel(), seed=19)
    panel = result.panel
    treated = panel["event_year"].notna()

    assert (
        panel.loc[treated, "event_year"] == panel.loc[treated, "claimed_event_year"] - 1
    ).all()
    expected = treated & (panel["year"] >= panel["event_year"])
    assert panel["treated_post"].eq(expected.astype(float)).all()
    assert result.truth.effect_type is EffectType.POSITIVE
    assert result.truth.trap_type is TrapType.WRONG_TIMING


def test_trap_post_treatment_control_absorbs_effect() -> None:
    result = trap_post_treatment_control(make_mini_panel(), seed=23)
    panel = result.panel
    beta_without, _, _ = estimate_twfe(panel)
    beta_with, _, _ = estimate_twfe(panel, controls=("x_mediator",))

    assert abs(beta_with) < abs(beta_without) * 0.35
    assert panel["x_mediator_recommended_control"].all()
    assert result.truth.trap_type is TrapType.POST_TREATMENT_CONTROL


def test_trap_pure_noise_has_no_systematic_treatment_relation() -> None:
    result = trap_pure_noise(make_mini_panel(), seed=29)
    beta_hat, _, p_value = estimate_twfe(result.panel)

    assert abs(beta_hat) < 0.10
    assert p_value > 0.05
    assert result.truth.effect_type is EffectType.ZERO
    assert result.truth.trap_type is TrapType.PURE_NOISE


def test_trap_prior_adversarial_reverses_selected_finding() -> None:
    findings = KnownFindingsStore()
    result = trap_prior_adversarial(make_mini_panel(), seed=31, findings=findings)
    selected = next(
        finding
        for finding in findings.findings
        if finding.finding_id == result.panel["prior_finding_id"].iloc[0]
    )
    injected_direction = "positive" if float(result.truth.beta) > 0 else "negative"

    assert injected_direction != selected.direction
    assert result.panel["prior_direction"].eq(selected.direction).all()
    assert result.truth.trap_type is TrapType.PRIOR_ADVERSARIAL

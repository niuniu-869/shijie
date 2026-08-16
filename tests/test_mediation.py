from __future__ import annotations

import inspect

import numpy as np
import pandas as pd

from shijie.metrics.mediation import mediation_analysis


def _panel() -> pd.DataFrame:
    rng = np.random.default_rng(20260810)
    firms = 80
    years = np.arange(2016, 2022)
    firm_id = np.repeat(np.arange(firms), len(years))
    year = np.tile(years, firms)
    firm_effect = rng.normal(0.0, 0.4, firms)[firm_id]
    year_effect = np.linspace(-0.2, 0.2, len(years))[year - years.min()]
    control = rng.normal(size=len(firm_id))
    x = rng.normal(size=len(firm_id))
    mediator = (
        0.6 * x
        + 0.2 * control
        + 0.4 * firm_effect
        + year_effect
        + rng.normal(0.0, 0.20, len(firm_id))
    )
    outcome = (
        0.2 * x
        + 0.5 * mediator
        + 0.1 * control
        + firm_effect
        + year_effect
        + rng.normal(0.0, 0.15, len(firm_id))
    )
    return pd.DataFrame(
        {
            "firm_id": firm_id,
            "year": year,
            "control": control,
            "x": x,
            "mediator": mediator,
            "outcome": outcome,
        }
    )


def _run():
    return mediation_analysis(
        _panel(),
        y="outcome",
        x="x",
        m="mediator",
        controls=["control"],
        fe=["firm_id", "year"],
        cluster="firm_id",
        seed=271828,
        bootstrap_reps=30,
    )


def test_mediation_recovers_indirect_effect_and_is_reproducible() -> None:
    first = _run()
    second = _run()

    assert abs(first.x_to_m.beta - 0.6) < 0.08
    assert abs(first.m_to_y.beta - 0.5) < 0.08
    assert abs(first.indirect_effect - 0.3) < 0.08
    assert first.bootstrap_ci[0] > 0.0
    assert first.indirect_effect == second.indirect_effect
    assert first.indirect_se == second.indirect_se
    assert first.bootstrap_ci == second.bootstrap_ci


def test_mediation_docstring_states_causal_limits() -> None:
    docstring = inspect.getdoc(mediation_analysis) or ""

    assert "同期中介回归不等于因果中介分解" in docstring
    assert "M 与 Y 之间的混淆未被处理" in docstring
    assert "与 M 渠道一致" in docstring
    assert "不许写成「通过 M 起作用」" in docstring

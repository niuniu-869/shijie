from __future__ import annotations

import importlib.util
import inspect
from collections.abc import Iterable, Sequence
from typing import Any

import numpy as np
import pandas as pd
import pyfixest as pf

from shijie.core.schemas import DiagResult, Spec
from shijie.metrics.estimate import (
    _build_formula,
    _event_time_from_name,
    _fit_model,
    _prepare_panel,
    _result_from_fit,
    estimate,
)


def _wild_bootstrap_available() -> bool:
    return importlib.util.find_spec("wildboottest") is not None


def _rwolf_available() -> bool:
    rwolf = getattr(pf, "rwolf", None)
    if not callable(rwolf):
        return False
    # pyfixest 0.60.0 只接收模型列表，无法从本接口的裸 p 值恢复联合重抽样。
    return "pvals" in inspect.signature(rwolf).parameters


def _event_study_fit(panel: pd.DataFrame, spec: Spec) -> tuple[Any, pd.DataFrame]:
    data = _prepare_panel(spec, panel, event_study=True)
    fit = pf.feols(
        _build_formula(spec, event_study=True),
        data=data,
        vcov={"CRV1": spec.cluster},
        seed=int(spec.seed),
    )
    return fit, data


def pre_trend(panel: pd.DataFrame, spec: Spec) -> DiagResult:
    """联合检验事件研究中基准期以前的所有 lead 系数。"""
    if "rel_year" not in panel.columns:
        return DiagResult(
            check_name="pre_trend",
            passed=False,
            statistic=None,
            p_value=None,
            method="data_insufficient",
            detail={
                "lead_terms": [],
                "reason": "数据不足：缺少 rel_year，且无法由 year 与 event_year 构造",
            },
        )
    fit, _ = _event_study_fit(panel, spec)
    coefficient_names = [str(name) for name in fit.coef().index]
    lead_names = [
        name
        for name in coefficient_names
        if (event_time := _event_time_from_name(name)) is not None and event_time < -1
    ]
    if not lead_names:
        return DiagResult(
            check_name="pre_trend",
            passed=False,
            statistic=None,
            p_value=None,
            method="event_study_joint_wald",
            detail={"lead_terms": [], "reason": "没有可联合检验的处理前系数"},
        )

    restriction = np.zeros((len(lead_names), len(coefficient_names)), dtype=float)
    for row, name in enumerate(lead_names):
        restriction[row, coefficient_names.index(name)] = 1.0
    wald = fit.wald_test(R=restriction, distribution="chi2")
    statistic = float(np.float64(wald["statistic"]))
    p_value = float(np.float64(wald["pvalue"]))
    return DiagResult(
        check_name="pre_trend",
        passed=p_value > 0.10,
        statistic=statistic,
        p_value=p_value,
        method="event_study_joint_wald",
        detail={
            "lead_terms": lead_names,
            "lead_estimates": {
                name: float(np.float64(fit.coef().loc[name])) for name in lead_names
            },
        },
    )


def _panel_axes(data: pd.DataFrame, spec: Spec) -> tuple[str, str]:
    if not spec.fe:
        raise ValueError("placebo 至少需要一个个体固定效应字段")
    unit = spec.fe[0]
    if "year" in data.columns and unit != "year":
        time = "year"
    elif len(spec.fe) >= 2:
        time = spec.fe[-1]
    else:
        raise ValueError("placebo 无法从规格中识别时间字段")
    return unit, time


def _placebo_assignment(
    data: pd.DataFrame,
    spec: Spec,
    rng: np.random.Generator,
) -> np.ndarray:
    unit, time = _panel_axes(data, spec)
    observed = data[spec.x].fillna(0.0).gt(0.0)
    treated_units = data.loc[observed, unit].drop_duplicates().to_numpy()
    all_units = data[unit].drop_duplicates().to_numpy()
    if len(treated_units) == 0:
        raise ValueError("placebo 需要主处理变量中至少有一个处理组")

    fake_units = rng.choice(
        all_units,
        size=min(len(treated_units), len(all_units)),
        replace=False,
    )
    possible_times = np.sort(data[time].dropna().unique())
    if len(possible_times) < 2:
        raise ValueError("placebo 需要至少两个不同时间点")
    fake_times = rng.choice(possible_times, size=len(fake_units), replace=True)
    onset_by_unit = dict(zip(fake_units.tolist(), fake_times.tolist(), strict=True))
    assigned_onset = data[unit].map(onset_by_unit)
    return (
        (assigned_onset.notna() & data[time].ge(assigned_onset))
        .astype(float)
        .to_numpy()
    )


def placebo(
    panel: pd.DataFrame,
    spec: Spec,
    n: int = 200,
    seed: int = 20260722,
) -> DiagResult:
    """随机化假处理组和假处理时点，定位真实估计的经验分位数。"""
    if n <= 0:
        raise ValueError("placebo 的 n 必须为正整数")
    actual = estimate(spec, panel)
    data = _prepare_panel(spec, panel, event_study=False)
    rng = np.random.default_rng(seed)
    placebo_betas: list[float] = []
    placebo_spec = spec.model_copy(
        update={
            "sample_filter": "",
            "transform": spec.transform.model_copy(update={"winsorize": 0.0}),
        }
    )

    for _ in range(n):
        placebo_panel = data.copy(deep=True)
        placebo_panel[spec.x] = _placebo_assignment(placebo_panel, spec, rng)
        placebo_betas.append(float(estimate(placebo_spec, placebo_panel).beta))

    distribution = np.asarray(placebo_betas, dtype=np.float64)
    quantile = float(
        (
            np.count_nonzero(distribution < actual.beta)
            + 0.5 * np.count_nonzero(distribution == actual.beta)
        )
        / len(distribution)
    )
    lower_tail = (np.count_nonzero(distribution <= actual.beta) + 1) / (n + 1)
    upper_tail = (np.count_nonzero(distribution >= actual.beta) + 1) / (n + 1)
    p_value = float(min(1.0, 2.0 * min(lower_tail, upper_tail)))
    return DiagResult(
        check_name="placebo",
        passed=p_value < 0.05,
        statistic=quantile,
        p_value=p_value,
        method="random_group_time_placebo",
        detail={
            "quantile": quantile,
            "actual_beta": actual.beta,
            "placebo_betas": placebo_betas,
            "n": n,
            "seed": seed,
        },
    )


def negative_control(
    panel: pd.DataFrame, spec: Spec, nc_outcomes: Sequence[str]
) -> DiagResult:
    """用同一识别规格估计理论上不应受影响的结果变量。"""
    if not nc_outcomes:
        raise ValueError("negative_control 至少需要一个负控结果变量")
    outcomes: dict[str, dict[str, float]] = {}
    for index, outcome in enumerate(nc_outcomes):
        nc_spec = spec.model_copy(
            update={"y": outcome, "spec_id": f"{spec.spec_id}_nc_{index:03d}"}
        )
        result = estimate(nc_spec, panel)
        outcomes[outcome] = {"beta": result.beta, "se": result.se, "p": result.p}

    p_values = [result["p"] for result in outcomes.values()]
    max_abs_t = max(abs(result["beta"] / result["se"]) for result in outcomes.values())
    return DiagResult(
        check_name="negative_control",
        passed=all(p_value > 0.05 for p_value in p_values),
        statistic=float(max_abs_t),
        p_value=float(min(p_values)),
        method="feols_crv1_negative_control",
        detail={"outcomes": outcomes},
    )


def _crv1_bootstrap_fallback(
    fit: Any,
    spec: Spec,
    target: str,
    *,
    reason: str,
    n_clusters: int,
) -> DiagResult:
    result = _result_from_fit(fit, spec, target, method="feols_crv1")
    return DiagResult(
        check_name="wild_cluster_bootstrap",
        passed=result.p < 0.05,
        statistic=float(result.beta / result.se),
        p_value=result.p,
        method="crv1_fallback",
        detail={
            "small_cluster_warning": True,
            "fallback_reason": reason,
            "n_clusters": n_clusters,
            "crv1_p_value": result.p,
        },
    )


def wild_cluster_bootstrap(spec: Spec, panel: pd.DataFrame) -> DiagResult:
    """执行主规格 wild cluster bootstrap，不可用时明确降级为 CRV1。"""
    fit, data, target = _fit_model(spec, panel)
    n_clusters = int(data[spec.cluster].nunique(dropna=True))
    if not _wild_bootstrap_available():
        return _crv1_bootstrap_fallback(
            fit,
            spec,
            target,
            reason="wildboottest backend unavailable",
            n_clusters=n_clusters,
        )

    try:
        boot = fit.wildboottest(
            reps=999,
            cluster=spec.cluster,
            param=target,
            seed=int(spec.seed),
        )
        statistic = float(np.float64(boot["t value"]))
        p_value = float(np.float64(boot["Pr(>|t|)"]))
    except Exception as exc:
        return _crv1_bootstrap_fallback(
            fit,
            spec,
            target,
            reason=f"wildboottest failed: {type(exc).__name__}",
            n_clusters=n_clusters,
        )

    return DiagResult(
        check_name="wild_cluster_bootstrap",
        passed=p_value < 0.05,
        statistic=statistic,
        p_value=p_value,
        method="wild_cluster_bootstrap",
        detail={
            "small_cluster_warning": n_clusters < 30,
            "n_clusters": n_clusters,
            "reps": 999,
        },
    )


def _validate_p_values(pvals: Iterable[float]) -> list[float]:
    values = [float(np.float64(value)) for value in pvals]
    if not values:
        raise ValueError("multiple_testing 至少需要一个 p 值")
    if any(not np.isfinite(value) or not 0.0 <= value <= 1.0 for value in values):
        raise ValueError("p 值必须是 [0, 1] 内的有限数")
    return values


def _bonferroni(values: Sequence[float]) -> list[float]:
    count = len(values)
    return [float(min(1.0, value * count)) for value in values]


def _rwolf_adjust(values: Sequence[float]) -> list[float]:
    result = pf.rwolf(
        pvals=np.asarray(values, dtype=np.float64),
        reps=9_999,
        seed=20260722,
    )
    if isinstance(result, pd.DataFrame):
        for column in result.columns:
            if "rw" in str(column).lower() and "p" in str(column).lower():
                return [float(value) for value in result[column].to_numpy()]
    raise ValueError("无法解析 pyfixest.rwolf 返回值")


def multiple_testing(pvals: Iterable[float], method: str = "romano_wolf") -> DiagResult:
    """校正跨规格或跨结果 p 值；无法重抽样时使用 Bonferroni。"""
    values = _validate_p_values(pvals)
    normalized_method = method.lower().replace("-", "_")
    fallback_reason: str | None = None

    if normalized_method in {"romano_wolf", "rwolf"}:
        if _rwolf_available():
            try:
                adjusted = _rwolf_adjust(values)
                result_method = "romano_wolf"
            except Exception as exc:
                fallback_reason = f"rwolf failed: {type(exc).__name__}"
                adjusted = _bonferroni(values)
                result_method = "bonferroni_fallback"
        else:
            fallback_reason = "pyfixest.rwolf unavailable for p-value-only input"
            adjusted = _bonferroni(values)
            result_method = "bonferroni_fallback"
    elif normalized_method == "bonferroni":
        adjusted = _bonferroni(values)
        result_method = "bonferroni"
    else:
        raise ValueError(f"不支持的多重检验方法: {method}")

    rejected = [value < 0.05 for value in adjusted]
    return DiagResult(
        check_name="multiple_testing",
        passed=any(rejected),
        statistic=float(sum(rejected)),
        p_value=float(min(adjusted)),
        method=result_method,
        detail={
            "raw_p_values": values,
            "adjusted_p_values": adjusted,
            "alpha": 0.05,
            "requested_method": method,
            "fallback_reason": fallback_reason,
        },
    )


__all__ = [
    "multiple_testing",
    "negative_control",
    "placebo",
    "pre_trend",
    "wild_cluster_bootstrap",
]

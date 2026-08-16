from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd
import pyfixest as pf
from scipy.stats import norm

from shijie.core.schemas import EstimateResult, Spec
from shijie.metrics._resampling import cluster_resample
from shijie.metrics.estimate import _prepare_panel


ControlGroup = Literal["not_yet_treated", "never_treated"]
_COHORT_VALUE = "shijie_cohort_value"
_SA_COHORT = "shijie_sa_cohort"
_SA_EVENT = "shijie_sa_event"
_SA_COEFFICIENT = re.compile(
    rf"^{_SA_EVENT}::(?P<event>-?\d+(?:\.\d+)?):"
    rf"{_SA_COHORT}::(?P<cohort>-?\d+(?:\.\d+)?)$"
)


@dataclass(frozen=True)
class StaggeredEffects:
    beta: float
    group_time: pd.DataFrame
    dynamic: pd.DataFrame
    n: int
    method: str


@dataclass(frozen=True)
class _PanelContext:
    data: pd.DataFrame
    unit: str
    time: str
    cohorts: tuple[float, ...]
    has_never_treated: bool


def _panel_axes(data: pd.DataFrame, spec: Spec) -> tuple[str, str]:
    if "year" in data.columns:
        time = "year"
    else:
        time_candidates = [
            column
            for column in reversed(spec.fe)
            if pd.api.types.is_numeric_dtype(data[column])
        ]
        if not time_candidates:
            raise ValueError("交错 DiD 无法从固定效应字段识别时间列；请提供 year")
        time = time_candidates[0]

    unit_candidates = [column for column in spec.fe if column != time]
    if not unit_candidates:
        raise ValueError("交错 DiD 至少需要一个个体固定效应字段")
    return unit_candidates[0], time


def _prepare_staggered_panel(spec: Spec, panel: pd.DataFrame) -> _PanelContext:
    if not spec.cohort:
        raise ValueError(
            "交错 DiD 需要 cohort 字段，用于确定每个个体首次被处理年份；"
            "不会回退到 feols"
        )
    if spec.cohort not in panel.columns:
        raise ValueError(f"panel 缺少 cohort 字段: {spec.cohort}")

    data = _prepare_panel(
        spec,
        panel,
        event_study=False,
        apply_window=False,
    )
    unit, time = _panel_axes(data, spec)
    complete_columns = {
        spec.y,
        spec.cluster,
        unit,
        time,
        *spec.controls,
        *spec.fe,
    }
    data = data.dropna(subset=sorted(complete_columns)).copy()
    if data.empty:
        raise ValueError("交错 DiD 在删除缺失值后没有可估计样本")

    numeric_time = pd.to_numeric(data[time], errors="coerce")
    if numeric_time.isna().any():
        raise ValueError(f"交错 DiD 的时间列 {time} 必须是数值年份")
    data[time] = numeric_time.astype(float)

    raw_cohort = pd.to_numeric(data[spec.cohort], errors="coerce")
    invalid_cohort = data[spec.cohort].notna() & raw_cohort.isna()
    if invalid_cohort.any():
        raise ValueError(f"cohort 字段 {spec.cohort} 必须是数值年份或空值")
    normalized_cohort = raw_cohort.where(np.isfinite(raw_cohort), 0.0)
    data[_COHORT_VALUE] = normalized_cohort.fillna(0.0).clip(lower=0.0)

    cohort_counts = data.groupby(unit, observed=True)[_COHORT_VALUE].nunique()
    if cohort_counts.gt(1).any():
        raise ValueError("同一个体存在多个 cohort 值，无法确定首次处理年份")
    if data.duplicated([unit, time]).any():
        raise ValueError("交错 DiD 要求每个个体-年份最多一行")

    max_time = float(data[time].max())
    treated_cohorts = tuple(
        sorted(
            float(value)
            for value in data[_COHORT_VALUE].unique()
            if 0.0 < float(value) <= max_time
        )
    )
    if len(treated_cohorts) < 2:
        raise ValueError("交错 DiD 至少需要两个有处理后观测的处理队列")

    has_never_treated = bool(data[_COHORT_VALUE].eq(0.0).any())
    has_not_yet_treated = any(
        data[_COHORT_VALUE].gt(time_value).any()
        for time_value in data[time].unique()
    )
    if not has_never_treated and not has_not_yet_treated:
        raise ValueError(
            "交错 DiD 缺少对照：既没有从未处理个体，也没有尚未处理个体"
        )

    return _PanelContext(
        data=data,
        unit=unit,
        time=time,
        cohorts=treated_cohorts,
        has_never_treated=has_never_treated,
    )


def _baseline_features(
    frame: pd.DataFrame,
    spec: Spec,
    context: _PanelContext,
) -> np.ndarray:
    parts = [np.ones((len(frame), 1), dtype=float)]
    extra_fe = [
        column
        for column in spec.fe
        if column not in {context.unit, context.time}
    ]
    for column in dict.fromkeys([*spec.controls, *extra_fe]):
        values = frame[column]
        if column in spec.controls and pd.api.types.is_numeric_dtype(values):
            parts.append(values.to_numpy(dtype=float).reshape(-1, 1))
            continue
        dummies = pd.get_dummies(values, prefix=column, drop_first=True, dtype=float)
        if not dummies.empty:
            parts.append(dummies.to_numpy(dtype=float))
    return np.column_stack(parts)


def _group_time_att(
    context: _PanelContext,
    spec: Spec,
    *,
    cohort: float,
    time: float,
    baseline: float,
    control_group: ControlGroup,
) -> tuple[float, int, int] | None:
    feature_columns = list(
        dict.fromkeys(
            [
                context.unit,
                spec.y,
                _COHORT_VALUE,
                *spec.controls,
                *[
                    column
                    for column in spec.fe
                    if column not in {context.unit, context.time}
                ],
            ]
        )
    )
    baseline_rows = context.data.loc[
        context.data[context.time].eq(baseline), feature_columns
    ].rename(columns={spec.y: "shijie_y_baseline"})
    current_rows = context.data.loc[
        context.data[context.time].eq(time),
        [context.unit, spec.y, _COHORT_VALUE],
    ].rename(
        columns={
            spec.y: "shijie_y_current",
            _COHORT_VALUE: "shijie_current_cohort",
        }
    )
    paired = baseline_rows.merge(
        current_rows,
        on=context.unit,
        how="inner",
        validate="one_to_one",
    )
    paired["shijie_delta_y"] = (
        paired["shijie_y_current"] - paired["shijie_y_baseline"]
    )
    treated = paired["shijie_current_cohort"].eq(cohort)
    if control_group == "never_treated":
        control = paired["shijie_current_cohort"].eq(0.0)
    else:
        control = paired["shijie_current_cohort"].eq(0.0) | paired[
            "shijie_current_cohort"
        ].gt(time)
    analysis = paired.loc[treated | control].copy()
    treated = analysis["shijie_current_cohort"].eq(cohort)
    control = ~treated
    if not treated.any() or not control.any():
        return None

    control_outcome = analysis.loc[control, "shijie_delta_y"].to_numpy(dtype=float)
    treated_outcome = analysis.loc[treated, "shijie_delta_y"].to_numpy(dtype=float)
    extra_fe = [
        column
        for column in spec.fe
        if column not in {context.unit, context.time}
    ]
    if not spec.controls and not extra_fe:
        att = float(treated_outcome.mean() - control_outcome.mean())
        return att, int(treated.sum()), int(control.sum())

    design = _baseline_features(analysis, spec, context)
    control_design = design[control.to_numpy()]
    treated_design = design[treated.to_numpy()]
    coefficients = np.linalg.lstsq(
        control_design,
        control_outcome,
        rcond=None,
    )[0]
    counterfactual = treated_design @ coefficients
    att = float(np.mean(treated_outcome - counterfactual))
    return att, int(treated.sum()), int(control.sum())


def _callaway_effects_from_context(
    spec: Spec,
    context: _PanelContext,
    *,
    control_group: ControlGroup,
) -> StaggeredEffects:
    if control_group == "never_treated" and not context.has_never_treated:
        raise ValueError("Callaway-Sant'Anna 的 never_treated 对照要求从未处理个体")

    observed_times = np.sort(context.data[context.time].unique())
    rows: list[dict[str, float | int]] = []
    for cohort in context.cohorts:
        pre_periods = observed_times[observed_times < cohort]
        if len(pre_periods) == 0:
            continue
        baseline = float(pre_periods[-1])
        post_periods = observed_times[
            (observed_times >= cohort)
            & (observed_times - cohort <= int(spec.window.post_years))
        ]
        for time in post_periods:
            effect = _group_time_att(
                context,
                spec,
                cohort=cohort,
                time=float(time),
                baseline=baseline,
                control_group=control_group,
            )
            if effect is None:
                continue
            att, treated_units, control_units = effect
            rows.append(
                {
                    "cohort": cohort,
                    "time": float(time),
                    "event_time": float(time - cohort),
                    "att": att,
                    "weight": treated_units,
                    "control_units": control_units,
                }
            )
    if not rows:
        raise ValueError(
            "Callaway-Sant'Anna 没有可估计的 ATT(g,t)："
            "需要处理前基准期和从未处理/尚未处理对照"
        )

    group_time = pd.DataFrame(rows)
    beta = float(np.average(group_time["att"], weights=group_time["weight"]))
    dynamic_rows: list[dict[str, float | int]] = []
    for event_time, frame in group_time.groupby("event_time", sort=True):
        dynamic_rows.append(
            {
                "event_time": float(event_time),
                "att": float(np.average(frame["att"], weights=frame["weight"])),
                "weight": int(frame["weight"].sum()),
                "cohorts": int(frame["cohort"].nunique()),
            }
        )
    method_control = "notyet" if control_group == "not_yet_treated" else "never"
    return StaggeredEffects(
        beta=beta,
        group_time=group_time,
        dynamic=pd.DataFrame(dynamic_rows),
        n=len(context.data),
        method=f"callaway_santanna_{method_control}",
    )


def callaway_santanna_effects(
    spec: Spec,
    panel: pd.DataFrame,
    *,
    control_group: ControlGroup = "not_yet_treated",
) -> StaggeredEffects:
    """计算 ATT(g,t)、事件时间效应及按处理个体-时期加权的总体 ATT。"""

    if control_group not in {"not_yet_treated", "never_treated"}:
        raise ValueError(f"不支持的 Callaway-Sant'Anna 对照组: {control_group}")
    context = _prepare_staggered_panel(spec, panel)
    return _callaway_effects_from_context(
        spec,
        context,
        control_group=control_group,
    )


def _normal_inference(beta: float, se: float) -> tuple[tuple[float, float], float]:
    if se <= 1e-12:
        p_value = 1.0 if abs(beta) <= 1e-12 else 0.0
    else:
        p_value = float(2.0 * norm.sf(abs(beta / se)))
    margin = float(norm.ppf(0.975) * se)
    return (float(beta - margin), float(beta + margin)), p_value


def estimate_callaway_santanna(
    spec: Spec,
    panel: pd.DataFrame,
    *,
    control_group: ControlGroup = "not_yet_treated",
    bootstrap_reps: int = 199,
) -> EstimateResult:
    """以聚类 bootstrap 推断 Callaway-Sant'Anna 总体 ATT。"""

    if control_group not in {"not_yet_treated", "never_treated"}:
        raise ValueError(f"不支持的 Callaway-Sant'Anna 对照组: {control_group}")
    if bootstrap_reps < 30:
        raise ValueError("聚类 bootstrap 至少需要 30 次重复")
    context = _prepare_staggered_panel(spec, panel)
    point = _callaway_effects_from_context(
        spec,
        context,
        control_group=control_group,
    )

    rng = np.random.default_rng(int(spec.seed))
    bootstrap_betas: list[float] = []
    for _ in range(bootstrap_reps):
        sampled = cluster_resample(
            context.data,
            spec.cluster,
            rng,
            id_columns=(context.unit,),
        )
        sampled_context = _PanelContext(
            data=sampled,
            unit=context.unit,
            time=context.time,
            cohorts=context.cohorts,
            has_never_treated=context.has_never_treated,
        )
        try:
            bootstrap_betas.append(
                _callaway_effects_from_context(
                    spec,
                    sampled_context,
                    control_group=control_group,
                ).beta
            )
        except ValueError:
            continue

    minimum_valid = max(30, bootstrap_reps // 2)
    if len(bootstrap_betas) < minimum_valid:
        raise ValueError(
            "聚类 bootstrap 的有效重复不足；请增加聚类数量或检查队列对照支持"
        )
    se = float(np.std(np.asarray(bootstrap_betas), ddof=1))
    ci, p_value = _normal_inference(point.beta, se)
    method = f"{point.method}_cluster_bootstrap"
    if len(bootstrap_betas) != bootstrap_reps:
        method += f"_partial_{len(bootstrap_betas)}of{bootstrap_reps}"
    return EstimateResult(
        beta=point.beta,
        se=se,
        ci=ci,
        p=p_value,
        p_adjusted=None,
        n=point.n,
        method=method,
        spec_id=spec.spec_id,
    )


def _sun_abraham_fit(
    spec: Spec,
    context: _PanelContext,
) -> tuple[object, pd.DataFrame, tuple[float, ...], str]:
    data = context.data.copy()
    if context.has_never_treated:
        target_cohorts = context.cohorts
        data[_SA_COHORT] = np.where(
            data[_COHORT_VALUE].isin(target_cohorts),
            data[_COHORT_VALUE],
            0.0,
        )
        reference = "never"
    else:
        last_cohort = max(context.cohorts)
        data = data.loc[data[context.time].lt(last_cohort)].copy()
        target_cohorts = tuple(
            cohort for cohort in context.cohorts if cohort < last_cohort
        )
        data[_SA_COHORT] = np.where(
            data[_COHORT_VALUE].isin(target_cohorts),
            data[_COHORT_VALUE],
            0.0,
        )
        reference = "lastcohort_notyet"
    if not target_cohorts:
        raise ValueError("Sun-Abraham 没有可与有效参照队列比较的处理队列")

    data[_SA_EVENT] = np.where(
        data[_SA_COHORT].gt(0.0),
        data[context.time] - data[_SA_COHORT],
        np.inf,
    )
    terms = [
        f"i({_SA_EVENT}, {_SA_COHORT}, ref=-1, ref2=0)",
        *spec.controls,
    ]
    formula = f"{spec.y} ~ {' + '.join(dict.fromkeys(terms))}"
    fixed_effects = list(
        dict.fromkeys([context.unit, context.time, *spec.fe])
    )
    formula += " | " + " + ".join(fixed_effects)
    fit = pf.feols(
        formula,
        data=data,
        vcov={"CRV1": spec.cluster},
        seed=int(spec.seed),
    )
    return fit, data, target_cohorts, reference


def _sun_abraham_effects_from_context(
    spec: Spec,
    context: _PanelContext,
) -> tuple[StaggeredEffects, np.ndarray, object]:
    fit, data, target_cohorts, reference = _sun_abraham_fit(spec, context)
    coefficient_names = [str(name) for name in fit.coef().index]
    cohort_sizes = (
        data.loc[data[_COHORT_VALUE].isin(target_cohorts)]
        .groupby(_COHORT_VALUE, observed=True)[context.unit]
        .nunique()
        .to_dict()
    )
    rows: list[dict[str, float | int | str]] = []
    coefficient_indices: list[int] = []
    for index, name in enumerate(coefficient_names):
        match = _SA_COEFFICIENT.match(name)
        if match is None:
            continue
        event_time = float(match.group("event"))
        cohort = float(match.group("cohort"))
        if (
            cohort not in target_cohorts
            or event_time < 0.0
            or event_time > int(spec.window.post_years)
        ):
            continue
        coefficient_indices.append(index)
        rows.append(
            {
                "cohort": cohort,
                "time": cohort + event_time,
                "event_time": event_time,
                "att": float(fit.coef().loc[name]),
                "weight": int(cohort_sizes[cohort]),
                "coefficient": name,
            }
        )
    if not rows:
        raise ValueError(
            "Sun-Abraham 没有可聚合的处理后交互项；"
            "请检查处理前参照期与处理后窗口"
        )

    group_time = pd.DataFrame(rows)
    raw_weights = group_time["weight"].to_numpy(dtype=float)
    normalized_weights = raw_weights / raw_weights.sum()
    restriction = np.zeros(len(coefficient_names), dtype=float)
    restriction[np.asarray(coefficient_indices, dtype=int)] = normalized_weights
    beta = float(restriction @ np.asarray(fit.coef(), dtype=float))
    dynamic_rows: list[dict[str, float | int]] = []
    for event_time, frame in group_time.groupby("event_time", sort=True):
        dynamic_rows.append(
            {
                "event_time": float(event_time),
                "att": float(np.average(frame["att"], weights=frame["weight"])),
                "weight": int(frame["weight"].sum()),
                "cohorts": int(frame["cohort"].nunique()),
            }
        )
    return (
        StaggeredEffects(
            beta=beta,
            group_time=group_time,
            dynamic=pd.DataFrame(dynamic_rows),
            n=int(fit._N),
            method=f"sun_abraham_interaction_weighted_{reference}",
        ),
        restriction,
        fit,
    )


def sun_abraham_effects(spec: Spec, panel: pd.DataFrame) -> StaggeredEffects:
    """计算队列×相对期交互项及按队列份额聚合的动态与总体效应。"""

    context = _prepare_staggered_panel(spec, panel)
    effects, _, _ = _sun_abraham_effects_from_context(spec, context)
    return effects


def estimate_sun_abraham(spec: Spec, panel: pd.DataFrame) -> EstimateResult:
    """用有效参照队列和 CRV1 推断 Sun-Abraham 交互加权 ATT。"""

    context = _prepare_staggered_panel(spec, panel)
    effects, restriction, fit = _sun_abraham_effects_from_context(spec, context)
    covariance = np.asarray(fit._vcov, dtype=float)
    active = np.flatnonzero(restriction)
    active_weights = restriction[active]
    active_covariance = covariance[np.ix_(active, active)]
    if not np.isfinite(active_covariance).all():
        raise ValueError("Sun-Abraham 的目标交互项协方差包含非有限数值")
    variance = float(active_weights @ active_covariance @ active_weights)
    se = float(np.sqrt(max(variance, 0.0)))
    ci, p_value = _normal_inference(effects.beta, se)
    return EstimateResult(
        beta=effects.beta,
        se=se,
        ci=ci,
        p=p_value,
        p_adjusted=None,
        n=effects.n,
        method=f"{effects.method}_crv1",
        spec_id=spec.spec_id,
    )


__all__ = [
    "StaggeredEffects",
    "callaway_santanna_effects",
    "estimate_callaway_santanna",
    "estimate_sun_abraham",
    "sun_abraham_effects",
]

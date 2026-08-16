from __future__ import annotations

import ast
from collections.abc import Sequence
from operator import eq, ge, gt, le, lt, ne
from typing import Any

import numpy as np
import pandas as pd
import pyfixest as pf

from shijie.core.schemas import EstimateResult, Spec


_FILTER_HINT_COLUMNS = ("is_soe", "non_tech", "industry", "city_id")
_COMPARATORS = {
    ast.Eq: eq,
    ast.NotEq: ne,
    ast.Lt: lt,
    ast.LtE: le,
    ast.Gt: gt,
    ast.GtE: ge,
}


def _is_noop_sample_filter(expression: str) -> bool:
    if not expression.strip():
        return True
    try:
        body = ast.parse(expression.strip(), mode="eval").body
    except SyntaxError:
        return False
    if isinstance(body, ast.Constant):
        return body.value is True
    if not isinstance(body, ast.Compare) or len(body.ops) != 1:
        return False
    comparator = _COMPARATORS.get(type(body.ops[0]))
    if comparator is None:
        return False
    try:
        left = ast.literal_eval(body.left)
        right = ast.literal_eval(body.comparators[0])
    except (ValueError, TypeError):
        return False
    return bool(comparator(left, right))


def sample_filter_columns(expression: str) -> set[str]:
    """提取 pandas query 表达式直接引用的列标识符。"""

    if _is_noop_sample_filter(expression):
        return set()
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError:
        return set()
    return {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}


def _available_filter_hint(panel: pd.DataFrame) -> str:
    subgroup_columns = [
        column for column in _FILTER_HINT_COLUMNS if column in panel.columns
    ]
    if subgroup_columns:
        return f"可用子群列: {', '.join(subgroup_columns)} 等"
    return f"可用列: {', '.join(sorted(str(column) for column in panel.columns))}"


def _required_columns(spec: Spec, *, event_study: bool = False) -> set[str]:
    columns = {spec.y, spec.x, spec.cluster, *spec.controls, *spec.fe}
    if event_study:
        columns.add("rel_year")
    return columns


def _validate_columns(
    panel: pd.DataFrame, spec: Spec, *, event_study: bool = False
) -> None:
    missing = sorted(_required_columns(spec, event_study=event_study) - set(panel))
    if missing:
        raise ValueError(f"panel 缺少规格所需字段: {missing}")


def _winsor_fraction(value: float) -> float:
    fraction = float(value)
    if fraction >= 1.0:
        fraction /= 100.0
    if not 0.0 <= fraction < 0.5:
        raise ValueError("winsorize 必须在 [0, 0.5) 内，或使用百分数 1/5")
    return fraction


def _prepare_panel(
    spec: Spec,
    panel: pd.DataFrame,
    *,
    event_study: bool = False,
    apply_window: bool = True,
) -> pd.DataFrame:
    _validate_columns(panel, spec, event_study=event_study)
    data = panel.copy(deep=True)

    filter_columns = sample_filter_columns(spec.sample_filter)
    missing_filter_columns = sorted(filter_columns - set(data.columns))
    if missing_filter_columns:
        missing = ", ".join(missing_filter_columns)
        raise ValueError(f"过滤列 {missing} 不存在；{_available_filter_hint(data)}")

    if not _is_noop_sample_filter(spec.sample_filter):
        try:
            data = data.query(spec.sample_filter).copy()
        except Exception as exc:
            raise ValueError(
                f"sample_filter 无法执行: {spec.sample_filter}；"
                f"{_available_filter_hint(data)}"
            ) from exc

    if apply_window and "rel_year" in data.columns:
        lower = -int(spec.window.pre_years)
        upper = int(spec.window.post_years)
        data = data.loc[data["rel_year"].between(lower, upper)].copy()

    fraction = _winsor_fraction(spec.transform.winsorize)
    if fraction:
        # 处理变量保持原始定义，只缩尾结果和连续控制变量。
        for column in [spec.y, *spec.controls]:
            if pd.api.types.is_numeric_dtype(data[column]):
                lower, upper = data[column].quantile([fraction, 1.0 - fraction])
                data[column] = data[column].clip(lower=lower, upper=upper)

    if data.empty:
        raise ValueError("规格筛选后没有可估计样本")
    return data


def _build_formula(spec: Spec, *, event_study: bool = False) -> str:
    if event_study:
        terms = ["i(rel_year, ref=-1)", *spec.controls]
    else:
        terms = [spec.x, *spec.controls]
    rhs = " + ".join(dict.fromkeys(terms)) if terms else "1"
    formula = f"{spec.y} ~ {rhs}"
    if spec.fe:
        formula += " | " + " + ".join(spec.fe)
    return formula


def _target_coefficient(fit: Any, spec: Spec, *, event_study: bool) -> str:
    names = [str(name) for name in fit.coef().index]
    if not event_study and spec.x in names:
        return spec.x
    if event_study:
        for candidate in ("rel_year::0", "rel_year::0.0"):
            if candidate in names:
                return candidate
        post_periods = [
            name
            for name in names
            if name.startswith("rel_year::")
            and _event_time_from_name(name) is not None
            and _event_time_from_name(name) >= 0
        ]
        if post_periods:
            return sorted(post_periods, key=lambda name: _event_time_from_name(name))[0]
    raise ValueError(f"无法在估计结果中定位目标系数；可用系数: {names}")


def _event_time_from_name(name: str) -> float | None:
    if "::" not in name:
        return None
    try:
        return float(name.rsplit("::", 1)[1])
    except ValueError:
        return None


def _fit_model(
    spec: Spec, panel: pd.DataFrame, *, force_event_study: bool | None = None
) -> tuple[Any, pd.DataFrame, str]:
    event_study = (
        spec.estimator == "event_study"
        if force_event_study is None
        else force_event_study
    )
    data = _prepare_panel(spec, panel, event_study=event_study)
    fit = pf.feols(
        _build_formula(spec, event_study=event_study),
        data=data,
        vcov={"CRV1": spec.cluster},
        seed=int(spec.seed),
    )
    target = _target_coefficient(fit, spec, event_study=event_study)
    return fit, data, target


def _as_float(value: Any) -> float:
    result = float(np.float64(value))
    if not np.isfinite(result):
        raise ValueError("估计结果包含非有限数值")
    return result


def _result_from_fit(
    fit: Any,
    spec: Spec,
    target: str,
    *,
    method: str,
) -> EstimateResult:
    confidence_interval = fit.confint().loc[target]
    beta = _as_float(fit.coef().loc[target])
    standard_error = _as_float(fit.se().loc[target])
    p_value = _as_float(fit.pvalue().loc[target])
    return EstimateResult(
        beta=beta,
        se=standard_error,
        ci=(
            _as_float(confidence_interval.iloc[0]),
            _as_float(confidence_interval.iloc[1]),
        ),
        p=p_value,
        n=int(fit._N),
        method=method,
        spec_id=spec.spec_id,
    )


def estimate(spec: Spec, panel: pd.DataFrame) -> EstimateResult:
    """执行一个已注册规格，并拒绝交错 DiD 的不完整队列输入。"""
    if spec.estimator == "callaway_santanna":
        from shijie.metrics.staggered import estimate_callaway_santanna

        return estimate_callaway_santanna(spec, panel)
    if spec.estimator == "sun_abraham":
        from shijie.metrics.staggered import estimate_sun_abraham

        return estimate_sun_abraham(spec, panel)

    fit, _, target = _fit_model(spec, panel)
    method = "event_study_crv1" if spec.estimator == "event_study" else "feols_crv1"
    return _result_from_fit(fit, spec, target, method=method)


__all__: Sequence[str] = ("estimate", "sample_filter_columns")

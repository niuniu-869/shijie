from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
import pyfixest as pf
from scipy.stats import norm

from shijie.metrics._resampling import cluster_resample


@dataclass(frozen=True)
class RegressionEffect:
    beta: float
    se: float
    p: float


@dataclass(frozen=True)
class MediationResult:
    total_effect: RegressionEffect
    x_to_m: RegressionEffect
    direct_effect: RegressionEffect
    m_to_y: RegressionEffect
    indirect_effect: float
    indirect_se: float
    indirect_p: float
    bootstrap_ci: tuple[float, float]
    n: int
    bootstrap_reps: int
    bootstrap_valid_reps: int
    method: str


def _formula(
    outcome: str,
    predictors: list[str],
    controls: list[str],
    fixed_effects: list[str],
) -> str:
    terms = list(
        dict.fromkeys(
            term for term in [*predictors, *controls] if term != outcome
        )
    )
    formula = f"{outcome} ~ {' + '.join(terms) if terms else '1'}"
    if fixed_effects:
        formula += " | " + " + ".join(dict.fromkeys(fixed_effects))
    return formula


def _coefficient(fit: object, name: str) -> RegressionEffect:
    coefficient_names = [str(value) for value in fit.coef().index]
    if name not in coefficient_names:
        raise ValueError(f"中介回归无法识别系数 {name}；可用系数: {coefficient_names}")
    return RegressionEffect(
        beta=float(fit.coef().loc[name]),
        se=float(fit.se().loc[name]),
        p=float(fit.pvalue().loc[name]),
    )


def _fit_paths(
    data: pd.DataFrame,
    *,
    y: str,
    x: str,
    m: str,
    controls: list[str],
    fe: list[str],
    cluster: str,
    seed: int,
) -> tuple[RegressionEffect, RegressionEffect, RegressionEffect, RegressionEffect, int]:
    fit_total = pf.feols(
        _formula(y, [x], controls, fe),
        data=data,
        vcov={"CRV1": cluster},
        seed=seed,
    )
    fit_mediator = pf.feols(
        _formula(m, [x], controls, fe),
        data=data,
        vcov={"CRV1": cluster},
        seed=seed,
    )
    fit_direct = pf.feols(
        _formula(y, [x, m], controls, fe),
        data=data,
        vcov={"CRV1": cluster},
        seed=seed,
    )
    return (
        _coefficient(fit_total, x),
        _coefficient(fit_mediator, x),
        _coefficient(fit_direct, x),
        _coefficient(fit_direct, m),
        int(fit_total._N),
    )


def mediation_analysis(
    panel: pd.DataFrame,
    *,
    y: str,
    x: str,
    m: str,
    controls: list[str],
    fe: list[str],
    cluster: str,
    seed: int = 20260722,
    bootstrap_reps: int = 199,
) -> MediationResult:
    """估计总效应、a 路径、直接效应、b 路径和间接效应。

    不能证明什么：同期中介回归不等于因果中介分解；M 与 Y 之间的混淆未被处理；
    报告时口径最多到「与 M 渠道一致」，不许写成「通过 M 起作用」。
    """

    if bootstrap_reps < 30:
        raise ValueError("中介检验的聚类 bootstrap 至少需要 30 次重复")
    required = set([y, x, m, cluster, *controls, *fe])
    missing = sorted(required - set(panel.columns))
    if missing:
        raise ValueError(f"中介检验缺少字段: {missing}")
    data = panel.dropna(subset=sorted(required)).copy()
    if data.empty:
        raise ValueError("中介检验在删除缺失值后没有可估计样本")
    if data[cluster].nunique() < 2:
        raise ValueError("中介检验的聚类标准误至少需要两个聚类")

    total, x_to_m, direct, m_to_y, n = _fit_paths(
        data,
        y=y,
        x=x,
        m=m,
        controls=controls,
        fe=fe,
        cluster=cluster,
        seed=seed,
    )
    indirect = float(x_to_m.beta * m_to_y.beta)
    indirect_se = float(
        np.sqrt(
            (m_to_y.beta**2) * (x_to_m.se**2)
            + (x_to_m.beta**2) * (m_to_y.se**2)
        )
    )
    if indirect_se <= 1e-12:
        indirect_p = 1.0 if abs(indirect) <= 1e-12 else 0.0
    else:
        indirect_p = float(2.0 * norm.sf(abs(indirect / indirect_se)))

    rng = np.random.default_rng(seed)
    bootstrap_indirect: list[float] = []
    for _ in range(bootstrap_reps):
        sampled = cluster_resample(
            data,
            cluster,
            rng,
        )
        try:
            _, sampled_x_to_m, _, sampled_m_to_y, _ = _fit_paths(
                sampled,
                y=y,
                x=x,
                m=m,
                controls=controls,
                fe=fe,
                cluster=cluster,
                seed=seed,
            )
        except (ValueError, RuntimeError, np.linalg.LinAlgError):
            continue
        bootstrap_indirect.append(sampled_x_to_m.beta * sampled_m_to_y.beta)

    minimum_valid = max(30, bootstrap_reps // 2)
    if len(bootstrap_indirect) < minimum_valid:
        raise ValueError(
            "中介检验的有效 bootstrap 重复不足；请增加聚类数量或检查变量变异"
        )
    lower, upper = np.quantile(bootstrap_indirect, [0.025, 0.975])
    method = "three_equation_sobel_delta_cluster_bootstrap"
    if len(bootstrap_indirect) != bootstrap_reps:
        method += f"_partial_{len(bootstrap_indirect)}of{bootstrap_reps}"
    return MediationResult(
        total_effect=total,
        x_to_m=x_to_m,
        direct_effect=direct,
        m_to_y=m_to_y,
        indirect_effect=indirect,
        indirect_se=indirect_se,
        indirect_p=indirect_p,
        bootstrap_ci=(float(lower), float(upper)),
        n=n,
        bootstrap_reps=bootstrap_reps,
        bootstrap_valid_reps=len(bootstrap_indirect),
        method=method,
    )


__all__ = ["MediationResult", "RegressionEffect", "mediation_analysis"]

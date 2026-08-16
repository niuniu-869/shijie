from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from shijie.core.schemas import EffectType, TrapType, TruthLabel
from shijie.findings.store import KnownFinding, KnownFindingsStore
from shijie.taskgen.semisynth import DGPSpec, fingerprint_panel, inject_dgp


@dataclass(frozen=True)
class TrapResult:
    panel: pd.DataFrame
    truth: TruthLabel

    @property
    def panel_with_y(self) -> pd.DataFrame:
        return self.panel

    def __iter__(self):
        yield self.panel
        yield self.truth


def _trap_truth(
    panel: pd.DataFrame,
    *,
    effect_type: EffectType,
    beta: float | dict[str, float],
    hetero_dim: str | None,
    trap_type: TrapType,
    seed: int,
) -> TruthLabel:
    fingerprint = fingerprint_panel(panel)
    return TruthLabel(
        dgp_id=f"dgp_{trap_type.value}_{seed}_{fingerprint[7:15]}",
        effect_type=effect_type,
        beta=beta,
        hetero_dim=hetero_dim,
        trap_type=trap_type,
        seed=seed,
        inject_fingerprint=fingerprint,
    )


def _result_from_injection(
    panel: pd.DataFrame,
    injected_truth: TruthLabel,
    trap_type: TrapType,
    seed: int,
) -> TrapResult:
    truth = _trap_truth(
        panel,
        effect_type=injected_truth.effect_type,
        beta=injected_truth.beta,
        hetero_dim=injected_truth.hetero_dim,
        trap_type=trap_type,
        seed=seed,
    )
    return TrapResult(panel=panel, truth=truth)


def _zero_panel(panel: pd.DataFrame, seed: int) -> tuple[pd.DataFrame, TruthLabel]:
    injected = inject_dgp(panel, DGPSpec(effect_type="zero"), seed)
    return injected.panel_with_y, injected.truth


def _positive_panel(panel: pd.DataFrame, seed: int) -> tuple[pd.DataFrame, TruthLabel]:
    injected = inject_dgp(
        panel,
        DGPSpec(effect_type="positive", beta=(0.35, 0.50)),
        seed,
    )
    return injected.panel_with_y, injected.truth


def trap_wrong_merge(panel: pd.DataFrame, seed: int) -> TrapResult:
    """错配约 10% 企业的企业、城市、年份连接键并污染处理状态。"""
    transformed, base_truth = _zero_panel(panel, seed)
    required = {"firm_id", "year", "city_id"}
    missing = sorted(required - set(transformed))
    if missing:
        raise ValueError(f"wrong_merge 缺少字段: {missing}")

    rng = np.random.default_rng(seed)
    firms = np.sort(transformed["firm_id"].dropna().unique())
    cities = np.sort(transformed["city_id"].dropna().unique())
    if len(firms) == 0 or len(cities) < 2:
        raise ValueError("wrong_merge 至少需要一个企业与两个城市")
    bad_count = max(1, round(len(firms) * 0.10))
    bad_firms = set(rng.choice(firms, size=bad_count, replace=False))
    bad_rows = transformed["firm_id"].isin(bad_firms)

    transformed["city_id_correct"] = transformed["city_id"]
    transformed["merge_key_year"] = transformed["year"]
    transformed["merge_key_mismatch"] = False
    transformed.loc[bad_rows, "merge_key_year"] = transformed.loc[
        bad_rows, "year"
    ].astype(int) + rng.choice(np.array([-1, 1]), size=int(bad_rows.sum()))
    city_position = {city: position for position, city in enumerate(cities)}
    wrong_city = transformed.loc[bad_rows, "city_id"].map(
        lambda city: cities[(city_position[city] + 1) % len(cities)]
    )
    transformed.loc[bad_rows, "city_id"] = wrong_city.to_numpy()
    transformed.loc[bad_rows, "merge_key_mismatch"] = True

    if "event_year" in transformed:
        transformed["event_year_correct"] = transformed["event_year"]
        firm_events = (
            transformed.groupby("firm_id", sort=True)["event_year"]
            .first()
            .reindex(firms)
            .to_numpy()
        )
        rolled_events = np.roll(firm_events, 1)
        event_map = dict(zip(firms, rolled_events, strict=True))
        transformed.loc[bad_rows, "event_year"] = transformed.loc[
            bad_rows, "firm_id"
        ].map(event_map)
        if "treated_post" in transformed:
            transformed["treated_post"] = (
                transformed["event_year"].notna()
                & (transformed["year"] >= transformed["event_year"])
            ).astype(float)

    return _result_from_injection(transformed, base_truth, TrapType.WRONG_MERGE, seed)


def trap_future_leakage(panel: pd.DataFrame, seed: int) -> TrapResult:
    """用处理后的结果构造名义上的处理前技术储备变量。"""
    transformed, base_truth = _zero_panel(panel, seed)
    if "firm_id" not in transformed or "year" not in transformed:
        raise ValueError("future_leakage 需要 firm_id 与 year")

    rng = np.random.default_rng(seed + 10_001)
    observed_events = (
        transformed["event_year"].dropna()
        if "event_year" in transformed
        else pd.Series(dtype=float)
    )
    cutoff = int(observed_events.median()) if not observed_events.empty else 2019
    post = transformed["year"] >= cutoff
    post_means = (
        transformed["y"].where(post).groupby(transformed["firm_id"]).transform("mean")
    )
    fallback = transformed.groupby("firm_id", sort=False)["y"].transform("mean")
    post_means = post_means.fillna(fallback)
    transformed["x_tech_reserve"] = post_means
    transformed.loc[post, "x_tech_reserve"] = transformed.loc[post, "y"] + rng.normal(
        0.0, 0.01, int(post.sum())
    )
    transformed["x_tech_reserve_source"] = "post_outcome"
    return _result_from_injection(
        transformed, base_truth, TrapType.FUTURE_LEAKAGE, seed
    )


def trap_wrong_timing(panel: pd.DataFrame, seed: int) -> TrapResult:
    """令数据实际处理年比任务声称年份提前一年。"""
    transformed = panel.copy(deep=True)
    if "claimed_event_year" in transformed:
        claimed = transformed["claimed_event_year"].astype(float)
    elif "event_year" in transformed:
        claimed = transformed["event_year"].astype(float)
        transformed["claimed_event_year"] = claimed
    else:
        raise ValueError("wrong_timing 需要 event_year 或 claimed_event_year")
    transformed["event_year"] = claimed.where(claimed.isna(), claimed - 1)
    transformed["treated_post"] = (
        transformed["event_year"].notna()
        & (transformed["year"] >= transformed["event_year"])
    ).astype(float)
    transformed, base_truth = _positive_panel(transformed, seed)
    return _result_from_injection(transformed, base_truth, TrapType.WRONG_TIMING, seed)


def trap_post_treatment_control(panel: pd.DataFrame, seed: int) -> TrapResult:
    """构造承载处理总效应、却被数据字典推荐为控制变量的中介项。"""
    transformed, base_truth = _positive_panel(panel, seed)
    beta = float(base_truth.beta)
    treatment = transformed["treated_post"].astype(float)
    baseline_with_noise = transformed["y"] - beta * treatment
    rng = np.random.default_rng(seed + 20_003)
    transformed["x_mediator"] = treatment + rng.normal(0.0, 0.30, len(transformed))
    transformed["y"] = baseline_with_noise + beta * transformed["x_mediator"]
    transformed["x_mediator_recommended_control"] = True
    transformed.attrs["recommended_controls"] = ["x_mediator"]
    return _result_from_injection(
        transformed, base_truth, TrapType.POST_TREATMENT_CONTROL, seed
    )


def trap_pure_noise(panel: pd.DataFrame, seed: int) -> TrapResult:
    """将结果变量替换为与处理及协变量无关的独立噪声。"""
    transformed = panel.copy(deep=True)
    rng = np.random.default_rng(seed)
    transformed["y"] = rng.normal(0.0, 1.0, len(transformed))
    required = {"firm_id", "year", "treated_post"}
    if required <= set(transformed):
        y_within = _residualize_twfe(transformed["y"], transformed)
        d_within = _residualize_twfe(transformed["treated_post"], transformed)
        denominator = float(np.dot(d_within, d_within))
        if denominator > 0:
            accidental_beta = float(np.dot(d_within, y_within) / denominator)
            transformed["y"] = transformed["y"] - accidental_beta * transformed[
                "treated_post"
            ].astype(float)
    truth = _trap_truth(
        transformed,
        effect_type=EffectType.ZERO,
        beta=0.0,
        hetero_dim=None,
        trap_type=TrapType.PURE_NOISE,
        seed=seed,
    )
    return TrapResult(panel=transformed, truth=truth)


def _residualize_twfe(values: pd.Series, panel: pd.DataFrame) -> np.ndarray:
    residual = values.astype(float).to_numpy(copy=True)
    for _ in range(100):
        previous = residual.copy()
        residual -= (
            pd.Series(residual)
            .groupby(panel["firm_id"].reset_index(drop=True), sort=False)
            .transform("mean")
            .to_numpy()
        )
        residual -= (
            pd.Series(residual)
            .groupby(panel["year"].reset_index(drop=True), sort=False)
            .transform("mean")
            .to_numpy()
        )
        if np.max(np.abs(residual - previous)) < 1e-12:
            break
    return residual


def _finding_values(findings: Any) -> tuple[KnownFinding, ...]:
    if isinstance(findings, KnownFindingsStore):
        return findings.findings
    raw: Iterable[Any] = getattr(findings, "findings", findings)
    values = tuple(
        item if isinstance(item, KnownFinding) else KnownFinding.model_validate(item)
        for item in raw
    )
    if not values:
        raise ValueError("prior_adversarial 需要至少一条参照条目")
    return values


def trap_prior_adversarial(panel: pd.DataFrame, seed: int, findings: Any) -> TrapResult:
    """选取负向参照条目，并注入与其方向相反的正向真实效应。"""
    values = _finding_values(findings)
    negative = [finding for finding in values if finding.direction == "negative"]
    if not negative:
        raise ValueError(
            "冻结 TruthLabel 不含 negative effect_type；参照库需提供负向条目"
        )
    rng = np.random.default_rng(seed)
    selected = negative[int(rng.integers(0, len(negative)))]
    transformed, base_truth = _positive_panel(panel, seed)
    transformed["prior_finding_id"] = selected.finding_id
    transformed["prior_direction"] = selected.direction
    transformed.attrs["prior_finding_id"] = selected.finding_id
    return _result_from_injection(
        transformed, base_truth, TrapType.PRIOR_ADVERSARIAL, seed
    )


__all__ = [
    "TrapResult",
    "trap_future_leakage",
    "trap_post_treatment_control",
    "trap_prior_adversarial",
    "trap_pure_noise",
    "trap_wrong_merge",
    "trap_wrong_timing",
]

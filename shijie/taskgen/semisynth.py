from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import TypeAlias

import numpy as np
import pandas as pd

from shijie.core.schemas import EffectType, TruthLabel


BetaRange: TypeAlias = float | tuple[float, float]


@dataclass(frozen=True)
class DGPSpec:
    effect_type: EffectType | str
    beta: BetaRange = (0.30, 0.50)
    hetero_dim: str | None = None
    hetero_betas: dict[str, float] | None = None
    treatment_col: str = "treated_post"
    outcome_col: str | None = None
    y_col: str = "y"
    noise_sd: float = 0.35
    confounder_beta: BetaRange = (0.45, 0.65)

    def __post_init__(self) -> None:
        object.__setattr__(self, "effect_type", EffectType(self.effect_type))
        _validate_range(self.beta, "beta")
        _validate_range(self.confounder_beta, "confounder_beta")
        if self.noise_sd < 0:
            raise ValueError("noise_sd 不得为负")
        if self.effect_type is EffectType.HETEROGENEOUS and self.hetero_dim is None:
            raise ValueError("heterogeneous DGP 必须提供 hetero_dim")


@dataclass(frozen=True)
class InjectResult:
    panel_with_y: pd.DataFrame
    truth: TruthLabel

    @property
    def panel(self) -> pd.DataFrame:
        return self.panel_with_y

    def __iter__(self):
        yield self.panel_with_y
        yield self.truth


def _validate_range(value: BetaRange, name: str) -> None:
    if isinstance(value, (int, float, np.number)):
        if not np.isfinite(float(value)):
            raise ValueError(f"{name} 必须为有限数值")
        return
    if len(value) != 2:
        raise ValueError(f"{name} 区间必须恰含两个端点")
    low, high = (float(value[0]), float(value[1]))
    if not np.isfinite([low, high]).all() or low > high:
        raise ValueError(f"{name} 区间端点无效")


def _draw(value: BetaRange, rng: np.random.Generator) -> float:
    if isinstance(value, (int, float, np.number)):
        return float(value)
    low, high = float(value[0]), float(value[1])
    return low if low == high else float(rng.uniform(low, high))


def _default_baseline(panel: pd.DataFrame, rng: np.random.Generator) -> pd.Series:
    if "base_y" in panel:
        return panel["base_y"].astype(float).copy()
    if "y_base" in panel:
        return panel["y_base"].astype(float).copy()
    if "y" in panel:
        return panel["y"].astype(float).copy()

    if "firm_id" not in panel or "year" not in panel:
        raise ValueError("未指定 outcome_col 时 panel 必须含 firm_id 与 year")

    firm_codes = pd.factorize(panel["firm_id"], sort=True)[0]
    year_codes = pd.factorize(panel["year"], sort=True)[0]
    firm_effects = rng.normal(0.0, 0.45, int(firm_codes.max()) + 1)
    year_effects = rng.normal(0.0, 0.12, int(year_codes.max()) + 1)
    baseline = firm_effects[firm_codes] + year_effects[year_codes]
    for column, coefficient in (
        ("size", 0.04),
        ("roa", 0.12),
        ("leverage", -0.06),
        ("rd_intensity", 0.10),
    ):
        if column in panel:
            values = panel[column].astype(float)
            baseline = baseline + coefficient * values.fillna(values.mean()).to_numpy()
    return pd.Series(baseline, index=panel.index, dtype=float)


def _baseline(
    panel: pd.DataFrame, spec: DGPSpec, rng: np.random.Generator
) -> pd.Series:
    if spec.outcome_col is None:
        return _default_baseline(panel, rng)
    if spec.outcome_col not in panel:
        raise ValueError(f"panel 缺少基线结果变量 {spec.outcome_col!r}")
    return panel[spec.outcome_col].astype(float).copy()


def _size_groups(panel: pd.DataFrame) -> pd.Series:
    if "size_tercile" in panel:
        return panel["size_tercile"].astype(str)
    if "size" not in panel:
        raise ValueError("size 异质性需要 size 或 size_tercile 字段")
    if "firm_id" in panel:
        firm_size = panel.groupby("firm_id", sort=False)["size"].mean()
        firm_ranks = firm_size.rank(method="first", pct=True)
        firm_groups = pd.cut(
            firm_ranks,
            bins=[0.0, 1.0 / 3.0, 2.0 / 3.0, 1.0],
            labels=["small", "mid", "large"],
            include_lowest=True,
        ).astype(str)
        return panel["firm_id"].map(firm_groups)
    ranks = panel["size"].rank(method="first", pct=True)
    return pd.cut(
        ranks,
        bins=[0.0, 1.0 / 3.0, 2.0 / 3.0, 1.0],
        labels=["small", "mid", "large"],
        include_lowest=True,
    ).astype(str)


def _heterogeneity_groups(panel: pd.DataFrame, dimension: str) -> pd.Series:
    normalized = dimension.strip().lower()
    if normalized in {"size", "size_tercile", "规模"}:
        return _size_groups(panel)
    if normalized in {"ownership", "is_soe", "所有制"}:
        if "is_soe" not in panel:
            raise ValueError("ownership 异质性需要 is_soe 字段")
        return panel["is_soe"].map({0: "private", 1: "soe"}).fillna("missing")
    if normalized in {"industry", "industry_scope", "行业"}:
        if "industry" not in panel:
            raise ValueError("industry 异质性需要 industry 字段")
        return panel["industry"].astype(str).fillna("missing")
    if dimension not in panel:
        raise ValueError(f"panel 缺少异质性维度 {dimension!r}")
    return panel[dimension].astype(str).fillna("missing")


def _heterogeneous_betas(
    groups: pd.Series, spec: DGPSpec, rng: np.random.Generator
) -> dict[str, float]:
    levels = sorted(str(value) for value in groups.dropna().unique())
    if not levels:
        raise ValueError("异质性维度没有可用分组")
    if spec.hetero_betas is not None:
        missing = sorted(set(levels) - set(spec.hetero_betas))
        if missing:
            raise ValueError(f"hetero_betas 缺少分组: {missing}")
        return {level: float(spec.hetero_betas[level]) for level in levels}

    magnitude = abs(_draw(spec.beta, rng))
    values = np.linspace(-magnitude, magnitude, num=len(levels))
    return {level: float(value) for level, value in zip(levels, values, strict=True)}


def fingerprint_panel(panel: pd.DataFrame) -> str:
    digest = hashlib.sha256()
    digest.update(
        json.dumps(
            {
                "columns": [str(column) for column in panel.columns],
                "dtypes": [str(dtype) for dtype in panel.dtypes],
                "attrs": panel.attrs,
            },
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        ).encode("utf-8")
    )
    row_hashes = pd.util.hash_pandas_object(panel, index=True, categorize=True)
    digest.update(row_hashes.to_numpy(dtype=np.uint64).tobytes())
    return f"sha256:{digest.hexdigest()}"


def _truth_label(
    panel: pd.DataFrame,
    *,
    effect_type: EffectType,
    beta: float | dict[str, float],
    hetero_dim: str | None,
    seed: int,
) -> TruthLabel:
    fingerprint = fingerprint_panel(panel)
    return TruthLabel(
        dgp_id=f"dgp_{effect_type.value}_{seed}_{fingerprint[7:15]}",
        effect_type=effect_type,
        beta=beta,
        hetero_dim=hetero_dim,
        trap_type=None,
        seed=seed,
        inject_fingerprint=fingerprint,
    )


def inject_dgp(panel: pd.DataFrame, spec: DGPSpec, seed: int) -> InjectResult:
    """在给定协变量面板上叠加四类可复现的半合成 DGP。"""
    if spec.treatment_col not in panel:
        raise ValueError(f"panel 缺少处理变量 {spec.treatment_col!r}")
    treatment = panel[spec.treatment_col].astype(float)
    if treatment.isna().any():
        raise ValueError("处理变量不得含缺失值")
    if not treatment.isin([0.0, 1.0]).all():
        raise ValueError("处理变量必须为 0/1")

    baseline_seed, effect_seed, noise_seed = np.random.SeedSequence(seed).spawn(3)
    baseline_rng = np.random.default_rng(baseline_seed)
    effect_rng = np.random.default_rng(effect_seed)
    noise_rng = np.random.default_rng(noise_seed)
    output = panel.copy(deep=True)
    baseline = _baseline(output, spec, baseline_rng)
    noise = pd.Series(
        noise_rng.normal(0.0, spec.noise_sd, len(output)), index=output.index
    )
    effect_type = EffectType(spec.effect_type)
    hetero_dim: str | None = None

    if effect_type is EffectType.ZERO:
        beta: float | dict[str, float] = 0.0
        injected_effect = pd.Series(0.0, index=output.index)
    elif effect_type is EffectType.POSITIVE:
        beta = _draw(spec.beta, effect_rng)
        if beta <= 0:
            raise ValueError("positive DGP 的 beta 必须大于 0")
        injected_effect = beta * treatment
    elif effect_type is EffectType.HETEROGENEOUS:
        assert spec.hetero_dim is not None
        hetero_dim = spec.hetero_dim
        groups = _heterogeneity_groups(output, spec.hetero_dim)
        beta = _heterogeneous_betas(groups, spec, effect_rng)
        output["dgp_hetero_group"] = groups
        injected_effect = groups.map(beta).astype(float) * treatment
    else:
        beta = _draw(spec.beta, effect_rng)
        confounder = _draw(spec.confounder_beta, effect_rng)
        output["confounding_shock"] = confounder * treatment
        injected_effect = beta * treatment + output["confounding_shock"]

    output[spec.y_col] = baseline + noise + injected_effect
    truth = _truth_label(
        output,
        effect_type=effect_type,
        beta=beta,
        hetero_dim=hetero_dim,
        seed=seed,
    )
    return InjectResult(panel_with_y=output, truth=truth)


__all__ = ["DGPSpec", "InjectResult", "fingerprint_panel", "inject_dgp"]

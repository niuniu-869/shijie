from __future__ import annotations

import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from io import BytesIO
from numbers import Integral, Real
from typing import Any

import matplotlib
import numpy as np
import pandas as pd

from shijie.core.schemas import RunLimits, Spec
from shijie.metrics.estimate import estimate

matplotlib.use("Agg")
from matplotlib import pyplot as plt  # noqa: E402


@dataclass(frozen=True)
class SpecGrid:
    base_spec: Spec
    controls: tuple[str, ...] | None = None
    windows: tuple[tuple[int, int], ...] | None = None
    fe: tuple[tuple[str, ...], ...] | None = None
    clusters: tuple[str, ...] | None = None
    winsorize: tuple[float, ...] | None = None
    outcomes: tuple[str, ...] | None = None
    max_specs: int = 200


@dataclass(frozen=True)
class SpecCurveEstimate:
    spec_id: str
    beta: float
    se: float
    p: float
    controls: tuple[str, ...]
    window: tuple[int, int]
    fe: tuple[str, ...]
    cluster: str
    winsorize: float
    outcome: str


@dataclass(frozen=True)
class SpecCurveResult:
    estimates: tuple[SpecCurveEstimate, ...]
    same_sign_significant_share: float
    median_effect: float
    figure_png: bytes
    total_candidates: int
    seed: int


def _grid_value(grid: SpecGrid | Mapping[str, Any], key: str, default: Any) -> Any:
    if isinstance(grid, SpecGrid):
        value = getattr(grid, key)
        return default if value is None else value
    return grid.get(key, default)


def _base_spec(grid: SpecGrid | Mapping[str, Any]) -> Spec:
    value = grid.base_spec if isinstance(grid, SpecGrid) else grid.get("base_spec")
    if value is None:
        raise ValueError("规格曲线 grid 必须提供 base_spec")
    return value if isinstance(value, Spec) else Spec.model_validate(value)


def _powerset(values: Sequence[str]) -> tuple[tuple[str, ...], ...]:
    unique = tuple(dict.fromkeys(values))
    return tuple(
        combination
        for size in range(len(unique) + 1)
        for combination in itertools.combinations(unique, size)
    )


def _sequence(value: Any) -> tuple[Any, ...] | None:
    if isinstance(value, (str, bytes, bytearray, Mapping)):
        return None
    if not isinstance(value, Sequence):
        return None
    return tuple(value)


def _standard_windows(base: Spec) -> tuple[tuple[int, int], ...]:
    full = (int(base.window.pre_years), int(base.window.post_years))
    compact = (max(1, full[0] - 1), max(1, full[1] - 1))
    return tuple(dict.fromkeys((full, compact)))


def _standard_fe(base: Spec) -> tuple[tuple[str, ...], ...]:
    full = tuple(base.fe)
    candidates = [full]
    if len(full) > 1:
        candidates.extend((value,) for value in full)
    return tuple(dict.fromkeys(candidates))


def _standard_clusters(base: Spec, panel: pd.DataFrame) -> tuple[str, ...]:
    candidates = [base.cluster]
    candidates.extend(
        value
        for value in base.fe
        if value in panel.columns and value.casefold() not in {"year", "quarter", "month"}
    )
    return tuple(dict.fromkeys(candidates))


def _normalize_strings(
    value: Any,
    default: tuple[str, ...],
    *,
    allowed: set[str],
    allow_empty: bool = False,
) -> tuple[str, ...]:
    sequence = _sequence(value)
    if sequence is None or any(not isinstance(item, str) for item in sequence):
        return default
    if not sequence:
        return () if allow_empty else default
    normalized = tuple(dict.fromkeys(item for item in sequence if item in allowed))
    return normalized or default


def _normalize_windows(
    values: Any,
    default: tuple[tuple[int, int], ...],
) -> tuple[tuple[int, int], ...]:
    sequence = _sequence(values)
    if sequence is None:
        return default
    normalized: list[tuple[int, int]] = []
    for value in sequence:
        try:
            if isinstance(value, Mapping):
                window = (int(value["pre_years"]), int(value["post_years"]))
            elif hasattr(value, "pre_years") and hasattr(value, "post_years"):
                window = (int(value.pre_years), int(value.post_years))
            else:
                window = (int(value[0]), int(value[1]))
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        if window[0] >= 0 and window[1] >= 0:
            normalized.append(window)
    return tuple(dict.fromkeys(normalized)) or default


def _normalize_fe(
    value: Any,
    default: tuple[tuple[str, ...], ...],
    *,
    allowed: set[str],
) -> tuple[tuple[str, ...], ...]:
    sequence = _sequence(value)
    if sequence is None:
        return default
    normalized: list[tuple[str, ...]] = []
    for item in sequence:
        fields = _sequence(item)
        if fields is None or any(not isinstance(field, str) for field in fields):
            continue
        if any(field not in allowed for field in fields):
            continue
        normalized.append(tuple(dict.fromkeys(fields)))
    return tuple(dict.fromkeys(normalized)) or default


def _normalize_winsorize(value: Any, default: tuple[float, ...]) -> tuple[float, ...]:
    sequence = _sequence(value)
    if sequence is None:
        return default
    normalized: list[float] = []
    for item in sequence:
        if isinstance(item, bool) or not isinstance(item, Real):
            continue
        candidate = float(item)
        fraction = candidate / 100.0 if candidate > 1.0 else candidate
        if np.isfinite(candidate) and 0.0 <= fraction < 0.5:
            normalized.append(candidate)
    return tuple(dict.fromkeys(normalized)) or default


def _normalize_limit(value: Any, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral) or int(value) <= 0:
        return default
    return min(int(value), RunLimits().max_specs)


def _candidate_specs(
    grid: SpecGrid | Mapping[str, Any],
    seed: int,
    panel: pd.DataFrame,
) -> tuple[list[tuple[Any, ...]], int]:
    base = _base_spec(grid)
    panel_columns = set(panel.columns)
    default_controls = tuple(
        control for control in dict.fromkeys(base.controls) if control in panel_columns
    )
    control_variables = _normalize_strings(
        _grid_value(grid, "controls", default_controls),
        default_controls,
        allowed=set(default_controls),
        allow_empty=True,
    )
    control_sets = _powerset(control_variables)
    windows = _normalize_windows(
        _grid_value(grid, "windows", _standard_windows(base)),
        _standard_windows(base),
    )
    fe_combinations = _normalize_fe(
        _grid_value(grid, "fe", _standard_fe(base)),
        _standard_fe(base),
        allowed=panel_columns,
    )
    default_clusters = _standard_clusters(base, panel)
    clusters = _normalize_strings(
        _grid_value(grid, "clusters", default_clusters),
        default_clusters,
        allowed=panel_columns,
    )
    default_winsorize = tuple(
        dict.fromkeys((float(base.transform.winsorize), 0.0, 1.0, 5.0))
    )
    winsor_values = _normalize_winsorize(
        _grid_value(grid, "winsorize", default_winsorize),
        default_winsorize,
    )
    outcomes = _normalize_strings(
        _grid_value(grid, "outcomes", (base.y,)),
        (base.y,),
        allowed={base.y} & panel_columns,
    )
    if not all((control_sets, fe_combinations, clusters, winsor_values, outcomes)):
        raise ValueError("规格曲线的每个维度都至少需要一个取值")

    candidates = list(
        itertools.product(
            control_sets,
            windows,
            fe_combinations,
            clusters,
            winsor_values,
            outcomes,
        )
    )
    total_candidates = len(candidates)
    max_specs = _normalize_limit(_grid_value(grid, "max_specs", 200), 200)
    if len(candidates) > max_specs:
        rng = np.random.default_rng(seed)
        selected = np.sort(rng.choice(len(candidates), size=max_specs, replace=False))
        candidates = [candidates[int(index)] for index in selected]
    return candidates, total_candidates


def _curve_spec(
    base: Spec,
    candidate: tuple[Any, ...],
    index: int,
    seed: int,
) -> Spec:
    controls, window, fixed_effects, cluster, winsorize, outcome = candidate
    return base.model_copy(
        update={
            "spec_id": f"{base.spec_id}_curve_{index:03d}",
            "y": str(outcome),
            "controls": list(controls),
            "fe": list(fixed_effects),
            "cluster": str(cluster),
            "window": base.window.model_copy(
                update={"pre_years": int(window[0]), "post_years": int(window[1])}
            ),
            "transform": base.transform.model_copy(
                update={"winsorize": float(winsorize)}
            ),
            "seed": int(seed + index),
        }
    )


def _render_curve(estimates: Sequence[SpecCurveEstimate]) -> bytes:
    ordered = sorted(estimates, key=lambda point: point.beta)
    effects = np.asarray([point.beta for point in ordered], dtype=np.float64)
    errors = 1.96 * np.asarray([point.se for point in ordered], dtype=np.float64)
    significant = np.asarray([point.p < 0.05 for point in ordered], dtype=bool)
    positions = np.arange(len(ordered))

    figure, axis = plt.subplots(figsize=(8.0, 4.5), constrained_layout=True)
    axis.errorbar(
        positions,
        effects,
        yerr=errors,
        fmt="none",
        ecolor="#8b929a",
        elinewidth=1.0,
        alpha=0.65,
        capsize=0,
    )
    axis.scatter(
        positions[~significant],
        effects[~significant],
        color="#687078",
        s=22,
        label="p >= 0.05",
        zorder=3,
    )
    axis.scatter(
        positions[significant],
        effects[significant],
        color="#b23a2b",
        s=25,
        label="p < 0.05",
        zorder=3,
    )
    axis.axhline(0.0, color="#202428", linewidth=1.0)
    axis.set_xlabel("Specification rank")
    axis.set_ylabel("Estimate with 95% CI")
    axis.set_xlim(-1, max(len(ordered), 1))
    axis.legend(frameon=False, loc="best")
    axis.spines[["top", "right"]].set_visible(False)

    buffer = BytesIO()
    figure.savefig(
        buffer,
        format="png",
        dpi=144,
        metadata={"Software": "SHIJIE"},
    )
    plt.close(figure)
    return buffer.getvalue()


def run_spec_curve(
    panel: pd.DataFrame,
    grid: SpecGrid | Mapping[str, Any],
    seed: int,
) -> SpecCurveResult:
    """运行受 200 条上限约束的确定性规格曲线。"""
    base = _base_spec(grid)
    candidates, total_candidates = _candidate_specs(grid, seed, panel)
    estimates: list[SpecCurveEstimate] = []

    for index, candidate in enumerate(candidates):
        spec = _curve_spec(base, candidate, index, seed)
        result = estimate(spec, panel)
        estimates.append(
            SpecCurveEstimate(
                spec_id=spec.spec_id,
                beta=float(result.beta),
                se=float(result.se),
                p=float(result.p),
                controls=tuple(spec.controls),
                window=(spec.window.pre_years, spec.window.post_years),
                fe=tuple(spec.fe),
                cluster=spec.cluster,
                winsorize=float(spec.transform.winsorize),
                outcome=spec.y,
            )
        )

    effects = np.asarray([point.beta for point in estimates], dtype=np.float64)
    median_effect = float(np.median(effects))
    reference_sign = float(np.sign(median_effect))
    if reference_sign == 0.0:
        share = 0.0
    else:
        share = float(
            np.mean(
                [
                    np.sign(point.beta) == reference_sign and point.p < 0.05
                    for point in estimates
                ]
            )
        )

    return SpecCurveResult(
        estimates=tuple(estimates),
        same_sign_significant_share=share,
        median_effect=median_effect,
        figure_png=_render_curve(estimates),
        total_candidates=total_candidates,
        seed=int(seed),
    )


__all__ = [
    "SpecCurveEstimate",
    "SpecCurveResult",
    "SpecGrid",
    "run_spec_curve",
]

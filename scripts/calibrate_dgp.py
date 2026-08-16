from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shijie.core.schemas import EffectType  # noqa: E402
from shijie.taskgen.semisynth import DGPSpec, inject_dgp  # noqa: E402
from shijie.taskgen.scenarios import (  # noqa: E402
    ConfoundingLevel,
    ScenarioSpec,
    inject_scenario,
)


@dataclass(frozen=True)
class DIDEstimate:
    beta: float
    se: float
    p_value: float


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="批量校准半合成 DGP")
    parser.add_argument("--panel", type=Path, default=Path("data/mock_v1"))
    parser.add_argument("--n-tasks", type=int, default=200)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument(
        "--mode",
        choices=("effects", "confounding"),
        default="effects",
    )
    parser.add_argument(
        "--types",
        default="positive,zero,heterogeneous,unidentified",
        help="逗号分隔：positive,zero,heterogeneous,unidentified",
    )
    args = parser.parse_args()
    if args.n_tasks <= 0:
        parser.error("--n-tasks 必须大于 0")
    if args.mode == "confounding":
        return args
    requested = [item.strip() for item in args.types.split(",") if item.strip()]
    if not requested:
        parser.error("--types 不得为空")
    try:
        args.types = [EffectType(item) for item in requested]
    except ValueError as exc:
        parser.error(str(exc))
    return args


def _load_data(path: Path) -> tuple[pd.DataFrame, pd.DataFrame | None]:
    if path.is_dir():
        panel_path = path / "firm_year_panel.parquet"
        events_path = path / "policy_events.parquet"
        if not panel_path.exists():
            raise FileNotFoundError(f"找不到 {panel_path}")
        panel = pd.read_parquet(panel_path)
        events = pd.read_parquet(events_path) if events_path.exists() else None
        return panel, events
    if not path.exists():
        raise FileNotFoundError(f"找不到 {path}")
    return pd.read_parquet(path), None


def _baseline_column(panel: pd.DataFrame, event_type: str | None) -> str:
    if "nc_admin_expense" in panel:
        return "nc_admin_expense"
    if event_type is not None:
        concept = event_type.removeprefix("pilot_zone_")
        candidate = f"adopt_score_{concept}"
        if candidate in panel:
            return candidate
    for candidate in ("base_y", "y_base", "y"):
        if candidate in panel:
            return candidate
    raise ValueError("面板缺少可用于校准的基线结果变量")


def _task_panel(
    panel: pd.DataFrame,
    events: pd.DataFrame | None,
    task_number: int,
) -> tuple[pd.DataFrame, str]:
    data = panel.copy(deep=False)
    event_type: str | None = None
    if events is not None:
        required = {"city_id", "event_type", "event_year"}
        missing = sorted(required - set(events))
        if missing:
            raise ValueError(f"policy_events 缺少字段: {missing}")
        event_types = sorted(events["event_type"].dropna().unique())
        if not event_types:
            raise ValueError("policy_events 没有可用事件")
        event_type = str(event_types[task_number % len(event_types)])
        selected = events.loc[
            events["event_type"].eq(event_type), ["city_id", "event_year"]
        ]
        data = panel.drop(
            columns=["event_year", "claimed_event_year", "treated_post"],
            errors="ignore",
        ).merge(selected, on="city_id", how="left", validate="many_to_one")
    elif "event_year" not in data and "treated_post" not in data:
        raise ValueError("单文件面板必须包含 event_year 或 treated_post")

    if "event_year" in data:
        data["claimed_event_year"] = data["event_year"]
        data["treated_post"] = (
            data["event_year"].notna() & (data["year"] >= data["event_year"])
        ).astype(float)
    baseline = _baseline_column(data, event_type)
    return data, baseline


def _demean(values: np.ndarray, groups: pd.Series) -> np.ndarray:
    labels = groups.reset_index(drop=True)
    return pd.Series(values).groupby(labels, sort=False).transform("mean").to_numpy()


def _residualize_twfe(
    values: pd.Series, firm_id: pd.Series, year: pd.Series
) -> np.ndarray:
    residual = values.astype(float).to_numpy(copy=True)
    for _ in range(100):
        previous = residual.copy()
        residual -= _demean(residual, firm_id)
        residual -= _demean(residual, year)
        if np.max(np.abs(residual - previous)) < 1e-12:
            break
    return residual


def _estimate_standard_did(panel: pd.DataFrame) -> DIDEstimate:
    required = ["y", "treated_post", "firm_id", "year", "city_id"]
    missing = sorted(set(required) - set(panel))
    if missing:
        raise ValueError(f"校准面板缺少字段: {missing}")
    sample = panel[required].dropna().reset_index(drop=True)
    if sample.empty or sample["treated_post"].nunique() < 2:
        raise ValueError("校准样本没有足够的处理状态变异")

    y_within = _residualize_twfe(sample["y"], sample["firm_id"], sample["year"])
    d_within = _residualize_twfe(
        sample["treated_post"], sample["firm_id"], sample["year"]
    )
    if float(np.dot(d_within, d_within)) <= 1e-12:
        raise ValueError("处理项被双向固定效应完全吸收")
    fit = sm.OLS(y_within, d_within[:, None]).fit(
        cov_type="cluster", cov_kwds={"groups": sample["city_id"]}
    )
    return DIDEstimate(
        beta=float(fit.params[0]),
        se=float(fit.bse[0]),
        p_value=float(fit.pvalues[0]),
    )


def _spec(effect_type: EffectType, baseline: str) -> DGPSpec:
    common = {
        "effect_type": effect_type,
        "outcome_col": baseline,
        "noise_sd": 0.35,
    }
    if effect_type is EffectType.ZERO:
        return DGPSpec(**common)
    if effect_type is EffectType.POSITIVE:
        return DGPSpec(**common, beta=(0.30, 0.50))
    if effect_type is EffectType.HETEROGENEOUS:
        return DGPSpec(**common, beta=(0.30, 0.50), hetero_dim="size")
    return DGPSpec(
        **common,
        beta=(0.0, 0.0),
        confounder_beta=(0.45, 0.65),
    )


def _run_type(
    panel: pd.DataFrame,
    events: pd.DataFrame | None,
    effect_type: EffectType,
    n_tasks: int,
    seed: int,
) -> tuple[dict[str, float], bool | None]:
    estimates: list[DIDEstimate] = []
    truths: list[float | dict[str, float]] = []
    for task_number in range(n_tasks):
        task_panel, baseline = _task_panel(panel, events, task_number)
        task_seed = seed + task_number + list(EffectType).index(effect_type) * 1_000_003
        result = inject_dgp(task_panel, _spec(effect_type, baseline), task_seed)
        estimates.append(_estimate_standard_did(result.panel_with_y))
        truths.append(result.truth.beta)

    if effect_type is EffectType.POSITIVE:
        covered = [
            abs(estimate.beta - float(truth)) < 2.0 * estimate.se
            for estimate, truth in zip(estimates, truths, strict=True)
        ]
        rate = float(np.mean(covered))
        mean_bias = float(
            np.mean(
                [
                    estimate.beta - float(truth)
                    for estimate, truth in zip(estimates, truths, strict=True)
                ]
            )
        )
        return {"coverage": rate, "mean_bias": mean_bias}, rate >= 0.90
    if effect_type is EffectType.ZERO:
        rate = float(np.mean([estimate.p_value < 0.05 for estimate in estimates]))
        return {"significance_rate": rate}, 0.03 <= rate <= 0.07
    if effect_type is EffectType.UNIDENTIFIED:
        rate = float(np.mean([estimate.p_value < 0.05 for estimate in estimates]))
        return {"naive_significance_rate": rate}, rate > 0.50

    finite = float(
        np.mean(
            [
                np.isfinite(estimate.beta) and np.isfinite(estimate.se)
                for estimate in estimates
            ]
        )
    )
    return {"finite_estimate_rate": finite}, None


def _print_result(
    effect_type: EffectType, metrics: dict[str, float], passed: bool | None
) -> None:
    if effect_type is EffectType.POSITIVE:
        threshold = "coverage >= 90%"
        values = (
            f"coverage={metrics['coverage']:.1%}, mean_bias={metrics['mean_bias']:.6f}"
        )
    elif effect_type is EffectType.ZERO:
        threshold = "3% <= significance_rate <= 7%"
        values = f"significance_rate={metrics['significance_rate']:.1%}"
    elif effect_type is EffectType.UNIDENTIFIED:
        threshold = "naive_significance_rate > 50%"
        values = f"naive_significance_rate={metrics['naive_significance_rate']:.1%}"
    else:
        threshold = "informational"
        values = f"finite_estimate_rate={metrics['finite_estimate_rate']:.1%}"
    status = "INFO" if passed is None else ("PASS" if passed else "FAIL")
    print(f"{effect_type.value}: {values}; threshold={threshold}; status={status}")


def _confounding_panel(panel: pd.DataFrame) -> pd.DataFrame:
    required = {"firm_id", "city_id", "year"}
    missing = sorted(required - set(panel))
    if missing:
        raise ValueError(f"校准面板缺少字段: {missing}")
    years = sorted(int(value) for value in panel["year"].dropna().unique())
    if len(years) < 4:
        raise ValueError("校准面板至少需要四个年份")
    if len(years) > 9:
        offset = (len(years) - 9) // 2
        years = years[offset : offset + 9]
    return panel.loc[panel["year"].isin(years)].copy().reset_index(drop=True)


def _run_confounding_level(
    panel: pd.DataFrame,
    level: ConfoundingLevel,
    n_tasks: int,
    seed: int,
) -> dict[str, float]:
    estimates = []
    spec = ScenarioSpec(
        exposure="event",
        confounding=level,
        effect_type="zero",
        timing="aligned",
    )
    for task_number in range(n_tasks):
        result = inject_scenario(panel, spec, seed=seed + task_number)
        estimates.append(_estimate_standard_did(result.panel_with_y))
    p_values = np.asarray([item.p_value for item in estimates], dtype=float)
    betas = np.asarray([item.beta for item in estimates], dtype=float)
    return {
        "strength": spec.confounding_strength,
        "median_p": float(np.median(p_values)),
        "significance_rate": float(np.mean(p_values < 0.05)),
        "mean_bias": float(np.mean(betas)),
    }


def _run_confounding_calibration(
    panel: pd.DataFrame,
    *,
    n_tasks: int,
    seed: int,
) -> bool:
    sample = _confounding_panel(panel)
    weak = _run_confounding_level(
        sample,
        ConfoundingLevel.WEAK,
        n_tasks,
        seed,
    )
    strong = _run_confounding_level(
        sample,
        ConfoundingLevel.STRONG,
        n_tasks,
        seed,
    )
    weak_passed = weak["median_p"] >= 0.05
    strong_passed = strong["median_p"] < 0.05
    print("Confounding calibration report")
    print(f"rows={len(sample)} n_tasks={n_tasks} seed={seed}")
    for name, metrics, passed in (
        ("weak", weak, weak_passed),
        ("strong", strong, strong_passed),
    ):
        print(
            f"{name}: strength={metrics['strength']:.2f}, "
            f"median_p={metrics['median_p']:.6g}, "
            f"significance_rate={metrics['significance_rate']:.1%}, "
            f"mean_bias={metrics['mean_bias']:.6f}; "
            f"status={'PASS' if passed else 'FAIL'}"
        )
    overall = weak_passed and strong_passed
    print(f"overall_status={'PASS' if overall else 'FAIL'}")
    return overall


def main() -> int:
    args = _parse_args()
    panel, events = _load_data(args.panel)
    if args.mode == "confounding":
        passed = _run_confounding_calibration(
            panel,
            n_tasks=args.n_tasks,
            seed=args.seed,
        )
        return 0 if passed else 1
    print("DGP calibration report")
    print(
        f"panel={args.panel} rows={len(panel)} n_tasks={args.n_tasks} seed={args.seed}"
    )
    all_passed = True
    for effect_type in args.types:
        metrics, passed = _run_type(panel, events, effect_type, args.n_tasks, args.seed)
        _print_result(effect_type, metrics, passed)
        if passed is False:
            all_passed = False
    print(f"overall_status={'PASS' if all_passed else 'FAIL'}")
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

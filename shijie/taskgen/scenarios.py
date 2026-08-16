from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pandas as pd
import yaml

from shijie.core.schemas import EffectType, TruthLabel
from shijie.taskgen.semisynth import InjectResult, fingerprint_panel


SCENARIO_SET_ID = "gate-c-v1.1"

# Calibration lock. These values were selected with:
# env -u DEEPSEEK_API_KEY .venv/bin/python scripts/calibrate_dgp.py \
#   --mode confounding --panel data/mock_v1 --n-tasks 20 --seed 7
# The weak setting has median p > 0.05; the strong setting has median p < 0.05.
# They are benchmark calibration values and must not be changed without a new card.
WEAK_CONFOUNDING = 0.05
STRONG_CONFOUNDING = 0.30


class ExposureMode(str, Enum):
    EVENT = "event"
    CONTINUOUS = "continuous"


class ConfoundingLevel(str, Enum):
    WEAK = "weak"
    STRONG = "strong"


class TimingMode(str, Enum):
    ALIGNED = "aligned"
    STAGGERED = "staggered"


@dataclass(frozen=True)
class ScenarioSpec:
    exposure: ExposureMode | str
    confounding: ConfoundingLevel | str
    effect_type: EffectType | str
    timing: TimingMode | str
    effect_size: float = 0.40
    noise_sd: float = 0.35

    def __post_init__(self) -> None:
        object.__setattr__(self, "exposure", ExposureMode(self.exposure))
        object.__setattr__(
            self,
            "confounding",
            ConfoundingLevel(self.confounding),
        )
        object.__setattr__(self, "effect_type", EffectType(self.effect_type))
        object.__setattr__(self, "timing", TimingMode(self.timing))
        if self.effect_type not in {EffectType.POSITIVE, EffectType.ZERO}:
            raise ValueError("Gate C 场景只支持 positive 与 zero")
        if not np.isfinite(self.effect_size) or self.effect_size <= 0:
            raise ValueError("effect_size 必须为正的有限数")
        if not np.isfinite(self.noise_sd) or self.noise_sd < 0:
            raise ValueError("noise_sd 必须为非负有限数")

    @property
    def confounding_strength(self) -> float:
        if self.confounding is ConfoundingLevel.WEAK:
            return WEAK_CONFOUNDING
        return STRONG_CONFOUNDING

    def parameters(self) -> dict[str, Any]:
        return {
            "exposure": self.exposure.value,
            "confounding": self.confounding.value,
            "confounding_strength": self.confounding_strength,
            "effect_type": self.effect_type.value,
            "timing": self.timing.value,
            "effect_size": float(self.effect_size),
            "noise_sd": float(self.noise_sd),
        }

    @property
    def scenario_id(self) -> str:
        payload = json.dumps(
            self.parameters(),
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        digest = hashlib.sha256(payload).hexdigest()[:12]
        parts = (
            "evt" if self.exposure is ExposureMode.EVENT else "grad",
            "wc" if self.confounding is ConfoundingLevel.WEAK else "sc",
            "pos" if self.effect_type is EffectType.POSITIVE else "zero",
            "align" if self.timing is TimingMode.ALIGNED else "stag",
        )
        return f"s_{'_'.join(parts)}_{digest}"


GATE_C_SCENARIOS: tuple[ScenarioSpec, ...] = (
    ScenarioSpec("event", "weak", "positive", "aligned"),
    ScenarioSpec("event", "strong", "zero", "staggered"),
    ScenarioSpec("continuous", "weak", "zero", "aligned"),
    ScenarioSpec("continuous", "strong", "positive", "staggered"),
    ScenarioSpec("event", "strong", "positive", "aligned"),
    ScenarioSpec("continuous", "weak", "zero", "staggered"),
)


@dataclass(frozen=True)
class ScenarioPrivateRecord:
    task_id: str
    scenario_id: str
    seed: int
    parameters: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "scenario_id": self.scenario_id,
            "seed": int(self.seed),
            "parameters": dict(self.parameters),
        }


def axis_coverage(
    specs: Sequence[ScenarioSpec] = GATE_C_SCENARIOS,
) -> dict[str, dict[str, int]]:
    coverage = {
        "exposure": {mode.value: 0 for mode in ExposureMode},
        "confounding": {level.value: 0 for level in ConfoundingLevel},
        "effect_type": {
            EffectType.POSITIVE.value: 0,
            EffectType.ZERO.value: 0,
        },
        "timing": {mode.value: 0 for mode in TimingMode},
    }
    for spec in specs:
        coverage["exposure"][spec.exposure.value] += 1
        coverage["confounding"][spec.confounding.value] += 1
        coverage["effect_type"][spec.effect_type.value] += 1
        coverage["timing"][spec.timing.value] += 1
    return coverage


def save_private_record(
    root: str | Path,
    run_id: str,
    record: ScenarioPrivateRecord,
) -> Path:
    _validate_component("run_id", run_id)
    _validate_component("task_id", record.task_id)
    path = Path(root) / run_id / "scenario_private" / f"{record.task_id}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(record.as_dict(), allow_unicode=True, sort_keys=True),
        encoding="utf-8",
    )
    return path


def load_private_record(
    root: str | Path,
    run_id: str,
    task_id: str,
) -> ScenarioPrivateRecord:
    _validate_component("run_id", run_id)
    _validate_component("task_id", task_id)
    path = Path(root) / run_id / "scenario_private" / f"{task_id}.yaml"
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("场景私有记录必须是映射")
    return ScenarioPrivateRecord(
        task_id=str(payload["task_id"]),
        scenario_id=str(payload["scenario_id"]),
        seed=int(payload["seed"]),
        parameters=dict(payload["parameters"]),
    )


def inject_scenario(
    panel: pd.DataFrame,
    spec: ScenarioSpec,
    *,
    seed: int,
) -> InjectResult:
    required = {"firm_id", "city_id", "year"}
    missing = sorted(required - set(panel))
    if missing:
        raise ValueError(f"场景面板缺少字段: {missing}")
    if panel.empty:
        raise ValueError("场景面板不得为空")

    output = panel.copy(deep=True).reset_index(drop=True)
    years = np.sort(output["year"].dropna().astype(int).unique())
    cities = sorted(str(value) for value in output["city_id"].dropna().unique())
    if len(years) < 4:
        raise ValueError("场景面板至少需要四个年份")
    if len(cities) < 4:
        raise ValueError("场景面板至少需要四个城市")

    assignment_seed, baseline_seed, noise_seed = np.random.SeedSequence(seed).spawn(3)
    assignment_rng = np.random.default_rng(assignment_seed)
    baseline_rng = np.random.default_rng(baseline_seed)
    noise_rng = np.random.default_rng(noise_seed)
    latent = dict(
        zip(cities, assignment_rng.normal(size=len(cities)), strict=True)
    )
    independent = dict(
        zip(cities, assignment_rng.normal(size=len(cities)), strict=True)
    )
    strength = spec.confounding_strength
    assignment_score = {
        city: independent[city] + strength * latent[city] for city in cities
    }
    event_years = _event_years(
        years,
        assignment_score,
        spec.exposure,
        spec.timing,
    )
    city_series = output["city_id"].astype(str)
    output["event_year"] = city_series.map(event_years).astype(float)
    output["claimed_event_year"] = output["event_year"]
    elapsed = output["year"].astype(float) - output["event_year"]
    post = output["event_year"].notna() & elapsed.ge(0)

    if spec.exposure is ExposureMode.EVENT:
        treatment = post.astype(float)
        common_profile = treatment
    else:
        city_intensity = {
            city: _sigmoid(independent[city] + strength * latent[city])
            for city in cities
        }
        ramp = ((elapsed + 1.0) / 3.0).clip(lower=0.0, upper=1.0).fillna(0.0)
        treatment = city_series.map(city_intensity).astype(float) * ramp
        common_profile = ramp

    output["treated_post"] = treatment.astype(float)
    output["rel_year"] = elapsed.where(output["event_year"].notna(), -1).astype(int)
    common_factor = city_series.map(latent).astype(float) * common_profile
    baseline = _baseline(output, baseline_rng)
    target_beta = (
        float(spec.effect_size) if spec.effect_type is EffectType.POSITIVE else 0.0
    )
    output["y"] = (
        baseline
        + target_beta * output["treated_post"]
        + strength * common_factor
        + noise_rng.normal(0.0, spec.noise_sd, len(output))
    )
    fingerprint = fingerprint_panel(output)
    label = TruthLabel(
        dgp_id=f"dgp_{spec.scenario_id}_{seed}_{fingerprint[7:15]}",
        effect_type=spec.effect_type,
        beta=target_beta,
        hetero_dim=None,
        trap_type=None,
        seed=int(seed),
        inject_fingerprint=fingerprint,
    )
    return InjectResult(output, label)


def _event_years(
    years: np.ndarray,
    assignment_score: dict[str, float],
    exposure: ExposureMode,
    timing: TimingMode,
) -> dict[str, float]:
    ranked = sorted(assignment_score, key=lambda city: assignment_score[city])
    if exposure is ExposureMode.EVENT:
        selected = ranked[len(ranked) // 2 :]
    else:
        selected = ranked

    if timing is TimingMode.ALIGNED:
        event_year = float(years[len(years) // 2])
        return {city: event_year for city in selected}

    interior = years[1:-1]
    n_cohorts = min(3, len(interior))
    positions = np.linspace(0, len(interior) - 1, num=n_cohorts, dtype=int)
    cohorts = [float(interior[position]) for position in positions]
    return {
        city: cohorts[index % len(cohorts)] for index, city in enumerate(selected)
    }


def _baseline(panel: pd.DataFrame, rng: np.random.Generator) -> pd.Series:
    firms = sorted(str(value) for value in panel["firm_id"].unique())
    years = sorted(int(value) for value in panel["year"].unique())
    firm_effect = dict(zip(firms, rng.normal(0.0, 0.45, len(firms)), strict=True))
    year_effect = dict(zip(years, rng.normal(0.0, 0.12, len(years)), strict=True))
    values = (
        panel["firm_id"].astype(str).map(firm_effect).astype(float)
        + panel["year"].astype(int).map(year_effect).astype(float)
    )
    for column, coefficient in (
        ("size", 0.04),
        ("rd_intensity", 0.10),
    ):
        if column not in panel:
            continue
        covariate = panel[column].astype(float)
        scale = float(covariate.std(ddof=0))
        if scale > 0:
            values = values + coefficient * (covariate - covariate.mean()) / scale
    return values.astype(float)


def _sigmoid(value: float) -> float:
    return float(1.0 / (1.0 + np.exp(-value)))


def _validate_component(name: str, value: str) -> None:
    if not value or value in {".", ".."} or Path(value).name != value:
        raise ValueError(f"{name} 必须是单个非空路径段")


__all__ = [
    "ConfoundingLevel",
    "ExposureMode",
    "GATE_C_SCENARIOS",
    "SCENARIO_SET_ID",
    "STRONG_CONFOUNDING",
    "ScenarioPrivateRecord",
    "ScenarioSpec",
    "TimingMode",
    "WEAK_CONFOUNDING",
    "axis_coverage",
    "inject_scenario",
    "load_private_record",
    "save_private_record",
]

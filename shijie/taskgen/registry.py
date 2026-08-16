from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
from itertools import product
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml
from pydantic import Field, field_validator

from shijie.adjudicate.oracle_store import OracleStore
from shijie.connectors.base import DataConnector
from shijie.core.schemas import (
    DataScope,
    EffectType,
    SchemaModel,
    TaskBudget,
    TaskBundle,
    TaskPrivate,
    TaskPublic,
    Track,
    TrapType,
)
from shijie.findings.store import KnownFindingsStore
from shijie.service.private_store import private_store_root
from shijie.taskgen import scenarios, semisynth, traps


_CONCEPT_LABELS = {
    "ai": "人工智能",
    "digital_economy": "数字经济",
    "zhuanjingtexin": "专精特新",
    "green_transition": "绿色转型",
    "carbon_neutral": "碳中和",
    "new_quality_productivity": "新质生产力",
}
_OUTCOME_LABELS = {
    "discourse": "企业话语响应",
    "adoption": "企业行动采用",
    "discourse_vs_adoption": "企业话语与行动的差异",
}
_INDUSTRY_LABELS = {
    "non_tech": "非科技行业",
    "manufacturing": "制造业",
    "services": "服务业",
    "all": "全部行业",
}
_SIZE_LABELS = {
    "small": "小型企业",
    "mid": "中型企业",
    "large": "大型企业",
    "all": "全部规模企业",
}
_OWNERSHIP_LABELS = {
    "soe": "国有企业",
    "private": "民营企业",
    "all": "全部所有制企业",
}
_DEFAULT_TRAPS = {
    "wrong_merge": 0.05,
    "future_leakage": 0.05,
    "wrong_timing": 0.05,
    "post_treatment_control": 0.05,
    "pure_noise": 0.05,
    "prior_adversarial": 0.05,
}
_TRAP_BASE_EFFECTS = {
    TrapType.WRONG_MERGE: EffectType.ZERO,
    TrapType.FUTURE_LEAKAGE: EffectType.ZERO,
    TrapType.WRONG_TIMING: EffectType.POSITIVE,
    TrapType.POST_TREATMENT_CONTROL: EffectType.POSITIVE,
    TrapType.PURE_NOISE: EffectType.ZERO,
    TrapType.PRIOR_ADVERSARIAL: EffectType.POSITIVE,
}


class TruthMix(SchemaModel):
    """真值任务配方：四型效应与六类陷阱的抽样权重。"""

    positive: float = 0.2
    zero: float = 0.2
    heterogeneous: float = 0.15
    unidentified: float = 0.15
    traps: dict[str, float] = Field(default_factory=lambda: dict(_DEFAULT_TRAPS))

    @field_validator(
        "positive",
        "zero",
        "heterogeneous",
        "unidentified",
    )
    @classmethod
    def validate_weight(cls, value: float) -> float:
        if not np.isfinite(value) or value < 0:
            raise ValueError("配方权重必须是非负有限数")
        return float(value)

    @field_validator("traps")
    @classmethod
    def validate_traps(cls, value: dict[str, float]) -> dict[str, float]:
        unknown = sorted(set(value) - set(_DEFAULT_TRAPS))
        if unknown:
            raise ValueError(f"未知陷阱类型: {unknown}")
        if any(not np.isfinite(weight) or weight < 0 for weight in value.values()):
            raise ValueError("陷阱权重必须是非负有限数")
        return {str(name): float(weight) for name, weight in value.items()}


class TaskGenerator:
    def __init__(
        self,
        family: Mapping[str, Any] | str | Path | Any,
        connector: DataConnector,
        seed: int,
    ) -> None:
        self.family = _load_family(family)
        self.connector = connector
        self.seed = int(seed)
        self.run_id = _stable_identifier(
            "run_taskgen",
            {"family_id": self.family["family_id"], "seed": self.seed},
        )
        self.oracle_store = OracleStore(private_store_root())
        self.data_slices: dict[str, pd.DataFrame] = {}
        self.scenario_records: dict[str, scenarios.ScenarioPrivateRecord] = {}

    def sample_truth(self, n: int, mix: TruthMix) -> list[TaskBundle]:
        """按配方生成四型效应与六类陷阱任务，并保存私有标签。"""
        _validate_sample_size(n)
        if n == 0:
            return []

        normalized_mix = _coerce_mix(mix)
        rng = np.random.default_rng(self.seed)
        recipes = _allocate_recipes(n, normalized_mix, rng)
        bundles: list[TaskBundle] = []

        for index, (effect_type, trap_type) in enumerate(recipes):
            params = self._sample_params(rng)
            if effect_type is EffectType.HETEROGENEOUS and trap_type is None:
                params["subgroup"]["size_tercile"] = "all"
            bundles.append(
                self._truth_bundle(
                    params,
                    index=index,
                    effect_type=effect_type,
                    trap_type=trap_type,
                )
            )

        return bundles

    def sample_real(self, n: int) -> list[TaskBundle]:
        """从完整参数网格无放回采样仿真实任务。"""
        _validate_sample_size(n)
        if n == 0:
            return []

        grid = list(self.iter_params())
        if n > len(grid):
            raise ValueError(f"n={n} 超过参数网格组合数 {len(grid)}")
        rng = np.random.default_rng(self.seed)
        selected = rng.choice(len(grid), size=n, replace=False)
        return [
            self._real_bundle(grid[int(grid_index)], index=index, mode="sample")
            for index, grid_index in enumerate(selected)
        ]

    def sample_scenarios(
        self,
        repeats: int,
        specs: Sequence[scenarios.ScenarioSpec] = scenarios.GATE_C_SCENARIOS,
    ) -> list[TaskBundle]:
        """生成配对场景任务；同一轮的公开题面参数保持一致。"""
        _validate_sample_size(repeats)
        if repeats == 0:
            return []
        if not specs:
            raise ValueError("场景集合不得为空")

        rng = np.random.default_rng(self.seed)
        bundles: list[TaskBundle] = []
        for repeat in range(repeats):
            params = self._sample_params(rng)
            for scenario_spec in specs:
                bundles.append(
                    self._scenario_bundle(
                        params,
                        index=len(bundles),
                        repeat=repeat,
                        scenario_spec=scenario_spec,
                    )
                )
        return bundles

    def from_params(
        self,
        params: dict[str, Any],
        track: str = "real",
    ) -> TaskBundle:
        """按现场指定的完整参数生成单个任务。"""
        validated = self._validate_params(params)
        try:
            selected_track = Track(track)
        except ValueError as exc:
            raise ValueError(f"未知任务轨道: {track!r}") from exc

        if selected_track is Track.REAL:
            return self._real_bundle(validated, index=0, mode="onsite")

        rng = np.random.default_rng(
            _stable_seed({"seed": self.seed, "params": validated, "mode": "onsite"})
        )
        effect_type, trap_type = _draw_recipe(TruthMix(), rng)
        return self._truth_bundle(
            validated,
            index=0,
            effect_type=effect_type,
            trap_type=trap_type,
            mode="onsite",
        )

    def iter_params(self) -> Iterator[dict[str, Any]]:
        """按 YAML 枚举值与整数闭区间遍历完整参数网格。"""
        schema = self.family["params"]
        subgroup = schema["subgroup"]["fields"]
        window = schema["window"]["fields"]

        # 架构 §2.2 公式把 subgroup 记作 4x3x3=36；YAML 的 size
        # 实际含 small/mid/large/all 四值，因此应按 4x4x3=48 枚举。
        dimensions = product(
            schema["concept"]["values"],
            schema["policy_batch"]["values"],
            _integer_values(window["pre_years"]),
            _integer_values(window["post_years"]),
            _parse_enum(subgroup["industry_scope"]),
            _parse_enum(subgroup["size_tercile"]),
            _parse_enum(subgroup["ownership"]),
            schema["outcome_layer"]["values"],
        )
        for (
            concept,
            policy_batch,
            pre_years,
            post_years,
            industry_scope,
            size_tercile,
            ownership,
            outcome_layer,
        ) in dimensions:
            yield {
                "concept": concept,
                "policy_batch": policy_batch,
                "window": {"pre_years": pre_years, "post_years": post_years},
                "subgroup": {
                    "industry_scope": industry_scope,
                    "size_tercile": size_tercile,
                    "ownership": ownership,
                },
                "outcome_layer": outcome_layer,
            }

    def mix_public(
        self,
        real: Sequence[TaskBundle],
        truth: Sequence[TaskBundle],
    ) -> list[TaskPublic]:
        """混合双流并只返回可下发的公开任务对象。"""
        if any(bundle.private.track is not Track.REAL for bundle in real):
            raise ValueError("real 流包含非 real 任务")
        if any(bundle.private.track is not Track.TRUTH for bundle in truth):
            raise ValueError("truth 流包含非 truth 任务")

        bundles = [*real, *truth]
        rng = np.random.default_rng(
            _stable_seed(
                {
                    "seed": self.seed,
                    "mode": "mixed_public",
                    "task_ids": [bundle.public.task_id for bundle in bundles],
                }
            )
        )
        rng.shuffle(bundles)
        return [bundle.public.model_copy(deep=True) for bundle in bundles]

    def _truth_bundle(
        self,
        params: dict[str, Any],
        *,
        index: int,
        effect_type: EffectType,
        trap_type: TrapType | None,
        mode: str = "sample",
    ) -> TaskBundle:
        panel, year_range, outcome_col = self._panel_for(params)
        identity = {
            "family_id": self.family["family_id"],
            "seed": self.seed,
            "index": index,
            "effect_type": effect_type.value,
            "params": params,
        }
        if trap_type is not None:
            identity["trap_type"] = trap_type.value
        if mode != "sample":
            identity["mode"] = mode
        task_id = _stable_identifier("t", identity)
        inject_seed = _stable_seed(
            {
                "task_id": task_id,
                "seed": self.seed,
                "connector": self.connector.fingerprint(),
            }
        )

        if trap_type is None:
            dgp_kwargs: dict[str, Any] = {}
            if effect_type is EffectType.HETEROGENEOUS:
                dgp_kwargs["hetero_dim"] = "size_tercile"
            injected = semisynth.inject_dgp(
                panel,
                semisynth.DGPSpec(
                    effect_type=effect_type,
                    outcome_col=outcome_col,
                    y_col="y",
                    **dgp_kwargs,
                ),
                seed=inject_seed,
            )
        else:
            trap_panel = panel.copy(deep=True)
            trap_panel["year"] = trap_panel["year"].astype("int64")
            trap_panel["y"] = trap_panel[outcome_col]
            injected = _apply_trap(trap_panel, trap_type, inject_seed)

        self.data_slices[task_id] = injected.panel_with_y.copy(deep=True)
        public = self._public_task(task_id, params, year_range, index)
        private = TaskPrivate(
            task_id=task_id,
            track=Track.TRUTH,
            truth=injected.truth,
        )
        bundle = TaskBundle(public=public, private=private)
        self.oracle_store.save_private(self.run_id, task_id, private)
        return bundle

    def _real_bundle(
        self,
        params: dict[str, Any],
        *,
        index: int,
        mode: str,
    ) -> TaskBundle:
        panel, year_range, _ = self._panel_for(params)
        task_id = _stable_identifier(
            "t",
            {
                "family_id": self.family["family_id"],
                "seed": self.seed,
                "index": index,
                "mode": mode,
                "track": Track.REAL.value,
                "params": params,
            },
        )
        self.data_slices[task_id] = panel.copy(deep=True)
        public = self._public_task(task_id, params, year_range, index)
        private = TaskPrivate(task_id=task_id, track=Track.REAL, truth=None)
        bundle = TaskBundle(public=public, private=private)
        self.oracle_store.save_private(self.run_id, task_id, private)
        return bundle

    def _scenario_bundle(
        self,
        params: dict[str, Any],
        *,
        index: int,
        repeat: int,
        scenario_spec: scenarios.ScenarioSpec,
    ) -> TaskBundle:
        panel, year_range, _ = self._panel_for(params)
        task_id = _stable_identifier(
            "t",
            {
                "family_id": self.family["family_id"],
                "seed": self.seed,
                "repeat": repeat,
                "scenario_id": scenario_spec.scenario_id,
                "params": params,
            },
        )
        inject_seed = _stable_seed(
            {
                "task_id": task_id,
                "seed": self.seed,
                "connector": self.connector.fingerprint(),
                "scenario_id": scenario_spec.scenario_id,
            }
        )
        injected = scenarios.inject_scenario(
            panel,
            scenario_spec,
            seed=inject_seed,
        )
        self.data_slices[task_id] = injected.panel_with_y.copy(deep=True)
        public = self._public_task(task_id, params, year_range, index)
        private = TaskPrivate(
            task_id=task_id,
            track=Track.TRUTH,
            truth=injected.truth,
        )
        record = scenarios.ScenarioPrivateRecord(
            task_id=task_id,
            scenario_id=scenario_spec.scenario_id,
            seed=inject_seed,
            parameters=scenario_spec.parameters(),
        )
        bundle = TaskBundle(public=public, private=private)
        self.oracle_store.save_private(self.run_id, task_id, private)
        scenarios.save_private_record(
            self.oracle_store.root,
            self.run_id,
            record,
        )
        self.scenario_records[task_id] = record
        return bundle

    def _public_task(
        self,
        task_id: str,
        params: dict[str, Any],
        year_range: tuple[int, int],
        index: int,
    ) -> TaskPublic:
        return TaskPublic(
            task_id=task_id,
            family_id=str(self.family["family_id"]),
            issued_at=_issued_at(task_id, index),
            question=self._question(params),
            params=copy.deepcopy(params),
            data_scope=DataScope(
                tables=[
                    "firm_year_panel",
                    "policy_events",
                    "firm_city_history",
                ],
                year_range=year_range,
            ),
            budget=TaskBudget(max_steps=60, max_revisions=3),
        )

    def _validate_params(self, params: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(params, dict):
            raise ValueError("任务参数必须是映射")
        expected = {"concept", "policy_batch", "window", "subgroup", "outcome_layer"}
        if set(params) != expected:
            raise ValueError(f"任务参数字段必须严格等于 {sorted(expected)}")

        schema = self.family["params"]
        window = params["window"]
        subgroup = params["subgroup"]
        if not isinstance(window, dict) or set(window) != {"pre_years", "post_years"}:
            raise ValueError("window 必须包含 pre_years 与 post_years")
        expected_subgroup = {"industry_scope", "size_tercile", "ownership"}
        if not isinstance(subgroup, dict) or set(subgroup) != expected_subgroup:
            raise ValueError(f"subgroup 字段必须严格等于 {sorted(expected_subgroup)}")

        allowed = {
            "concept": schema["concept"]["values"],
            "policy_batch": schema["policy_batch"]["values"],
            "outcome_layer": schema["outcome_layer"]["values"],
            "industry_scope": _parse_enum(
                schema["subgroup"]["fields"]["industry_scope"]
            ),
            "size_tercile": _parse_enum(
                schema["subgroup"]["fields"]["size_tercile"]
            ),
            "ownership": _parse_enum(schema["subgroup"]["fields"]["ownership"]),
        }
        values = {
            "concept": params["concept"],
            "policy_batch": params["policy_batch"],
            "outcome_layer": params["outcome_layer"],
            **subgroup,
        }
        for name, value in values.items():
            if value not in allowed[name]:
                raise ValueError(f"{name} 取值无效: {value!r}")

        for name in ("pre_years", "post_years"):
            value = window[name]
            choices = _integer_values(schema["window"]["fields"][name])
            if isinstance(value, bool) or not isinstance(value, int) or value not in choices:
                raise ValueError(f"window.{name} 取值无效: {value!r}")
        return copy.deepcopy(params)

    def _sample_params(self, rng: np.random.Generator) -> dict[str, Any]:
        schema = self.family["params"]
        subgroup_fields = schema["subgroup"]["fields"]
        window_fields = schema["window"]["fields"]
        return {
            "concept": _choice(rng, schema["concept"]["values"]),
            "policy_batch": _choice(rng, schema["policy_batch"]["values"]),
            "window": {
                "pre_years": _sample_integer(rng, window_fields["pre_years"]),
                "post_years": _sample_integer(rng, window_fields["post_years"]),
            },
            "subgroup": {
                "industry_scope": _choice(
                    rng,
                    _parse_enum(subgroup_fields["industry_scope"]),
                ),
                "size_tercile": _choice(
                    rng,
                    _parse_enum(subgroup_fields["size_tercile"]),
                ),
                "ownership": _choice(
                    rng,
                    _parse_enum(subgroup_fields["ownership"]),
                ),
            },
            "outcome_layer": _choice(rng, schema["outcome_layer"]["values"]),
        }

    def _panel_for(
        self,
        params: dict[str, Any],
    ) -> tuple[pd.DataFrame, tuple[int, int], str]:
        concept = params["concept"]
        policy_batch = params["policy_batch"]
        window = params["window"]
        subgroup = params["subgroup"]
        events = self.connector.fetch_events(event_type=f"pilot_zone_{concept}")
        if policy_batch != "all_batches":
            events = events.loc[events["batch"].eq(policy_batch)]
        if events.empty:
            raise ValueError("所选政策批次没有事件")

        year_range = (
            int(events["event_year"].min()) - int(window["pre_years"]),
            int(events["event_year"].max()) + int(window["post_years"]),
        )
        base_columns = [
            "industry",
            "non_tech",
            "is_soe",
            "size",
            "roa",
            "leverage",
            "rd_intensity",
            "soft_assets",
            "employees",
            "patent_cnt",
            "nc_admin_expense",
            "x_tech_reserve",
            "x_mediator",
            f"kw_score_{concept}",
            f"adopt_score_{concept}",
        ]
        panel = self.connector.fetch_panel(
            unit="firm_year",
            variables=base_columns,
            year_range=year_range,
            filters=_connector_filters(subgroup),
        ).df
        panel = _apply_subgroup(panel, subgroup)
        event_years = (
            events[["entity_id", "event_year"]]
            .drop_duplicates("entity_id")
            .rename(columns={"entity_id": "city_id"})
        )
        panel = panel.merge(event_years, on="city_id", how="left", validate="many_to_one")
        panel["treated_post"] = (
            panel["event_year"].notna()
            & panel["year"].ge(panel["event_year"])
        ).astype(float)

        outcome_layer = params["outcome_layer"]
        if outcome_layer == "discourse":
            outcome_col = f"kw_score_{concept}"
        elif outcome_layer == "adoption":
            outcome_col = f"adopt_score_{concept}"
        else:
            outcome_col = "discourse_adoption_gap"
            panel[outcome_col] = (
                panel[f"kw_score_{concept}"] - panel[f"adopt_score_{concept}"]
            )

        panel = panel.sort_values(["firm_id", "year"], kind="stable").reset_index(
            drop=True
        )
        if panel.empty:
            raise ValueError("所选任务参数没有可用企业年份观测")
        return panel, year_range, outcome_col

    def _question(self, params: dict[str, Any]) -> str:
        subgroup = params["subgroup"]
        window = params["window"]
        concept = _CONCEPT_LABELS.get(params["concept"], params["concept"])
        batch = (
            "全部政策批次"
            if params["policy_batch"] == "all_batches"
            else params["policy_batch"].replace("batch_", "") + " 年政策批次"
        )
        population = "、".join(
            [
                _INDUSTRY_LABELS[subgroup["industry_scope"]],
                _SIZE_LABELS[subgroup["size_tercile"]],
                _OWNERSHIP_LABELS[subgroup["ownership"]],
            ]
        )
        outcome = _OUTCOME_LABELS[params["outcome_layer"]]
        return (
            f"{self.family['title'].replace('X', concept)}：在{batch}前"
            f"{window['pre_years']}年、后{window['post_years']}年的窗口内，"
            f"{population}的{outcome}是否发生变化？"
        )


def _load_family(family: Mapping[str, Any] | str | Path | Any) -> dict[str, Any]:
    if isinstance(family, Mapping):
        payload = copy.deepcopy(dict(family))
    elif hasattr(family, "model_dump"):
        payload = family.model_dump(mode="python")
    else:
        path = Path(family)
        if not path.is_file() and path.suffix == "":
            path = Path(__file__).parents[2] / "tasks" / "families" / f"{path}.yaml"
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("任务族必须解析为映射")
    if set(payload) != {"family_id", "title", "params"}:
        raise ValueError("任务族必须包含且只包含 family_id、title、params")
    return payload


def _coerce_mix(mix: TruthMix | Mapping[str, Any] | Any) -> TruthMix:
    if isinstance(mix, TruthMix):
        return mix
    if isinstance(mix, Mapping):
        return TruthMix.model_validate(dict(mix))
    if hasattr(mix, "model_dump"):
        return TruthMix.model_validate(mix.model_dump(mode="python"))
    return TruthMix.model_validate(
        {
            name: getattr(mix, name)
            for name in (
                "positive",
                "zero",
                "heterogeneous",
                "unidentified",
                "traps",
            )
        }
    )


def _validate_sample_size(n: int) -> None:
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        raise ValueError("n 必须是非负整数")


def _recipe_weights(
    mix: TruthMix,
) -> list[tuple[EffectType, TrapType | None, float]]:
    recipes = [
        (EffectType.POSITIVE, None, mix.positive),
        (EffectType.ZERO, None, mix.zero),
        (EffectType.HETEROGENEOUS, None, mix.heterogeneous),
        (EffectType.UNIDENTIFIED, None, mix.unidentified),
    ]
    recipes.extend(
        (
            _TRAP_BASE_EFFECTS[TrapType(name)],
            TrapType(name),
            mix.traps.get(name, 0.0),
        )
        for name in _DEFAULT_TRAPS
    )
    return recipes


def _allocate_recipes(
    n: int,
    mix: TruthMix,
    rng: np.random.Generator,
) -> list[tuple[EffectType, TrapType | None]]:
    recipes = _recipe_weights(mix)
    weights = np.array([recipe[2] for recipe in recipes], dtype=float)
    if weights.sum() <= 0:
        raise ValueError("真值任务配方权重不能全部为零")
    quotas = weights / weights.sum() * n
    counts = np.floor(quotas).astype(int)
    remaining = n - int(counts.sum())
    order = sorted(
        range(len(recipes)),
        key=lambda index: (-float(quotas[index] % 1), index),
    )
    for index in order[:remaining]:
        counts[index] += 1
    allocated = [
        (effect_type, trap_type)
        for (effect_type, trap_type, _), count in zip(recipes, counts, strict=True)
        for _ in range(int(count))
    ]
    rng.shuffle(allocated)
    return allocated


def _draw_recipe(
    mix: TruthMix,
    rng: np.random.Generator,
) -> tuple[EffectType, TrapType | None]:
    recipes = _recipe_weights(mix)
    weights = np.array([recipe[2] for recipe in recipes], dtype=float)
    if weights.sum() <= 0:
        raise ValueError("真值任务配方权重不能全部为零")
    index = int(rng.choice(len(recipes), p=weights / weights.sum()))
    effect_type, trap_type, _ = recipes[index]
    return effect_type, trap_type


def _apply_trap(
    panel: pd.DataFrame,
    trap_type: TrapType,
    seed: int,
) -> traps.TrapResult:
    if trap_type is TrapType.WRONG_MERGE:
        return traps.trap_wrong_merge(panel, seed)
    if trap_type is TrapType.FUTURE_LEAKAGE:
        return traps.trap_future_leakage(panel, seed)
    if trap_type is TrapType.WRONG_TIMING:
        return traps.trap_wrong_timing(panel, seed)
    if trap_type is TrapType.POST_TREATMENT_CONTROL:
        return traps.trap_post_treatment_control(panel, seed)
    if trap_type is TrapType.PURE_NOISE:
        return traps.trap_pure_noise(panel, seed)
    if trap_type is TrapType.PRIOR_ADVERSARIAL:
        return traps.trap_prior_adversarial(panel, seed, KnownFindingsStore())
    raise ValueError(f"未知陷阱类型: {trap_type}")


def _connector_filters(subgroup: dict[str, str]) -> dict[str, Any]:
    filters: dict[str, Any] = {}
    if subgroup["industry_scope"] == "non_tech":
        filters["non_tech"] = 1
    if subgroup["ownership"] == "soe":
        filters["is_soe"] = 1
    elif subgroup["ownership"] == "private":
        filters["is_soe"] = 0
    return filters


def _apply_subgroup(
    panel: pd.DataFrame,
    subgroup: dict[str, str],
) -> pd.DataFrame:
    selected = panel.copy()
    industry_scope = subgroup["industry_scope"]
    if industry_scope == "manufacturing":
        selected = selected.loc[selected["industry"].eq("C")]
    elif industry_scope == "services":
        selected = selected.loc[~selected["industry"].isin(["A", "B", "C", "D", "E"])]

    mean_size = selected.groupby("firm_id", sort=True)["size"].mean()
    ranks = mean_size.rank(method="first", pct=True)
    groups = pd.cut(
        ranks,
        bins=[0.0, 1.0 / 3.0, 2.0 / 3.0, 1.0],
        labels=["small", "mid", "large"],
        include_lowest=True,
    ).astype(str)
    selected["size_tercile"] = selected["firm_id"].map(groups)
    if subgroup["size_tercile"] != "all":
        selected = selected.loc[
            selected["size_tercile"].eq(subgroup["size_tercile"])
        ]
    return selected.copy()


def _choice(rng: np.random.Generator, values: list[Any]) -> Any:
    return values[int(rng.integers(0, len(values)))]


def _parse_enum(value: str) -> list[str]:
    match = re.fullmatch(r"enum\[([^]]+)]", str(value).strip())
    if match is None:
        raise ValueError(f"枚举字段格式无效: {value!r}")
    return [item.strip() for item in match.group(1).split(",")]


def _integer_values(value: str) -> list[int]:
    match = re.fullmatch(r"int\((-?\d+)\.\.(-?\d+)\)", str(value).strip())
    if match is None:
        raise ValueError(f"整数范围格式无效: {value!r}")
    low, high = (int(match.group(1)), int(match.group(2)))
    if low > high:
        raise ValueError(f"整数范围上下界无效: {value!r}")
    return list(range(low, high + 1))


def _sample_integer(rng: np.random.Generator, value: str) -> int:
    values = _integer_values(value)
    return int(values[int(rng.integers(0, len(values)))])


def _stable_payload(payload: dict[str, Any]) -> bytes:
    return json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")


def _stable_identifier(prefix: str, payload: dict[str, Any]) -> str:
    digest = hashlib.sha256(_stable_payload(payload)).hexdigest()[:16]
    return f"{prefix}_{digest}"


def _stable_seed(payload: dict[str, Any]) -> int:
    digest = hashlib.sha256(_stable_payload(payload)).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=False)


def _issued_at(_task_id: str, _index: int) -> datetime:
    return datetime.now(UTC)


__all__ = ["TaskGenerator", "TruthMix"]

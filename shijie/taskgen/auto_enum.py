"""从连接器数据画像自动枚举、预筛并写出真实任务队列。"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
from collections.abc import Iterator, Mapping
from itertools import product
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from shijie.connectors.base import DataConnector
from shijie.connectors.profile import (
    ColumnProfile,
    ColumnRole,
    DatasetProfile,
    Variation,
    registered_profile_column_names,
)
from shijie.core.schemas import TaskPublic, Track
from shijie.findings.store import KnownFindingsStore
from shijie.taskgen.gov_discourse import apply_industry_scope
from shijie.taskgen.registry import TaskGenerator, _choice, _stable_identifier


FAMILY_ID = "auto_enum_v1"
FAMILY_PATH = (
    Path(__file__).resolve().parents[2] / "tasks" / "families" / f"{FAMILY_ID}.yaml"
)
FINRATIO_FAMILY_ID = "auto_enum_finratio_v1"
FINRATIO_FAMILY_PATH = (
    Path(__file__).resolve().parents[2]
    / "tasks"
    / "families"
    / f"{FINRATIO_FAMILY_ID}.yaml"
)
QUEUE_DIR = Path(__file__).resolve().parents[2] / "queue"

SAMPLE_DOMAINS = (
    "all",
    "manufacturing",
    "tech_services",
    "non_financial",
)
DESIGN_TEMPLATES = (
    "panel_fe_ols",
    "continuous_exposure",
    "staggered_did",
)
MIN_LAYER_ROWS = 5_000
MIN_CLUSTERS = 30
MIN_STAGGERED_UNITS = 30
MIN_STAGGERED_YEARS = 3
# ENUM2 预筛口径：profile 的年度最高频值占比达到 95% 即视为饱和。
MAX_DOMINANT_SHARE = 0.95
_FIXED_WINDOW = {"pre_years": 3, "post_years": 1}

_SAMPLE_LABELS = {
    "all": "全部行业企业",
    "manufacturing": "制造业企业",
    "tech_services": "信息技术与科研服务业企业",
    "non_financial": "非金融企业",
}
_BATCH_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class AutoEnumTaskGenerator(TaskGenerator):
    """从 dataset profile 自动枚举候选研究问题的任务生成器。

    分层 n 是套用 ``sample_domain`` 后、尚未按候选 x/y 删除缺失值的连接器
    可见行数。连续处理的组内变异按连接器真实处理赋值层计算：linked 去重到
    城市年后扣除城市均值，finratio 则在行业年聚类内扣除均值；离散处理以取值数
    是否至少为 2 判定；交错处理要求至少 30 个处理单元且处理年份至少覆盖 3 年。
    聚类数也按同一个真实处理赋值层计算，不为缺少城市字段的面板伪造地理层。

    排序分数只使用确定性面板统计：
    ``log1p(usable_n) * log1p(usable_cluster_count) *
    (0.2 * treat_within_share + 0.8 * outcome_within_share)``。``usable_n`` 是 x/y
    都非缺失的企业年数，``usable_cluster_count`` 是其中的城市数；二者都是纯计数。
    ``treat_within_share`` 是处理变量城市内平方和占总平方和的比例，
    ``outcome_within_share`` 是结果变量企业内平方和占总平方和的比例，分别衡量
    城市固定效应和企业固定效应下可用于识别的变异。结果侧占 0.8，避免每个
    ``(x, sample_domain)`` 共用的处理统计再次主导其全部 y；处理侧仍占 0.2，
    保留对识别所需处理变异的排序信息。两个比例与其加权平均均无量纲，任一变量
    整体换单位不会改变分数。各输入与结果都在写队列前保留 12 位小数，因此同一
    输入逐位可复现；排序只改变队列顺序，不参与准入。

    本族的 ``window`` 固定为前 3 年、后 1 年，只用于满足 ``Spec.window``
    契约与记录年份范围，不作为枚举维度；各连接器使用 profile 的真实年份范围。
    """

    _FIELDS = ("x", "y", "sample_domain", "design_template", "window")

    def __init__(
        self,
        family: Mapping[str, Any] | str | Path | Any,
        connector: DataConnector,
        seed: int,
        *,
        findings_store: KnownFindingsStore | str | Path | None = None,
    ) -> None:
        super().__init__(family, connector, seed)
        self.findings_store = (
            findings_store
            if isinstance(findings_store, KnownFindingsStore)
            else KnownFindingsStore(findings_store)
        )
        self._profile_cache: DatasetProfile | None = None

    def _validate_params(self, params: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(params, dict):
            raise ValueError("任务参数必须是映射")
        if set(params) != set(self._FIELDS):
            raise ValueError(f"任务参数字段必须严格等于 {sorted(self._FIELDS)}")

        columns = self._eligible_columns()
        treatments = {column.name: column for column in columns[0]}
        outcomes = {column.name for column in columns[1]}
        x = params["x"]
        y = params["y"]
        sample_domain = params["sample_domain"]
        design_template = params["design_template"]
        window = params["window"]
        if x not in treatments:
            raise ValueError(f"x 不是连接器显式登记的处理列: {x!r}")
        if y not in outcomes:
            raise ValueError(f"y 不是可作主结果的显式登记结果列: {y!r}")
        if sample_domain not in SAMPLE_DOMAINS:
            raise ValueError(f"sample_domain 取值无效: {sample_domain!r}")
        if design_template not in DESIGN_TEMPLATES:
            raise ValueError(f"design_template 取值无效: {design_template!r}")
        expected_design = _design_for(treatments[x].variation)
        if design_template != expected_design:
            raise ValueError(
                f"design_template 与 x 的 variation 不一致: 应为 {expected_design!r}"
            )
        if (
            not isinstance(window, dict)
            or set(window) != set(_FIXED_WINDOW)
            or any(
                isinstance(value, bool) or not isinstance(value, int)
                for value in window.values()
            )
            or window != _FIXED_WINDOW
        ):
            raise ValueError(f"window 必须固定为 {_FIXED_WINDOW}")
        return copy.deepcopy(params)

    def _sample_params(self, rng: np.random.Generator) -> dict[str, Any]:
        grid = list(self.iter_params())
        if not grid:
            raise ValueError("连接器画像没有可枚举的候选参数")
        return copy.deepcopy(_choice(rng, grid))

    def iter_params(self) -> Iterator[dict[str, Any]]:
        treatments, outcomes = self._eligible_columns()
        for x, y, sample_domain in product(
            treatments,
            outcomes,
            SAMPLE_DOMAINS,
        ):
            yield {
                "x": x.name,
                "y": y.name,
                "sample_domain": sample_domain,
                "design_template": _design_for(x.variation),
                "window": copy.deepcopy(_FIXED_WINDOW),
            }

    def _panel_for(
        self,
        params: dict[str, Any],
    ) -> tuple[pd.DataFrame, tuple[int, int], str]:
        profile = self._dataset_profile()
        if profile.period_range is None:
            raise ValueError("连接器画像没有可用年份范围")
        x = str(params["x"])
        y = str(params["y"])
        variables = [column.name for column in profile.columns]
        panel = self.connector.fetch_panel(
            unit="firm_year",
            variables=variables,
            year_range=profile.period_range,
        ).df
        panel = apply_industry_scope(panel, str(params["sample_domain"]))
        panel = panel.loc[panel[x].notna() & panel[y].notna()].copy()
        if "city" in panel:
            panel["city_id"] = panel["city"]
        panel = panel.sort_values(["firm_id", "year"], kind="stable").reset_index(
            drop=True
        )
        if panel.empty:
            raise ValueError("所选任务参数没有可用企业年份观测")
        year_range = (int(panel["year"].min()), int(panel["year"].max()))
        return panel, year_range, y

    def _public_task(
        self,
        task_id: str,
        params: dict[str, Any],
        year_range: tuple[int, int],
        index: int,
    ) -> TaskPublic:
        task = super()._public_task(task_id, params, year_range, index)
        tables = (
            ["firm_year_discourse", "city_year_discourse"]
            if self.connector.name == "linked_discourse"
            else self.connector.list_tables()
        )
        return task.model_copy(
            update={"data_scope": task.data_scope.model_copy(update={"tables": tables})}
        )

    def _question(self, params: dict[str, Any]) -> str:
        descriptions = {
            column.name: column.description
            for column in self._dataset_profile().columns
        }
        population = _SAMPLE_LABELS[str(params["sample_domain"])]
        return (
            f"在{population}中，{descriptions[str(params['x'])]}越高时，"
            f"{descriptions[str(params['y'])]}是否也发生系统性变化？"
        )

    def enumerate_queue_rows(
        self,
        *,
        limit: int | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """逐道应用确定性门槛，返回已排序队列行与淘汰账。"""

        if limit is not None and (
            isinstance(limit, bool) or not isinstance(limit, int) or limit < 0
        ):
            raise ValueError("limit 必须是非负整数或 None")

        params_grid = list(self.iter_params())
        treatments, outcomes = self._eligible_columns()
        profile = self._dataset_profile()
        if profile.period_range is None:
            raise ValueError("连接器画像没有可用年份范围")
        variables = [
            "industry",
            "is_financial",
            *_assignment_columns(self.connector.name),
            *[column.name for column in treatments],
            *[column.name for column in outcomes],
        ]
        full_panel = self.connector.fetch_panel(
            unit="firm_year",
            variables=list(dict.fromkeys(variables)),
            year_range=profile.period_range,
        ).df
        domain_panels: dict[str, pd.DataFrame] = {}
        supported_domains: set[str] = set()
        for domain in SAMPLE_DOMAINS:
            domain_panel = apply_industry_scope(full_panel, domain)
            domain_panels[domain] = domain_panel
            if domain == "all" or 0 < len(domain_panel) < len(full_panel):
                supported_domains.add(domain)
        saturation = {
            record.column: float(record.maximum_dominant_share)
            for record in profile.saturation
        }
        novelty_keys = {
            _normalized_novelty_key(
                finding.x_concept,
                finding.y_concept,
                finding.population,
            )
            for finding in self.findings_store.findings
        }
        metrics_cache: dict[tuple[str, str], dict[str, Any]] = {}
        rows: list[dict[str, Any]] = []
        rejected = {
            "sample_domain": 0,
            "layer_n": 0,
            "saturation": 0,
            "treatment_variation": 0,
            "cluster_count": 0,
            "novelty": 0,
        }

        for params in params_grid:
            domain = str(params["sample_domain"])
            if domain not in supported_domains:
                rejected["sample_domain"] += 1
                continue
            layer_n = len(domain_panels[domain])
            if layer_n < MIN_LAYER_ROWS:
                rejected["layer_n"] += 1
                continue

            max_dominant_share = saturation.get(str(params["x"]))
            if (
                max_dominant_share is not None
                and max_dominant_share >= MAX_DOMINANT_SHARE
            ):
                rejected["saturation"] += 1
                continue

            metric_key = (domain, str(params["x"]))
            if metric_key not in metrics_cache:
                metrics_cache[metric_key] = _treatment_metrics(
                    domain_panels[domain],
                    str(params["x"]),
                    str(params["design_template"]),
                    connector_name=self.connector.name,
                )
            metrics = metrics_cache[metric_key]
            if not metrics["variation_ok"]:
                rejected["treatment_variation"] += 1
                continue
            if metrics["cluster_count"] < MIN_CLUSTERS:
                rejected["cluster_count"] += 1
                continue

            novelty_key = _novelty_key(params)
            if (
                _normalized_novelty_key(
                    str(params["x"]),
                    str(params["y"]),
                    domain,
                )
                in novelty_keys
            ):
                rejected["novelty"] += 1
                continue

            prescreen = {
                "layer_n": layer_n,
                "cluster_count": int(metrics["cluster_count"]),
                "treat_variation": float(metrics["treat_variation"]),
                "novelty_key": novelty_key,
                "max_dominant_share": max_dominant_share,
            }
            prescreen.update(
                _ranking_metrics(
                    domain_panels[domain],
                    str(params["x"]),
                    str(params["y"]),
                    connector_name=self.connector.name,
                )
            )
            task_key = _task_key(self.family["family_id"], self.seed, params)
            rows.append(
                {
                    "task_key": task_key,
                    "source": "taskgen_auto",
                    "connector": _queue_connector_name(self.connector.name),
                    "generator": "auto_enum",
                    "generator_params": copy.deepcopy(params),
                    "seed": self.seed,
                    "prescreen": prescreen,
                    "rank_score": _rank_score(prescreen),
                    "question_zh": self._question(params),
                }
            )

        rows.sort(key=lambda row: (-row["rank_score"], row["task_key"]))
        accepted_before_limit = len(rows)
        if limit is not None:
            rows = rows[:limit]
        template_counts = {
            template: sum(
                row["generator_params"]["design_template"] == template for row in rows
            )
            for template in DESIGN_TEMPLATES
        }
        raw_template_counts = {
            template: sum(
                params["design_template"] == template for params in params_grid
            )
            for template in DESIGN_TEMPLATES
        }
        stats = {
            "raw_combinations": len(params_grid),
            "rejected": rejected,
            "accepted_before_limit": accepted_before_limit,
            "queued": len(rows),
            "raw_template_counts": raw_template_counts,
            "template_counts": template_counts,
        }
        return rows, stats

    def write_queue(
        self,
        batch_id: str,
        *,
        limit: int | None = None,
        queue_dir: str | Path = QUEUE_DIR,
    ) -> tuple[Path, list[dict[str, Any]], dict[str, Any]]:
        """把候选按稳定 JSONL 口径写入指定批次队列。"""

        if _BATCH_ID.fullmatch(batch_id) is None or batch_id in {".", ".."}:
            raise ValueError("batch_id 只能包含字母、数字、点、下划线与连字符")
        rows, stats = self.enumerate_queue_rows(limit=limit)
        directory = Path(queue_dir)
        directory.mkdir(parents=True, exist_ok=True)
        destination = directory / f"{batch_id}.jsonl"
        payload = "\n".join(
            json.dumps(
                row,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            for row in rows
        )
        destination.write_text(
            f"{payload}\n" if payload else "",
            encoding="utf-8",
        )
        return destination, rows, stats

    def _dataset_profile(self) -> DatasetProfile:
        if self._profile_cache is None:
            self._profile_cache = self.connector.dataset_profile()
        return self._profile_cache

    def _eligible_columns(
        self,
    ) -> tuple[tuple[ColumnProfile, ...], tuple[ColumnProfile, ...]]:
        registered = registered_profile_column_names()
        columns = self._dataset_profile().columns
        treatments = tuple(
            sorted(
                (
                    column
                    for column in columns
                    if column.role is ColumnRole.TREATMENT and column.name in registered
                ),
                key=lambda column: column.name,
            )
        )
        outcomes = tuple(
            sorted(
                (
                    column
                    for column in columns
                    if column.role is ColumnRole.OUTCOME
                    and column.name in registered
                    and (
                        not column.name.startswith("mda_")
                        or column.name.endswith("_says")
                    )
                ),
                key=lambda column: column.name,
            )
        )
        return treatments, outcomes


def build_auto_enum_environment(
    *, seed: int, connector_name: str = "linked"
) -> tuple[DataConnector, AutoEnumTaskGenerator]:
    """按真实环境变量构造指定连接器与自动枚举任务生成器。"""

    if connector_name == "linked":
        # 延迟导入：合流连接器依赖授权数据路径，其他任务族不该为它付代价。
        from shijie.connectors.linked.connector import LinkedDiscourseConnector

        panel_path = os.environ.get("SHIJIE_FIRM_PANEL_PARQUET")
        if not panel_path:
            raise FileNotFoundError(
                "未指定企业面板缓存：请设置环境变量 SHIJIE_FIRM_PANEL_PARQUET"
            )
        connector = LinkedDiscourseConnector(panel_path=panel_path)
        family_path = FAMILY_PATH
    elif connector_name == "finratio":
        from shijie.connectors.finratio.connector import FinRatioConnector

        connector = FinRatioConnector()
        family_path = FINRATIO_FAMILY_PATH
    else:
        raise ValueError(f"未知自动枚举连接器: {connector_name}")
    return connector, AutoEnumTaskGenerator(family_path, connector, seed=seed)


def _queue_connector_name(connector_name: str) -> str:
    return "auto_enum_finratio" if connector_name == "finratio" else "auto_enum"


def _assignment_columns(connector_name: str) -> tuple[str, ...]:
    return ("industry_year",) if connector_name == "finratio" else ("city",)


def _cluster_series(panel: pd.DataFrame, connector_name: str) -> pd.Series:
    if connector_name == "finratio":
        if "industry_year" not in panel:
            raise ValueError("finratio 面板缺少真实处理赋值层字段: industry_year")
        return panel["industry_year"]
    if "city" not in panel:
        raise ValueError("连接器面板缺少真实处理赋值层字段: city")
    return panel["city"]


def _treatment_layer(
    panel: pd.DataFrame,
    x: str,
    connector_name: str,
) -> tuple[pd.DataFrame, str]:
    if connector_name == "finratio":
        required = ["firm_id", "year", "industry_year", x]
        missing = sorted(set(required) - set(panel))
        if missing:
            raise ValueError(f"finratio 面板缺少真实处理赋值层字段: {missing}")
        layer = panel.loc[:, required].dropna(subset=required)
        cluster_column = "industry_year"
        sort_columns = ["industry_year", "firm_id", "year"]
    else:
        required = ["city", "year", x]
        missing = sorted(set(required) - set(panel))
        if missing:
            raise ValueError(f"连接器面板缺少真实处理赋值层字段: {missing}")
        layer = (
            panel.loc[:, required]
            .dropna(subset=required)
            .drop_duplicates(["city", "year"])
        )
        cluster_column = "city"
        sort_columns = ["city", "year"]
    return (
        layer.sort_values(sort_columns, kind="stable").reset_index(drop=True),
        cluster_column,
    )


def _design_for(variation: Variation) -> str:
    if variation is Variation.CONTINUOUS:
        return "continuous_exposure"
    if variation is Variation.STAGGERED_EVENT:
        return "staggered_did"
    return "panel_fe_ols"


def _treatment_metrics(
    panel: pd.DataFrame,
    x: str,
    design_template: str,
    *,
    connector_name: str = "linked_discourse",
) -> dict[str, Any]:
    layer, cluster_column = _treatment_layer(panel, x, connector_name)
    cluster_count = int(layer[cluster_column].nunique())
    if design_template == "continuous_exposure":
        values = pd.to_numeric(layer[x], errors="coerce")
        valid = layer.loc[values.notna(), [cluster_column]].copy()
        valid[x] = values.loc[values.notna()].astype(float)
        within = valid[x] - valid.groupby(cluster_column, sort=True)[x].transform(
            "mean"
        )
        treat_variation = float((within * within).mean()) if not within.empty else 0.0
        variation_ok = math.isfinite(treat_variation) and treat_variation > 0.0
    elif design_template == "staggered_did":
        treated = layer.loc[layer[x].notna(), [cluster_column, x]]
        treated_units = int(treated[cluster_column].nunique())
        treatment_years = int(treated[x].nunique())
        treat_variation = float(treatment_years)
        variation_ok = (
            treated_units >= MIN_STAGGERED_UNITS
            and treatment_years >= MIN_STAGGERED_YEARS
        )
    else:
        distinct_values = int(layer[x].nunique())
        treat_variation = float(max(distinct_values - 1, 0))
        variation_ok = distinct_values >= 2
    return {
        "cluster_count": cluster_count,
        "treat_variation": round(treat_variation, 12),
        "variation_ok": bool(variation_ok),
    }


def _normalized_novelty_key(x: str, y: str, population: str) -> tuple[str, str, str]:
    return tuple(value.strip().casefold() for value in (x, y, population))


def _novelty_key(params: dict[str, Any]) -> str:
    return "|".join(str(params[name]) for name in ("x", "y", "sample_domain"))


def _task_key(family_id: str, seed: int, params: dict[str, Any]) -> str:
    return _stable_identifier(
        "t",
        {
            "family_id": family_id,
            "seed": seed,
            "index": 0,
            "mode": "onsite",
            "track": Track.REAL.value,
            "params": params,
        },
    )


def _rank_score(prescreen: dict[str, Any]) -> float:
    score = (
        math.log1p(int(prescreen["usable_n"]))
        * math.log1p(int(prescreen["usable_cluster_count"]))
        * (
            0.2 * float(prescreen["treat_within_share"])
            + 0.8 * float(prescreen["outcome_within_share"])
        )
    )
    return round(score, 12)


def _ranking_metrics(
    panel: pd.DataFrame,
    x: str,
    y: str,
    *,
    connector_name: str = "linked_discourse",
) -> dict[str, Any]:
    complete = panel.loc[panel[x].notna() & panel[y].notna()].copy()
    treatment_layer, cluster_column = _treatment_layer(
        complete,
        x,
        connector_name,
    )
    complete_clusters = _cluster_series(complete, connector_name)
    return {
        "usable_n": len(complete),
        "usable_cluster_count": int(complete_clusters.nunique()),
        "treat_within_share": _within_variation_share(
            treatment_layer,
            x,
            cluster_column,
        ),
        "outcome_within_share": _within_variation_share(
            complete,
            y,
            "firm_id",
        ),
    }


def _within_variation_share(
    frame: pd.DataFrame,
    value_column: str,
    group_column: str,
) -> float:
    values = pd.to_numeric(frame[value_column], errors="coerce")
    valid = frame.loc[values.notna(), [group_column]].copy()
    valid[value_column] = values.loc[values.notna()].astype(float)
    if valid.empty:
        return 0.0
    centered = valid[value_column] - valid[value_column].mean()
    total_ss = float((centered * centered).sum())
    if not math.isfinite(total_ss) or total_ss <= 0.0:
        return 0.0
    within = valid[value_column] - valid.groupby(group_column, sort=True)[
        value_column
    ].transform("mean")
    share = float((within * within).sum()) / total_ss
    return round(share, 12) if math.isfinite(share) else 0.0


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="自动枚举并预筛真实研究任务")
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--limit", type=int)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    _, generator = build_auto_enum_environment(seed=args.seed)
    destination, _, stats = generator.write_queue(
        args.batch_id,
        limit=args.limit,
    )
    print(f"候选空间原始组合数: {stats['raw_combinations']}")
    print(f"样本域淘汰数: {stats['rejected']['sample_domain']}")
    print(f"分层 n 淘汰数: {stats['rejected']['layer_n']}")
    print(f"处理饱和淘汰数: {stats['rejected']['saturation']}")
    print(f"处理变异淘汰数: {stats['rejected']['treatment_variation']}")
    print(f"聚类数淘汰数: {stats['rejected']['cluster_count']}")
    print(f"新颖性去重淘汰数: {stats['rejected']['novelty']}")
    print(f"最终入队条数: {stats['queued']}")
    print(
        "设计模板条数: "
        + ", ".join(
            f"{name}={stats['template_counts'][name]}" for name in DESIGN_TEMPLATES
        )
    )
    print(f"队列文件: {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "AutoEnumTaskGenerator",
    "FAMILY_ID",
    "FAMILY_PATH",
    "FINRATIO_FAMILY_ID",
    "FINRATIO_FAMILY_PATH",
    "MAX_DOMINANT_SHARE",
    "build_auto_enum_environment",
]

"""真实数据任务生成器：地方政府政策话语 → 辖区上市公司的话语与行为。

只覆写 `TaskGenerator` 的面板构造与问题措辞两个方法，参数校验、采样、
网格枚举、任务打包全部沿用基类——真实轨与合成轨共用同一套任务契约。

本生成器只出 `Track.REAL` 任务：真实数据没有注入真值。

与 `RealDidTaskGenerator` 的差别是**识别策略**：那个族用试验区批复年份做
离散冲击，但 4 个试验区的批复年是 null，DiD 做不成主设定；本族改用
**连续的政府话语强度**，配企业+年双固定效应，识别来自同城不同年的话语起落。
"""

from __future__ import annotations

from typing import Any

import pandas as pd

import copy

import numpy as np

from shijie.connectors.linked.panel import CONCEPT_WORDS
from shijie.core.schemas import TaskPublic
from shijie.taskgen.registry import (
    TaskGenerator,
    _choice,
    _integer_values,
    _parse_enum,
    _sample_integer,
)

# 标签必须与词表实际抓到的东西一致。旧标签「专精特新与技术创新」把 12% 的词
# 摆在最前面，读者会当成专精特新政策话语——实测该族 89.9% 的命中来自「研发投入」。
_CONCEPT_LABELS = {
    "digital_technology": "数字化与智能技术披露",
    "green_transition": "绿色低碳与节能披露",
    "rnd_innovation": "研发与技术创新披露",
}
_BEHAVIOR_LABELS = {
    "asset_growth": "资产增长率",
    "roa": "总资产净利率",
    "leverage": "资产负债率",
    "revenue_ps": "每股营业收入",
}
_GOV_MEASURE_LABELS = {
    "mention_binary": "是否提及",
    "intensity_per_10k": "提及密度（每万字）",
}
_INDUSTRY_LABELS = {
    "manufacturing": "制造业企业",
    "tech_services": "信息技术与科研服务业企业",
    "non_financial": "非金融企业",
    "all": "全部行业企业",
}
_SIZE_LABELS = {
    "small": "营收规模最小三分之一",
    "mid": "营收规模居中三分之一",
    "large": "营收规模最大三分之一",
    "all": "各规模",
}

_MANUFACTURING = ("C",)
_TECH_SERVICES = ("I", "M")
_FINANCIAL = ("J",)

# 面板真实覆盖的年份。企业侧受 MD&A 库起点限制，政府侧领先一年已在连接器里处理。
PANEL_YEARS = (2010, 2023)


class GovDiscourseTaskGenerator(TaskGenerator):
    """在话语传导面板上生成「政府说 → 企业说/做」任务。"""

    # 基类的 _validate_params / _sample_params 把字段名硬编码成
    # {concept, policy_batch, window, subgroup, outcome_layer}，
    # 与「族 YAML 是参数契约的唯一来源」这条相矛盾。本族的字段不同，
    # 因此在子类里按自己的 schema 覆写这两个方法；基类不动，
    # 免得连坐 real_pilot_did 与合成族。
    _FIELDS = ("concept", "outcome_layer", "behavior_outcome", "gov_measure", "window", "subgroup")
    _SUBGROUP_FIELDS = ("industry_scope", "size_tercile", "ownership")

    def _validate_params(self, params: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(params, dict):
            raise ValueError("任务参数必须是映射")
        if set(params) != set(self._FIELDS):
            raise ValueError(f"任务参数字段必须严格等于 {sorted(self._FIELDS)}")

        schema = self.family["params"]
        window = params["window"]
        subgroup = params["subgroup"]
        if not isinstance(window, dict) or set(window) != {"pre_years", "post_years"}:
            raise ValueError("window 必须包含 pre_years 与 post_years")
        if not isinstance(subgroup, dict) or set(subgroup) != set(self._SUBGROUP_FIELDS):
            raise ValueError(f"subgroup 字段必须严格等于 {sorted(self._SUBGROUP_FIELDS)}")

        allowed = {
            "concept": schema["concept"]["values"],
            "outcome_layer": schema["outcome_layer"]["values"],
            "behavior_outcome": schema["behavior_outcome"]["values"],
            "gov_measure": schema["gov_measure"]["values"],
            **{
                name: _parse_enum(schema["subgroup"]["fields"][name])
                for name in self._SUBGROUP_FIELDS
            },
        }
        values = {
            "concept": params["concept"],
            "outcome_layer": params["outcome_layer"],
            "behavior_outcome": params["behavior_outcome"],
            "gov_measure": params["gov_measure"],
            **subgroup,
        }
        for name, value in values.items():
            if value not in allowed[name]:
                raise ValueError(f"{name} 取值无效: {value!r}")

        # 两层的取值必须自洽：行为层要指定结果变量，话语层不许指定。
        if params["outcome_layer"] == "behavior" and params["behavior_outcome"] == "none":
            raise ValueError("outcome_layer=behavior 时 behavior_outcome 不能为 none")
        if params["outcome_layer"] == "discourse" and params["behavior_outcome"] != "none":
            raise ValueError("outcome_layer=discourse 时 behavior_outcome 必须为 none")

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
        layer = _choice(rng, schema["outcome_layer"]["values"])
        behaviors = [value for value in schema["behavior_outcome"]["values"] if value != "none"]
        return {
            "concept": _choice(rng, schema["concept"]["values"]),
            "outcome_layer": layer,
            "behavior_outcome": _choice(rng, behaviors) if layer == "behavior" else "none",
            "gov_measure": _choice(rng, schema["gov_measure"]["values"]),
            "window": {
                "pre_years": _sample_integer(rng, window_fields["pre_years"]),
                "post_years": _sample_integer(rng, window_fields["post_years"]),
            },
            "subgroup": {
                name: _choice(rng, _parse_enum(subgroup_fields[name]))
                for name in self._SUBGROUP_FIELDS
            },
        }

    def _panel_for(self, params: dict[str, Any]) -> tuple[pd.DataFrame, tuple[int, int], str]:
        concept = params["concept"]
        if concept not in CONCEPT_WORDS:
            raise ValueError(f"未知概念族: {concept}")
        layer = params["outcome_layer"]
        window = params["window"]

        if layer == "discourse":
            outcome_column = f"mda_{concept}_says"
        else:
            behavior = params["behavior_outcome"]
            if behavior == "none":
                raise ValueError("outcome_layer=behavior 时必须指定 behavior_outcome")
            outcome_column = behavior

        gov_column = (
            f"gov_{concept}_says"
            if params["gov_measure"] == "mention_binary"
            else f"gov_{concept}_per_10k"
        )

        # 窗口参数在本族里是**样本年份跨度**，不是围绕某个批复年的前后窗——
        # 本族没有离散冲击。取面板中段对称收缩，保证不同窗口设定真的取到不同样本。
        mid = (PANEL_YEARS[0] + PANEL_YEARS[1]) // 2
        requested_range = (
            max(PANEL_YEARS[0], mid - int(window["pre_years"]) - 2),
            min(PANEL_YEARS[1], mid + int(window["post_years"]) + 2),
        )

        variables = [
            "industry",
            "is_financial",
            "province",
            "revenue_ps",
            "net_assets_ps",
            "mda_chars",
            "mda_is_truncated",
            "gov_source_level",
            gov_column,
            *dict.fromkeys(_BEHAVIOR_LABELS),
            *[f"mda_{name}_says" for name in CONCEPT_WORDS],
            *[f"gov_{name}_says" for name in CONCEPT_WORDS],
            *[f"gov_{name}_per_10k" for name in CONCEPT_WORDS],
        ]
        panel = self.connector.fetch_panel(
            unit="firm_year",
            variables=list(dict.fromkeys(variables)),
            year_range=requested_range,
        ).df
        if panel.empty:
            raise ValueError(f"请求年份 {requested_range} 在数据源中没有观测")

        panel = _apply_subgroup(panel, params["subgroup"])
        # 回归聚类沿用 city_id 命名，但连接器仍需保留 city 作为面板键。
        panel["city_id"] = panel["city"]
        panel = panel.sort_values(["firm_id", "year"], kind="stable").reset_index(drop=True)
        panel = panel.loc[panel[outcome_column].notna() & panel[gov_column].notna()]
        panel = panel.reset_index(drop=True)
        if panel.empty:
            raise ValueError("所选任务参数没有可用企业年份观测")

        # 声明的年份范围必须等于面板最终真实覆盖的年份，不能声称不存在的数据。
        year_range = (int(panel["year"].min()), int(panel["year"].max()))
        return panel, year_range, outcome_column

    def _public_task(
        self,
        task_id: str,
        params: dict[str, Any],
        year_range: tuple[int, int],
        index: int,
    ) -> TaskPublic:
        task = super()._public_task(task_id, params, year_range, index)
        return task.model_copy(
            update={
                "data_scope": task.data_scope.model_copy(
                    update={
                        "tables": ["firm_year_discourse", "city_year_discourse"]
                    }
                )
            }
        )

    def _question(self, params: dict[str, Any]) -> str:
        subgroup = params["subgroup"]
        concept = _CONCEPT_LABELS[params["concept"]]
        measure = _GOV_MEASURE_LABELS[params["gov_measure"]]
        population = "、".join(
            [_INDUSTRY_LABELS[subgroup["industry_scope"]], _SIZE_LABELS[subgroup["size_tercile"]]]
        )
        if params["outcome_layer"] == "discourse":
            outcome = f"这些企业在当年年报管理层讨论与分析中提到「{concept}」的概率"
        else:
            outcome = f"这些企业当年的{_BEHAVIOR_LABELS[params['behavior_outcome']]}"
        return (
            f"一个城市的政府工作报告在上一年对「{concept}」的{measure}越高，"
            f"该市注册的{population}，{outcome}是否越高？"
        )


def _apply_subgroup(panel: pd.DataFrame, subgroup: dict[str, str]) -> pd.DataFrame:
    """按行业与规模代理切分子样本。与 real_did 同一套口径，不另起一份。"""
    panel = apply_industry_scope(panel, subgroup["industry_scope"])

    tercile = subgroup["size_tercile"]
    if tercile != "all":
        panel = _size_tercile(panel, tercile)
    return panel.copy()


def apply_industry_scope(panel: pd.DataFrame, scope: str) -> pd.DataFrame:
    """按政府话语任务族的既有行业口径切分样本域。"""
    if scope == "manufacturing":
        panel = panel.loc[panel["industry"].isin(_MANUFACTURING)]
    elif scope == "tech_services":
        panel = panel.loc[panel["industry"].isin(_TECH_SERVICES)]
    elif scope == "non_financial":
        panel = panel.loc[~panel["industry"].isin(_FINANCIAL) & ~panel["is_financial"]]
    return panel.copy()


def _size_tercile(panel: pd.DataFrame, tercile: str) -> pd.DataFrame:
    """按每股营业收入的年度内三分位取子样本。

    分位在每个年度内单独计算，避免把跨年度的价格与规模漂移当成组间差异。
    """
    if panel.empty:
        return panel
    ranks = panel.groupby("year")["revenue_ps"].rank(pct=True, method="average")
    if tercile == "small":
        mask = ranks.le(1 / 3)
    elif tercile == "mid":
        mask = ranks.gt(1 / 3) & ranks.le(2 / 3)
    else:
        mask = ranks.gt(2 / 3)
    return panel.loc[mask.fillna(False)]


__all__ = [
    "GovDiscourseTaskGenerator",
    "PANEL_YEARS",
    "apply_industry_scope",
]

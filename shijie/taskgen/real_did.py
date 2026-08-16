"""真实数据任务生成器：试验区设立 × 上市公司财务结果。

只覆写 `TaskGenerator` 的面板构造与问题措辞两个方法，参数校验、采样、
网格枚举、任务打包全部沿用基类——真实轨与合成轨共用同一套任务契约，
差异只在数据从哪里来。

本生成器只出 `Track.REAL` 任务：真实数据没有注入真值，`sample_truth`
会因缺少可注入的结果列而失败，这是刻意的，不做静默降级。
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from shijie.connectors.resset.connector import PILOT_FIRST_YEAR_COLUMN
from shijie.taskgen.registry import TaskGenerator


# 结果变量族 → 真实面板列。
_OUTCOME_COLUMNS = {
    "profitability": "roa",
    "leverage": "leverage",
    "intangible": "intangible_ratio",
    "growth": "asset_growth",
}
_CONCEPT_LABELS = {
    "profitability": "盈利能力",
    "leverage": "资产负债率",
    "intangible": "无形资产比率",
    "growth": "资产增长率",
}
_OUTCOME_LAYER_LABELS = {"level": "水平值", "change": "较上年变化"}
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

# 证监会行业门类代码。
_MANUFACTURING = ("C",)
_TECH_SERVICES = ("I", "M")
_FINANCIAL = ("J",)


class RealDidTaskGenerator(TaskGenerator):
    """在真实上市公司面板上生成试验区 DiD 任务。"""

    def _panel_for(
        self,
        params: dict[str, Any],
    ) -> tuple[pd.DataFrame, tuple[int, int], str]:
        policy_batch = params["policy_batch"]
        window = params["window"]

        events = self.connector.fetch_events(event_type="pilot_zone_ai")
        if policy_batch != "all_batches":
            events = events.loc[events["batch"].eq(policy_batch)]
        if events.empty:
            raise ValueError("所选政策批次没有事件")

        requested_range = (
            int(events["event_year"].min()) - int(window["pre_years"]),
            int(events["event_year"].max()) + int(window["post_years"]),
        )
        outcome_column = _OUTCOME_COLUMNS[params["concept"]]
        # 取全部候选结果列：actor 需要能看到协变量，不只是被问的那一个。
        variables = [
            "industry",
            "is_financial",
            "province",
            "revenue_ps",
            "net_assets_ps",
            PILOT_FIRST_YEAR_COLUMN,
            *dict.fromkeys(_OUTCOME_COLUMNS.values()),
        ]
        panel = self.connector.fetch_panel(
            unit="firm_year",
            variables=variables,
            year_range=requested_range,
        ).df
        if panel.empty:
            raise ValueError(f"请求年份 {requested_range} 在数据源中没有观测")

        panel = _apply_subgroup(panel, params["subgroup"])
        event_years = (
            events[["entity_id", "event_year"]]
            .drop_duplicates("entity_id")
            .rename(columns={"entity_id": "city_id"})
        )
        panel = panel.merge(
            event_years, on="city_id", how="left", validate="many_to_one"
        )
        panel["treated_post"] = (
            panel["event_year"].notna() & panel["year"].ge(panel["event_year"])
        ).astype(float)
        # 单批次任务只把该批次视作处理队列；其他批次仍留作对照。
        panel[PILOT_FIRST_YEAR_COLUMN] = (
            panel["event_year"].fillna(0).astype("int64")
        )

        panel = panel.sort_values(["firm_id", "year"], kind="stable").reset_index(
            drop=True
        )
        if params["outcome_layer"] == "change":
            outcome_column = f"{outcome_column}_change"
            panel[outcome_column] = panel.groupby("firm_id")[
                _OUTCOME_COLUMNS[params["concept"]]
            ].diff()

        panel = panel.loc[panel[outcome_column].notna()].reset_index(drop=True)
        if panel.empty:
            raise ValueError("所选任务参数没有可用企业年份观测")
        # 声明的年份范围必须等于面板最终真实覆盖的年份：请求窗口可能越出
        # 数据覆盖（2021 批次 +4 年 = 2025，面板止于 2023），差分口径还会
        # 吃掉首年。任何一处对不上，data_scope 就是在声称不存在的数据。
        year_range = (int(panel["year"].min()), int(panel["year"].max()))
        return panel, year_range, outcome_column

    def _question(self, params: dict[str, Any]) -> str:
        subgroup = params["subgroup"]
        window = params["window"]
        concept = _CONCEPT_LABELS[params["concept"]]
        batch = (
            "全部批次"
            if params["policy_batch"] == "all_batches"
            else params["policy_batch"].replace("batch_", "") + " 年批次"
        )
        population = "、".join(
            [
                _INDUSTRY_LABELS[subgroup["industry_scope"]],
                _SIZE_LABELS[subgroup["size_tercile"]],
            ]
        )
        layer = _OUTCOME_LAYER_LABELS[params["outcome_layer"]]
        return (
            f"国家人工智能试验区{batch}获批前{window['pre_years']}年、"
            f"后{window['post_years']}年的窗口内，试验区所在城市注册的"
            f"{population}，其{concept}的{layer}是否发生变化？"
        )


def _apply_subgroup(panel: pd.DataFrame, subgroup: dict[str, str]) -> pd.DataFrame:
    """按行业与规模代理切分子样本。"""
    scope = subgroup["industry_scope"]
    if scope == "manufacturing":
        panel = panel.loc[panel["industry"].isin(_MANUFACTURING)]
    elif scope == "tech_services":
        panel = panel.loc[panel["industry"].isin(_TECH_SERVICES)]
    elif scope == "non_financial":
        panel = panel.loc[~panel["industry"].isin(_FINANCIAL) & ~panel["is_financial"]]

    tercile = subgroup["size_tercile"]
    if tercile != "all":
        panel = _size_tercile(panel, tercile)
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


__all__ = ["RealDidTaskGenerator"]

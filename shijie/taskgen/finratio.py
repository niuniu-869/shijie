"""行业需求暴露与存货、现金流结果的任务生成器。"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from shijie.connectors.base import DataConnector
from shijie.connectors.finratio import FinRatioConnector
from shijie.core.schemas import TaskPublic
from shijie.taskgen.registry import (
    TaskGenerator,
    _choice,
    _integer_values,
    _sample_integer,
)


FAMILY_ID = "industry_demand_inventory_cashflow"
FAMILY_PATH = (
    Path(__file__).resolve().parents[2]
    / "tasks"
    / "families"
    / f"{FAMILY_ID}.yaml"
)
PANEL_YEARS = (1999, 2024)

_OUTCOME_LABELS = {
    "inventory_turnover": "存货周转率",
    "operating_cash_flow_growth": "经营活动现金流量净额增长率",
    "revenue_cash_content": "营业收入现金含量",
}


class FinRatioTaskGenerator(TaskGenerator):
    """从 FINRATIO 企业年度面板生成连续行业暴露任务。"""

    _FIELDS = ("outcome", "window")

    def _validate_params(self, params: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(params, dict):
            raise ValueError("任务参数必须是映射")
        if set(params) != set(self._FIELDS):
            raise ValueError(f"任务参数字段必须严格等于 {sorted(self._FIELDS)}")

        schema = self.family["params"]
        outcome = params["outcome"]
        if outcome not in schema["outcome"]["values"]:
            raise ValueError(f"outcome 取值无效: {outcome!r}")

        window = params["window"]
        if not isinstance(window, dict) or set(window) != {
            "pre_years",
            "post_years",
        }:
            raise ValueError("window 必须包含 pre_years 与 post_years")
        for name in ("pre_years", "post_years"):
            value = window[name]
            choices = _integer_values(schema["window"]["fields"][name])
            if isinstance(value, bool) or not isinstance(value, int) or value not in choices:
                raise ValueError(f"window.{name} 取值无效: {value!r}")
        return copy.deepcopy(params)

    def _sample_params(self, rng: np.random.Generator) -> dict[str, Any]:
        schema = self.family["params"]
        return {
            "outcome": _choice(rng, schema["outcome"]["values"]),
            "window": {
                name: _sample_integer(rng, schema["window"]["fields"][name])
                for name in ("pre_years", "post_years")
            },
        }

    def iter_params(self) -> Iterator[dict[str, Any]]:
        schema = self.family["params"]
        for outcome in schema["outcome"]["values"]:
            for pre_years in _integer_values(
                schema["window"]["fields"]["pre_years"]
            ):
                for post_years in _integer_values(
                    schema["window"]["fields"]["post_years"]
                ):
                    yield {
                        "outcome": outcome,
                        "window": {
                            "pre_years": pre_years,
                            "post_years": post_years,
                        },
                    }

    def _panel_for(
        self,
        params: dict[str, Any],
    ) -> tuple[pd.DataFrame, tuple[int, int], str]:
        outcome = str(params["outcome"])
        window = params["window"]
        midpoint = (PANEL_YEARS[0] + PANEL_YEARS[1]) // 2
        requested_range = (
            max(PANEL_YEARS[0], midpoint - int(window["pre_years"])),
            min(PANEL_YEARS[1], midpoint + int(window["post_years"])),
        )
        variables = [
            "industry_name",
            "is_financial",
            "operating_revenue_growth",
            "industry_year_valid_firms",
            "industry_demand_shock",
            *_OUTCOME_LABELS,
        ]
        panel = self.connector.fetch_panel(
            unit="firm_year",
            variables=variables,
            year_range=requested_range,
            filters={},
        ).df
        panel = panel.loc[
            panel[outcome].notna() & panel["industry_demand_shock"].notna()
        ].copy()
        panel = panel.sort_values(["firm_id", "year"], kind="stable").reset_index(
            drop=True
        )
        if panel.empty:
            raise ValueError("所选任务参数没有可用企业年份观测")
        year_range = (int(panel["year"].min()), int(panel["year"].max()))
        return panel, year_range, outcome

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
                    update={"tables": ["firm_year_finratio"]}
                )
            }
        )

    def _question(self, params: dict[str, Any]) -> str:
        outcome = _OUTCOME_LABELS[str(params["outcome"])]
        return (
            "以同行业同年其他企业平均营业收入增长定义的行业需求冲击，"
            f"对样本企业的{outcome}有什么影响？"
        )


def build_finratio_task_environment(
    *,
    seed: int,
    data_dir: str | Path | None = None,
    family_path: str | Path = FAMILY_PATH,
) -> tuple[DataConnector, FinRatioTaskGenerator]:
    connector = FinRatioConnector(data_dir=data_dir)
    return connector, FinRatioTaskGenerator(family_path, connector, seed=seed)


__all__ = [
    "FAMILY_ID",
    "FAMILY_PATH",
    "PANEL_YEARS",
    "FinRatioTaskGenerator",
    "build_finratio_task_environment",
]

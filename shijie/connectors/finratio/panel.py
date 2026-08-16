"""FINRATIO 行业需求暴露面板的确定性构造。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from shijie.connectors.resset.loader import (
    LoadReport,
    load_company_info,
    load_financial_ratios,
)


MIN_INDUSTRY_YEAR_FIRMS = 5


@dataclass(frozen=True, slots=True)
class FinRatioBuildReport:
    source_rows: int
    annual_rows: int
    company_matched_rows: int
    unmatched_rows: int
    cinfo_rows_dropped: int
    small_group_rows_dropped: int
    final_rows: int
    final_firms: int

    def as_dict(self) -> dict[str, int]:
        return {
            "source_rows": self.source_rows,
            "annual_rows": self.annual_rows,
            "company_matched_rows": self.company_matched_rows,
            "unmatched_rows": self.unmatched_rows,
            "cinfo_rows_dropped": self.cinfo_rows_dropped,
            "small_group_rows_dropped": self.small_group_rows_dropped,
            "final_rows": self.final_rows,
            "final_firms": self.final_firms,
        }


def build_finratio_panel(
    data_dir: str | Path,
    *,
    year_range: tuple[int, int] = (1990, 2024),
) -> tuple[pd.DataFrame, FinRatioBuildReport]:
    """构造企业年度面板，并按固定五家门槛计算留一法行业冲击。"""

    directory = Path(data_dir)
    load_report = LoadReport()
    companies = load_company_info(directory / "RESSET_CINFO_1.csv", load_report)
    ratios = load_financial_ratios(
        directory / "RESSET_FINRATIO_1.csv", load_report
    )
    ratios = ratios.loc[ratios["year"].between(*year_range)].copy()
    annual_rows = len(ratios)

    company_columns = [
        "stock_code",
        "industry",
        "industry_name",
        "is_financial",
    ]
    panel = ratios.merge(
        companies[company_columns],
        on="stock_code",
        how="inner",
        validate="many_to_one",
    )
    company_matched_rows = len(panel)
    if panel.duplicated(["stock_code", "year"]).any():
        raise ValueError("FINRATIO 年报在企业年度键上不唯一")

    growth = panel["operating_revenue_growth"]
    panel["_valid_growth"] = growth.notna().astype("int64")
    panel["_growth_sum_value"] = growth.fillna(0.0)
    group_keys = ["industry", "year"]
    panel["industry_year_valid_firms"] = panel.groupby(
        group_keys,
        dropna=False,
    )["_valid_growth"].transform("sum")
    group_sum = panel.groupby(group_keys, dropna=False)[
        "_growth_sum_value"
    ].transform("sum")
    peer_count = (
        panel["industry_year_valid_firms"] - panel["_valid_growth"]
    ).where(lambda value: value.gt(0))
    panel["industry_demand_shock"] = (
        group_sum - panel["_growth_sum_value"]
    ) / peer_count

    eligible = (
        panel["industry"].notna()
        & panel["industry"].ne("")
        & panel["industry_year_valid_firms"].ge(MIN_INDUSTRY_YEAR_FIRMS)
    )
    dropped = int((~eligible).sum())
    print(f"finratio_leave_one_out_dropped_rows={dropped}")
    panel = panel.loc[eligible].copy()
    panel["industry_year"] = (
        panel["industry"].astype(str)
        + ":"
        + panel["year"].astype(str)
    )
    panel = panel.rename(columns={"stock_code": "firm_id"})
    panel = panel.drop(columns=["_valid_growth", "_growth_sum_value"])

    ordered = [
        "firm_id",
        "year",
        "industry",
        "industry_name",
        "is_financial",
        "industry_year",
        "operating_revenue_growth",
        "industry_year_valid_firms",
        "industry_demand_shock",
        "inventory_turnover",
        "operating_cash_flow_growth",
        "revenue_cash_content",
    ]
    panel = (
        panel.loc[:, ordered]
        .sort_values(["firm_id", "year"], kind="stable")
        .reset_index(drop=True)
    )
    report = FinRatioBuildReport(
        source_rows=load_report.finratio_rows_total,
        annual_rows=annual_rows,
        company_matched_rows=company_matched_rows,
        unmatched_rows=annual_rows - company_matched_rows,
        cinfo_rows_dropped=load_report.cinfo_rows_dropped,
        small_group_rows_dropped=dropped,
        final_rows=len(panel),
        final_firms=int(panel["firm_id"].nunique()),
    )
    return panel, report


__all__ = [
    "MIN_INDUSTRY_YEAR_FIRMS",
    "FinRatioBuildReport",
    "build_finratio_panel",
]

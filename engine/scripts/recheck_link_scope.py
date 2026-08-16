#!/usr/bin/env python3
"""复算：去掉「必须有 MD&A 记录」这层筛选后，同一规格的结论会不会变。

为什么需要：`shijie/connectors/linked/panel.py:193` 对 MD&A 做**无条件 inner join**，
哪怕处理变量是政府工作报告文本、结果变量是财务指标，任务面板也一律先按年报
可得性筛一遍，样本从约 60,000 行降到约 39,000 行。MD&A 可得性与企业规模、
上市年限、披露质量相关，是一层选择而不是随机缺失。

2026-08-14 实测：三条被 dsh-batch-1 报为「精确零」的融资端关系，
去掉这层筛选后全部变成显著负相关（最强的一条 p<0.0001）。

时序必须与连接器一致：`panel.py:206` 把政府报告年份 +GOV_LEAD_YEARS，
即 t−1 年的报告配 t 年的企业。漏掉这个滞后会得出完全相反的结论——
第一次复算就栽在这里（创新话语→ROA 从 p=0.008 变成 p=0.34）。

用法（需要 SHIJIE_MDA_DB / SHIJIE_GOV_REPORT_DIR / SHIJIE_FIRM_PANEL_PARQUET）：
    .venv/bin/python engine/scripts/recheck_link_scope.py
"""

from __future__ import annotations

import os
import warnings

import pandas as pd
import pyfixest as pf

from shijie.connectors.linked.connector import (
    MUNICIPALITIES,
    LinkedDiscourseConnector,
    _batched,
)
from shijie.connectors.linked.panel import GOV_LEAD_YEARS, reduce_documents

warnings.filterwarnings("ignore")

# (x, y, 样本域, 归档 β/p/n)——归档值取自各 run 账本 ESTIMATE 事件。
CASES = [
    ("gov_rnd_innovation_count", "roa", "non_financial", "+0.000703 0.0085 38,605"),
    ("gov_rnd_innovation_count", "roa", "all", "+0.000699 0.0093 39,420"),
    ("gov_rnd_innovation_count", "asset_growth", "all", "+0.002213 0.0402 39,415"),
    ("gov_digital_technology_count", "roa", "non_financial", "+0.000021 0.8384 38,605"),
    ("gov_rnd_innovation_per_10k", "leverage", "all", "-0.001132 0.3487 39,420"),
    ("gov_digital_technology_per_10k", "leverage", "all", "+0.000218 0.6679 39,420"),
    ("gov_digital_technology_per_10k", "leverage", "non_financial", "+0.000166 0.7418 38,605"),
]


def gov_only_panel() -> pd.DataFrame:
    """只要求城市有政府工作报告，不要求企业有 MD&A 记录。"""

    connector = LinkedDiscourseConnector(
        panel_path=os.environ["SHIJIE_FIRM_PANEL_PARQUET"]
    )
    low, high = connector.year_range
    gov_low, gov_high = low - GOV_LEAD_YEARS, high
    placeholders = ",".join("?" * len(MUNICIPALITIES))
    with connector._gov_connection() as connection:
        cursor = connection.execute(
            "SELECT city_name, year, content, length(content) FROM city_reports"
            " WHERE year BETWEEN ? AND ? AND content IS NOT NULL"
            " UNION ALL "
            "SELECT province_name, year, content, length(content) FROM province_reports"
            f" WHERE province_name IN ({placeholders})"
            " AND year BETWEEN ? AND ? AND content IS NOT NULL",
            (gov_low, gov_high, *MUNICIPALITIES, gov_low, gov_high),
        )
        gov = reduce_documents(_batched(cursor), "gov")
        levels = pd.read_sql(
            "SELECT city_name, year, 'city' AS source_level FROM city_reports"
            " WHERE year BETWEEN ? AND ?"
            " UNION ALL "
            "SELECT province_name AS city_name, year,"
            " 'province_as_municipality' AS source_level FROM province_reports"
            f" WHERE province_name IN ({placeholders}) AND year BETWEEN ? AND ?",
            connection,
            params=(gov_low, gov_high, *MUNICIPALITIES, gov_low, gov_high),
        )

    panel = pd.read_parquet(os.environ["SHIJIE_FIRM_PANEL_PARQUET"])
    panel["city"] = panel["city_id"].map(connector._normalize_city)
    gov = gov.merge(levels, on=["city_name", "year"], how="left")
    gov["city"] = gov["city_name"].map(connector._normalize_city)
    gov["year"] = gov["year"] + GOV_LEAD_YEARS
    gov_columns = ["city", "year"] + [
        column
        for column in gov.columns
        if column.startswith("gov_") and column != "gov_chars"
    ]
    merged = panel.merge(gov[gov_columns], on=["city", "year"], how="inner")
    return merged[(merged.year >= low) & (merged.year <= high)]


def main() -> int:
    merged = gov_only_panel()
    header = f"{'X':34s} {'Y':13s} {'域':13s} {'β直连':>11s} {'p':>7s} {'n':>7s} | 归档 β/p/n"
    print(header)
    for x, y, domain, archived in CASES:
        frame = merged if domain == "all" else merged[~merged.is_financial.astype(bool)]
        frame = frame.dropna(subset=[y, x]).copy()
        low, high = frame[y].quantile([0.01, 0.99])
        frame["_y"] = frame[y].clip(low, high)
        fit = pf.feols(f"_y ~ {x} | firm_id + year", data=frame, vcov={"CRV1": "city"})
        row = fit.tidy().iloc[0]
        print(
            f"{x:34s} {y:13s} {domain:13s} {row['Estimate']:+11.6f} "
            f"{row['Pr(>|t|)']:7.4f} {int(fit._N):7,d} | {archived}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

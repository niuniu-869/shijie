"""RESSET 原始 CSV → 企业—年度面板。

三条硬约束写死在本模块里：

1. **只读**。数据留在授权目录内，本模块不写回、不改名、不复制原始文件。
2. **不读个人信息**。CINFO 含董秘/证券事务代表/法人代表/总经理的姓名、
   电话、传真、邮箱（第 28–39、53–56 列），列白名单里一律不出现。
3. **不静默截断**。CINFO 有 129 行因自由文本转义导致列宽漂移，本模块按
   字段格式自校验后丢弃不可信行，并把丢弃数记进 `LoadReport`。
"""

from __future__ import annotations

import csv
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from shijie.connectors.resset.zones import normalize_city


# CINFO 列白名单：索引 → 面板列名。刻意停在第 27 列，之后是联系方式。
_CINFO_COLUMNS = {
    2: "company_code",
    7: "stock_code",
    17: "industry",
    18: "industry_name",
    21: "is_financial",
    23: "province",
    25: "city_name",
    27: "region_name",
}
_CINFO_HEADER_WIDTH = 58

# FINRATIO 字段映射：原始代码 → 面板列名。百分数字段在 _PERCENT_FIELDS 里换算。
_FINRATIO_COLUMNS = {
    "CompanyCode": "company_code",
    "A_Stkcd": "stock_code",
    "Enddt": "end_date",
    "Reporttype": "report_type",
    "ROACut": "roa",
    "ROE": "roe",
    "DbAstRt": "leverage",
    "IntanAssRt": "intangible_ratio",
    "TotAstYTDGrRt": "asset_growth",
    "NAPS": "net_assets_ps",
    "MIncmPS": "revenue_ps",
    "OpeIncmGrRt": "operating_revenue_growth",
    "InvtrTrRat": "inventory_turnover",
    "NOCFGrRt": "operating_cash_flow_growth",
    "OpeIncmCashCvr": "revenue_cash_content",
}
_PERCENT_FIELDS = (
    "roa",
    "roe",
    "leverage",
    "intangible_ratio",
    "asset_growth",
    "operating_revenue_growth",
    "operating_cash_flow_growth",
    "revenue_cash_content",
)

_STOCK_CODE_PATTERN = r"\d{6}"
_STOCK_CODE_RE = re.compile(rf"^{_STOCK_CODE_PATTERN}$")
_COMPANY_CODE_RE = re.compile(r"^\d+$")

# 自校验用到的 CINFO 列位置，与 _CINFO_COLUMNS 同源。
_INDEX_STOCK = 7
_INDEX_COMPANY = 2
_INDEX_INDUSTRY = 17


@dataclass(slots=True)
class LoadReport:
    """一次面板构建的可核查记录，写进披露表用。"""

    cinfo_rows_total: int = 0
    cinfo_rows_dropped: int = 0
    finratio_rows_total: int = 0
    panel_rows: int = 0
    panel_firms: int = 0
    unmatched_firms: int = 0
    dropped_reasons: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "cinfo_rows_total": self.cinfo_rows_total,
            "cinfo_rows_dropped": self.cinfo_rows_dropped,
            "finratio_rows_total": self.finratio_rows_total,
            "panel_rows": self.panel_rows,
            "panel_firms": self.panel_firms,
            "unmatched_firms": self.unmatched_firms,
            "dropped_reasons": dict(self.dropped_reasons),
        }


def load_company_info(path: str | Path, report: LoadReport) -> pd.DataFrame:
    """读取 CINFO 的标识与注册地字段，逐行自校验后返回公司维表。"""
    records: list[dict[str, object]] = []
    with open(path, encoding="gb18030", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        if len(header) != _CINFO_HEADER_WIDTH:
            raise ValueError(
                f"CINFO 表头应为 {_CINFO_HEADER_WIDTH} 列，实际 {len(header)} 列"
            )
        for row in reader:
            report.cinfo_rows_total += 1
            reason = _cinfo_reject_reason(row)
            if reason is not None:
                report.cinfo_rows_dropped += 1
                report.dropped_reasons[reason] = (
                    report.dropped_reasons.get(reason, 0) + 1
                )
                continue
            record = {name: row[index].strip() for index, name in _CINFO_COLUMNS.items()}
            record["city_id"] = normalize_city(
                record["city_name"], record["region_name"]
            )
            records.append(record)
    frame = pd.DataFrame.from_records(records)
    frame["is_financial"] = frame["is_financial"].eq("1")
    return frame.drop(columns=["city_name", "region_name"])


def _cinfo_reject_reason(row: list[str]) -> str | None:
    """行不可信时返回原因，可信时返回 None。"""
    if len(row) < _CINFO_HEADER_WIDTH:
        return "row_too_short"
    code = row[_INDEX_STOCK].strip()
    if not code:
        return "no_a_share_code"
    if not _STOCK_CODE_RE.match(code):
        return "malformed_stock_code"
    if not _COMPANY_CODE_RE.match(row[_INDEX_COMPANY].strip()):
        return "malformed_company_code"
    # 列位移的典型症状：本该是行业门类代码的位置出现了长文本。
    if len(row[_INDEX_INDUSTRY].strip()) > 4:
        return "shifted_columns"
    return None


def load_financial_ratios(path: str | Path, report: LoadReport) -> pd.DataFrame:
    """读取 FINRATIO 的年度财务比率，百分数统一换算为比例。"""
    frame = pd.read_csv(
        path,
        encoding="utf-8-sig",
        usecols=list(_FINRATIO_COLUMNS),
        dtype={"CompanyCode": str, "A_Stkcd": str},
        low_memory=False,
    ).rename(columns=_FINRATIO_COLUMNS)
    report.finratio_rows_total = len(frame)

    # 当前交付的该文件全部为年报；换成含季报的数据时这里会自动收敛到年报。
    frame = frame.loc[frame["report_type"].eq("Q4")]
    frame = frame.loc[
        frame["stock_code"].str.fullmatch(_STOCK_CODE_PATTERN, na=False)
    ].copy()
    frame["year"] = frame["end_date"].str.slice(0, 4).astype(int)
    for column in _PERCENT_FIELDS:
        frame[column] = pd.to_numeric(frame[column], errors="coerce") / 100.0
    for column in ("net_assets_ps", "revenue_ps", "inventory_turnover"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    return frame.drop(columns=["end_date", "report_type", "company_code"])


def build_firm_year_panel(
    data_dir: str | Path,
    *,
    year_range: tuple[int, int] = (2008, 2023),
) -> tuple[pd.DataFrame, LoadReport]:
    """合并公司维表与财务比率，返回企业—年度面板。"""
    directory = Path(data_dir)
    report = LoadReport()
    companies = load_company_info(directory / "RESSET_CINFO_1.csv", report)
    ratios = load_financial_ratios(directory / "RESSET_FINRATIO_1.csv", report)

    ratios = ratios.loc[ratios["year"].between(*year_range)]
    panel = ratios.merge(
        companies.drop(columns=["company_code"]),
        on="stock_code",
        how="inner",
        validate="many_to_one",
    )
    report.unmatched_firms = int(
        ratios["stock_code"].nunique() - panel["stock_code"].nunique()
    )
    panel = panel.rename(columns={"stock_code": "firm_id"})
    panel = panel.loc[panel["city_id"].ne("")].reset_index(drop=True)

    ordered = [
        "firm_id",
        "year",
        "city_id",
        "province",
        "industry",
        "industry_name",
        "is_financial",
        "roa",
        "roe",
        "leverage",
        "intangible_ratio",
        "asset_growth",
        "net_assets_ps",
        "revenue_ps",
    ]
    panel = panel.loc[:, ordered].sort_values(["firm_id", "year"]).reset_index(drop=True)
    report.panel_rows = len(panel)
    report.panel_firms = int(panel["firm_id"].nunique())
    return panel, report


def source_fingerprint(data_dir: str | Path) -> str:
    """对两个原始文件取 SHA-256，作为数据快照指纹。"""
    directory = Path(data_dir)
    digest = hashlib.sha256()
    for name in ("RESSET_CINFO_1.csv", "RESSET_FINRATIO_1.csv"):
        path = directory / name
        if not path.is_file():
            raise FileNotFoundError(f"缺少 RESSET 原始文件: {path}")
        file_digest = hashlib.sha256()
        with open(path, "rb") as handle:
            while chunk := handle.read(1 << 22):
                file_digest.update(chunk)
        digest.update(name.encode("utf-8"))
        digest.update(file_digest.digest())
    return f"sha256:{digest.hexdigest()}"


__all__ = [
    "LoadReport",
    "build_firm_year_panel",
    "load_company_info",
    "load_financial_ratios",
    "source_fingerprint",
]

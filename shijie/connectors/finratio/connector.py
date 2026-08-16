"""RESSET FINRATIO 行业需求暴露连接器。"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from shijie.connectors.base import (
    DataConnector,
    DocumentRef,
    PanelResult,
    TableSchema,
)
from shijie.connectors.finratio.panel import (
    MIN_INDUSTRY_YEAR_FIRMS,
    FinRatioBuildReport,
    build_finratio_panel,
)
from shijie.connectors.profile import (
    ColumnProfile,
    ColumnRole,
    DatasetProfile,
    KnownDefect,
    Measurement,
    Variation,
    build_dataset_profile,
)
from shijie.connectors.resset.connector import resolve_data_dir
from shijie.connectors.resset.loader import source_fingerprint
from shijie.core.schemas import DataManifest, ManifestQuery


TABLE_NAMES = ("firm_year_finratio",)

_DESCRIPTIONS = {
    "firm_id": "企业标识（A 股六位代码）",
    "year": "会计年度",
    "industry": "证监会行业门类代码",
    "industry_name": "证监会行业门类名称",
    "is_financial": "金融行业标记",
    "industry_year": "行业与会计年度组成的聚类标识",
    "operating_revenue_growth": "本企业营业收入增长率",
    "industry_year_valid_firms": "行业年度内营业收入增长率非空的企业数",
    "industry_demand_shock": "同行业同年其他企业营业收入增长率的留一均值",
    "inventory_turnover": "存货周转率",
    "operating_cash_flow_growth": "经营活动现金流量净额增长率",
    "revenue_cash_content": "营业收入现金含量",
}
_UNITS = {
    "year": "年",
    "operating_revenue_growth": "比例（原始百分数已除以 100）",
    "industry_year_valid_firms": "家",
    "industry_demand_shock": "比例（原始百分数已除以 100）",
    "inventory_turnover": "次",
    "operating_cash_flow_growth": "比例（原始百分数已除以 100）",
    "revenue_cash_content": "比例（原始百分数已除以 100）",
}


def _frame_hash(frame: pd.DataFrame) -> str:
    digest = hashlib.sha256()
    digest.update("\0".join(frame.columns).encode("utf-8"))
    digest.update("\0".join(str(dtype) for dtype in frame.dtypes).encode("utf-8"))
    digest.update(pd.util.hash_pandas_object(frame, index=False).values.tobytes())
    return f"sha256:{digest.hexdigest()}"


class FinRatioConnector(DataConnector):
    name = "finratio"
    version = "0.1.0"

    def __init__(
        self,
        data_dir: str | Path | None = None,
        *,
        year_range: tuple[int, int] = (1990, 2024),
    ) -> None:
        self.data_dir = resolve_data_dir(data_dir)
        self.year_range = year_range
        self._tables: dict[str, pd.DataFrame] = {}
        self._build_report: FinRatioBuildReport | None = None
        self._fingerprint: str | None = None

    @property
    def build_report(self) -> FinRatioBuildReport:
        if self._build_report is None:
            self._load_table(TABLE_NAMES[0])
        assert self._build_report is not None
        return self._build_report

    def _load_table(self, table: str) -> pd.DataFrame:
        if table not in TABLE_NAMES:
            raise KeyError(table)
        if table not in self._tables:
            panel, report = build_finratio_panel(
                self.data_dir,
                year_range=self.year_range,
            )
            self._tables[table] = panel
            self._build_report = report
        return self._tables[table]

    def manifest(self) -> DataManifest:
        return DataManifest(
            connector=self.name,
            connector_version=self.version,
            snapshot_fingerprint=self.fingerprint(),
            queries=[],
        )

    def list_tables(self) -> list[str]:
        return list(TABLE_NAMES)

    def table_schema(self, table: str) -> TableSchema:
        frame = self._load_table(table)
        return TableSchema(
            table=table,
            columns=[
                {
                    "name": str(column),
                    "dtype": str(dtype),
                    "unit": _UNITS.get(str(column)),
                    "missing_codes": [],
                    "description_zh": _DESCRIPTIONS.get(str(column), str(column)),
                }
                for column, dtype in frame.dtypes.items()
            ],
        )

    def fetch_panel(
        self,
        *,
        unit: str,
        variables: list[str],
        year_range: tuple[int, int],
        filters: dict[str, Any] | None = None,
    ) -> PanelResult:
        if unit != "firm_year":
            raise ValueError(f"不支持的面板单位: {unit}")
        if year_range[0] > year_range[1]:
            raise ValueError("year_range 起始年份不得晚于结束年份")

        source = self._load_table(TABLE_NAMES[0])
        unknown = sorted(set(variables) - set(source.columns))
        if unknown:
            raise KeyError(
                f"未知字段: {', '.join(unknown)}；"
                f"本连接器可用字段: {', '.join(map(str, source.columns))}"
            )
        selected = source.loc[source["year"].between(*year_range)].copy()
        for column, value in (filters or {}).items():
            if column not in source.columns:
                raise KeyError(f"未知筛选字段: {column}")
            if value is None:
                selected = selected.loc[selected[column].isna()]
            elif isinstance(value, (list, tuple, set, frozenset)):
                selected = selected.loc[selected[column].isin(value)]
            else:
                selected = selected.loc[selected[column].eq(value)]

        keys = ["firm_id", "year", "industry", "industry_year"]
        output_columns = list(dict.fromkeys([*keys, *variables]))
        selected = selected.loc[:, output_columns].reset_index(drop=True)
        result_hash = _frame_hash(selected)
        params = {
            "unit": unit,
            "variables": list(variables),
            "year_range": list(year_range),
            "filters": filters or {},
        }
        seed = repr((params, result_hash)).encode("utf-8")
        query = ManifestQuery(
            query_id=f"q_{hashlib.sha256(seed).hexdigest()[:12]}",
            method="fetch_panel",
            params=params,
            n_rows=len(selected),
            columns=list(selected.columns),
            result_hash=result_hash,
            ts=datetime.now(UTC),
            ledger_seq=0,
        )
        return PanelResult(df=selected, manifest_entry=query)

    def fetch_events(
        self,
        *,
        event_type: str,
        year_range: tuple[int, int] | None = None,
    ) -> pd.DataFrame:
        del event_type, year_range
        return pd.DataFrame(
            columns=["entity_id", "event_type", "event_year", "batch", "meta"]
        )

    def fetch_documents(
        self,
        *,
        doc_type: str,
        entity_ids: list[str] | None,
        year_range: tuple[int, int],
    ) -> Iterator[DocumentRef]:
        del doc_type, entity_ids, year_range
        raise NotImplementedError("FINRATIO 连接器不提供文档正文")

    def link_table(self, *, kind: str) -> pd.DataFrame:
        raise NotImplementedError(f"FINRATIO 连接器不提供链接表: {kind}")

    def fingerprint(self) -> str:
        if self._fingerprint is None:
            self._fingerprint = source_fingerprint(self.data_dir)
        return self._fingerprint

    def capabilities(self) -> set[str]:
        return {"real_world_data"}

    @classmethod
    def profile_column_names(cls) -> set[str]:
        return set(_DESCRIPTIONS)

    def dataset_profile(self, sample_filter: str = "") -> DatasetProfile:
        panel = self._load_table(TABLE_NAMES[0])
        columns = [self._column_profile(str(name)) for name in panel.columns]
        report = self.build_report
        return build_dataset_profile(
            dataset_id=f"{self.name}@{self.version}",
            frame=panel,
            columns=columns,
            known_defects=[
                KnownDefect(
                    description=(
                        "留一法行业需求暴露来自样本企业自身的营业收入增长，"
                        "不是外生政策冲击，只能解释为相对独立于单个企业的行业层暴露。"
                    ),
                    impact_direction="endogeneity_unknown",
                ),
                KnownDefect(
                    description=(
                        "三个结果的非空率与覆盖不同：存货周转率 95.69%（1990–2024），"
                        "营业收入现金含量 93.29%（1997–2024），经营现金流增长率 "
                        "88.05%（1999–2024）；完整案例样本受最后一项约束。"
                    ),
                    impact_direction="sample_selection_unknown",
                ),
                KnownDefect(
                    description=(
                        "增长率在上期分母接近零时可能出现极端值；"
                        "上期为零或空值时源数据不计算该指标。"
                    ),
                    impact_direction="outlier_sensitivity",
                ),
                KnownDefect(
                    description=(
                        "行业门类来自当前公司信息表，不是逐年时点口径，"
                        "历史行业归属可能错配。"
                    ),
                    impact_direction="assignment_misclassification_unknown",
                ),
            ],
            base_layers=[
                (
                    "finratio_source_rows",
                    report.source_rows,
                    "FINRATIO 原始记录",
                ),
                (
                    "annual_a_share_rows",
                    report.annual_rows,
                    "保留年报、有效 A 股代码与连接器年份窗口",
                ),
                (
                    "company_matched_rows",
                    report.company_matched_rows,
                    "匹配到非敏感公司行业字段",
                ),
                (
                    "leave_one_out_minimum",
                    report.final_rows,
                    f"行业年度营业收入增长率有效企业数至少 {MIN_INDUSTRY_YEAR_FIRMS} 家",
                ),
            ],
            sample_filter=sample_filter,
        )

    @staticmethod
    def _column_profile(name: str) -> ColumnProfile:
        common = {
            "name": name,
            "unit": _UNITS.get(name),
            "description": _DESCRIPTIONS.get(name, name),
        }
        if name == "firm_id":
            return ColumnProfile(
                **common,
                role=ColumnRole.ENTITY,
                measurement=Measurement.CATEGORICAL,
                variation=Variation.NONE,
            )
        if name == "year":
            return ColumnProfile(
                **common,
                role=ColumnRole.TIME,
                measurement=Measurement.CATEGORICAL,
                variation=Variation.NONE,
            )
        if name in {"industry", "industry_name", "industry_year", "is_financial"}:
            return ColumnProfile(
                **common,
                role=ColumnRole.SECTOR,
                measurement=(
                    Measurement.BINARY
                    if name == "is_financial"
                    else Measurement.CATEGORICAL
                ),
                variation=Variation.NONE,
            )
        if name == "industry_demand_shock":
            return ColumnProfile(
                **common,
                role=ColumnRole.TREATMENT,
                measurement=Measurement.INTENSITY,
                variation=Variation.CONTINUOUS,
            )
        if name == "inventory_turnover":
            return ColumnProfile(
                **common,
                role=ColumnRole.OUTCOME,
                measurement=Measurement.COUNT,
                variation=Variation.CONTINUOUS,
            )
        if name in {"operating_cash_flow_growth", "revenue_cash_content"}:
            return ColumnProfile(
                **common,
                role=ColumnRole.OUTCOME,
                measurement=Measurement.RATIO,
                variation=Variation.CONTINUOUS,
            )
        return ColumnProfile(
            **common,
            role=ColumnRole.EXCLUDED,
            measurement=(
                Measurement.COUNT
                if name == "industry_year_valid_firms"
                else Measurement.RATIO
            ),
            variation=(
                Variation.DISCRETE
                if name == "industry_year_valid_firms"
                else Variation.CONTINUOUS
            ),
        )


__all__ = ["FinRatioConnector", "TABLE_NAMES"]

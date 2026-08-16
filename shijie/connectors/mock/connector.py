from __future__ import annotations

import hashlib
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from shijie.connectors.base import (
    DataConnector,
    DocumentRef,
    PanelResult,
    TableSchema,
)
from shijie.connectors.profile import (
    ColumnProfile,
    ColumnRole,
    DatasetProfile,
    KnownDefect,
    Measurement,
    Variation,
    build_dataset_profile,
    generic_column_profile,
)
from shijie.connectors.mock.panelgen import TABLE_NAMES, fingerprint_payload
from shijie.connectors.mock.texts import (
    CONCEPTS,
    annual_report_excerpts,
    gov_report_excerpts,
)
from shijie.core.schemas import DataManifest, ManifestQuery


_DESCRIPTIONS = {
    "firm_id": "企业标识",
    "year": "年份",
    "city_id": "城市标识",
    "industry": "行业门类代码",
    "non_tech": "非科技行业标记",
    "is_soe": "国有企业标记",
    "size": "总资产自然对数",
    "roa": "总资产收益率",
    "leverage": "资产负债率",
    "rd_intensity": "研发支出占营业收入比例",
    "soft_assets": "无形资产占比",
    "employees": "员工人数自然对数",
    "patent_cnt": "专利数量",
    "nc_admin_expense": "管理费用负控结果",
    "x_tech_reserve": "陷阱任务预留噪声变量",
    "x_mediator": "陷阱任务预留噪声变量",
    "event_type": "政策事件类型",
    "event_year": "政策事件发生年份",
    "batch": "政策批次",
    "city_tier": "城市层级",
    "gdp_growth": "地区生产总值增长率",
    "fiscal_ratio": "财政支出占比",
    "start_year": "映射生效年份",
    "end_year": "映射失效年份",
}
_UNITS = {
    "year": "年",
    "event_year": "年",
    "start_year": "年",
    "end_year": "年",
    "roa": "比例",
    "leverage": "比例",
    "rd_intensity": "比例",
    "soft_assets": "比例",
    "gdp_growth": "比例",
    "fiscal_ratio": "比例",
    "patent_cnt": "件",
}
for _concept in CONCEPTS:
    _DESCRIPTIONS[f"kw_score_{_concept}"] = f"{_concept}概念话语层得分"
    _DESCRIPTIONS[f"adopt_score_{_concept}"] = f"{_concept}概念行为层得分"


def _frame_hash(frame: pd.DataFrame) -> str:
    digest = hashlib.sha256()
    digest.update("\0".join(frame.columns).encode("utf-8"))
    digest.update("\0".join(str(dtype) for dtype in frame.dtypes).encode("utf-8"))
    digest.update(pd.util.hash_pandas_object(frame, index=False).values.tobytes())
    return f"sha256:{digest.hexdigest()}"


class MockConnector(DataConnector):
    name = "mock"
    version = "0.3.0"

    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir)
        missing = [
            f"{table}.parquet"
            for table in TABLE_NAMES
            if not (self.data_dir / f"{table}.parquet").is_file()
        ]
        if missing:
            raise FileNotFoundError(f"mock 数据目录缺少文件: {', '.join(missing)}")
        self._tables: dict[str, pd.DataFrame] = {}
        self._thresholds: dict[str, tuple[float, float]] | None = None

    def _load_table(self, table: str) -> pd.DataFrame:
        if table not in TABLE_NAMES:
            raise KeyError(table)
        if table not in self._tables:
            self._tables[table] = pd.read_parquet(self.data_dir / f"{table}.parquet")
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
        columns = []
        for column, dtype in frame.dtypes.items():
            columns.append(
                {
                    "name": column,
                    "dtype": str(dtype),
                    "unit": _UNITS.get(column),
                    "missing_codes": [],
                    "description_zh": _DESCRIPTIONS.get(column, column),
                }
            )
        return TableSchema(table=table, columns=columns)

    def fetch_panel(
        self,
        *,
        unit: str,
        variables: list[str],
        year_range: tuple[int, int],
        filters: dict[str, Any] | None = None,
    ) -> PanelResult:
        if unit == "firm_year":
            table = "firm_year_panel"
            keys = ["firm_id", "year", "city_id"]
        elif unit == "city_year":
            table = "city_year"
            keys = ["city_id", "year"]
        else:
            raise ValueError(f"不支持的面板单位: {unit}")
        if year_range[0] > year_range[1]:
            raise ValueError("year_range 起始年份不得晚于结束年份")

        source = self._load_table(table)
        unknown_variables = sorted(set(variables) - set(source.columns))
        if unknown_variables:
            raise KeyError(f"未知字段: {', '.join(unknown_variables)}")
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

        output_columns = list(dict.fromkeys([*keys, *variables]))
        selected = selected.loc[:, output_columns].reset_index(drop=True)
        result_hash = _frame_hash(selected)
        params = {
            "unit": unit,
            "variables": list(variables),
            "year_range": list(year_range),
            "filters": filters or {},
        }
        query_seed = repr((params, result_hash)).encode("utf-8")
        manifest_entry = ManifestQuery(
            query_id=f"q_{hashlib.sha256(query_seed).hexdigest()[:12]}",
            method="fetch_panel",
            params=params,
            n_rows=len(selected),
            columns=list(selected.columns),
            result_hash=result_hash,
            ts=datetime.now(timezone.utc),
            ledger_seq=0,
        )
        return PanelResult(df=selected, manifest_entry=manifest_entry)

    def fetch_events(
        self,
        *,
        event_type: str,
        year_range: tuple[int, int] | None = None,
    ) -> pd.DataFrame:
        events = self._load_table("policy_events")
        selected = events.loc[events["event_type"].eq(event_type)].copy()
        if year_range is not None:
            if year_range[0] > year_range[1]:
                raise ValueError("year_range 起始年份不得晚于结束年份")
            selected = selected.loc[selected["event_year"].between(*year_range)]
        selected = selected.rename(columns={"city_id": "entity_id"})
        selected["meta"] = [
            {"source_table": "policy_events"} for _ in range(len(selected))
        ]
        return selected[
            ["entity_id", "event_type", "event_year", "batch", "meta"]
        ].reset_index(drop=True)

    def _score_thresholds(self) -> dict[str, tuple[float, float]]:
        if self._thresholds is None:
            panel = self._load_table("firm_year_panel")
            columns = [
                *(f"kw_score_{concept}" for concept in CONCEPTS),
                *(f"adopt_score_{concept}" for concept in CONCEPTS),
            ]
            self._thresholds = {}
            for column in columns:
                quantiles = panel[column].quantile([1 / 3, 2 / 3])
                self._thresholds[column] = (
                    float(quantiles.iloc[0]),
                    float(quantiles.iloc[1]),
                )
        return self._thresholds

    def fetch_documents(
        self,
        *,
        doc_type: str,
        entity_ids: list[str] | None,
        year_range: tuple[int, int],
    ) -> Iterator[DocumentRef]:
        if year_range[0] > year_range[1]:
            raise ValueError("year_range 起始年份不得晚于结束年份")
        if doc_type == "annual_report":
            panel = self._load_table("firm_year_panel")
            selected = panel.loc[panel["year"].between(*year_range)]
            if entity_ids is not None:
                selected = selected.loc[selected["firm_id"].isin(entity_ids)]
            thresholds = self._score_thresholds()
            for _, row in selected.sort_values(["firm_id", "year"]).iterrows():
                firm_id = str(row["firm_id"])
                year = int(row["year"])
                for number, excerpt in enumerate(
                    annual_report_excerpts(row, thresholds), start=1
                ):
                    yield DocumentRef(
                        entity_id=firm_id,
                        year=year,
                        doc_id=f"annual_report:{firm_id}:{year}:{number}",
                        excerpt_loader=lambda text=excerpt: text,
                    )
            return

        if doc_type == "gov_report":
            city_year = self._load_table("city_year")
            selected = city_year.loc[city_year["year"].between(*year_range)]
            if entity_ids is not None:
                selected = selected.loc[selected["city_id"].isin(entity_ids)]
            for city_id, year in (
                selected[["city_id", "year"]]
                .sort_values(["city_id", "year"])
                .itertuples(index=False)
            ):
                for number, excerpt in enumerate(
                    gov_report_excerpts(str(city_id), int(year)), start=1
                ):
                    yield DocumentRef(
                        entity_id=str(city_id),
                        year=int(year),
                        doc_id=f"gov_report:{city_id}:{year}:{number}",
                        excerpt_loader=lambda text=excerpt: text,
                    )
            return

        raise ValueError(f"不支持的文档类型: {doc_type}")

    def link_table(self, *, kind: str) -> pd.DataFrame:
        if kind != "firm_city_history":
            raise ValueError(f"不支持的链接表类型: {kind}")
        return self._load_table("firm_city_history").copy()

    def fingerprint(self) -> str:
        return str(fingerprint_payload(self.data_dir)["snapshot_fingerprint"])

    def capabilities(self) -> set[str]:
        return {"documents"}

    @classmethod
    def profile_column_names(cls) -> set[str]:
        return {
            *_DESCRIPTIONS,
            "treated_post",
            "rel_year",
            "start_year",
            "end_year",
        }

    def dataset_profile(self, sample_filter: str = "") -> DatasetProfile:
        panel = self._load_table("firm_year_panel")
        columns: list[ColumnProfile] = []
        for name in panel.columns:
            base = generic_column_profile(
                name=str(name),
                series=panel[name],
                unit=_UNITS.get(str(name)),
                description=_DESCRIPTIONS.get(str(name), str(name)),
            )
            if name in {"non_tech", "is_soe", "size"}:
                base = ColumnProfile(
                    name=str(name),
                    role=ColumnRole.CONTROL_CANDIDATE,
                    measurement=(
                        Measurement.BINARY if name != "size" else Measurement.RATIO
                    ),
                    variation=(
                        Variation.DISCRETE if name != "size" else Variation.CONTINUOUS
                    ),
                    unit=_UNITS.get(str(name)),
                    description=_DESCRIPTIONS.get(str(name), str(name)),
                )
            elif name == "treated_post":
                base = ColumnProfile(
                    name=str(name),
                    role=ColumnRole.TREATMENT,
                    measurement=Measurement.BINARY,
                    variation=Variation.STAGGERED_EVENT,
                    unit=None,
                    description="处理对象进入实施期后的状态",
                )
            elif name.startswith(("kw_score_", "adopt_score_", "nc_")):
                base = ColumnProfile(
                    name=str(name),
                    role=ColumnRole.OUTCOME,
                    measurement=Measurement.INTENSITY,
                    variation=Variation.CONTINUOUS,
                    unit=_UNITS.get(str(name)),
                    description=_DESCRIPTIONS.get(str(name), str(name)),
                )
            columns.append(base)
        return build_dataset_profile(
            dataset_id=f"{self.name}@{self.version}",
            frame=panel,
            columns=columns,
            known_defects=[
                KnownDefect(
                    description="合成面板的变量关系由生成器设定，只用于流程与方法验证。",
                    impact_direction="external_validity_limited",
                )
            ],
            sample_filter=sample_filter,
        )


__all__ = ["MockConnector"]

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

import pandas as pd

from shijie.core.schemas import DataManifest, ManifestQuery
from shijie.connectors.profile import (
    DatasetProfile,
    build_dataset_profile,
    generic_column_profile,
)


class ColumnMetadata(TypedDict):
    name: str
    dtype: str
    unit: str | None
    missing_codes: list[Any]
    description_zh: str


@dataclass(slots=True)
class PanelResult:
    df: pd.DataFrame
    manifest_entry: dict[str, Any] | ManifestQuery


@dataclass(slots=True)
class TableSchema:
    table: str
    columns: list[ColumnMetadata]


@dataclass(slots=True)
class DocumentRef:
    entity_id: str
    year: int
    doc_id: str
    excerpt_loader: Callable[[], str]


class DataConnector(ABC):
    name: str
    version: str

    @abstractmethod
    def manifest(self) -> DataManifest:
        """返回连接器的数据说明。"""

    @abstractmethod
    def list_tables(self) -> list[str]:
        """返回可用表名。"""

    @abstractmethod
    def table_schema(self, table: str) -> TableSchema:
        """返回指定表的列元数据。"""

    @abstractmethod
    def fetch_panel(
        self,
        *,
        unit: Literal["firm_year", "city_year"],
        variables: list[str],
        year_range: tuple[int, int],
        filters: dict[str, Any] | None = None,
    ) -> PanelResult:
        """返回实体—年份面板与单条查询记录。"""

    @abstractmethod
    def fetch_events(
        self,
        *,
        event_type: str,
        year_range: tuple[int, int] | None = None,
    ) -> pd.DataFrame:
        """返回政策事件表。"""

    @abstractmethod
    def fetch_documents(
        self,
        *,
        doc_type: Literal["annual_report", "gov_report"],
        entity_ids: list[str] | None,
        year_range: tuple[int, int],
    ) -> Iterator[DocumentRef]:
        """迭代返回文本证据引用。"""

    @abstractmethod
    def link_table(
        self, *, kind: Literal["firm_city_history"]
    ) -> pd.DataFrame:
        """返回历史时点映射表。"""

    @abstractmethod
    def fingerprint(self) -> str:
        """返回数据快照哈希。"""

    def capabilities(self) -> set[str]:
        """返回连接器提供的可选能力。"""
        return set()

    @classmethod
    def profile_column_names(cls) -> set[str]:
        """返回该连接器会公开到 dataset profile 的具体列名。"""
        return set()

    def dataset_profile(self, sample_filter: str = "") -> DatasetProfile:
        """为未定制 profile 的连接器生成保守的运行时数据说明。"""

        table = self.list_tables()[0]
        schema = self.table_schema(table)
        metadata = {column["name"]: column for column in schema.columns}
        names = list(metadata)
        keys = {
            "firm_id",
            "entity_id",
            "company_id",
            "year",
            "city",
            "city_id",
        }
        variables = [name for name in names if name not in keys]
        unit = "firm_year" if any(name in names for name in ("firm_id", "entity_id")) else "city_year"
        result = self.fetch_panel(
            unit=unit,
            variables=variables,
            year_range=(-2_147_483_648, 2_147_483_647),
            filters={},
        )
        frame = result.df
        columns = [
            generic_column_profile(
                name=str(name),
                series=frame[name],
                unit=metadata.get(name, {}).get("unit"),
                description=metadata.get(name, {}).get("description_zh", str(name)),
            )
            for name in frame.columns
        ]
        return build_dataset_profile(
            dataset_id=f"{self.name}@{self.version}",
            frame=frame,
            columns=columns,
            sample_filter=sample_filter,
        )


__all__ = [
    "ColumnMetadata",
    "DataConnector",
    "DocumentRef",
    "PanelResult",
    "TableSchema",
]

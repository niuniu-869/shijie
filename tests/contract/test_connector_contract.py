from collections.abc import Iterator, Mapping
from typing import Any

import pandas as pd
import pytest

from shijie.connectors.base import (
    DataConnector,
    DocumentRef,
    PanelResult,
    TableSchema,
)
from shijie.core.schemas import DataManifest


_STUB_SCHEMA = TableSchema(
    table="firm_year_panel",
    columns=[
        {
            "name": "firm_id",
            "dtype": "str",
            "unit": None,
            "missing_codes": [],
            "description_zh": "企业标识",
        },
        {
            "name": "year",
            "dtype": "int",
            "unit": "年",
            "missing_codes": [],
            "description_zh": "年份",
        },
    ],
)
_STUB_PANEL = pd.DataFrame(
    {"firm_id": ["F1", "F1", "F2"], "year": [2020, 2021, 2020]}
)


class InMemoryStubConnector(DataConnector):
    name = "memory"
    version = "1"

    def manifest(self) -> DataManifest:
        return DataManifest(
            connector=self.name,
            connector_version=self.version,
            snapshot_fingerprint=self.fingerprint(),
            queries=[],
        )

    def list_tables(self) -> list[str]:
        return ["firm_year_panel"]

    def table_schema(self, table: str) -> TableSchema:
        if table not in self.list_tables():
            raise KeyError(table)
        return _STUB_SCHEMA

    def fetch_panel(
        self, *, unit, variables, year_range, filters=None
    ) -> PanelResult:
        return PanelResult(
            df=_STUB_PANEL.copy(),
            manifest_entry={"query_id": "q1", "result_hash": "sha256:stub"},
        )

    def fetch_events(self, *, event_type, year_range=None) -> pd.DataFrame:
        return pd.DataFrame()

    def fetch_documents(
        self, *, doc_type, entity_ids, year_range
    ) -> Iterator[DocumentRef]:
        return iter(())

    def link_table(self, *, kind) -> pd.DataFrame:
        return pd.DataFrame()

    def fingerprint(self) -> str:
        return "sha256:in-memory-stub"


def _manifest_mapping(entry: object) -> Mapping[str, Any]:
    if isinstance(entry, Mapping):
        return entry
    model_dump = getattr(entry, "model_dump", None)
    assert callable(model_dump), "manifest_entry 必须是 dict 或可序列化子模型"
    return model_dump()


def check_connector(connector: DataConnector) -> None:
    tables = connector.list_tables()
    assert tables, "连接器必须声明至少一张表"
    for table in tables:
        schema = connector.table_schema(table)
        assert schema.table in tables
        assert schema.table == table

    result = connector.fetch_panel(
        unit="firm_year", variables=[], year_range=(0, 9999)
    )
    assert isinstance(result, PanelResult)
    assert "year" in result.df.columns
    assert {"firm_id", "city_id"} & set(result.df.columns)

    manifest_entry = _manifest_mapping(result.manifest_entry)
    assert manifest_entry
    assert manifest_entry.get("result_hash")
    assert connector.fingerprint() == connector.fingerprint()


@pytest.mark.parametrize("connector", [InMemoryStubConnector()])
def test_connector_contract(connector: DataConnector) -> None:
    check_connector(connector)

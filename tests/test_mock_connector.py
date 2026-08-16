from __future__ import annotations

import json

import pandas as pd
import pytest

from shijie.connectors.base import DataConnector
from shijie.connectors.mock.connector import MockConnector
from shijie.connectors.mock.panelgen import generate_mock_data
from tests.contract.test_connector_contract import check_connector


CONCEPTS = (
    "ai",
    "digital_economy",
    "zhuanjingtexin",
    "green_transition",
    "carbon_neutral",
    "new_quality_productivity",
)


@pytest.fixture(scope="module")
def mock_data_dir(tmp_path_factory: pytest.TempPathFactory):
    data_dir = tmp_path_factory.mktemp("mock_data")
    generate_mock_data(seed=42, out=data_dir)
    return data_dir


@pytest.mark.parametrize("connector_factory", [MockConnector])
def test_mock_connector_contract(connector_factory, mock_data_dir) -> None:
    connector: DataConnector = connector_factory(mock_data_dir)
    check_connector(connector)


def test_fingerprint_deterministic(tmp_path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"

    generate_mock_data(seed=42, out=first)
    generate_mock_data(seed=42, out=second)

    assert (first / "fingerprint.json").read_bytes() == (
        second / "fingerprint.json"
    ).read_bytes()
    assert MockConnector(first).fingerprint() == MockConnector(second).fingerprint()


def test_main_table_rowcount(mock_data_dir) -> None:
    panel = pd.read_parquet(mock_data_dir / "firm_year_panel.parquet")
    assert 25_200 <= len(panel) <= 30_800


def test_schema_dtypes(mock_data_dir) -> None:
    panel = pd.read_parquet(mock_data_dir / "firm_year_panel.parquet")
    expected = {
        "firm_id",
        "year",
        "city_id",
        "industry",
        "non_tech",
        "is_soe",
        "size",
        "roa",
        "leverage",
        "rd_intensity",
        "soft_assets",
        "employees",
        "patent_cnt",
        "nc_admin_expense",
        "x_tech_reserve",
        "x_mediator",
    }
    expected.update(f"kw_score_{concept}" for concept in CONCEPTS)
    expected.update(f"adopt_score_{concept}" for concept in CONCEPTS)

    assert expected <= set(panel.columns)
    assert pd.api.types.is_string_dtype(panel["firm_id"])
    assert pd.api.types.is_integer_dtype(panel["year"])
    assert pd.api.types.is_integer_dtype(panel["patent_cnt"])
    for concept in CONCEPTS:
        assert pd.api.types.is_float_dtype(panel[f"kw_score_{concept}"])
        assert pd.api.types.is_float_dtype(panel[f"adopt_score_{concept}"])


def test_generated_tables_and_connector_queries(mock_data_dir) -> None:
    expected_tables = {
        "firm_year_panel",
        "policy_events",
        "city_year",
        "firm_city_history",
    }
    connector = MockConnector(mock_data_dir)

    assert set(connector.list_tables()) == expected_tables
    fingerprint_payload = json.loads(
        (mock_data_dir / "fingerprint.json").read_text(encoding="utf-8")
    )
    assert fingerprint_payload["snapshot_fingerprint"] == connector.fingerprint()

    panel_result = connector.fetch_panel(
        unit="firm_year",
        variables=["size", "roa", "is_soe"],
        year_range=(2020, 2021),
        filters={"is_soe": 1},
    )
    assert list(panel_result.df.columns) == [
        "firm_id",
        "year",
        "city_id",
        "size",
        "roa",
        "is_soe",
    ]
    assert panel_result.df["year"].between(2020, 2021).all()
    assert panel_result.df["is_soe"].eq(1).all()

    events = connector.fetch_events(event_type="pilot_zone_ai", year_range=(2020, 2020))
    assert not events.empty
    assert events["event_type"].eq("pilot_zone_ai").all()
    assert events["event_year"].eq(2020).all()

    documents = list(
        connector.fetch_documents(
            doc_type="annual_report",
            entity_ids=panel_result.df["firm_id"].drop_duplicates().head(1).tolist(),
            year_range=(2020, 2020),
        )
    )
    assert 2 <= len(documents) <= 4
    assert all(document.excerpt_loader() for document in documents)

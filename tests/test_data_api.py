from __future__ import annotations

from datetime import UTC, datetime

import pytest

from shijie.actor.data_api import DataAPI, DataLimitError
from shijie.connectors.mock.connector import MockConnector
from shijie.connectors.mock.panelgen import generate_mock_data
from shijie.core.ledger import Ledger
from shijie.core.schemas import EventType


RUN_META = {
    "run_id": "run_data_api",
    "seed": 42,
    "model": "scripted",
    "connector_fingerprint": "sha256:test",
}


@pytest.fixture(scope="module")
def mock_connector(tmp_path_factory: pytest.TempPathFactory) -> MockConnector:
    data_dir = tmp_path_factory.mktemp("data_api_mock")
    generate_mock_data(seed=42, out=data_dir)
    return MockConnector(data_dir)


def _api(
    mock_connector: MockConnector,
    tmp_path,
    *,
    max_rows: int = 10_000,
    max_columns: int = 100,
) -> tuple[DataAPI, Ledger]:
    ledger = Ledger(tmp_path / "ledger.jsonl", RUN_META)
    api = DataAPI(
        mock_connector,
        ledger,
        run_id="run_data_api",
        task_id="task_data_api",
        actor="test_actor",
        max_rows=max_rows,
        max_columns=max_columns,
        clock=lambda: datetime(2026, 8, 1, 9, 0, tzinfo=UTC),
    )
    return api, ledger


def test_whitelist_rejects(mock_connector, tmp_path) -> None:
    api, _ = _api(mock_connector, tmp_path)

    with pytest.raises(PermissionError):
        api.link_table(kind="firm_city_history")
    with pytest.raises(PermissionError):
        _ = api.connector


def test_fetch_writes_query_ledger(mock_connector, tmp_path) -> None:
    api, ledger = _api(mock_connector, tmp_path)

    result = api.fetch_panel(
        unit="firm_year",
        variables=["size", "roa"],
        year_range=(2020, 2020),
        filters={"is_soe": 1},
    )

    entries = list(ledger.tail(0))
    assert len(entries) == 1
    assert entries[0].event is EventType.QUERY
    assert entries[0].payload["method"] == "fetch_panel"
    assert entries[0].payload["result_hash"].startswith("sha256:")
    assert result.manifest_entry.result_hash == entries[0].payload["result_hash"]
    assert api.manifest.queries == [result.manifest_entry]


def test_actor_field_dictionary_marks_panel_and_event_columns(
    mock_connector,
    monkeypatch,
    tmp_path,
) -> None:
    panel = mock_connector._load_table("firm_year_panel").copy(deep=True)
    panel["treated_post"] = 0.0
    monkeypatch.setitem(mock_connector._tables, "firm_year_panel", panel)
    api, _ = _api(mock_connector, tmp_path)

    panel_schema = api.table_schema("firm_year_panel")
    event_schema = api.table_schema("policy_events")
    panel_descriptions = {
        column["name"]: column["description_zh"]
        for column in panel_schema.columns
    }
    event_descriptions = {
        column["name"]: column["description_zh"]
        for column in event_schema.columns
    }

    assert "1=已处理期" in panel_descriptions["treated_post"]
    for column in ("batch", "event_year", "event_type"):
        assert "policy_events 专属" in event_descriptions[column]
        assert "不经 query_panel" in event_descriptions[column]


def test_row_col_limit(mock_connector, tmp_path) -> None:
    row_api, row_ledger = _api(mock_connector, tmp_path / "rows", max_rows=3)
    result = row_api.fetch_events(event_type="pilot_zone_ai")

    assert len(result) == 3
    row_event = list(row_ledger.tail(0))[0]
    assert row_event.payload["status"] == "truncated"
    assert row_event.payload["limits"]["original_rows"] > 3
    assert row_event.payload["n_rows"] == 3

    col_api, col_ledger = _api(
        mock_connector,
        tmp_path / "columns",
        max_columns=3,
    )
    with pytest.raises(DataLimitError):
        col_api.fetch_panel(
            unit="firm_year",
            variables=["size"],
            year_range=(2020, 2020),
        )

    col_event = list(col_ledger.tail(0))[0]
    assert col_event.payload["status"] == "rejected"
    assert col_event.payload["limits"]["original_columns"] > 3
    assert col_event.payload["result_hash"].startswith("sha256:")

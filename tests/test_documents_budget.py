from __future__ import annotations

import copy
import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from shijie.actor.data_api import DataAPI
from shijie.actor.loop import _ActorRuntime, run_actor
from shijie.actor.model_client import ScriptedModelClient
from shijie.connectors.base import (
    DataConnector,
    DocumentRef,
    PanelResult,
    TableSchema,
)
from shijie.connectors.linked.connector import LinkedDiscourseConnector
from shijie.core.environment import Environment
from shijie.core.ledger import Ledger
from shijie.core.schemas import (
    DataManifest,
    ManifestQuery,
    Problem,
    RunLimits,
    TaskPublic,
)
from shijie.findings.matcher import KnownFindingsMatcher


class BudgetConnector(DataConnector):
    name = "budget"
    version = "1"

    def __init__(self, texts: list[str]) -> None:
        self.texts = texts
        self.loads = [0 for _ in texts]
        self.panel = pd.DataFrame(
            {
                "firm_id": ["F1", "F2"],
                "year": [2020, 2020],
                "city_id": ["C1", "C2"],
                "x": [1.0, 2.0],
                "y": [2.0, 3.0],
            }
        )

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
        if table != "firm_year_panel":
            raise KeyError(table)
        return TableSchema(
            table=table,
            columns=[
                {
                    "name": str(column),
                    "dtype": str(dtype),
                    "unit": None,
                    "missing_codes": [],
                    "description_zh": str(column),
                }
                for column, dtype in self.panel.dtypes.items()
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
        del unit, filters
        columns = list(dict.fromkeys(["firm_id", "year", "city_id", *variables]))
        frame = self.panel.loc[
            self.panel["year"].between(*year_range), columns
        ].copy()
        query = ManifestQuery(
            query_id="q_budget",
            method="fetch_panel",
            params={},
            n_rows=len(frame),
            columns=columns,
            result_hash="sha256:budget",
            ts=datetime(2026, 8, 9, tzinfo=UTC),
            ledger_seq=0,
        )
        return PanelResult(df=frame, manifest_entry=query)

    def fetch_events(
        self,
        *,
        event_type: str,
        year_range: tuple[int, int] | None = None,
    ) -> pd.DataFrame:
        del event_type, year_range
        return pd.DataFrame()

    def fetch_documents(
        self,
        *,
        doc_type: str,
        entity_ids: list[str] | None,
        year_range: tuple[int, int],
    ) -> Iterator[DocumentRef]:
        del doc_type, year_range
        wanted = set(entity_ids) if entity_ids is not None else None
        for index in range(len(self.texts)):
            entity_id = f"F{index + 1}"
            if wanted is not None and entity_id not in wanted:
                continue
            yield DocumentRef(
                entity_id=entity_id,
                year=2020,
                doc_id=f"doc:{index}",
                excerpt_loader=self._loader(index),
            )

    def _loader(self, index: int):
        def load() -> str:
            self.loads[index] += 1
            return self.texts[index]

        return load

    def link_table(self, *, kind: str) -> pd.DataFrame:
        del kind
        return pd.DataFrame()

    def fingerprint(self) -> str:
        return "sha256:budget"


class RecordingClient(ScriptedModelClient):
    def __init__(self, script: dict[str, Any]) -> None:
        super().__init__(script)
        self.snapshots: list[list[dict[str, Any]]] = []
        self.tool_snapshots: list[list[dict[str, Any]]] = []

    def chat(self, messages: list[dict], tools: list[dict]):
        self.snapshots.append(copy.deepcopy(messages))
        self.tool_snapshots.append(copy.deepcopy(tools))
        return super().chat(messages, tools)


def _api(
    connector: DataConnector,
    tmp_path: Path,
    **limits: Any,
) -> tuple[DataAPI, Ledger]:
    ledger = Ledger(
        tmp_path / "ledger.jsonl",
        {"run_id": "run_docs", "seed": 1, "model": "scripted"},
    )
    api = DataAPI(
        connector,
        ledger,
        run_id="run_docs",
        task_id="task_docs",
        actor="actor",
        **limits,
    )
    return api, ledger


def test_document_budgets_load_each_returned_body_once(tmp_path: Path) -> None:
    connector = BudgetConnector(["abcdef", "ghijkl", "mnop", "qrst"])
    api, ledger = _api(
        connector,
        tmp_path,
        max_documents=3,
        max_total_chars=10,
    )

    batch = api.fetch_documents(
        doc_type="annual_report",
        entity_ids=None,
        year_range=(2020, 2020),
    )

    assert [item.excerpt for item in batch.documents] == ["abcdef", "ghij"]
    assert connector.loads == [1, 1, 0, 0]
    assert batch.limits == {
        "max_documents": 3,
        "max_total_chars": 10,
        "matched_documents": 4,
        "returned_documents": 2,
        "omitted_documents": 2,
        "returned_chars": 10,
        "truncated_chars": 2,
    }
    assert any("返回 2 篇、10 字" in caveat for caveat in batch.caveats)

    query = list(ledger.tail(0))[-1]
    assert query.payload["status"] == "truncated"
    assert query.payload["caveats"] == batch.caveats
    assert query.payload["limits"]["omitted_documents"] == 2


def test_document_query_hash_uses_identifiers_not_body(tmp_path: Path) -> None:
    first, _ = _api(
        BudgetConnector(["first body"]),
        tmp_path / "first",
        max_documents=1,
        max_total_chars=100,
    )
    second, _ = _api(
        BudgetConnector(["different body"]),
        tmp_path / "second",
        max_documents=1,
        max_total_chars=100,
    )

    first.fetch_documents(
        doc_type="annual_report",
        entity_ids=None,
        year_range=(2020, 2020),
    )
    second.fetch_documents(
        doc_type="annual_report",
        entity_ids=None,
        year_range=(2020, 2020),
    )

    assert (
        first.manifest.queries[-1].result_hash
        == second.manifest.queries[-1].result_hash
    )


def test_document_budget_environment_overrides(
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("SHIJIE_MAX_DOCUMENTS", "1")
    monkeypatch.setenv("SHIJIE_MAX_TOTAL_CHARS", "4")
    api, _ = _api(BudgetConnector(["abcdef", "ghijkl"]), tmp_path)

    batch = api.fetch_documents(
        doc_type="annual_report",
        entity_ids=None,
        year_range=(2020, 2020),
    )

    assert batch.limits["max_documents"] == 1
    assert batch.limits["max_total_chars"] == 4
    assert batch.documents[0].excerpt == "abcd"


def test_read_documents_caveats_reach_next_model_turn(tmp_path: Path) -> None:
    connector = BudgetConnector(["abcdef", "ghijkl"])
    task = TaskPublic(
        task_id="task_docs",
        family_id="policy_concept_adoption",
        issued_at=datetime(2026, 8, 9, tzinfo=UTC),
        question="读取文本证据",
        params={
            "concept": "ai",
            "window": {"pre_years": 1, "post_years": 1},
        },
        data_scope={
            "tables": ["firm_year_panel"],
            "year_range": [2020, 2020],
        },
        budget={"max_steps": 2, "max_revisions": 1},
    )
    api, ledger = _api(
        connector,
        tmp_path,
        max_documents=1,
        max_total_chars=5,
    )
    environment = Environment(
        problem=Problem(
            problem_id="problem_docs",
            title="文本读取",
            program="验证文本预算",
            task_families=[task.family_id],
            motivation="验证预算",
            references=[],
        ),
        connector=connector,
        data_api=api,
        ledger=ledger,
        findings_view=KnownFindingsMatcher(),
        limits=RunLimits(
            max_steps_per_task=2,
            max_revisions=1,
            max_exec_seconds=5,
            max_specs=5,
        ),
        task_queue=[task],
    )
    model = RecordingClient(
        {
            "main": [
                {
                    "name": "read_documents",
                    "arguments": {
                        "doc_type": "annual_report",
                        "entity_ids": ["F1", "F2"],
                        "year_range": [2020, 2020],
                    },
                },
                {"name": "list_data", "arguments": {}},
            ]
        }
    )

    run_actor(environment, task, model)

    assert connector.loads == [1, 0]
    second_turn = json.dumps(model.snapshots[1], ensure_ascii=False)
    assert "文档读取已按预算截断" in second_turn
    run_python_schema = next(
        item["function"]
        for item in model.tool_snapshots[0]
        if item["function"]["name"] == "run_python"
    )
    assert "默认已提供 `panel.parquet`" in run_python_schema["description"]


def test_run_python_keeps_caller_panel_override(tmp_path: Path) -> None:
    connector = BudgetConnector(["text"])
    custom_panel = tmp_path / "custom.parquet"
    pd.DataFrame({"custom": [1, 2, 3]}).to_parquet(custom_panel, index=False)
    task = TaskPublic(
        task_id="task_python_override",
        family_id="policy_concept_adoption",
        issued_at=datetime(2026, 8, 9, tzinfo=UTC),
        question="核对调用方输入",
        params={
            "concept": "ai",
            "window": {"pre_years": 1, "post_years": 1},
        },
        data_scope={
            "tables": ["firm_year_panel"],
            "year_range": [2020, 2020],
        },
        budget={"max_steps": 1, "max_revisions": 1},
    )
    api, ledger = _api(connector, tmp_path / "runtime")
    environment = Environment(
        problem=Problem(
            problem_id="problem_python_override",
            title="输入覆盖",
            program="验证调用方输入优先",
            task_families=[task.family_id],
            motivation="验证输入优先级",
            references=[],
        ),
        connector=connector,
        data_api=api,
        ledger=ledger,
        findings_view=KnownFindingsMatcher(),
        limits=RunLimits(
            max_steps_per_task=1,
            max_revisions=1,
            max_exec_seconds=5,
            max_specs=5,
        ),
        task_queue=[task],
    )
    runtime = _ActorRuntime(
        environment,
        task,
        feedback_on=False,
        skills=[],
        skill_warnings=[],
    )

    outcome = runtime._run_python(
        {
            "code": (
                "import pandas as pd\n"
                "d = pd.read_parquet(inputs['panel.parquet'])\n"
                "print(d.shape, list(d.columns))\n"
            ),
            "inputs": {"panel.parquet": str(custom_panel)},
        }
    )

    result = outcome.content["result"]
    assert result["exit_code"] == 0
    assert "(3, 1) ['custom']" in result["stdout"]


def _linked_connector(tmp_path: Path) -> LinkedDiscourseConnector:
    panel_path = tmp_path / "panel.parquet"
    pd.DataFrame(
        [{"firm_id": "000001", "year": 2020, "city_id": "南京市"}]
    ).to_parquet(panel_path, index=False)

    mda_path = tmp_path / "mda.sqlite3"
    with sqlite3.connect(mda_path) as connection:
        connection.execute(
            "CREATE TABLE mda_reports "
            "(symbol TEXT, year INTEGER, mda_text TEXT, mda_chars INTEGER)"
        )
        connection.execute(
            "INSERT INTO mda_reports VALUES (?, ?, ?, ?)",
            ("000001", 2020, "正文", 2),
        )

    gov_dir = tmp_path / "gov"
    gov_dir.mkdir()
    gov_path = gov_dir / "government_reports_cleaned_2002_2025_fixed.db"
    with sqlite3.connect(gov_path) as connection:
        connection.execute(
            "CREATE TABLE city_reports "
            "(city_name TEXT, year INTEGER, content TEXT)"
        )
        connection.execute(
            "CREATE TABLE province_reports "
            "(province_name TEXT, year INTEGER, content TEXT)"
        )
        connection.execute(
            "INSERT INTO city_reports VALUES (?, ?, ?)",
            ("南京市", 2020, "报告正文"),
        )

    return LinkedDiscourseConnector(
        panel_path=panel_path,
        mda_db=mda_path,
        gov_dir=gov_dir,
    )


def test_linked_empty_entity_ids_return_no_documents(tmp_path: Path) -> None:
    connector = _linked_connector(tmp_path)

    assert list(
        connector.fetch_documents(
            doc_type="annual_report",
            entity_ids=[],
            year_range=(2020, 2020),
        )
    ) == []
    assert list(
        connector.fetch_documents(
            doc_type="gov_report",
            entity_ids=[],
            year_range=(2020, 2020),
        )
    ) == []

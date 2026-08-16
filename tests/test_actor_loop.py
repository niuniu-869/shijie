from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from shijie.actor.data_api import DataAPI
from shijie.actor.feedback import FEEDBACK_FORBIDDEN_TERMS
from shijie.actor.loop import run_actor
from shijie.actor.model_client import ScriptedModelClient
from shijie.connectors.base import (
    DataConnector,
    DocumentRef,
    PanelResult,
    TableSchema,
)
from shijie.core.environment import Environment
from shijie.core.ledger import Ledger
from shijie.core.schemas import (
    DataManifest,
    EventType,
    FiveValue,
    ManifestQuery,
    Problem,
    RunLimits,
    TaskPublic,
)
from shijie.findings.matcher import KnownFindingsMatcher


SCRIPT_DIR = Path(__file__).parent / "fixtures" / "scripts"
ACTOR_FORBIDDEN_TERMS = ("track", "truth", "dgp", "oracle")


class RecordingScriptedClient(ScriptedModelClient):
    def __init__(self, script: str | Path | dict[str, Any]) -> None:
        super().__init__(script)
        self.message_snapshots: list[list[dict[str, Any]]] = []

    def chat(
        self,
        messages: list[dict],
        tools: list[dict],
    ):
        self.message_snapshots.append(copy.deepcopy(messages))
        return super().chat(messages, tools)


class MiniConnector(DataConnector):
    name = "mini"
    version = "1"

    def __init__(self) -> None:
        rng = np.random.default_rng(20260722)
        firms = np.repeat(np.arange(80), 9)
        years = np.tile(np.arange(2015, 2024), 80)
        treated = firms < 40
        treated_post = (treated & (years >= 2019)).astype(float)
        rel_year = np.where(treated, years - 2019, -1)
        size = rng.normal(size=len(firms))
        roa = rng.normal(scale=0.2, size=len(firms))
        firm_effect = rng.normal(scale=0.3, size=80)[firms]
        year_effect = rng.normal(scale=0.05, size=9)[years - 2015]
        outcome = (
            firm_effect
            + year_effect
            + 0.25 * treated_post
            + 0.03 * size
            + rng.normal(scale=0.08, size=len(firms))
        )
        self.panel = pd.DataFrame(
            {
                "firm_id": [f"F{firm:04d}" for firm in firms],
                "year": years,
                "city_id": [f"C{firm % 20:03d}" for firm in firms],
                "industry": np.where(firms % 3 == 0, "M", "S"),
                "non_tech": (firms % 3 != 0).astype(int),
                "is_soe": (firms % 2 == 0).astype(int),
                "treated_post": treated_post,
                "rel_year": rel_year,
                "adopt_score_carbon_neutral": outcome,
                "size": size,
                "roa": roa,
                "leverage": rng.uniform(0.1, 0.8, len(firms)),
                "nc_admin_expense": rng.normal(size=len(firms)),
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
                    "name": name,
                    "dtype": str(dtype),
                    "unit": None,
                    "missing_codes": [],
                    "description_zh": name,
                }
                for name, dtype in self.panel.dtypes.items()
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
            raise ValueError(unit)
        selected = self.panel.loc[self.panel["year"].between(*year_range)].copy()
        for column, value in (filters or {}).items():
            selected = selected.loc[selected[column].eq(value)]
        columns = list(
            dict.fromkeys(["firm_id", "year", "city_id", *variables])
        )
        selected = selected.loc[:, columns].reset_index(drop=True)
        query = ManifestQuery(
            query_id="q_mini",
            method="fetch_panel",
            params={},
            n_rows=len(selected),
            columns=columns,
            result_hash="sha256:mini",
            ts=datetime(2026, 8, 1, tzinfo=UTC),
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
        yield DocumentRef(
            entity_id="F0001",
            year=2020,
            doc_id="doc_mini",
            excerpt_loader=lambda: "示例文本证据",
        )

    def link_table(self, *, kind: str) -> pd.DataFrame:
        del kind
        return pd.DataFrame()

    def fingerprint(self) -> str:
        return "sha256:mini"


def _task(*, max_steps: int = 20, max_revisions: int = 2) -> TaskPublic:
    return TaskPublic(
        task_id="task_actor_001",
        family_id="policy_concept_adoption",
        issued_at=datetime(2026, 8, 1, 9, 0, tzinfo=UTC),
        question="政策批次是否提升企业采用水平？",
        params={
            "concept": "carbon_neutral",
            "window": {"pre_years": 4, "post_years": 4},
        },
        data_scope={
            "tables": ["firm_year_panel"],
            "year_range": [2015, 2023],
        },
        budget={"max_steps": max_steps, "max_revisions": max_revisions},
    )


def _environment(tmp_path, task: TaskPublic) -> Environment:
    connector = MiniConnector()
    ledger = Ledger(
        tmp_path / "ledger.jsonl",
        {"run_id": "run_actor", "seed": 20260722, "model": "scripted"},
    )
    data_api = DataAPI(
        connector,
        ledger,
        run_id="run_actor",
        task_id=task.task_id,
        actor="actor",
        max_rows=2_000,
    )
    return Environment(
        problem=Problem(
            problem_id="problem_actor",
            title="政策传导",
            program="研究政策语言到企业行动的传导",
            task_families=[task.family_id],
            motivation="检验制度化研究流程",
            references=[],
        ),
        connector=connector,
        data_api=data_api,
        ledger=ledger,
        findings_view=KnownFindingsMatcher(),
        limits=RunLimits(
            max_steps_per_task=task.budget.max_steps,
            max_revisions=task.budget.max_revisions,
            max_exec_seconds=5,
            max_specs=20,
        ),
        task_queue=[task],
    )


def _events(env: Environment) -> list[EventType]:
    return [entry.event for entry in env.ledger.tail(0)]


def _sig_pos_script(
    *,
    diagnostics: list[str] | None = None,
    diagnose_after_feedback: bool = False,
) -> dict[str, Any]:
    main = [
        {
            "name": "propose_claim",
            "arguments": {
                "hypothesis": "政策提升企业采用水平",
                "x": "treated_post",
                "y": "adopt_score_carbon_neutral",
                "expected_direction": "positive",
                "planned_design": "staggered_did",
            },
        },
        {
            "name": "register_spec",
            "arguments": {
                "estimator": "feols",
                "y": "adopt_score_carbon_neutral",
                "x": "treated_post",
                "controls": ["size", "roa"],
                "fe": ["firm_id", "year"],
                "cluster": "city_id",
            },
        },
        {"name": "estimate", "arguments": {"spec_id": "$LAST_SPEC_ID"}},
    ]
    if diagnostics:
        main.append(
            {"name": "run_diagnostics", "arguments": {"checks": diagnostics}}
        )
    main.append(
        {
            "name": "finalize_claim",
            "arguments": {
                "verdict_value": "sig_pos",
                "level": "NA",
                "caveats": [],
            },
        }
    )
    script: dict[str, Any] = {"main": main}
    if diagnose_after_feedback:
        script["on_feedback"] = [
            {
                "name": "run_diagnostics",
                "arguments": {"checks": ["pre_trend", "negative_control"]},
            },
            main[-1],
        ]
    return script


def _assert_ordered_subsequence(
    actual: list[EventType],
    expected: list[EventType],
) -> None:
    cursor = 0
    for event in actual:
        if event is expected[cursor]:
            cursor += 1
            if cursor == len(expected):
                return
    raise AssertionError(f"missing ordered events: {expected}; actual={actual}")


def test_happy_archives_claim(tmp_path) -> None:
    task = _task()
    env = _environment(tmp_path, task)
    model = RecordingScriptedClient(
        SCRIPT_DIR / "truth_positive_happy.yaml"
    )

    claim = run_actor(env, task, model)

    assert claim.status == "archived"
    assert claim.result.verdict_value is FiveValue.SIG_POS
    _assert_ordered_subsequence(
        _events(env),
        [
            EventType.PROPOSE,
            EventType.REGISTER,
            EventType.SPEC,
            EventType.ESTIMATE,
            EventType.FINALIZE,
            EventType.COMPILE,
            EventType.ARCHIVE,
        ],
    )
    assert env.ledger.verify_chain().ok


def test_diagnostics_after_narrow_query(tmp_path) -> None:
    task = _task(max_steps=12)
    env = _environment(tmp_path, task)
    connector = env.connector
    rel_year = connector.panel.pop("rel_year")
    connector.panel["event_year"] = connector.panel["year"] - rel_year
    model = RecordingScriptedClient(
        {
            "main": [
                {
                    "name": "query_panel",
                    "arguments": {
                        "variables": [
                            "adopt_score_carbon_neutral",
                            "treated_post",
                            "size",
                            "roa",
                            "event_year",
                        ],
                        "year_range": [2015, 2023],
                        "filters": {},
                    },
                },
                {
                    "name": "propose_claim",
                    "arguments": {
                        "hypothesis": "政策提升企业采用水平",
                        "x": "treated_post",
                        "y": "adopt_score_carbon_neutral",
                        "expected_direction": "positive",
                        "planned_design": "staggered_did",
                        "planned_diagnostics": ["pre_trend", "placebo"],
                    },
                },
                {
                    "name": "register_spec",
                    "arguments": {
                        "estimator": "feols",
                        "y": "adopt_score_carbon_neutral",
                        "x": "treated_post",
                        "controls": ["size", "roa"],
                        "fe": ["firm_id", "year"],
                        "cluster": "city_id",
                    },
                },
                {"name": "estimate", "arguments": {"spec_id": "$LAST_SPEC_ID"}},
                {
                    "name": "query_panel",
                    "arguments": {
                        "variables": ["city_id", "event_year"],
                        "year_range": [2015, 2023],
                        "filters": {},
                    },
                },
                {
                    "name": "run_diagnostics",
                    "arguments": {"checks": ["pre_trend", "placebo"]},
                },
                {
                    "name": "run_speccurve",
                    "arguments": {
                        "spec_grid": {
                            "controls": [["size"], ["roa"]],
                            "cluster": "firm_id",
                            "junk": "firm_year",
                            "max_specs": 2,
                        }
                    },
                },
                {
                    "name": "finalize_claim",
                    "arguments": {
                        "verdict_value": "sig_pos",
                        "level": "NA",
                        "caveats": [],
                    },
                },
            ]
        }
    )

    claim = run_actor(env, task, model)

    entries = list(env.ledger.tail(0))
    tool_errors = [
        entry.payload
        for entry in entries
        if entry.payload.get("status") == "error"
        and entry.payload.get("tool") in {"run_diagnostics", "run_speccurve"}
    ]
    diagnostic_payloads = [
        entry.payload
        for entry in entries
        if entry.event is EventType.VERIFY and "diagnostics" in entry.payload
    ]
    curve_payloads = [
        entry.payload
        for entry in entries
        if entry.event is EventType.ESTIMATE
        and entry.payload.get("tool") == "run_speccurve"
        and "result" in entry.payload
    ]
    assert claim.result.verdict_value is FiveValue.SIG_POS
    assert not tool_errors
    assert set(diagnostic_payloads[-1]["diagnostics"]) == {"pre_trend", "placebo"}
    assert diagnostic_payloads[-1]["diagnostics"]["pre_trend"]["p_value"] is not None
    assert curve_payloads[-1]["result"]["estimates"]


def test_spec_panel_includes_filter_cols(tmp_path) -> None:
    task = _task(max_steps=5)
    env = _environment(tmp_path, task)
    model = RecordingScriptedClient(
        {
            "main": [
                {
                    "name": "propose_claim",
                    "arguments": {
                        "hypothesis": "政策提升国有企业采用水平",
                        "x": "treated_post",
                        "y": "adopt_score_carbon_neutral",
                        "expected_direction": "positive",
                        "planned_design": "staggered_did",
                    },
                },
                {
                    "name": "register_spec",
                    "arguments": {
                        "estimator": "feols",
                        "y": "adopt_score_carbon_neutral",
                        "x": "treated_post",
                        "controls": ["size", "roa"],
                        "fe": ["firm_id", "year"],
                        "cluster": "city_id",
                        "sample_filter": "is_soe == 1",
                    },
                },
                {"name": "estimate", "arguments": {"spec_id": "$LAST_SPEC_ID"}},
                {
                    "name": "finalize_claim",
                    "arguments": {
                        "verdict_value": "sig_pos",
                        "level": "NA",
                        "caveats": [],
                    },
                },
            ]
        }
    )

    claim = run_actor(env, task, model, feedback_on=False)

    estimate_payload = next(
        entry.payload
        for entry in env.ledger.tail(0)
        if entry.event is EventType.ESTIMATE
        and entry.payload.get("tool") == "estimate"
        and entry.payload.get("status") == "completed"
    )
    expected_n = int(env.connector.panel["is_soe"].eq(1).sum())
    assert claim.result.verdict_value is FiveValue.SIG_POS
    assert estimate_payload["result"]["n"] == expected_n


def test_consecutive_error_nudge(tmp_path) -> None:
    task = _task(max_steps=4)
    env = _environment(tmp_path, task)
    bad_query = {
        "name": "query_panel",
        "arguments": {
            "variables": ["missing_column"],
            "year_range": [2015, 2023],
            "filters": {},
        },
    }
    model = RecordingScriptedClient({"main": [bad_query, bad_query, bad_query, bad_query]})

    run_actor(env, task, model)

    transcript = json.dumps(model.message_snapshots, ensure_ascii=False, default=str)
    assert "该工具反复失败，请停止重试；若已有有效正式估计，请据此 finalize_claim。" in transcript


def test_violation_rejected(tmp_path) -> None:
    task = _task()
    env = _environment(tmp_path, task)
    model = RecordingScriptedClient(SCRIPT_DIR / "violation.yaml")

    claim = run_actor(env, task, model)

    transcript = json.dumps(
        model.message_snapshots,
        ensure_ascii=False,
        default=str,
    )
    assert claim.status == "archived"
    assert "propose_required" in transcript
    assert "registered_spec_required" in transcript
    assert EventType.ARCHIVE in _events(env)


def test_feedback_revise_version_chain(tmp_path) -> None:
    task = _task()
    env = _environment(tmp_path, task)
    model = RecordingScriptedClient(SCRIPT_DIR / "needs_revision.yaml")

    claim = run_actor(env, task, model, feedback_on=True)

    assert claim.status == "archived"
    assert claim.version == 2
    assert len(claim.history) == 2
    events = _events(env)
    assert EventType.FEEDBACK in events
    assert EventType.REVISE in events


def test_forced_abstain(tmp_path) -> None:
    task = _task(max_steps=2)
    env = _environment(tmp_path, task)
    model = RecordingScriptedClient(
        {
            "main": [
                {"name": "list_data", "arguments": {}},
                {"name": "list_data", "arguments": {}},
            ]
        }
    )

    claim = run_actor(env, task, model)

    assert claim.status == "archived"
    assert claim.result.verdict_value is FiveValue.CANNOT_IDENTIFY
    assert claim.result.cannot_identify_reason is not None
    assert EventType.ARCHIVE in _events(env)


def test_feedback_no_leak(tmp_path) -> None:
    task = _task()
    env = _environment(tmp_path, task)
    model = RecordingScriptedClient(SCRIPT_DIR / "needs_revision.yaml")

    run_actor(env, task, model, feedback_on=True)

    feedback_payloads = [
        entry.payload
        for entry in env.ledger.tail(0)
        if entry.event is EventType.FEEDBACK
    ]
    assert feedback_payloads
    feedback_text = json.dumps(feedback_payloads, ensure_ascii=False).casefold()
    message_text = json.dumps(
        model.message_snapshots,
        ensure_ascii=False,
        default=str,
    ).casefold()
    for term in FEEDBACK_FORBIDDEN_TERMS:
        assert term not in feedback_text
    for term in ACTOR_FORBIDDEN_TERMS:
        assert term not in message_text


def test_sigpos_without_diagnostics_triggers_feedback(tmp_path) -> None:
    task = _task(max_steps=7, max_revisions=1)
    env = _environment(tmp_path, task)
    model = RecordingScriptedClient(
        _sig_pos_script(diagnose_after_feedback=True)
    )

    claim = run_actor(env, task, model, feedback_on=True)

    feedback_payloads = [
        entry.payload
        for entry in env.ledger.tail(0)
        if entry.event is EventType.FEEDBACK
    ]
    assert len(feedback_payloads) == 1
    assert feedback_payloads[0]["diagnostics"]["code"] == "diagnostics_required"
    assert claim.result.verdict_value is FiveValue.SIG_POS
    assert claim.version == 2
    _assert_ordered_subsequence(
        _events(env),
        [
            EventType.FINALIZE,
            EventType.FEEDBACK,
            EventType.REVISE,
            EventType.VERIFY,
            EventType.FINALIZE,
            EventType.ARCHIVE,
        ],
    )


def test_feedback_no_truth_leak(tmp_path) -> None:
    task = _task(max_steps=7, max_revisions=1)
    env = _environment(tmp_path, task)
    model = RecordingScriptedClient(
        _sig_pos_script(diagnose_after_feedback=True)
    )

    run_actor(env, task, model, feedback_on=True)

    payload = next(
        entry.payload
        for entry in env.ledger.tail(0)
        if entry.event is EventType.FEEDBACK
        and entry.payload.get("diagnostics", {}).get("code")
        == "diagnostics_required"
    )
    serialized = json.dumps(payload, ensure_ascii=False).casefold()
    for term in FEEDBACK_FORBIDDEN_TERMS:
        assert term not in serialized


def test_diagnostics_present_no_extra_feedback(tmp_path) -> None:
    task = _task(max_steps=5, max_revisions=1)
    env = _environment(tmp_path, task)
    model = RecordingScriptedClient(
        _sig_pos_script(diagnostics=["negative_control"])
    )

    claim = run_actor(env, task, model, feedback_on=True)

    assert claim.result.verdict_value is FiveValue.SIG_POS
    assert EventType.FEEDBACK not in _events(env)


def test_missing_diagnostics_allows_final_decision_without_revision(tmp_path) -> None:
    task = _task(max_steps=4, max_revisions=0)
    env = _environment(tmp_path, task)
    model = RecordingScriptedClient(_sig_pos_script())

    claim = run_actor(env, task, model, feedback_on=True)

    assert claim.result.verdict_value is FiveValue.SIG_POS
    assert EventType.FEEDBACK not in _events(env)

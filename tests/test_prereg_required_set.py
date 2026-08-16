from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from shijie.actor.data_api import DataAPI
from shijie.actor.loop import run_actor
from shijie.actor.model_client import ScriptedModelClient
from shijie.adjudicate.adjudicator import (
    _payload_claim_id,
    _preregistration_ok,
    real_track,
)
from shijie.connectors.base import (
    DataConnector,
    DocumentRef,
    PanelResult,
    TableSchema,
)
from shijie.core.diagnostics import required_identification_diagnostics
from shijie.core.environment import Environment
from shijie.core.ledger import Ledger
from shijie.core.schemas import (
    Claim,
    DataManifest,
    EventType,
    LedgerEntry,
    ManifestQuery,
    Problem,
    RunLimits,
    TaskPublic,
)
from shijie.findings.matcher import KnownFindingsMatcher


PROJECT_ROOT = Path(__file__).parents[1]
BATCH_PATH = PROJECT_ROOT / "docs" / "rounds" / "pipeline-batch-1" / "batch.jsonl"
REAL_CORPUS_FAMILY_ID = "auto_enum_v1"
MOCK_FAMILY_ID = "policy_concept_adoption"
ISSUED_AT = datetime(2026, 8, 12, 8, 0, tzinfo=UTC)


class IdentificationConnector(DataConnector):
    name = "identification_fixture"
    version = "1"

    def __init__(self) -> None:
        rng = np.random.default_rng(20260812)
        firms = np.repeat(np.arange(36), 8)
        years = np.tile(np.arange(2015, 2023), 36)
        treated = firms < 18
        treated_post = (treated & (years >= 2019)).astype(float)
        firm_effect = rng.normal(scale=0.25, size=36)[firms]
        year_effect = rng.normal(scale=0.05, size=8)[years - 2015]
        self.panel = pd.DataFrame(
            {
                "firm_id": [f"F{firm:03d}" for firm in firms],
                "year": years,
                "city_id": [f"C{firm % 12:02d}" for firm in firms],
                "treated_post": treated_post,
                "rel_year": np.where(treated, years - 2019, -1),
                "outcome": (
                    firm_effect
                    + year_effect
                    + 0.15 * treated_post
                    + rng.normal(scale=0.12, size=len(firms))
                ),
                "nc_outcome": rng.normal(size=len(firms)),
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
        columns = list(dict.fromkeys(["firm_id", "year", "city_id", *variables]))
        selected = selected.loc[:, columns].reset_index(drop=True)
        return PanelResult(
            df=selected,
            manifest_entry=ManifestQuery(
                query_id="q_identification_fixture",
                method="fetch_panel",
                params={"year_range": list(year_range)},
                n_rows=len(selected),
                columns=columns,
                result_hash="sha256:identification-fixture",
                ts=ISSUED_AT,
                ledger_seq=0,
            ),
        )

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
        del doc_type, entity_ids, year_range
        return iter(())

    def link_table(self, *, kind: str) -> pd.DataFrame:
        del kind
        return pd.DataFrame()

    def fingerprint(self) -> str:
        return "sha256:identification-fixture"


@dataclass(frozen=True)
class ActorRun:
    claim: Claim
    ledger: Ledger
    run_meta: dict[str, Any]


def _append_task_issued(ledger: Ledger, task: TaskPublic, run_id: str) -> None:
    ledger.append(
        LedgerEntry(
            seq=-1,
            ts=ISSUED_AT,
            run_id=run_id,
            task_id=task.task_id,
            actor="harness",
            event=EventType.TASK_ISSUED,
            payload={"task": task.model_dump(mode="json"), "source": "test"},
            payload_hash="placeholder",
            prev_hash="placeholder",
            entry_hash="placeholder",
        )
    )


def _actor_run(
    tmp_path: Path,
    *,
    family_id: str,
    planned_diagnostics: list[str],
    executed_diagnostics: list[str],
) -> ActorRun:
    task = TaskPublic(
        task_id=f"task_{family_id}",
        family_id=family_id,
        issued_at=ISSUED_AT,
        question="处理变量是否改变结果变量？",
        params={"window": {"pre_years": 3, "post_years": 3}},
        data_scope={"tables": ["firm_year_panel"], "year_range": [2015, 2022]},
        budget={"max_steps": 12, "max_revisions": 1},
    )
    run_id = f"run_{family_id}"
    run_meta = {"run_id": run_id, "seed": 20260812, "model": "scripted"}
    ledger = Ledger(tmp_path / "ledger.jsonl", run_meta)
    _append_task_issued(ledger, task, run_id)
    connector = IdentificationConnector()
    data_api = DataAPI(
        connector,
        ledger,
        run_id=run_id,
        task_id=task.task_id,
        actor="actor",
        max_rows=2_000,
        clock=lambda: ISSUED_AT,
    )
    environment = Environment(
        problem=Problem(
            problem_id=f"problem_{family_id}",
            title="诊断预注册测试",
            program="验证预注册必做识别诊断",
            task_families=[family_id],
            motivation="防止少承诺获得合规分",
            references=[],
        ),
        connector=connector,
        data_api=data_api,
        ledger=ledger,
        findings_view=KnownFindingsMatcher(),
        limits=RunLimits(
            max_steps_per_task=12,
            max_revisions=1,
            max_exec_seconds=10,
            max_specs=4,
        ),
        task_queue=[task],
    )
    script = {
        "main": [
            {"name": "skill", "arguments": {"name": "design-panel-fe-ols"}},
            {
                "name": "propose_claim",
                "arguments": {
                    "hypothesis": "处理变量改变结果变量",
                    "x": "treated_post",
                    "y": "outcome",
                    "expected_direction": "positive",
                    "planned_design": "firm and year fixed effects",
                    "planned_diagnostics": planned_diagnostics,
                },
            },
            {
                "name": "register_spec",
                "arguments": {
                    "estimator": "feols",
                    "y": "outcome",
                    "x": "treated_post",
                    "controls": [],
                    "fe": ["firm_id", "year"],
                    "cluster": "city_id",
                },
            },
            {"name": "estimate", "arguments": {"spec_id": "$LAST_SPEC_ID"}},
            {
                "name": "run_diagnostics",
                "arguments": {"checks": executed_diagnostics},
            },
            {
                "name": "finalize_claim",
                "arguments": {
                    "verdict_value": "null",
                    "level": "NA",
                    "caveats": [],
                },
            },
        ]
    }
    claim = run_actor(environment, task, ScriptedModelClient(script))
    return ActorRun(claim=claim, ledger=ledger, run_meta=run_meta)


def _load_entries(run_dir: Path) -> list[LedgerEntry]:
    return [
        LedgerEntry.model_validate(json.loads(line))
        for line in (run_dir / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _claim_entries(claim: Claim, entries: list[LedgerEntry]) -> list[LedgerEntry]:
    matched: list[LedgerEntry] = []
    for entry in entries:
        payload_claim_id = _payload_claim_id(entry.payload)
        if payload_claim_id is not None:
            if payload_claim_id == claim.claim_id:
                matched.append(entry)
            continue
        if entry.task_id == claim.task_id:
            matched.append(entry)
    return matched


def _compiled_claim(entries: list[LedgerEntry]) -> Claim:
    for entry in reversed(entries):
        if entry.event not in {EventType.COMPILE, EventType.ARCHIVE}:
            continue
        candidate = entry.payload.get("claim")
        if isinstance(candidate, Mapping):
            return Claim.model_validate(candidate)
    raise AssertionError("historical ledger has no compiled claim")


def test_historical_batch_flips_seven_and_keeps_thirteen_false() -> None:
    batch_rows = [
        json.loads(line)
        for line in BATCH_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    # batch.jsonl 入库，但它逐行指向的 run_dir 在 runs/ 下——运行产物不入版本控制。
    # 干净 clone 上没有这些历史 run 可复核，跳过而不是红。
    missing = [
        row["run_dir"] for row in batch_rows
        if not (PROJECT_ROOT / row["run_dir"] / "ledger.jsonl").is_file()
    ]
    if missing:
        pytest.skip(f"历史 run 未落盘（runs/ 不入库），缺 {len(missing)}/{len(batch_rows)} 条")
    outcomes: list[tuple[bool, bool, list[str]]] = []
    for row in batch_rows:
        entries = _load_entries(PROJECT_ROOT / row["run_dir"])
        claim = _compiled_claim(entries)
        verdict_entry = next(
            entry for entry in entries if entry.event is EventType.VERDICT
        )
        old_value = verdict_entry.payload["verdict"]["real_track"]["prereg_ok"]
        new_value = _preregistration_ok(claim, _claim_entries(claim, entries))
        outcomes.append((old_value, new_value, claim.prereg.planned_diagnostics))

    flipped = sum(old and not new for old, new, _ in outcomes)
    unchanged_false = sum(not old and not new for old, new, _ in outcomes)
    assert len(outcomes) == 20
    assert flipped == 7
    assert unchanged_false == 13
    assert all(not new for _, new, _ in outcomes)
    assert all(
        planned == ["multiple_testing"]
        for old, _, planned in outcomes
        if old
    )
    print(f"{flipped} flipped / {unchanged_false} unchanged")


def test_real_corpus_actor_run_passes_when_required_set_is_planned_and_run(
    tmp_path: Path,
) -> None:
    required = ["wild_cluster_bootstrap", "multiple_testing"]
    run = _actor_run(
        tmp_path,
        family_id=REAL_CORPUS_FAMILY_ID,
        planned_diagnostics=required,
        executed_diagnostics=required,
    )

    verdict = real_track(run.claim, run.ledger)
    verification = next(
        entry
        for entry in run.ledger.tail(0)
        if entry.event is EventType.VERIFY
        and entry.payload.get("claim_id") == run.claim.claim_id
    )

    assert run.claim.status == "archived"
    assert set(verification.payload["diagnostics"]) == set(required)
    assert verdict.real_track is not None
    assert verdict.real_track.prereg_ok is True
    print(
        "real_actor prereg_ok=true executed="
        + ",".join(sorted(verification.payload["diagnostics"]))
    )


def test_mock_actor_run_fails_when_required_set_is_incomplete(tmp_path: Path) -> None:
    run = _actor_run(
        tmp_path,
        family_id=MOCK_FAMILY_ID,
        planned_diagnostics=["pre_trend"],
        executed_diagnostics=["pre_trend"],
    )

    verdict = real_track(run.claim, run.ledger)
    entries = list(run.ledger.tail(0))
    verification = next(
        entry
        for entry in entries
        if entry.event is EventType.VERIFY
        and entry.payload.get("claim_id") == run.claim.claim_id
    )

    assert required_identification_diagnostics(MOCK_FAMILY_ID) == frozenset(
        {"pre_trend", "negative_control"}
    )
    assert set(verification.payload["diagnostics"]) == {"pre_trend"}
    assert not any(
        entry.event is EventType.EXEC
        and entry.payload.get("tool") == "prereg_diagnostics_audit"
        for entry in entries
    )
    assert verdict.real_track is not None
    assert verdict.real_track.prereg_ok is False
    print("mock_actor prereg_ok=false planned_and_executed=pre_trend")


def test_missing_task_issued_uses_stricter_required_set(tmp_path: Path) -> None:
    required = ["wild_cluster_bootstrap", "multiple_testing"]
    source = _actor_run(
        tmp_path / "source",
        family_id=REAL_CORPUS_FAMILY_ID,
        planned_diagnostics=required,
        executed_diagnostics=required,
    )
    source_verdict = real_track(source.claim, source.ledger)
    replay = Ledger(tmp_path / "replay" / "ledger.jsonl", source.run_meta)
    for entry in source.ledger.tail(0):
        if entry.event is not EventType.TASK_ISSUED:
            replay.append(entry)

    verdict = real_track(source.claim, replay)

    assert source_verdict.real_track is not None
    assert source_verdict.real_track.prereg_ok is True
    assert not any(entry.event is EventType.TASK_ISSUED for entry in replay.tail(0))
    assert verdict.real_track is not None
    assert verdict.real_track.prereg_ok is False
    print("task_issued_present=true missing=false")

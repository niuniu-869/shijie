from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml

from shijie.actor.tools import TOOL_SCHEMAS
from shijie.core.ledger import Ledger
from shijie.metrics import diagnostics


PROJECT_ROOT = Path(__file__).parents[1]
PYTHON = PROJECT_ROOT / ".venv" / "bin" / "python"
RUN_SCRIPT = PROJECT_ROOT / "scripts" / "run_task.py"
SCRIPT = Path(__file__).parent / "fixtures" / "scripts" / "prereg_mismatch.yaml"


@dataclass(frozen=True)
class PreregRun:
    run_dir: Path
    claim_dir: Path


def _tool_schema(name: str) -> dict:
    return next(
        schema["function"]
        for schema in TOOL_SCHEMAS
        if schema["function"]["name"] == name
    )


def _ledger_entries(run_dir: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in (run_dir / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    ]


@pytest.fixture(scope="module")
def prereg_run(tmp_path_factory: pytest.TempPathFactory) -> PreregRun:
    workdir = tmp_path_factory.mktemp("prereg_diagnostics")
    completed = subprocess.run(
        [
            str(PYTHON),
            str(RUN_SCRIPT),
            "--flagship",
            "--model",
            "scripted",
            "--script",
            str(SCRIPT),
        ],
        cwd=workdir,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr

    run_dirs = list((workdir / "runs").iterdir())
    assert len(run_dirs) == 1
    claim_dirs = list((next((run_dirs[0] / "tasks").iterdir()) / "claims").iterdir())
    assert len(claim_dirs) == 1
    return PreregRun(run_dir=run_dirs[0], claim_dir=claim_dirs[0])


def test_propose_claim_requires_real_diagnostics() -> None:
    propose = _tool_schema("propose_claim")
    parameters = propose["parameters"]
    planned = parameters["properties"]["planned_diagnostics"]

    assert "planned_diagnostics" in parameters["required"]
    assert planned["minItems"] == 1
    assert planned["uniqueItems"] is True
    assert set(planned["items"]["enum"]) == set(diagnostics.__all__)
    assert all(
        callable(getattr(diagnostics, name)) for name in planned["items"]["enum"]
    )


def test_propose_claim_exposes_idea_card_fields_but_not_server_attestation() -> None:
    propose = _tool_schema("propose_claim")
    properties = propose["parameters"]["properties"]

    for field in (
        "motivation",
        "population",
        "contribution",
        "falsification",
        "idea_source",
    ):
        assert properties[field]["type"] == "string"
    assert "created_without_joint_xy_access" not in properties


def test_prereg_diagnostics_reach_claim_ledger_and_verdict(
    prereg_run: PreregRun,
) -> None:
    claim = json.loads(
        (prereg_run.claim_dir / "claim.json").read_text(encoding="utf-8")
    )
    verdict = json.loads(
        (prereg_run.claim_dir / "verdict.json").read_text(encoding="utf-8")
    )
    planned = claim["prereg"]["planned_diagnostics"]

    assert planned == ["multiple_testing", "negative_control"]
    assert all(callable(getattr(diagnostics, name)) for name in planned)
    assert verdict["real_track"]["prereg_ok"] is False

    entries = _ledger_entries(prereg_run.run_dir)
    propose = next(entry for entry in entries if entry["event"] == "PROPOSE")
    assert propose["payload"]["claim"]["prereg"]["planned_diagnostics"] == planned

    run_meta = yaml.safe_load(
        (prereg_run.run_dir / "run.yaml").read_text(encoding="utf-8")
    )
    assert Ledger(prereg_run.run_dir / "ledger.jsonl", run_meta).verify_chain().ok


def test_declared_but_unrun_diagnostics_are_audited(prereg_run: PreregRun) -> None:
    entries = _ledger_entries(prereg_run.run_dir)
    audits = [
        entry["payload"]
        for entry in entries
        if entry["event"] == "EXEC"
        and entry["payload"].get("tool") == "prereg_diagnostics_audit"
    ]

    assert len(audits) == 1
    assert audits[0]["status"] == "mismatch"
    assert audits[0]["planned_diagnostics"] == [
        "multiple_testing",
        "negative_control",
    ]
    assert audits[0]["executed_diagnostics"] == ["multiple_testing"]
    assert audits[0]["missing_diagnostics"] == ["negative_control"]
    assert audits[0]["unplanned_diagnostics"] == []

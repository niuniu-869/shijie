from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from shijie.core.schemas import EventType, LedgerEntry


ROOT = Path(__file__).parents[1]
FIXTURE_DIR = ROOT / "tests" / "fixtures" / "frontend"
FIXTURE_PATHS = (
    FIXTURE_DIR / "run_demo.jsonl",
    FIXTURE_DIR / "run_trap.jsonl",
)


def _load_entries(path: Path) -> list[LedgerEntry]:
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines, f"fixture 不能为空: {path.name}"
    return [LedgerEntry.model_validate_json(line) for line in lines]


@pytest.mark.parametrize("path", FIXTURE_PATHS, ids=lambda path: path.stem)
def test_every_fixture_line_is_a_ledger_entry(path: Path) -> None:
    _load_entries(path)


def test_demo_fixture_contains_revision_chain() -> None:
    entries = _load_entries(FIXTURE_DIR / "run_demo.jsonl")

    revision = next(entry for entry in entries if entry.event is EventType.REVISE)
    assert revision.payload["from_version"] == 1
    assert revision.payload["version"] == 2

    compiled = next(entry for entry in entries if entry.event is EventType.COMPILE)
    assert compiled.payload["claim"]["version"] == 2
    assert compiled.payload["claim"]["result"]["verdict_value"] == "sig_pos"


def test_trap_fixture_concludes_null_and_oracle_passes() -> None:
    entries = _load_entries(FIXTURE_DIR / "run_trap.jsonl")

    archived = next(entry for entry in entries if entry.event is EventType.ARCHIVE)
    assert archived.payload["claim"]["result"]["verdict_value"] == "null"

    verdict_entry = next(entry for entry in entries if entry.event is EventType.VERDICT)
    truth_verdict = verdict_entry.payload["verdict"]["truth_track"]
    assert truth_verdict["trap_injected"] == "pure_noise"
    assert truth_verdict["pass"] is True


def test_families_fixture_matches_family_definition() -> None:
    family_yaml = yaml.safe_load(
        (ROOT / "tasks" / "families" / "policy_concept_adoption.yaml").read_text(
            encoding="utf-8"
        )
    )
    family_fixture = json.loads(
        (FIXTURE_DIR / "families.json").read_text(encoding="utf-8")
    )

    assert family_fixture == family_yaml

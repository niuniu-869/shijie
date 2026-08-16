from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from scripts import run_task as run_task_module
from shijie.actor.model_client import ScriptedModelClient
from shijie.core.schemas import Spec


PROJECT_ROOT = Path(__file__).parents[1]
PYTHON = PROJECT_ROOT / ".venv" / "bin" / "python"


class RecordingScriptedClient(ScriptedModelClient):
    def __init__(self, script: Path) -> None:
        super().__init__(script)
        self.message_snapshots: list[list[dict[str, Any]]] = []

    def chat(
        self,
        messages: list[dict],
        tools: list[dict],
    ):
        self.message_snapshots.append(copy.deepcopy(messages))
        return super().chat(messages, tools)


def _write_script(tmp_path: Path, main: list[dict[str, Any]]) -> Path:
    script_path = tmp_path / "staggered_script.json"
    script_path.write_text(
        json.dumps({"main": main}, ensure_ascii=False),
        encoding="utf-8",
    )
    return script_path


def _scripted_args(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    script_path: Path,
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("SHIJIE_PRIVATE_STORE_ROOT", str(tmp_path / "private_store"))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            str(PYTHON),
            "--task-type",
            "truth_positive",
            "--seed",
            "35",
            "--model",
            "scripted",
            "--script",
            str(script_path),
        ],
    )
    return run_task_module._arguments()


def _base_steps() -> list[dict[str, Any]]:
    return [
        {
            "name": "propose_claim",
            "arguments": {
                "hypothesis": "分批实施政策改变结果",
                "x": "treated_post",
                "y": "adopt_score_carbon_neutral",
                "expected_direction": "no_change",
                "planned_design": "staggered_did",
            },
        }
    ]


def _values(estimator: str) -> dict[str, object]:
    return {
        "spec_id": "s_schema",
        "claim_id": "c_schema",
        "estimator": estimator,
        "y": "y",
        "x": "x",
        "controls": [],
        "fe": ["firm_id", "year"],
        "cluster": "firm_id",
        "sample_filter": "",
        "window": {"pre_years": 2, "post_years": 3},
        "transform": {"winsorize": 0.0},
        "seed": 1,
        "registered_at_seq": 1,
    }


@pytest.mark.parametrize(
    "estimator",
    ["feols", "event_study", "callaway_santanna", "sun_abraham"],
)
def test_spec_accepts_all_estimators(estimator: str) -> None:
    assert Spec(**_values(estimator)).estimator == estimator


def test_old_spec_without_cohort_still_round_trips_without_new_key() -> None:
    spec = Spec(**_values("feols"))

    assert spec.cohort is None
    assert "cohort" not in spec.model_dump(mode="json")


def test_new_spec_serializes_cohort_when_present() -> None:
    values = _values("callaway_santanna")
    values["cohort"] = "first_treated_year"

    spec = Spec(**values)

    assert spec.model_dump(mode="json")["cohort"] == "first_treated_year"


def test_scripted_run_records_callaway_santanna_method(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    script_path = _write_script(
        tmp_path,
        [
            *_base_steps(),
            {
                "name": "register_spec",
                "arguments": {
                    "estimator": "callaway_santanna",
                    "y": "adopt_score_carbon_neutral",
                    "x": "treated_post",
                    "controls": [],
                    "fe": ["firm_id", "year"],
                    "cluster": "city_id",
                    "cohort": "event_year",
                },
            },
            {"name": "estimate", "arguments": {"spec_id": "$LAST_SPEC_ID"}},
            {
                "name": "finalize_claim",
                "arguments": {
                    "verdict_value": "null",
                    "level": "NA",
                    "caveats": [],
                },
            },
        ],
    )
    original_build_environment = run_task_module._build_environment

    def build_staggered_environment(connector_name: str, seed: int):
        connector, generator = original_build_environment(connector_name, seed)
        original_sample = generator.sample_truth

        def sample_with_staggered_cohorts(n, mix):
            bundles = original_sample(n, mix)
            for bundle in bundles:
                panel = generator.data_slices[bundle.public.task_id]
                treated_firms = sorted(
                    panel.loc[panel["event_year"].notna(), "firm_id"]
                    .astype(str)
                    .unique()
                )
                years = sorted(panel["year"].astype(int).unique())
                cohort_years = (years[1], years[len(years) // 2], years[-2])
                assignments = {
                    firm: float(cohort_years[index % len(cohort_years)])
                    for index, firm in enumerate(treated_firms)
                }
                cohort = panel["firm_id"].astype(str).map(assignments)
                panel["event_year"] = cohort
                panel["claimed_event_year"] = cohort
                panel["treated_post"] = (
                    cohort.notna() & panel["year"].ge(cohort)
                ).astype(float)
                panel["rel_year"] = (
                    panel["year"] - cohort
                ).where(cohort.notna(), -1).astype(int)
            return bundles

        generator.sample_truth = sample_with_staggered_cohorts
        return connector, generator

    monkeypatch.setattr(
        run_task_module,
        "_build_environment",
        build_staggered_environment,
    )
    args = _scripted_args(monkeypatch, tmp_path, script_path)

    run_dir, _, _, _ = run_task_module.run_task(args)

    entries = [
        json.loads(line)
        for line in (run_dir / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    estimate_entry = next(
        entry
        for entry in entries
        if entry["event"] == "ESTIMATE"
        and entry["payload"].get("tool") == "estimate"
        and entry["payload"].get("status") == "completed"
    )
    assert estimate_entry["payload"]["result"]["method"].startswith(
        "callaway_santanna_"
    )


def test_scripted_run_returns_cohort_required_correction(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    script_path = _write_script(
        tmp_path,
        [
            *_base_steps(),
            {
                "name": "register_spec",
                "arguments": {
                    "estimator": "callaway_santanna",
                    "y": "adopt_score_carbon_neutral",
                    "x": "treated_post",
                    "controls": [],
                    "fe": ["firm_id", "year"],
                    "cluster": "city_id",
                },
            },
            {
                "name": "register_spec",
                "arguments": {
                    "estimator": "feols",
                    "y": "adopt_score_carbon_neutral",
                    "x": "treated_post",
                    "controls": [],
                    "fe": ["firm_id", "year"],
                    "cluster": "city_id",
                },
            },
            {"name": "estimate", "arguments": {"spec_id": "$LAST_SPEC_ID"}},
            {
                "name": "finalize_claim",
                "arguments": {
                    "verdict_value": "null",
                    "level": "NA",
                    "caveats": [],
                },
            },
        ],
    )
    client = RecordingScriptedClient(script_path)

    def recording_model_client(model_name: str, script: Path | None):
        assert model_name == "scripted"
        assert script == script_path
        return client, "scripted", "scripted_yaml_v1"

    monkeypatch.setattr(run_task_module, "_model_client", recording_model_client)
    args = _scripted_args(monkeypatch, tmp_path, script_path)

    run_task_module.run_task(args)

    tool_payloads = []
    for snapshot in client.message_snapshots:
        for message in snapshot:
            if message.get("role") != "tool":
                continue
            content = message.get("content")
            if isinstance(content, str):
                tool_payloads.append(json.loads(content))
    assert any(
        payload.get("correction", {}).get("code") == "cohort_required"
        for payload in tool_payloads
    )

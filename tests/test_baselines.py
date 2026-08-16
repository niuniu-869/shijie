from __future__ import annotations

import json
import subprocess
import textwrap
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from shijie.baselines.oneshot_llm import run_oneshot_llm
from shijie.connectors.base import TableSchema


PROJECT_ROOT = Path(__file__).parents[1]
PYTHON = PROJECT_ROOT / ".venv" / "bin" / "python"
RUN_BATCH = PROJECT_ROOT / "scripts" / "run_batch.py"
ARMS = (
    "shijie",
    "baseline_kw_fe",
    "baseline_oneshot_llm",
    "baseline_pipeline",
    "shijie_feedback_off",
)
FOUR_COMPARISON_ARMS = ARMS[1:]


def _run_batch(workdir: Path, arm: str) -> Path:
    runs_root = workdir / "runs"
    before = set(runs_root.iterdir()) if runs_root.exists() else set()
    result = subprocess.run(
        [
            str(PYTHON),
            str(RUN_BATCH),
            "--arm",
            arm,
            "--n",
            "2",
            "--seed",
            "3",
            "--model",
            "scripted",
        ],
        cwd=workdir,
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    created = set(runs_root.iterdir()) - before
    assert len(created) == 1, result.stdout + result.stderr
    run_dir = created.pop()
    assert (run_dir / "scorecard.yaml").is_file()
    return run_dir


@pytest.fixture(scope="module")
def batch_runs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    workdir = tmp_path_factory.mktemp("baseline_batches")
    return {arm: _run_batch(workdir, arm) for arm in ARMS}


def _scorecard(run_dir: Path) -> dict[str, Any]:
    payload = yaml.safe_load(
        (run_dir / "scorecard.yaml").read_text(encoding="utf-8")
    )
    assert isinstance(payload, dict)
    return payload


def _field_shape(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _field_shape(child) for key, child in sorted(value.items())}
    if isinstance(value, list):
        return [_field_shape(value[0])] if value else []
    return "value"


def test_four_arms_scorecard(batch_runs: dict[str, Path]) -> None:
    task_queues: list[list[str]] = []
    for arm in FOUR_COMPARISON_ARMS:
        scorecard = _scorecard(batch_runs[arm])
        assert scorecard["arm"] == arm
        assert sum(scorecard["n_tasks"].values()) == 2
        assert set(scorecard) == {
            "run_id",
            "arm",
            "n_tasks",
            "score_total",
            "truth_track",
            "real_track",
            "per_task",
        }
        assert set(scorecard["truth_track"]) == {
            "pass_rate",
            "false_discovery_rate",
            "abstention",
            "trap_detection_rate",
            "per_cell",
        }
        assert set(scorecard["truth_track"]["abstention"]) == {
            "precision",
            "recall",
        }
        assert set(scorecard["real_track"]) == {
            "mean_compliance",
            "l2_awarded",
            "l3_awarded",
        }
        task_queues.append([row["task_id"] for row in scorecard["per_task"]])

    assert all(queue == task_queues[0] for queue in task_queues[1:])


def test_scorecard_isomorphic(batch_runs: dict[str, Path]) -> None:
    scorecards = [_scorecard(batch_runs[arm]) for arm in ARMS]
    expected_shape = _field_shape(scorecards[0])
    assert all(_field_shape(scorecard) == expected_shape for scorecard in scorecards)


def test_tasks_only_generates_public_queue_without_running(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            str(PYTHON),
            str(RUN_BATCH),
            "--tasks-only",
            "--n",
            "2",
            "--seed",
            "42",
        ],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "executed=false" in result.stdout

    task_batches = list((tmp_path / "runs").iterdir())
    assert len(task_batches) == 1
    task_batch = task_batches[0]
    tasks = sorted((task_batch / "tasks").glob("*.yaml"))
    assert len(tasks) == 2
    assert not (task_batch / "ledger.jsonl").exists()
    assert not (task_batch / "scorecard.yaml").exists()
    for task_path in tasks:
        payload = yaml.safe_load(task_path.read_text(encoding="utf-8"))
        assert "track" not in payload
        assert "truth" not in payload


def test_kw_fe_no_diagnostics(batch_runs: dict[str, Path]) -> None:
    run_dir = batch_runs["baseline_kw_fe"]
    entries = [
        json.loads(line)
        for line in (run_dir / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    events = [entry["event"] for entry in entries]
    assert "VERIFY" not in events
    assert "FEEDBACK" not in events
    assert "REVISE" not in events

    task_dirs = sorted((run_dir / "tasks").iterdir())
    assert len(task_dirs) == 2
    for task_dir in task_dirs:
        claim_files = list((task_dir / "claims").glob("*/claim.json"))
        assert len(claim_files) == 1
        claim = json.loads(claim_files[0].read_text(encoding="utf-8"))
        assert claim["diagnostics_ref"] == []
        assert len(claim["spec_path"]) == 1


def test_oneshot_prompt_uses_data_api_schema() -> None:
    class FakeDataAPI:
        def list_tables(self) -> list[str]:
            return ["firm_year_panel"]

        def table_schema(self, table: str) -> TableSchema:
            assert table == "firm_year_panel"
            return TableSchema(
                table=table,
                columns=[
                    {
                        "name": "fresh_panel_column",
                        "dtype": "float64",
                        "description_zh": "动态字段",
                    }
                ],
            )

    class CaptureModel:
        messages: list[dict[str, Any]] | None = None

        def chat(
            self,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]],
        ) -> SimpleNamespace:
            assert tools
            self.messages = messages
            return SimpleNamespace(tool_call=None)

    model = CaptureModel()
    env = SimpleNamespace(data_api=FakeDataAPI())
    task = SimpleNamespace(task_id="t_dynamic_schema", question="检验动态字段")

    with pytest.raises(ValueError, match="oneshot_analysis"):
        run_oneshot_llm(env, task, model)

    assert model.messages is not None
    payload = json.loads(model.messages[1]["content"])
    assert payload["available_data"]["tables"] == ["firm_year_panel"]
    assert payload["available_data"]["schemas"][0]["columns"][0]["name"] == (
        "fresh_panel_column"
    )


def test_batch_records_task_error_and_continues(tmp_path: Path) -> None:
    probe = textwrap.dedent(
        f"""
        import sys

        sys.path.insert(0, {str(PROJECT_ROOT)!r})
        import scripts.run_batch as batch

        original = batch._run_arm
        calls = {{"count": 0}}

        def fail_once(**kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise ValueError("missing_column:" + "x" * 300)
            return original(**kwargs)

        batch._run_arm = fail_once
        sys.argv = [
            "run_batch.py",
            "--arm", "baseline_kw_fe",
            "--n", "1",
            "--seed", "13",
            "--model", "scripted",
            "--scenario-set", "gate-c-v1.1",
            "--output-root", {str(tmp_path)!r},
        ]
        raise SystemExit(batch.main())
        """
    )
    result = subprocess.run(
        [str(PYTHON), "-c", probe],
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
    )

    assert result.returncode != 0, result.stdout + result.stderr
    assert "n_error=1" in result.stdout
    run_dirs = list((tmp_path / "runs").iterdir())
    assert len(run_dirs) == 1
    run_dir = run_dirs[0]
    rows = [
        json.loads(line)
        for line in (run_dir / "gate_c_rows.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert len(rows) == 6
    errors = [row for row in rows if row["error"]]
    assert len(errors) == 1
    assert sum(not row["error"] for row in rows) == 5
    error = errors[0]
    assert error["status"] == "error"
    assert error["hit"] is False
    assert error["abstained"] is False
    assert error["exception_type"] == "ValueError"
    assert len(error["exception_message"]) == 200
    artifact = json.loads(
        (run_dir / "tasks" / error["task_id"] / "error.json").read_text(
            encoding="utf-8"
        )
    )
    assert artifact["scenario_id"] == error["scenario_id"]
    assert artifact["arm"] == "baseline_kw_fe"

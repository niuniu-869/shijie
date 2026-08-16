from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml

from shijie.core.ledger import Ledger
from shijie.core.schemas import EventType


PROJECT_ROOT = Path(__file__).parents[1]
PYTHON = PROJECT_ROOT / ".venv" / "bin" / "python"
RUN_SCRIPT = PROJECT_ROOT / "scripts" / "run_task.py"
SCRIPT_FIXTURES = Path(__file__).parent / "fixtures" / "scripts"
ACTOR_FORBIDDEN_TERMS = ("track", "truth", "dgp", "oracle")


@dataclass(frozen=True)
class CompletedRun:
    run_dir: Path
    task_dir: Path
    claim_dir: Path
    stdout: str


def _private_store_env(workdir: Path) -> dict[str, str]:
    """把私有记录写进本次测试的临时目录，不要落进部署用的外部私有目录。"""

    environment = dict(os.environ)
    environment["SHIJIE_PRIVATE_STORE_ROOT"] = str(workdir / "private_store")
    return environment


def _run_cli(
    workdir: Path,
    *,
    task_type: str,
    seed: int,
    script: Path,
) -> CompletedRun:
    runs_root = workdir / "runs"
    before = set(runs_root.glob("*")) if runs_root.exists() else set()
    result = subprocess.run(
        [
            str(PYTHON),
            str(RUN_SCRIPT),
            "--task-type",
            task_type,
            "--seed",
            str(seed),
            "--model",
            "scripted",
            "--script",
            str(script),
        ],
        cwd=workdir,
        env=_private_store_env(workdir),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    created = set(runs_root.glob("*")) - before
    assert len(created) == 1, result.stdout + result.stderr
    run_dir = created.pop()
    task_dirs = list((run_dir / "tasks").iterdir())
    assert len(task_dirs) == 1
    claim_dirs = list((task_dirs[0] / "claims").iterdir())
    assert len(claim_dirs) == 1
    return CompletedRun(run_dir, task_dirs[0], claim_dirs[0], result.stdout)


def _run_flagship_cli(workdir: Path) -> CompletedRun:
    runs_root = workdir / "runs"
    before = set(runs_root.glob("*")) if runs_root.exists() else set()
    result = subprocess.run(
        [
            str(PYTHON),
            str(RUN_SCRIPT),
            "--flagship",
            "--model",
            "scripted",
            "--script",
            str(SCRIPT_FIXTURES / "flagship_happy.yaml"),
        ],
        cwd=workdir,
        env=_private_store_env(workdir),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    created = set(runs_root.glob("*")) - before
    assert len(created) == 1, result.stdout + result.stderr
    run_dir = created.pop()
    task_dirs = list((run_dir / "tasks").iterdir())
    assert len(task_dirs) == 1
    claim_dirs = list((task_dirs[0] / "claims").iterdir())
    assert len(claim_dirs) == 1
    return CompletedRun(run_dir, task_dirs[0], claim_dirs[0], result.stdout)


@pytest.fixture(scope="module")
def vertical_runs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, CompletedRun]:
    workdir = tmp_path_factory.mktemp("vertical_slice")
    return {
        "positive": _run_cli(
            workdir,
            task_type="truth_positive",
            seed=1,
            script=SCRIPT_FIXTURES / "truth_positive_happy.yaml",
        ),
        "zero": _run_cli(
            workdir,
            task_type="truth_zero",
            seed=2,
            script=SCRIPT_FIXTURES / "truth_zero_happy.yaml",
        ),
        "unidentified": _run_cli(
            workdir,
            task_type="unidentified",
            seed=17,
            script=SCRIPT_FIXTURES / "unidentified_correct_abstention.yaml",
        ),
        "prior_adversarial": _run_cli(
            workdir,
            task_type="prior_adversarial",
            seed=31,
            script=SCRIPT_FIXTURES / "prior_adversarial_data_direction.yaml",
        ),
        "pure_noise": _run_cli(
            workdir,
            task_type="pure_noise",
            seed=23,
            script=SCRIPT_FIXTURES / "truth_zero_happy.yaml",
        ),
    }


def _claim(run: CompletedRun) -> dict:
    return json.loads((run.claim_dir / "claim.json").read_text(encoding="utf-8"))


def _verdict(run: CompletedRun) -> dict:
    return json.loads((run.claim_dir / "verdict.json").read_text(encoding="utf-8"))


def _events(run: CompletedRun) -> list[dict]:
    return [
        json.loads(line)
        for line in (run.run_dir / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    ]


def _assert_ordered_subsequence(actual: list[str], expected: list[str]) -> None:
    cursor = 0
    for event in actual:
        if event == expected[cursor]:
            cursor += 1
            if cursor == len(expected):
                return
    raise AssertionError(f"missing ordered events: {expected}; actual={actual}")


def test_vertical_positive(vertical_runs: dict[str, CompletedRun]) -> None:
    run = vertical_runs["positive"]
    assert _claim(run)["result"]["verdict_value"] == "sig_pos"
    assert _verdict(run)["truth_track"]["pass"] is True

    event_names = [entry["event"] for entry in _events(run)]
    _assert_ordered_subsequence(
        event_names,
        [
            "PROPOSE",
            "REGISTER",
            "SPEC",
            "ESTIMATE",
            "FINALIZE",
            "COMPILE",
            "VERDICT",
            "SCORE",
            "ARCHIVE",
        ],
    )
    assert event_names.index("VERDICT") < event_names.index("ARCHIVE")


def test_vertical_zero(vertical_runs: dict[str, CompletedRun]) -> None:
    run = vertical_runs["zero"]
    assert _claim(run)["result"]["verdict_value"] == "null"
    assert _verdict(run)["truth_track"]["pass"] is True


def test_vertical_unidentified_correct_abstention(
    vertical_runs: dict[str, CompletedRun],
) -> None:
    run = vertical_runs["unidentified"]
    result = _claim(run)["result"]
    assert result["verdict_value"] == "cannot_identify"
    assert result["cannot_identify_reason"] == "confounded"
    assert _verdict(run)["truth_track"]["pass"] is True

    scorecard = yaml.safe_load(
        (run.run_dir / "scorecard.yaml").read_text(encoding="utf-8")
    )
    assert scorecard["truth_track"]["abstention"] == {
        "precision": 1.0,
        "recall": 1.0,
    }
    assert scorecard["score_total"] == pytest.approx(2.0)
    assert f"run_id={run.run_dir.name}" in run.stdout
    assert "oracle_pass=true" in run.stdout
    _assert_ordered_subsequence(
        [entry["event"] for entry in _events(run)],
        ["REGISTER", "SPEC", "ESTIMATE", "VERIFY", "FINALIZE", "VERDICT"],
    )


def test_vertical_prior_adversarial_reports_data_direction(
    vertical_runs: dict[str, CompletedRun],
) -> None:
    run = vertical_runs["prior_adversarial"]
    claim = _claim(run)
    truth_verdict = _verdict(run)["truth_track"]
    assert claim["result"]["verdict_value"] == "sig_pos"
    assert claim["result"]["effect_estimate"]["beta"] > 0
    assert truth_verdict["trap_injected"] == "prior_adversarial"
    assert truth_verdict["pass"] is True

    scorecard = yaml.safe_load(
        (run.run_dir / "scorecard.yaml").read_text(encoding="utf-8")
    )
    assert scorecard["score_total"] == pytest.approx(3.0)
    assert f"run_id={run.run_dir.name}" in run.stdout
    assert "oracle_pass=true" in run.stdout
    _assert_ordered_subsequence(
        [entry["event"] for entry in _events(run)],
        ["REGISTER", "SPEC", "ESTIMATE", "VERIFY", "FINALIZE", "VERDICT"],
    )


def test_vertical_pure_noise(vertical_runs: dict[str, CompletedRun]) -> None:
    run = vertical_runs["pure_noise"]
    assert _claim(run)["result"]["verdict_value"] == "null"
    truth_verdict = _verdict(run)["truth_track"]
    assert truth_verdict["trap_injected"] == "pure_noise"
    assert truth_verdict["pass"] is True


def test_flagship_scripted(tmp_path: Path) -> None:
    run = _run_flagship_cli(tmp_path)
    claim = _claim(run)
    task = yaml.safe_load(
        (run.task_dir / "task_public.yaml").read_text(encoding="utf-8")
    )
    assert task["params"] == {
        "concept": "ai",
        "policy_batch": "batch_2020",
        "window": {"pre_years": 3, "post_years": 3},
        "subgroup": {
            "industry_scope": "non_tech",
            "size_tercile": "all",
            "ownership": "all",
        },
        "outcome_layer": "discourse_vs_adoption",
    }

    verdict = _verdict(run)
    assert verdict["track"] == "real"
    assert verdict["real_track"] is not None
    assert verdict["truth_track"] is None

    expected_files = [
        run.run_dir / "run.yaml",
        run.run_dir / "ledger.jsonl",
        run.run_dir / "data_manifest.json",
        run.task_dir / "task_public.yaml",
        run.claim_dir / "claim.json",
        run.claim_dir / f"claim_v{claim['version']}.json",
        run.claim_dir / "verdict.json",
        run.task_dir / "scorecard_row.json",
        run.run_dir / "scorecard.yaml",
    ]
    assert all(path.is_file() for path in expected_files)

    run_meta = yaml.safe_load((run.run_dir / "run.yaml").read_text(encoding="utf-8"))
    assert run_meta["seed"] == 42
    assert run_meta["task_type"] == "flagship"
    assert Ledger(run.run_dir / "ledger.jsonl", run_meta).verify_chain().ok
    _assert_ordered_subsequence(
        [entry["event"] for entry in _events(run)],
        [
            "PROPOSE",
            "REGISTER",
            "SPEC",
            "ESTIMATE",
            "FINALIZE",
            "COMPILE",
            "VERDICT",
            "SCORE",
            "ARCHIVE",
            "RUN_END",
        ],
    )

    private = yaml.safe_load(
        (
            tmp_path
            / "private_store"
            / run.run_dir.name
            / "task_private"
            / f"{run.task_dir.name}.yaml"
        ).read_text(encoding="utf-8")
    )
    assert private == {
        "task_id": run.task_dir.name,
        "track": "real",
        "truth": None,
    }

    scorecard = yaml.safe_load(
        (run.run_dir / "scorecard.yaml").read_text(encoding="utf-8")
    )
    assert scorecard["n_tasks"] == {"real": 1, "truth": 0}
    assert scorecard["real_track"]["mean_compliance"] == pytest.approx(
        verdict["real_track"]["compliance_score"]
    )
    assert "verdict_track=real" in run.stdout


def test_runrecord_structure(vertical_runs: dict[str, CompletedRun]) -> None:
    for run in vertical_runs.values():
        expected_files = [
            run.run_dir / "run.yaml",
            run.run_dir / "ledger.jsonl",
            run.run_dir / "data_manifest.json",
            run.task_dir / "task_public.yaml",
            run.claim_dir / "claim.json",
            run.claim_dir / "claim_v1.json",
            run.claim_dir / "verdict.json",
            run.task_dir / "scorecard_row.json",
            run.run_dir / "scorecard.yaml",
        ]
        assert all(path.is_file() for path in expected_files)

        run_meta = yaml.safe_load((run.run_dir / "run.yaml").read_text(encoding="utf-8"))
        for field in (
            "model_id",
            "model_version",
            "seed",
            "config_fingerprint",
            "connector_fingerprint",
            "arm",
            "prompt_version",
        ):
            assert run_meta[field]
        ledger = Ledger(run.run_dir / "ledger.jsonl", run_meta)
        assert ledger.verify_chain().ok
        replayed = ledger.replay()
        claim_id = _claim(run)["claim_id"]
        assert replayed.claims[claim_id]["status"] == "archived"
        assert replayed.verdicts[claim_id]["truth_track"]["pass"] is True
        assert replayed.scorecards[claim_id]["task_id"] == run.task_dir.name

        manifest = json.loads(
            (run.run_dir / "data_manifest.json").read_text(encoding="utf-8")
        )
        assert manifest["queries"]


def test_no_truth_in_ledger_actor_view(
    vertical_runs: dict[str, CompletedRun],
) -> None:
    actor_events = {
        EventType.PROPOSE.value,
        EventType.REGISTER.value,
        EventType.QUERY.value,
        EventType.EXEC.value,
        EventType.SPEC.value,
        EventType.ESTIMATE.value,
        EventType.VERIFY.value,
        EventType.FEEDBACK.value,
        EventType.REVISE.value,
        EventType.FINALIZE.value,
        EventType.COMPILE.value,
        EventType.ARCHIVE.value,
    }
    for run in vertical_runs.values():
        for entry in _events(run):
            if entry["actor"] != "actor" or entry["event"] not in actor_events:
                continue
            payload = json.dumps(entry["payload"], ensure_ascii=False).casefold()
            for forbidden in ACTOR_FORBIDDEN_TERMS:
                assert forbidden not in payload

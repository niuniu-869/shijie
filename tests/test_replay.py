from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).parents[1]
RUN_TASK_SCRIPT = PROJECT_ROOT / "scripts" / "run_task.py"
REPLAY_SCRIPT = PROJECT_ROOT / "scripts" / "replay.py"
SCRIPT_FIXTURE = (
    PROJECT_ROOT / "tests" / "fixtures" / "scripts" / "truth_positive_happy.yaml"
)
DETERMINISTIC_ENV = {
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
    "OMP_NUM_THREADS": "1",
    "POLARS_MAX_THREADS": "1",
    "PYTHONHASHSEED": "0",
    "RAYON_NUM_THREADS": "1",
}


@dataclass(frozen=True)
class ScriptedRun:
    workdir: Path
    run_dir: Path


@pytest.fixture(scope="module")
def scripted_run(tmp_path_factory: pytest.TempPathFactory) -> ScriptedRun:
    workdir = tmp_path_factory.mktemp("replay")
    env = os.environ.copy()
    env.update(DETERMINISTIC_ENV)
    completed = subprocess.run(
        [
            sys.executable,
            str(RUN_TASK_SCRIPT),
            "--task-type",
            "truth_positive",
            "--seed",
            "35",
            "--model",
            "scripted",
            "--script",
            str(SCRIPT_FIXTURE),
        ],
        cwd=workdir,
        check=False,
        capture_output=True,
        env=env,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    run_dirs = list((workdir / "runs").iterdir())
    assert len(run_dirs) == 1
    return ScriptedRun(workdir=workdir, run_dir=run_dirs[0])


def _run_replay(run: ScriptedRun, *options: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.update(DETERMINISTIC_ENV)
    return subprocess.run(
        [
            sys.executable,
            str(REPLAY_SCRIPT),
            "--run",
            run.run_dir.name,
            *options,
        ],
        cwd=run.workdir,
        check=False,
        capture_output=True,
        env=env,
        text=True,
        timeout=120,
    )


def _completed_estimates(run_dir: Path) -> list[dict]:
    entries = [
        json.loads(line)
        for line in (run_dir / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    return [
        entry
        for entry in entries
        if entry["event"] == "ESTIMATE"
        and entry["payload"].get("tool") == "estimate"
        and entry["payload"].get("status") == "completed"
    ]


def test_reexecute_bit_identical(scripted_run: ScriptedRun) -> None:
    estimates = _completed_estimates(scripted_run.run_dir)
    assert estimates

    completed = _run_replay(scripted_run, "--re-execute")

    assert completed.returncode == 0, completed.stdout + completed.stderr
    for entry in estimates:
        prefix = (
            f"re_execute seq={entry['seq']} "
            f"spec_id={entry['payload']['spec_id']}"
        )
        assert (
            f"{prefix} beta=bit-identical se=bit-identical p=bit-identical"
            in completed.stdout
        )
    assert f"re_execute_ok=true checked={len(estimates)}" in completed.stdout


def test_verify_chain_locates_tamper(
    scripted_run: ScriptedRun,
    tmp_path: Path,
) -> None:
    copied_run_dir = tmp_path / "runs" / scripted_run.run_dir.name
    shutil.copytree(scripted_run.run_dir, copied_run_dir)
    ledger_path = copied_run_dir / "ledger.jsonl"
    lines = ledger_path.read_text(encoding="utf-8").splitlines()
    target = _completed_estimates(copied_run_dir)[0]
    tampered = json.loads(lines[target["seq"]])
    tampered["payload"]["result"]["beta"] += 1.0
    lines[target["seq"]] = json.dumps(
        tampered,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    ledger_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    copied = ScriptedRun(workdir=tmp_path, run_dir=copied_run_dir)

    completed = _run_replay(copied, "--verify-chain")

    assert completed.returncode != 0
    assert (
        f"chain_ok=false bad_seq={target['seq']}" in completed.stdout
        + completed.stderr
    )


def test_replay_sh_generated(scripted_run: ScriptedRun) -> None:
    completed = _run_replay(scripted_run, "--verify-chain", "--re-execute")
    assert completed.returncode == 0, completed.stdout + completed.stderr

    replay_script = scripted_run.run_dir / "replay.sh"
    assert replay_script.is_file()
    assert (
        f"python scripts/replay.py --run {scripted_run.run_dir.name} "
        "--verify-chain --re-execute"
        in replay_script.read_text(encoding="utf-8")
    )


def test_ledger_core_no_metrics_import() -> None:
    source = (PROJECT_ROOT / "shijie" / "core" / "ledger.py").read_text(
        encoding="utf-8"
    )
    forbidden_import = re.compile(
        r"^\s*(?:from|import)\s+[^\n]*(?:metrics|taskgen)",
        re.MULTILINE,
    )
    assert forbidden_import.search(source) is None

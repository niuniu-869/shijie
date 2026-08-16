from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from shijie.connectors.linked.connector import LinkedDiscourseConnector


PROJECT_ROOT = Path(__file__).parents[1]
PYTHON = PROJECT_ROOT / ".venv" / "bin" / "python"
RUN_SCRIPT = PROJECT_ROOT / "scripts" / "run_task.py"
REPLAY_SCRIPT = PROJECT_ROOT / "scripts" / "replay.py"
SCRIPT_FIXTURES = Path(__file__).parent / "fixtures" / "scripts"
FORBIDDEN_PROMPT_TERMS = ("track", "truth", "dgp", "oracle")


@dataclass(frozen=True)
class LinkedRun:
    run_dir: Path
    task_dir: Path
    claim_dir: Path
    stdout: str


def _source_environment(root: Path) -> dict[str, str]:
    data_root = root / "linked_sources"
    gov_dir = data_root / "gov_report"
    gov_dir.mkdir(parents=True)
    panel_path = data_root / "firm_year_panel.parquet"
    mda_path = data_root / "mda.sqlite3"
    gov_path = gov_dir / "government_reports_cleaned_2002_2025_fixed.db"

    rng = np.random.default_rng(20260809)
    cities = ["南京市", "杭州市", "苏州市", "成都市", "武汉市", "合肥市"]
    panel_rows: list[dict[str, object]] = []
    mda_rows: list[tuple[str, int, str, int]] = []
    gov_rows: list[tuple[str, int, str]] = []

    for city_index, city in enumerate(cities):
        for year in range(2009, 2023):
            mentions = 1 + (city_index * 3 + year) % 5
            content = "数字经济" * mentions + " 稳增长促就业" * 120
            gov_rows.append((city, year, content))

        for firm_index in range(8):
            firm_id = f"{city_index + 1}{firm_index:05d}"
            firm_effect = (firm_index - 3.5) * 0.002
            for year in range(2010, 2024):
                exposure = 1 + (city_index * 3 + year - 1) % 5
                says = (firm_index + city_index + year + exposure) % 4 != 0
                mda_text = (
                    "公司推进数字经济与智能制造。" if says else "公司坚持稳健经营。"
                )
                mda_chars = 34_000 if (firm_index + year) % 5 == 0 else 8_000
                mda_rows.append((firm_id, year, mda_text, mda_chars))
                panel_rows.append(
                    {
                        "firm_id": firm_id,
                        "year": year,
                        "city_id": city,
                        "province": f"省{city_index % 3}",
                        "industry": "C" if firm_index < 5 else "I",
                        "is_financial": False,
                        "asset_growth": (
                            0.008 * exposure
                            + firm_effect
                            + 0.001 * (year - 2010)
                            + rng.normal(0.0, 0.015)
                        ),
                        "roa": 0.03 + firm_effect + rng.normal(0.0, 0.008),
                        "leverage": 0.35 + 0.01 * city_index + rng.normal(0.0, 0.02),
                        "net_assets_ps": 3.0 + 0.1 * firm_index + rng.normal(0.0, 0.1),
                        "revenue_ps": 2.0 + 0.2 * firm_index + 0.03 * (year - 2010),
                    }
                )

    pd.DataFrame(panel_rows).to_parquet(panel_path, index=False)
    with sqlite3.connect(mda_path) as connection:
        connection.execute(
            "CREATE TABLE mda_reports "
            "(symbol TEXT, year INTEGER, mda_text TEXT, mda_chars INTEGER)"
        )
        connection.executemany(
            "INSERT INTO mda_reports VALUES (?, ?, ?, ?)",
            mda_rows,
        )
    with sqlite3.connect(gov_path) as connection:
        connection.execute(
            "CREATE TABLE city_reports (city_name TEXT, year INTEGER, content TEXT)"
        )
        connection.execute(
            "CREATE TABLE province_reports "
            "(province_name TEXT, year INTEGER, content TEXT)"
        )
        connection.executemany(
            "INSERT INTO city_reports VALUES (?, ?, ?)",
            gov_rows,
        )

    environment = {
        **os.environ,
        "PYTHONPATH": str(PROJECT_ROOT),
        "MPLCONFIGDIR": str(root / "matplotlib"),
        "SHIJIE_MDA_DB": str(mda_path),
        "SHIJIE_GOV_REPORT_DIR": str(gov_dir),
        "SHIJIE_FIRM_PANEL_PARQUET": str(panel_path),
    }
    environment.pop("SHIJIE_CACHE_DIR", None)
    return environment


def _run_linked(
    workdir: Path,
    env: dict[str, str],
    *,
    outcome_layer: str,
    script_path: Path | None = None,
) -> LinkedRun:
    behavior_outcome = "none" if outcome_layer == "discourse" else "asset_growth"
    script = script_path or SCRIPT_FIXTURES / f"linked_{outcome_layer}.yaml"
    params = {
        "concept": "digital_technology",
        "outcome_layer": outcome_layer,
        "behavior_outcome": behavior_outcome,
        "gov_measure": "intensity_per_10k",
        "window": {"pre_years": 3, "post_years": 3},
        "subgroup": {
            "industry_scope": "all",
            "size_tercile": "all",
            "ownership": "all",
        },
    }
    runs_root = workdir / "runs"
    before = set(runs_root.glob("*")) if runs_root.exists() else set()
    completed = subprocess.run(
        [
            str(PYTHON),
            str(RUN_SCRIPT),
            "--params-json",
            json.dumps(params, ensure_ascii=False),
            "--connector",
            "linked",
            "--seed",
            "42",
            "--model",
            "scripted",
            "--script",
            str(script),
        ],
        cwd=workdir,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    created = set(runs_root.glob("*")) - before
    assert len(created) == 1, completed.stdout + completed.stderr
    run_dir = created.pop()
    task_dirs = list((run_dir / "tasks").iterdir())
    assert len(task_dirs) == 1
    claim_dirs = list((task_dirs[0] / "claims").iterdir())
    assert len(claim_dirs) == 1
    return LinkedRun(run_dir, task_dirs[0], claim_dirs[0], completed.stdout)


@pytest.fixture(scope="module")
def linked_runs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, LinkedRun]:
    root = tmp_path_factory.mktemp("linked_track")
    workdir = root / "workdir"
    workdir.mkdir()
    env = _source_environment(root)
    return {
        layer: _run_linked(workdir, env, outcome_layer=layer)
        for layer in ("discourse", "behavior")
    }


def _ledger_entries(run: LinkedRun) -> list[dict[str, object]]:
    return [
        json.loads(line)
        for line in (run.run_dir / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    ]


@pytest.mark.parametrize("layer", ["discourse", "behavior"])
def test_linked_layer_archives_normally(
    linked_runs: dict[str, LinkedRun], layer: str
) -> None:
    run = linked_runs[layer]
    expected = [
        run.run_dir / "run.yaml",
        run.run_dir / "scorecard.yaml",
        run.run_dir / "ledger.jsonl",
        run.run_dir / "data_manifest.json",
        run.claim_dir / "verdict.json",
    ]
    assert all(path.is_file() for path in expected)

    task = yaml.safe_load((run.task_dir / "task_public.yaml").read_text(encoding="utf-8"))
    claim = json.loads((run.claim_dir / "claim.json").read_text(encoding="utf-8"))
    verdict = json.loads((run.claim_dir / "verdict.json").read_text(encoding="utf-8"))
    assert task["params"]["outcome_layer"] == layer
    assert claim["result"]["verdict_value"] == "null"
    assert all(item["type"] != "forced_archive" for item in claim["result"]["caveats"])
    assert verdict["verdict_id"]
    assert verdict["track"] == "real"
    assert verdict["real_track"] is not None
    assert "ledger_chain_ok=true" in run.stdout


@pytest.mark.parametrize("layer", ["discourse", "behavior"])
def test_linked_chain_and_manifest(
    linked_runs: dict[str, LinkedRun], layer: str
) -> None:
    run = linked_runs[layer]
    completed = subprocess.run(
        [
            str(PYTHON),
            str(REPLAY_SCRIPT),
            "--run",
            run.run_dir.name,
            "--verify-chain",
        ],
        cwd=run.run_dir.parents[1],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "chain_ok=true" in completed.stdout

    run_meta = yaml.safe_load((run.run_dir / "run.yaml").read_text(encoding="utf-8"))
    manifest = json.loads(
        (run.run_dir / "data_manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["connector"] == "linked_discourse"
    assert manifest["snapshot_fingerprint"] == run_meta["connector_fingerprint"]
    assert manifest["snapshot_fingerprint"].startswith("sha256:")


@pytest.mark.parametrize("layer", ["discourse", "behavior"])
def test_linked_prompt_exposes_truncation(
    linked_runs: dict[str, LinkedRun], layer: str
) -> None:
    prompt_entries = [
        entry
        for entry in _ledger_entries(linked_runs[layer])
        if entry["actor"] == "actor"
        and entry["event"] == "EXEC"
        and entry["payload"].get("tool") == "model_prompt"
    ]
    assert len(prompt_entries) == 1
    prompt = json.dumps(prompt_entries[0]["payload"]["message"], ensure_ascii=False)
    assert "截断" in prompt
    assert "按提没提到计，不按词频" in prompt
    lowered = prompt.casefold()
    assert all(term not in lowered for term in FORBIDDEN_PROMPT_TERMS)


def _connector_from_environment(
    environment: dict[str, str],
    *,
    cache_dir: Path | None = None,
) -> LinkedDiscourseConnector:
    return LinkedDiscourseConnector(
        panel_path=environment["SHIJIE_FIRM_PANEL_PARQUET"],
        mda_db=environment["SHIJIE_MDA_DB"],
        gov_dir=environment["SHIJIE_GOV_REPORT_DIR"],
        cache_dir=cache_dir,
    )


def test_cache_report_survives_slice_and_legacy_cache_stays_read_only(
    tmp_path: Path,
) -> None:
    environment = _source_environment(tmp_path)
    panel_dir = Path(environment["SHIJIE_FIRM_PANEL_PARQUET"]).parent
    writer = _connector_from_environment(environment, cache_dir=panel_dir)
    full_panel = writer._load_table("firm_year_discourse")
    full_report = writer.coverage_report()
    cache_path = writer._cache_path()
    sidecar_path = writer._sidecar_path(cache_path)

    assert cache_path.is_file()
    assert sidecar_path.is_file()
    assert not list(panel_dir.glob(".*.tmp"))

    cached = _connector_from_environment(environment, cache_dir=panel_dir)
    cached_panel = cached._load_table("firm_year_discourse")
    cached._tables["firm_year_discourse"] = cached_panel.head(3).copy()
    cached_report = cached.coverage_report()
    assert cached_report["link_report"] == full_report["link_report"]

    sidecar_path.unlink()
    cache_hash = hashlib.sha256(cache_path.read_bytes()).hexdigest()
    cache_mtime = cache_path.stat().st_mtime_ns
    reader = _connector_from_environment(environment)
    legacy_panel = reader._load_table("firm_year_discourse")
    reader._tables["firm_year_discourse"] = legacy_panel.head(2).copy()
    report = reader.coverage_report()
    link_report = report["link_report"]

    assert len(legacy_panel) == len(full_panel)
    assert {
        "panel_rows",
        "row_coverage",
        "unmatched_cities",
        "dirty_city_keys",
    } <= set(link_report)
    assert link_report["final_rows"] == len(full_panel)
    assert any("旧缓存没有覆盖报告 sidecar" in item for item in report["caveats"])
    assert not sidecar_path.exists()
    assert cache_path.stat().st_mtime_ns == cache_mtime
    assert hashlib.sha256(cache_path.read_bytes()).hexdigest() == cache_hash


def test_run_python_receives_visible_linked_panel(tmp_path: Path) -> None:
    environment = _source_environment(tmp_path)
    workdir = tmp_path / "workdir"
    workdir.mkdir()
    script = yaml.safe_load(
        (SCRIPT_FIXTURES / "linked_discourse.yaml").read_text(encoding="utf-8")
    )
    script["main"].insert(
        1,
        {
            "name": "run_python",
            "arguments": {
                "code": (
                    "import json\n"
                    "import pandas as pd\n"
                    "d = pd.read_parquet(inputs['panel.parquet'])\n"
                    "print(json.dumps({'shape': list(d.shape), "
                    "'columns': sorted(d.columns)}, ensure_ascii=False))\n"
                ),
                "inputs": {},
            },
        },
    )
    script_path = tmp_path / "run_python.yaml"
    script_path.write_text(
        yaml.safe_dump(script, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )

    run = _run_linked(
        workdir,
        environment,
        outcome_layer="discourse",
        script_path=script_path,
    )
    execution = next(
        entry["payload"]["result"]
        for entry in _ledger_entries(run)
        if entry["event"] == "EXEC"
        and entry["payload"].get("tool") == "run_python"
        and entry["payload"].get("status") == "completed"
    )
    output = json.loads(str(execution["stdout"]).strip())
    full_connector = _connector_from_environment(environment)
    full_panel = full_connector._load_table("firm_year_discourse")

    assert execution["exit_code"] == 0
    assert 0 < output["shape"][0] <= len(full_panel)
    assert set(output["columns"]) <= set(full_panel.columns)


def test_five_scripted_linked_runs_share_atomic_cache(tmp_path: Path) -> None:
    environment = _source_environment(tmp_path)
    cache_dir = tmp_path / "shared_cache"
    environment["SHIJIE_CACHE_DIR"] = str(cache_dir)
    workdirs = [tmp_path / f"worker_{index}" for index in range(5)]
    for workdir in workdirs:
        workdir.mkdir()

    def run_one(workdir: Path) -> LinkedRun:
        return _run_linked(workdir, environment, outcome_layer="discourse")

    with ThreadPoolExecutor(max_workers=5) as executor:
        runs = list(executor.map(run_one, workdirs))

    assert len(runs) == 5
    assert all((run.run_dir / "scorecard.yaml").is_file() for run in runs)
    cache_files = list(cache_dir.glob("linked_discourse_*.parquet"))
    sidecars = list(cache_dir.glob("linked_discourse_*.parquet.linkreport.json"))
    assert len(cache_files) == 1
    assert len(sidecars) == 1
    pd.read_parquet(cache_files[0])
    json.loads(sidecars[0].read_text(encoding="utf-8"))
    assert not list(cache_dir.glob(".*.tmp"))

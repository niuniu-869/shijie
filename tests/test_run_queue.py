from __future__ import annotations

import json
import math
import sys
from datetime import UTC, datetime
from pathlib import Path


PROJECT_ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
import run_queue  # noqa: E402
import run_task  # noqa: E402

from shijie.core.schemas import DataScope, TaskBudget, TaskPublic  # noqa: E402


def _task(family_id: str) -> TaskPublic:
    return TaskPublic(
        task_id="t_0123456789abcdef",
        family_id=family_id,
        issued_at=datetime.now(UTC),
        question="测试问题",
        params={
            "x": "x_column",
            "y": "y_column",
            "sample_domain": "all",
            "design_template": "continuous_exposure",
        },
        data_scope=DataScope(tables=["panel"], year_range=(2010, 2022)),
        budget=TaskBudget(max_steps=60, max_revisions=3),
    )


def _write_ledger(
    run_dir: Path,
    *,
    verdict_value: str,
    caveats: int,
    prereg_ok: bool,
) -> None:
    run_dir.mkdir(parents=True)
    events = [
        {
            "event": "VERDICT",
            "payload": {"verdict": {"real_track": {"prereg_ok": prereg_ok}}},
        },
        {
            "event": "ARCHIVE",
            "payload": {
                "claim": {
                    "result": {
                        "verdict_value": verdict_value,
                        "caveats": [{} for _ in range(caveats)],
                    }
                }
            },
        },
    ]
    (run_dir / "ledger.jsonl").write_text(
        "".join(json.dumps(event) + "\n" for event in events),
        encoding="utf-8",
    )


def _write_multiplicity_ledger(
    run_dir: Path,
    *,
    x: str,
    y: str,
    p_value: float | None,
) -> None:
    _write_ledger(
        run_dir,
        verdict_value="null",
        caveats=0,
        prereg_ok=True,
    )
    ledger_path = run_dir / "ledger.jsonl"
    events = [
        {
            "event": "REGISTER",
            "payload": {
                "claim": {
                    "prereg": {
                        "x_concept": x,
                        "y_concept": y,
                    }
                }
            },
        },
        {
            "event": "FINALIZE",
            "payload": {
                "status": "submitted",
                "multiplicity": {
                    "family": (
                        []
                        if p_value is None
                        else [{"x": x, "y": y, "p": p_value}]
                    )
                },
            },
        },
        *[
            json.loads(line)
            for line in ledger_path.read_text(encoding="utf-8").splitlines()
        ],
    ]
    ledger_path.write_text(
        "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events),
        encoding="utf-8",
    )


def test_auto_enum_task_uses_full_data_slice_for_data_api() -> None:
    task = _task("auto_enum_v1")
    assert run_task._data_api_max_rows(task, 39_578) == 39_578
    assert run_task._data_api_max_rows(task, 9_000) == 10_000


def test_auto_enum_outcome_and_problem_are_family_specific() -> None:
    task = _task("auto_enum_v1")
    assert run_task._task_outcome(task) == "y_column"
    problem = run_task._problem(task.family_id)
    assert problem.problem_id == "p_auto_enum_discovery"
    assert problem.task_families == ["auto_enum_v1"]


def test_batch_summary_reads_ledgers_and_separates_error_from_abstention(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(run_queue, "PROJECT_ROOT", tmp_path)
    _write_ledger(
        tmp_path / "runs" / "run_sig",
        verdict_value="sig_pos",
        caveats=2,
        prereg_ok=True,
    )
    _write_ledger(
        tmp_path / "runs" / "run_abstain",
        verdict_value="cannot_identify",
        caveats=4,
        prereg_ok=False,
    )
    records = [
        {
            "task_key": "t_sig",
            "queue_line": 1,
            "status": "success",
            "run_id": "run_sig",
            "run_dir": "runs/run_sig",
        },
        {
            "task_key": "t_abstain",
            "queue_line": 2,
            "status": "success",
            "run_id": "run_abstain",
            "run_dir": "runs/run_abstain",
        },
        {
            "task_key": "t_error",
            "queue_line": 3,
            "status": "error",
            "error": "参数无效",
        },
    ]

    summary, archived, _ = run_queue.summarize_batch(records)

    assert summary["run_count"] == 3
    assert summary["archived_count"] == 2
    assert summary["failure_count"] == 1
    assert summary["five_value_distribution"] == {
        "sig_pos": 1,
        "sig_neg": 0,
        "null": 0,
        "conditional": 0,
        "cannot_identify": 1,
    }
    assert summary["abstention_count"] == 1
    assert summary["abstention_rate"] == 0.5
    assert summary["mean_caveats"] == 3.0
    assert summary["prereg_ok_count"] == 1
    assert summary["cost"] == "未采集"
    assert len(archived) == 2


def test_resume_only_skips_success_with_archive(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(run_queue, "PROJECT_ROOT", tmp_path)
    _write_ledger(
        tmp_path / "runs" / "run_complete",
        verdict_value="null",
        caveats=0,
        prereg_ok=True,
    )
    records = [
        {
            "task_key": "t_complete",
            "status": "success",
            "run_dir": "runs/run_complete",
        },
        {
            "task_key": "t_missing_archive",
            "status": "success",
            "run_dir": "runs/run_missing",
        },
        {"task_key": "t_error", "status": "error"},
    ]
    assert run_queue._successful_task_keys(records) == {"t_complete"}


def test_batch_multiplicity_reproduces_real_smoke_batch(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(run_queue, "PROJECT_ROOT", tmp_path)
    x = "gov_digital_technology_count"
    smoke_results = [
        ("roa", 0.8216),
        ("leverage", 0.6469),
        ("revenue_ps", 0.3058),
        ("asset_growth", 0.7130),
        ("net_assets_ps", 0.02796),
        ("mda_digital_technology_says", 0.00604438454407874),
        ("roe", 0.04587),
        ("mda_green_transition_says", 0.4981),
        ("mda_rnd_innovation_says", 0.1262),
    ]
    synthetic_runs = [
        (f"t_{index}", y, p_value, "all")
        for index, (y, p_value) in enumerate(smoke_results, 1)
    ]
    synthetic_runs.extend(
        [
            ("t_non_financial", "non_financial_outcome", 0.5, "non_financial"),
            ("t_missing_main_p", "missing_outcome", None, "all"),
        ]
    )

    queue_path = tmp_path / "queue" / "synthetic-batch.jsonl"
    batch_path = tmp_path / "docs" / "rounds" / "synthetic-batch" / "batch.jsonl"
    queue_path.parent.mkdir(parents=True)
    batch_path.parent.mkdir(parents=True)
    queue_rows = []
    batch_rows = []
    for queue_line, (task_key, y, p_value, sample_domain) in enumerate(
        synthetic_runs,
        1,
    ):
        run_id = f"run_{task_key}"
        _write_multiplicity_ledger(
            tmp_path / "runs" / run_id,
            x=x,
            y=y,
            p_value=p_value,
        )
        queue_rows.append(
            {
                "task_key": task_key,
                "generator_params": {
                    "x": x,
                    "y": y,
                    "sample_domain": sample_domain,
                },
            }
        )
        batch_rows.append(
            {
                "task_key": task_key,
                "queue_line": queue_line,
                "status": "success",
                "run_id": run_id,
                "run_dir": f"runs/{run_id}",
            }
        )
    queue_path.write_text(
        "".join(json.dumps(row) + "\n" for row in queue_rows),
        encoding="utf-8",
    )
    batch_path.write_text(
        "".join(json.dumps(row) + "\n" for row in batch_rows),
        encoding="utf-8",
    )

    records = run_queue._load_results(batch_path)
    task_keys = {item.task_key for item in run_queue._read_queue(queue_path)}
    report_dir = tmp_path / "report"
    report_dir.mkdir()

    summary = run_queue._write_reports(
        out_dir=report_dir,
        queue_path=queue_path,
        records=records,
        task_keys=task_keys,
    )

    snapshot = json.loads(
        (report_dir / "batch.json").read_text(encoding="utf-8")
    )
    rows = snapshot["multiplicity_results"]
    target = next(
        row for row in rows if row["y"] == "mda_digital_technology_says"
    )
    assert target["group_x"] == "gov_digital_technology_count"
    assert target["family_size"] == 9
    assert math.isclose(target["p_raw"], 0.00604438454407874)
    assert math.isclose(target["p_adjusted"], 0.05439946089670866)
    assert summary["batch_multiplicity"]["raw_significant_count"] == 3
    assert summary["batch_multiplicity"]["surviving_count"] == 0
    assert summary["batch_multiplicity"]["family_sizes"] == [
        {
            "x": "gov_digital_technology_count",
            "sample_domain": "all",
            "run_count": 9,
        },
        {
            "x": "gov_digital_technology_count",
            "sample_domain": "non_financial",
            "run_count": 1,
        },
    ]
    missing = next(row for row in rows if row["task_key"] == "t_missing_main_p")
    assert missing["p_raw"] is None
    assert missing["p_adjusted"] is None
    assert summary["batch_multiplicity"]["missing_main_p_count"] == 1
    readme = (report_dir / "README.md").read_text(encoding="utf-8")
    assert "| gov_digital_technology_count | all | 9 |" in readme
    assert "| 0.006044 | 0.0544 | 否 |" in readme
    assert "| 校正前 p<0.05 条数 | 3 |" in readme
    assert "| 校正后存活条数 | 0 |" in readme
    assert "| 无主假说 p | 1 |" in readme
    assert "t_missing_main_p" in readme
    assert "本批有 3 条在单 run 口径下显著" in readme


def test_batch_multiplicity_reports_missing_p_and_x_mismatch(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(run_queue, "PROJECT_ROOT", tmp_path)
    run_dir = tmp_path / "runs" / "run_missing_p"
    _write_ledger(
        run_dir,
        verdict_value="cannot_identify",
        caveats=1,
        prereg_ok=False,
    )
    ledger_path = run_dir / "ledger.jsonl"
    events = [
        {
            "event": "REGISTER",
            "payload": {
                "claim": {
                    "prereg": {
                        "x_concept": "ledger_x",
                        "y_concept": "outcome_y",
                    }
                }
            },
        },
        *[
            json.loads(line)
            for line in ledger_path.read_text(encoding="utf-8").splitlines()
        ],
    ]
    ledger_path.write_text(
        "".join(json.dumps(event) + "\n" for event in events),
        encoding="utf-8",
    )
    queue_path = tmp_path / "queue.jsonl"
    queue_path.write_text(
        json.dumps(
            {
                "task_key": "t_missing",
                "generator_params": {
                    "x": "queue_x",
                    "y": "outcome_y",
                    "sample_domain": "all",
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    records = [
        {
            "task_key": "t_missing",
            "queue_line": 1,
            "status": "success",
            "run_id": "run_missing_p",
            "run_dir": "runs/run_missing_p",
        }
    ]

    report_dir = tmp_path / "report"
    report_dir.mkdir()
    summary = run_queue._write_reports(
        out_dir=report_dir,
        queue_path=queue_path,
        records=records,
        task_keys={"t_missing"},
    )

    multiplicity = summary["batch_multiplicity"]
    assert multiplicity["missing_main_p_count"] == 1
    assert multiplicity["x_mismatch_count"] == 1
    readme = (report_dir / "README.md").read_text(encoding="utf-8")
    assert "| 无主假说 p | 1 |" in readme
    assert "不一致：队列=queue_x；账本=ledger_x" in readme


def test_batch_multiplicity_keeps_error_separate_from_abstention(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(run_queue, "PROJECT_ROOT", tmp_path)
    _write_ledger(
        tmp_path / "runs" / "run_abstain",
        verdict_value="cannot_identify",
        caveats=1,
        prereg_ok=False,
    )
    queue_path = tmp_path / "queue.jsonl"
    queue_path.write_text(
        "\n".join(
            json.dumps(
                {
                    "task_key": task_key,
                    "generator_params": {
                        "x": "x_column",
                        "y": y,
                        "sample_domain": "all",
                    },
                }
            )
            for task_key, y in (("t_abstain", "y_a"), ("t_error", "y_b"))
        )
        + "\n",
        encoding="utf-8",
    )
    records = [
        {
            "task_key": "t_abstain",
            "queue_line": 1,
            "status": "success",
            "run_id": "run_abstain",
            "run_dir": "runs/run_abstain",
        },
        {
            "task_key": "t_error",
            "queue_line": 2,
            "status": "error",
            "error": "参数无效",
        },
    ]

    summary = run_queue._write_reports(
        out_dir=tmp_path,
        queue_path=queue_path,
        records=records,
        task_keys={"t_abstain", "t_error"},
    )

    assert summary["failure_count"] == 1
    assert summary["abstention_count"] == 1
    assert summary["batch_multiplicity"]["missing_main_p_count"] == 2

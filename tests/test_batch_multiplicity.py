from __future__ import annotations

import json
import math
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
import run_queue  # noqa: E402


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _write_ledger(
    run_dir: Path,
    *,
    x: str,
    y: str,
    p_value: float | None,
) -> None:
    events: list[dict[str, object]] = [
        {
            "event": "REGISTER",
            "payload": {
                "claim": {"prereg": {"x_concept": x, "y_concept": y}}
            },
        },
        {"event": "FINALIZE", "payload": {"status": "submitted"}},
        {
            "event": "VERDICT",
            "payload": {"verdict": {"real_track": {"prereg_ok": True}}},
        },
        {
            "event": "ARCHIVE",
            "payload": {
                "claim": {"result": {"verdict_value": "null", "caveats": []}}
            },
        },
    ]
    if p_value is not None:
        finalize_payload = events[1]["payload"]
        assert isinstance(finalize_payload, dict)
        finalize_payload["multiplicity"] = {
            "family": [{"x": x, "y": y, "p": p_value}]
        }
    _write_jsonl(run_dir / "ledger.jsonl", events)


def _write_batch(
    tmp_path: Path,
    cases: list[tuple[str, str, str, float | None]],
) -> tuple[Path, list[dict[str, object]], set[str]]:
    queue_path = tmp_path / "queue" / "batch.jsonl"
    queue_rows: list[dict[str, object]] = []
    records: list[dict[str, object]] = []
    for queue_line, (x, y, sample_domain, p_value) in enumerate(cases, 1):
        task_key = f"t_{queue_line}"
        run_id = f"run_{queue_line}"
        _write_ledger(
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
        records.append(
            {
                "task_key": task_key,
                "queue_line": queue_line,
                "status": "success",
                "run_id": run_id,
                "run_dir": f"runs/{run_id}",
            }
        )
    _write_jsonl(queue_path, queue_rows)
    return queue_path, records, {str(row["task_key"]) for row in queue_rows}


def _generate_report(
    tmp_path: Path,
    monkeypatch,
    cases: list[tuple[str, str, str, float | None]],
) -> tuple[dict[str, object], dict[str, object], str]:
    monkeypatch.setattr(run_queue, "PROJECT_ROOT", tmp_path)
    queue_path, records, task_keys = _write_batch(tmp_path, cases)
    report_dir = tmp_path / "report"
    report_dir.mkdir()
    summary = run_queue._write_reports(
        out_dir=report_dir,
        queue_path=queue_path,
        records=records,
        task_keys=task_keys,
    )
    snapshot = json.loads((report_dir / "batch.json").read_text(encoding="utf-8"))
    readme = (report_dir / "README.md").read_text(encoding="utf-8")
    return summary, snapshot, readme


def test_batch_report_presents_three_scopes_and_conservative_result(
    tmp_path: Path,
    monkeypatch,
) -> None:
    x = "gov_digital_technology_count"
    cases = [
        (x, "roa", "all", 0.8216),
        (x, "leverage", "all", 0.6469),
        (x, "revenue_ps", "all", 0.3058),
        (x, "asset_growth", "all", 0.7130),
        (x, "net_assets_ps", "all", 0.02796),
        (x, "mda_digital_technology_says", "all", 0.00604438454407874),
        (x, "roe", "all", 0.04587),
        (x, "mda_green_transition_says", "all", 0.4981),
        (x, "mda_rnd_innovation_says", "all", 0.1262),
        (x, "asset_growth", "non_financial", 0.5),
    ]

    summary, snapshot, readme = _generate_report(tmp_path, monkeypatch, cases)

    multiplicity = summary["batch_multiplicity"]
    assert isinstance(multiplicity, dict)
    scopes = multiplicity["scopes"]
    assert isinstance(scopes, dict)
    full_batch = scopes["full_batch"]
    by_x = scopes["by_x_sample_domain"]
    by_y = scopes["by_y_sample_domain"]
    assert (full_batch["raw_significant_count"], full_batch["surviving_count"]) == (
        3,
        0,
    )
    assert (by_x["raw_significant_count"], by_x["surviving_count"]) == (3, 0)
    assert (by_y["raw_significant_count"], by_y["surviving_count"]) == (3, 3)
    assert full_batch["conservative"] is True
    assert multiplicity["conclusion_basis"] == "full_batch"

    rows = snapshot["multiplicity_results"]
    target = next(
        row for row in rows if row["y"] == "mda_digital_technology_says"
    )
    assert target["family_size_by_x"] == 9
    assert math.isclose(target["p_adjusted_by_x"], 0.05439946089670866)
    assert math.isclose(target["p_adjusted_by_y"], target["p_raw"])
    assert target["survives_by_x_alpha_0_05"] is False
    assert target["survives_by_y_alpha_0_05"] is True
    assert target["survives_full_batch_alpha_0_05"] is False

    assert full_batch["surviving_count"] <= by_x["surviving_count"]
    assert full_batch["surviving_count"] <= by_y["surviving_count"]
    assert "| 全批次族 | **保守口径** | 3 | 0 | 0 |" in readme
    assert "| 按 (x, 样本域) 分组 | 方向诊断 | 3 | 0 | 0 |" in readme
    assert "| 按 (y, 样本域) 分组 | 方向诊断 | 3 | 3 | 0 |" in readme
    assert "结论以最保守口径为准；分组口径只用于看多重性来自哪个方向" in readme


def test_missing_main_p_is_explicit_in_all_scopes(
    tmp_path: Path,
    monkeypatch,
) -> None:
    cases = [
        ("gov_digital_technology_count", f"outcome_{index}", "all", None)
        for index in range(10)
    ]

    summary, snapshot, readme = _generate_report(tmp_path, monkeypatch, cases)

    multiplicity = summary["batch_multiplicity"]
    assert isinstance(multiplicity, dict)
    scopes = multiplicity["scopes"]
    assert isinstance(scopes, dict)
    for scope in scopes.values():
        assert scope["raw_significant_count"] == 0
        assert scope["surviving_count"] == 0
        assert scope["missing_main_p_count"] == 10

    rows = snapshot["multiplicity_results"]
    assert len(rows) == 10
    for row in rows:
        assert row["p_raw"] is None
        assert row["p_adjusted_by_x"] is None
        assert row["p_adjusted_by_y"] is None
        assert row["p_adjusted_full_batch"] is None
        assert row["survives_by_x_alpha_0_05"] is None
        assert row["survives_by_y_alpha_0_05"] is None
        assert row["survives_full_batch_alpha_0_05"] is None
    assert readme.count("| 方向诊断 | 0 | 0 | 10 |") == 2
    assert "| 全批次族 | **保守口径** | 0 | 0 | 10 |" in readme
    assert readme.count("无主假说 p") >= 10

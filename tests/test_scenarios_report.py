from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any


ROOT = Path(__file__).parents[1]
PYTHON = ROOT / ".venv" / "bin" / "python"
REPORT = ROOT / "engine" / "scripts" / "gate_c_report.py"
ARMS = (
    "shijie",
    "baseline_kw_fe",
    "baseline_oneshot_llm",
    "baseline_pipeline",
)


def _row(
    scenario_id: str,
    arm: str,
    index: int,
    *,
    positive: bool,
    strong_result: bool,
) -> dict[str, Any]:
    target = 0.4 if positive else 0.0
    if strong_result:
        estimate = 0.42 if positive else 0.01
        verdict = "sig_pos" if positive else "null"
    else:
        estimate = -0.10 if positive else 0.25
        verdict = "null" if positive else "sig_pos"
    return {
        "scenario_id": scenario_id,
        "task_id": f"t_{scenario_id}_{arm}_{index}",
        "arm": arm,
        "target_beta": target,
        "estimated_beta": estimate,
        "verdict_value": verdict,
    }


def _write_rows(root: Path, *, primary_wins: bool) -> None:
    for arm in ARMS:
        run_dir = root / arm
        run_dir.mkdir(parents=True)
        rows = []
        for scenario_id, positive in (("s_alpha", True), ("s_beta", False)):
            for index in range(3):
                rows.append(
                    _row(
                        scenario_id,
                        arm,
                        index,
                        positive=positive,
                        strong_result=(arm == "shijie") == primary_wins,
                    )
                )
        (run_dir / "gate_c_rows.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in rows),
            encoding="utf-8",
        )


def _replace_arm_with_errors(root: Path, arm: str) -> None:
    rows = []
    for scenario_id, positive in (("s_alpha", True), ("s_beta", False)):
        for index in range(3):
            rows.append(
                {
                    "status": "error",
                    "error": True,
                    "scenario_id": scenario_id,
                    "task_id": f"t_{scenario_id}_{arm}_{index}",
                    "arm": arm,
                    "target_beta": 0.4 if positive else 0.0,
                    "estimated_beta": None,
                    "verdict_value": None,
                    "hit": False,
                    "false_positive": False if not positive else None,
                    "abstained": False,
                    "direction_correct": None,
                    "absolute_bias": None,
                    "exception_type": "ValueError",
                    "exception_message": "panel 缺少规格所需字段: ['missing']",
                }
            )
    (root / arm / "gate_c_rows.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows),
        encoding="utf-8",
    )


def _run_report(root: Path) -> str:
    env = dict(os.environ)
    env.pop("DEEPSEEK_API_KEY", None)
    result = subprocess.run(
        [str(PYTHON), str(REPORT), "--runs-root", str(root)],
        cwd=ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_report_has_all_sections_and_all_win_warning(tmp_path: Path) -> None:
    _write_rows(tmp_path, primary_wins=True)

    output = _run_report(tmp_path)

    assert "## 1. 跨设定平均" in output
    assert "## 2. shijie 不如 baseline 的场景" in output
    assert "## 3. 样本量与统计不确定性" in output
    assert "一个都没有" in output
    assert "这很可疑" in output
    assert "| s_alpha | shijie | 3 |" in output
    assert re.search(r"\b(track|truth|dgp|oracle)\b", output, re.I) is None


def test_report_lists_weaker_scenarios(tmp_path: Path) -> None:
    _write_rows(tmp_path, primary_wins=False)

    output = _run_report(tmp_path)

    assert "一个都没有" not in output
    assert "s_alpha 对 baseline_kw_fe" in output
    assert "s_beta 对 baseline_pipeline" in output


def test_report_warns_when_an_arm_has_no_successes(tmp_path: Path) -> None:
    _write_rows(tmp_path, primary_wins=True)
    _replace_arm_with_errors(tmp_path, "baseline_oneshot_llm")

    output = _run_report(tmp_path)

    warning = "baseline_oneshot_llm 本次没有任何成功运行，四臂对照实际只有 3 臂"
    assert warning in output
    assert output.index(warning) < output.index("## 场景 × 四臂")
    assert "| n_attempted | n_ok | 失败率 |" in output
    assert "| s_alpha | baseline_oneshot_llm | 3 | 0 | 100.0% |" in output
    assert (
        "baseline_oneshot_llm 在 s_alpha 上 3 次全部失败，"
        "该格不参与跨设定平均"
    ) in output
    assert "ValueError: panel 缺少规格所需字段" in output

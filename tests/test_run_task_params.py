from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parents[1]
PYTHON = PROJECT_ROOT / ".venv" / "bin" / "python"
RUN_SCRIPT = PROJECT_ROOT / "scripts" / "run_task.py"

# scripts/ 不是包，测试内联到 sys.path 后直接 import run_task 的 dry-run 逻辑。
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
import run_task  # noqa: E402


def _valid_params(**overrides: object) -> dict[str, object]:
    """旗舰参数为基底，逐维覆盖以覆盖边界取值。"""
    base = {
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
    base.update(overrides)
    return base


# 覆盖每一维的边界与代表取值（family schema：concept 6 值、policy_batch 4 值、
# window pre 2..5 / post 1..4、subgroup 三维、outcome_layer 3 值）。
DRY_RUN_COMBOS: list[dict[str, object]] = [
    _valid_params(),  # 旗舰基线
    _valid_params(concept="new_quality_productivity", outcome_layer="discourse"),
    _valid_params(concept="green_transition",
                  subgroup={"industry_scope": "manufacturing",
                            "size_tercile": "all", "ownership": "all"}),
    _valid_params(concept="carbon_neutral", outcome_layer="adoption",
                  subgroup={"industry_scope": "all",
                            "size_tercile": "all", "ownership": "soe"}),
    _valid_params(concept="zhuanjingtexin", outcome_layer="adoption",
                  subgroup={"industry_scope": "all",
                            "size_tercile": "small", "ownership": "all"}),
    _valid_params(concept="digital_economy", policy_batch="batch_2019",
                  window={"pre_years": 2, "post_years": 1}),  # 窗口下界
    _valid_params(policy_batch="all_batches",
                  window={"pre_years": 5, "post_years": 4}),  # 窗口上界
    _valid_params(subgroup={"industry_scope": "services",
                            "size_tercile": "large", "ownership": "private"}),
]


def _dry_run_args(params: dict[str, object]) -> argparse.Namespace:
    seed = int(run_task._load_yaml(
        run_task.PROJECT_ROOT / "configs" / "run_default.yaml")["seed"])
    return argparse.Namespace(
        params_json=json.dumps(params, ensure_ascii=False),
        dry_run=True,
        seed=seed,
        model=None,
        script=None,
        task_type=None,
        flagship=False,
    )


@pytest.mark.parametrize("params", DRY_RUN_COMBOS)
def test_dry_run_generates_task_with_faithful_echo(
    params: dict[str, object],
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = run_task._dry_run(_dry_run_args(params))
    captured = capsys.readouterr()
    assert exit_code == 0, captured.err
    lines = dict(
        line.split("=", 1)
        for line in captured.out.splitlines()
        if "=" in line
    )
    # 逐字段回显与输入严格一致。
    subgroup = params["subgroup"]
    window = params["window"]
    assert lines["concept"] == params["concept"]
    assert lines["policy_batch"] == params["policy_batch"]
    assert lines["window.pre_years"] == str(window["pre_years"])
    assert lines["window.post_years"] == str(window["post_years"])
    assert lines["subgroup.industry_scope"] == subgroup["industry_scope"]
    assert lines["subgroup.size_tercile"] == subgroup["size_tercile"]
    assert lines["subgroup.ownership"] == subgroup["ownership"]
    assert lines["outcome_layer"] == params["outcome_layer"]
    assert lines["dry_run"] == "true"
    assert lines["task_id"].startswith("t_")
    # params_echo 与输入 JSON 语义一致（键排序无关）。
    echoed = json.loads(lines["params_echo"])
    assert echoed == params
    # 真实生成了数据切片（非空）。
    assert int(lines["data_slice_rows"]) > 0


def test_dry_run_rejects_unknown_concept() -> None:
    args = _dry_run_args(_valid_params(concept="不存在"))
    assert run_task._dry_run(args) == 1


def test_dry_run_rejects_out_of_range_window() -> None:
    # pre_years 上界是 5，6 越界必须报错非零退出。
    args = _dry_run_args(_valid_params(window={"pre_years": 6, "post_years": 3}))
    assert run_task._dry_run(args) == 1


def test_dry_run_rejects_missing_fields() -> None:
    args = argparse.Namespace(
        params_json='{"concept":"ai"}',
        dry_run=True,
        seed=42,
        model=None,
        script=None,
        task_type=None,
        flagship=False,
    )
    assert run_task._dry_run(args) == 1


def test_dry_run_rejects_malformed_json() -> None:
    args = argparse.Namespace(
        params_json="{not json",
        dry_run=True,
        seed=42,
        model=None,
        script=None,
        task_type=None,
        flagship=False,
    )
    assert run_task._dry_run(args) == 1


def test_cli_dry_run_exit_zero(tmp_path: Path) -> None:
    params = _valid_params(concept="green_transition",
                           subgroup={"industry_scope": "manufacturing",
                                     "size_tercile": "all", "ownership": "all"})
    result = subprocess.run(
        [str(PYTHON), str(RUN_SCRIPT),
         "--params-json", json.dumps(params, ensure_ascii=False), "--dry-run"],
        cwd=tmp_path, check=False, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "dry_run=true" in result.stdout
    assert "concept=green_transition" in result.stdout
    # dry-run 不落 runs/ 目录。
    assert not (tmp_path / "runs").exists()


def test_cli_dry_run_unknown_concept_nonzero(tmp_path: Path) -> None:
    result = subprocess.run(
        [str(PYTHON), str(RUN_SCRIPT),
         "--params-json", '{"concept":"不存在"}', "--dry-run"],
        cwd=tmp_path, check=False, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode != 0
    assert result.stderr.strip()  # 有可读错误信息

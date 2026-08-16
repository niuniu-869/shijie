from __future__ import annotations

import json
import resource

import numpy as np
import pandas as pd

from shijie.actor.loop import _ActorRuntime, _tool_result_message
from shijie.sandbox.executor import (
    _DEFAULT_MEMORY_LIMIT_BYTES,
    _MEMORY_LIMIT_ENV,
    _MEMORY_MARKER,
    ExecResult,
    SubprocessExecutor,
    _apply_memory_limit,
)
from tests.test_actor_loop import _environment, _task


def test_memory_limit_defaults_and_environment_override(monkeypatch) -> None:
    calls: list[tuple[int, tuple[int, int]]] = []
    monkeypatch.setattr(
        resource,
        "setrlimit",
        lambda kind, limits: calls.append((kind, limits)),
    )
    monkeypatch.delenv(_MEMORY_LIMIT_ENV, raising=False)

    assert _apply_memory_limit() == _DEFAULT_MEMORY_LIMIT_BYTES
    assert calls[-1] == (
        resource.RLIMIT_AS,
        (_DEFAULT_MEMORY_LIMIT_BYTES, _DEFAULT_MEMORY_LIMIT_BYTES),
    )

    overridden = 3 * 1024**3
    monkeypatch.setenv(_MEMORY_LIMIT_ENV, str(overridden))
    assert _apply_memory_limit() == overridden
    assert calls[-1] == (resource.RLIMIT_AS, (overridden, overridden))


def test_real_scale_analysis_runs_under_default_memory_limit() -> None:
    code = """
import json
import numpy as np
import pandas as pd
import resource

rows = 39_578
rng = np.random.default_rng(20260812)
frame = pd.DataFrame(
    rng.normal(size=(rows, 36)),
    columns=[f"x{index}" for index in range(36)],
)
frame["group"] = np.arange(rows) % 25
grouped = frame.groupby("group", as_index=False)[["x0", "x1", "x2"]].mean()
merged = frame[["group", "x0", "x1", "x2"]].merge(
    grouped,
    on="group",
    suffixes=("", "_mean"),
    validate="many_to_one",
)
described = merged[["x0", "x1", "x2"]].describe()
design = np.column_stack(
    [np.ones(rows), frame[["x1", "x2", "x3"]].to_numpy()]
)
outcome = (
    0.5
    + 0.2 * frame["x1"].to_numpy()
    - 0.1 * frame["x2"].to_numpy()
    + 0.01 * frame["x0"].to_numpy()
)
beta = np.linalg.lstsq(design, outcome, rcond=None)[0]
print(json.dumps({
    "memory_limit": list(resource.getrlimit(resource.RLIMIT_AS)),
    "frame_shape": list(frame.shape),
    "grouped_shape": list(grouped.shape),
    "merged_shape": list(merged.shape),
    "described_shape": list(described.shape),
    "beta": beta.round(3).tolist(),
}))
"""
    result = SubprocessExecutor(drop_privileges=False).run(
        code,
        inputs={},
        timeout_s=20,
    )
    try:
        assert result.exit_code == 0, result.stderr
        output = json.loads(result.stdout)
        assert output == {
            "memory_limit": [
                _DEFAULT_MEMORY_LIMIT_BYTES,
                _DEFAULT_MEMORY_LIMIT_BYTES,
            ],
            "frame_shape": [39_578, 37],
            "grouped_shape": [25, 4],
            "merged_shape": [39_578, 7],
            "described_shape": [8, 3],
            "beta": [0.5, 0.2, -0.1, 0.0],
        }
    finally:
        result.cleanup()


def test_research_import_stack_fits_under_default_memory_limit(tmp_path) -> None:
    """判据要落在真实工序上：读 parquet + statsmodels，不是纯 numpy 造数。

    上一版判据只 import numpy/pandas 就宣布「真实规模跑得动」，于是 2 GiB 的
    RLIMIT_AS 通过了测试却让线上运行连 import 都过不去——研究工序真正要的是
    parquet 输入和 statsmodels，这两样各自还要再吃上百 MB 地址空间。
    """

    panel = tmp_path / "panel.parquet"
    pd.DataFrame(
        {
            "firm_id": np.arange(39_572) % 4_223,
            "year": 2010 + np.arange(39_572) % 14,
            "city": np.arange(39_572) % 274,
            "x": np.random.default_rng(20260814).normal(size=39_572),
            "y": np.random.default_rng(20260815).normal(size=39_572),
        }
    ).to_parquet(panel, index=False)

    code = """
import json
import numpy as np
import pandas as pd
import statsmodels.api as sm

frame = pd.read_parquet('panel.parquet')
dummies = pd.get_dummies(frame['city'], prefix='c', drop_first=True, dtype=float)
design = sm.add_constant(pd.concat([frame[['x']], dummies], axis=1))
fitted = sm.OLS(frame['y'], design).fit()
print(json.dumps({'rows': int(frame.shape[0]), 'params': int(fitted.params.shape[0])}))
"""
    result = SubprocessExecutor(drop_privileges=False).run(
        code,
        inputs={"panel.parquet": panel},
        timeout_s=120,
    )
    try:
        assert result.exit_code == 0, result.stderr
        assert json.loads(result.stdout) == {"rows": 39_572, "params": 275}
    finally:
        result.cleanup()


def test_memory_limit_marker_reaches_run_python_tool_result(tmp_path) -> None:
    task = _task(max_steps=1)
    runtime = _ActorRuntime(
        _environment(tmp_path, task),
        task,
        feedback_on=False,
        skills=[],
        skill_warnings=[],
    )
    runtime.executor = SubprocessExecutor(drop_privileges=False)

    outcome = runtime._run_python(
        {"code": "bytearray(5 * 1024**3)\n", "inputs": {}}
    )

    tool_result = outcome.content["result"]
    agent_message = _tool_result_message("run_python", "call_memory", outcome.content)
    assert tool_result["exit_code"] != 0
    assert _MEMORY_MARKER in tool_result["stderr"]
    assert tool_result["stderr"].endswith("byte address-space limit\n")
    assert _MEMORY_MARKER in agent_message["content"]
    assert ExecResult(
        stdout=tool_result["stdout"],
        stderr=tool_result["stderr"],
        artifacts={},
        exit_code=tool_result["exit_code"],
    ).memory_limited is True


def test_timeout_kills() -> None:
    result = SubprocessExecutor().run(
        "import time\ntime.sleep(5)\n",
        inputs={},
        timeout_s=0.1,
    )

    assert result.exit_code != 0
    assert result.timed_out is True
    assert "[TIMEOUT]" in result.stderr


def test_artifacts_from_workdir(tmp_path) -> None:
    source = tmp_path / "source.txt"
    source.write_text("ready", encoding="utf-8")
    result = SubprocessExecutor().run(
        (
            "from pathlib import Path\n"
            "value = Path('input.txt').read_text()\n"
            "Path('result.txt').write_text(value + '-done')\n"
        ),
        inputs={"input.txt": source},
        timeout_s=2,
    )

    assert result.exit_code == 0
    assert set(result.artifacts) == {"result.txt"}
    assert result.artifacts["result.txt"].read_text(encoding="utf-8") == "ready-done"


def test_env_scrubbed(monkeypatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "must-not-leak")
    monkeypatch.setenv("KIMI_API_KEY", "must-not-leak")
    monkeypatch.setenv("GLM_API_KEY", "must-not-leak")

    result = SubprocessExecutor().run(
        "import os\nprint(os.environ.get('DEEPSEEK_API_KEY'))\n",
        inputs={},
        timeout_s=2,
    )

    assert result.exit_code == 0
    assert result.stdout == "None\n"
    assert "must-not-leak" not in result.stdout

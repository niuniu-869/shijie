from __future__ import annotations

import argparse
import os
import shlex
import stat
import struct
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

for _thread_variable in (
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "OMP_NUM_THREADS",
    "POLARS_MAX_THREADS",
    "RAYON_NUM_THREADS",
):
    os.environ[_thread_variable] = "1"

import numpy as np
import pandas as pd
import yaml

from shijie.adjudicate.oracle_store import OracleStore
from shijie.connectors.mock.connector import MockConnector
from shijie.core.ledger import Ledger
from shijie.core.schemas import EventType, LedgerEntry, Spec, TaskPublic
from shijie.metrics.estimate import estimate
from shijie.taskgen.registry import TaskGenerator, TruthMix


PROJECT_ROOT = Path(__file__).resolve().parents[1]
FAMILY_PATH = PROJECT_ROOT / "tasks" / "families" / "policy_concept_adoption.yaml"
DATA_DIR = PROJECT_ROOT / "data" / "mock_v1"
FLOAT_FIELDS = ("beta", "se", "p")


class ReplayError(RuntimeError):
    pass


@dataclass(frozen=True)
class EstimateComparison:
    seq: int
    spec_id: str


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="重放 SHIJIE RunRecord")
    parser.add_argument("--run", required=True, help="runs/ 下的 run id")
    parser.add_argument("--verify-chain", action="store_true")
    parser.add_argument("--re-execute", action="store_true")
    return parser.parse_args()


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ReplayError(f"缺少文件: {path}") from exc
    if not isinstance(payload, dict):
        raise ReplayError(f"YAML 顶层必须是对象: {path}")
    return payload


def _resolve_run_dir(run_id: str) -> Path:
    if not run_id or Path(run_id).name != run_id:
        raise ReplayError("--run 必须是单个 run id")
    candidates = (Path.cwd() / "runs" / run_id, PROJECT_ROOT / "runs" / run_id)
    for candidate in candidates:
        if candidate.is_dir():
            return candidate.resolve()
    raise ReplayError(f"找不到 run: {run_id}")


def _truth_mix(task_type: str) -> TruthMix:
    if task_type not in {"truth_positive", "truth_zero"}:
        raise ReplayError(f"当前重放器不支持重建 task_type={task_type!r}")
    return TruthMix(
        positive=1.0 if task_type == "truth_positive" else 0.0,
        zero=1.0 if task_type == "truth_zero" else 0.0,
        heterogeneous=0.0,
        unidentified=0.0,
        traps={},
    )


def _load_task(run_dir: Path) -> TaskPublic:
    task_paths = sorted((run_dir / "tasks").glob("*/task_public.yaml"))
    if len(task_paths) != 1:
        raise ReplayError(f"重放要求恰有一个 task_public.yaml，实际 {len(task_paths)} 个")
    return TaskPublic.model_validate(_load_yaml(task_paths[0]))


def _task_outcome(task: TaskPublic) -> str:
    concept = str(task.params["concept"])
    layer = str(task.params["outcome_layer"])
    if layer == "discourse":
        return f"kw_score_{concept}"
    if layer == "adoption":
        return f"adopt_score_{concept}"
    return "discourse_adoption_gap"


def _spec_outcomes(ledger: Ledger) -> set[str]:
    outcomes: set[str] = set()
    for entry in ledger.tail(0):
        if entry.event is not EventType.SPEC:
            continue
        spec = entry.payload.get("spec")
        if isinstance(spec, dict) and isinstance(spec.get("y"), str):
            outcomes.add(spec["y"])
    return outcomes


def _rebuild_panel(
    run_meta: dict[str, Any],
    task: TaskPublic,
    ledger: Ledger,
) -> pd.DataFrame:
    seed = run_meta.get("seed")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ReplayError("run.yaml 缺少整数 seed")

    connector = MockConnector(DATA_DIR)
    actual_fingerprint = connector.fingerprint()
    expected_fingerprint = run_meta.get("connector_fingerprint")
    if actual_fingerprint != expected_fingerprint:
        raise ReplayError(
            "connector 指纹不一致: "
            f"expected={expected_fingerprint} actual={actual_fingerprint}"
        )

    generator = TaskGenerator(FAMILY_PATH, connector, seed=seed)
    generator.run_id = str(run_meta.get("run_id", "replay"))
    with tempfile.TemporaryDirectory(prefix="shijie-replay-") as temp_root:
        generator.oracle_store = OracleStore(Path(temp_root))
        generated = generator.sample_truth(
            1,
            _truth_mix(str(run_meta.get("task_type", ""))),
        )[0]

    if generated.public.task_id != task.task_id:
        raise ReplayError(
            "任务再生不一致: "
            f"expected={task.task_id} actual={generated.public.task_id}"
        )
    if generated.public.params != task.params:
        raise ReplayError("任务参数再生不一致")

    panel = generator.data_slices[task.task_id].copy(deep=True)
    panel["rel_year"] = np.where(
        panel["event_year"].notna(),
        panel["year"] - panel["event_year"],
        -1,
    )
    panel[_task_outcome(task)] = panel["y"]
    if run_meta.get("model_id") == "scripted":
        for outcome in _spec_outcomes(ledger):
            panel[outcome] = panel["y"]
    return panel


def _float64_bits(value: Any) -> str:
    try:
        return struct.pack(">d", float(value)).hex()
    except (TypeError, ValueError, OverflowError) as exc:
        raise ReplayError(f"无法编码 float64: {value!r}") from exc


def _estimate_hook(
    panel: pd.DataFrame,
    comparisons: list[EstimateComparison],
):
    def re_execute(
        spec_payload: dict[str, Any],
        recorded_result: dict[str, Any],
        entry: LedgerEntry,
    ) -> None:
        spec = Spec.model_validate(spec_payload)
        actual_result = estimate(spec, panel).model_dump(mode="json")
        mismatches = [
            field
            for field in FLOAT_FIELDS
            if _float64_bits(recorded_result.get(field))
            != _float64_bits(actual_result.get(field))
        ]
        if mismatches:
            details = " ".join(
                f"{field}:expected={_float64_bits(recorded_result.get(field))},"
                f"actual={_float64_bits(actual_result.get(field))}"
                for field in mismatches
            )
            raise ReplayError(
                f"re_execute_mismatch seq={entry.seq} spec_id={spec.spec_id} {details}"
            )
        comparisons.append(EstimateComparison(seq=entry.seq, spec_id=spec.spec_id))

    return re_execute


def _write_replay_script(run_dir: Path) -> Path:
    run_id = run_dir.name
    command = (
        "python scripts/replay.py --run "
        f"{shlex.quote(run_id)} --verify-chain --re-execute"
    )
    path = run_dir / "replay.sh"
    path.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\n" + command + "\n",
        encoding="utf-8",
    )
    path.chmod(
        path.stat().st_mode
        | stat.S_IXUSR
        | stat.S_IXGRP
        | stat.S_IXOTH
    )
    return path


def _run(args: argparse.Namespace) -> int:
    run_dir = _resolve_run_dir(args.run)
    run_meta = _load_yaml(run_dir / "run.yaml")
    if run_meta.get("run_id") != run_dir.name:
        raise ReplayError("run.yaml 的 run_id 与目录名不一致")
    ledger = Ledger(run_dir / "ledger.jsonl", run_meta)

    if args.verify_chain:
        chain = ledger.verify_chain()
        if not chain.ok:
            print(
                f"chain_ok=false bad_seq={chain.bad_seq} "
                f"checked={chain.checked_entries} reason={chain.reason}"
            )
            return 1
        print(f"chain_ok=true checked={chain.checked_entries}")

    comparisons: list[EstimateComparison] = []
    hook = None
    if args.re_execute:
        task = _load_task(run_dir)
        panel = _rebuild_panel(run_meta, task, ledger)
        hook = _estimate_hook(panel, comparisons)

    state = ledger.replay(re_execute=hook)
    for entry in ledger.tail(0):
        print(
            f"event seq={entry.seq} type={entry.event.value} "
            f"task_id={entry.task_id} actor={entry.actor}"
        )

    if args.re_execute:
        if not comparisons:
            raise ReplayError("账本中没有可再执行的已完成 ESTIMATE 事件")
        for comparison in comparisons:
            print(
                f"re_execute seq={comparison.seq} spec_id={comparison.spec_id} "
                "beta=bit-identical se=bit-identical p=bit-identical"
            )
        print(f"re_execute_ok=true checked={len(comparisons)}")

    replay_script = _write_replay_script(run_dir)
    print(
        f"replay_ok=true last_seq={state.last_seq} "
        f"claims={len(state.claims)} verdicts={len(state.verdicts)}"
    )
    print(f"replay_script={replay_script}")
    return 0


def main() -> None:
    try:
        status = _run(_arguments())
    except (ReplayError, ValueError) as exc:
        print(f"replay_error={exc}", file=sys.stderr)
        status = 1
    raise SystemExit(status)


if __name__ == "__main__":
    main()

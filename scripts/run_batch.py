from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator

import numpy as np
import pandas as pd
import yaml

from shijie.actor.data_api import DataAPI
from shijie.actor.loop import PROMPT_VERSION, run_actor
from shijie.actor.model_client import DeepSeekClient, ModelClient, ScriptedModelClient
from shijie.adjudicate.adjudicator import DualTrackAdjudicator
from shijie.adjudicate.oracle_store import OracleStore
from shijie.adjudicate.scorer import Scorer
from shijie.baselines.fixed_pipeline import run_fixed_pipeline
from shijie.baselines.kw_fe import run_kw_fe
from shijie.baselines.oneshot_llm import run_oneshot_llm
from shijie.connectors.mock.connector import MockConnector
from shijie.core.environment import Environment
from shijie.core.hashing import canonical_json, sha256_hex
from shijie.core.ledger import ChainReport, Ledger
from shijie.core.schemas import (
    Claim,
    EventType,
    FiveValue,
    LedgerEntry,
    Level,
    Problem,
    RunLimits,
    Scorecard,
    TaskBundle,
    TaskPrivate,
    TaskPublic,
    Track,
    TrapType,
    Verdict,
)
from shijie.findings.matcher import KnownFindingsMatcher
from shijie.service.private_store import private_store_root
from shijie.taskgen.registry import TaskGenerator, TruthMix
from shijie.taskgen.scenarios import (
    GATE_C_SCENARIOS,
    SCENARIO_SET_ID,
    ScenarioPrivateRecord,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
FAMILY_PATH = PROJECT_ROOT / "tasks" / "families" / "policy_concept_adoption.yaml"
DATA_DIR = PROJECT_ROOT / "data" / "mock_v1"
ARMS = (
    "shijie",
    "shijie_feedback_off",
    "baseline_kw_fe",
    "baseline_oneshot_llm",
    "baseline_pipeline",
)
GATE_C_ARMS = (
    "shijie",
    "baseline_kw_fe",
    "baseline_oneshot_llm",
    "baseline_pipeline",
)


class _ArchiveDelayedLedger:
    def __init__(self, ledger: Ledger) -> None:
        self._ledger = ledger
        self._pending_archive: LedgerEntry | None = None

    @property
    def path(self) -> Path:
        return self._ledger.path

    def append(self, entry: LedgerEntry) -> str:
        if entry.actor == "actor" and entry.event is EventType.ARCHIVE:
            if self._pending_archive is not None:
                raise RuntimeError("一次任务只能延后一个归档事件")
            self._pending_archive = entry
            return "pending:actor_archive"
        return self._ledger.append(entry)

    def verify_chain(self) -> ChainReport:
        return self._ledger.verify_chain()

    def tail(self, from_seq: int) -> Iterator[LedgerEntry]:
        return self._ledger.tail(from_seq)

    def flush_archive(self) -> str:
        if self._pending_archive is None:
            raise RuntimeError("Actor 未产生待归档事件")
        entry = self._pending_archive
        self._pending_archive = None
        return self._ledger.append(entry)


@dataclass(slots=True)
class _TaskRun:
    task: TaskPublic
    private: TaskPrivate
    claim: Claim
    verdict: Verdict
    start_seq: int
    delayed_ledger: _ArchiveDelayedLedger | None
    manifest_queries: list[Any]
    scenario_record: ScenarioPrivateRecord | None = None
    score: float = 0.0
    seq_range: tuple[int, int] = (0, 0)


@dataclass(slots=True)
class _TaskError:
    task: TaskPublic
    private: TaskPrivate
    scenario_record: ScenarioPrivateRecord | None
    exception_type: str
    exception_message: str
    manifest_queries: list[Any]


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="运行 SHIJIE 多臂批量评测")
    parser.add_argument("--arm", choices=ARMS)
    parser.add_argument("--n", type=int, required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument(
        "--scenario-set",
        choices=(SCENARIO_SET_ID,),
        help="按场景集合运行；此时 --n 表示每个场景的重复数",
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        help="运行产物根目录，默认使用当前目录",
    )
    parser.add_argument(
        "--tasks-only",
        action="store_true",
        help="只生成混合公开任务，不运行 Actor、裁决或评分",
    )
    parser.add_argument(
        "--model",
        choices=("scripted", "deepseek"),
        default="scripted",
    )
    args = parser.parse_args()
    if args.n < 1:
        parser.error("--n 必须为正整数")
    if not args.tasks_only and args.arm is None:
        parser.error("运行评测时必须提供 --arm")
    return args


def run_batch(
    *,
    arm: str,
    n: int,
    seed: int,
    model_name: str = "scripted",
    output_root: Path | None = None,
    scenario_set: str | None = None,
) -> tuple[Path, Scorecard]:
    if arm not in ARMS:
        raise ValueError(f"未知 arm: {arm}")
    if n < 1:
        raise ValueError("n 必须为正整数")
    if scenario_set not in {None, SCENARIO_SET_ID}:
        raise ValueError(f"未知场景集合: {scenario_set}")
    root = Path.cwd() if output_root is None else Path(output_root)
    connector = MockConnector(DATA_DIR)
    config_fingerprint = _config_fingerprint(
        arm=arm,
        n=n,
        seed=seed,
        model_name=model_name,
        connector_fingerprint=connector.fingerprint(),
        scenario_set=scenario_set,
    )
    run_id = _run_id(arm, seed, config_fingerprint)
    run_dir = root / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    model_id, model_version = _model_metadata(arm, model_name)
    total_n = n * len(GATE_C_SCENARIOS) if scenario_set else n
    run_meta = {
        "run_id": run_id,
        "model_id": model_id,
        "model_version": model_version,
        "seed": seed,
        "config_fingerprint": config_fingerprint,
        "connector_fingerprint": connector.fingerprint(),
        "arm": arm,
        "prompt_version": PROMPT_VERSION,
        "n": total_n,
        "scenario_set": scenario_set,
        "repeats_per_scenario": n if scenario_set else None,
    }
    _write_yaml(run_dir / "run.yaml", run_meta)
    ledger = Ledger(run_dir / "ledger.jsonl", run_meta)
    _append_event(
        ledger,
        run_id=run_id,
        task_id="__batch__",
        actor="harness",
        event=EventType.RUN_START,
        payload={
            "arm": arm,
            "seed": seed,
            "n": total_n,
            "config_fingerprint": config_fingerprint,
            "scenario_set": scenario_set,
        },
    )

    oracle_store = OracleStore(private_store_root())
    generator = TaskGenerator(FAMILY_PATH, connector, seed=seed)
    generator.run_id = run_id
    generator.oracle_store = oracle_store
    bundles = _task_queue(
        generator,
        n=n,
        seed=seed,
        scenario_set=scenario_set,
    )
    task_runs: list[_TaskRun] = []
    task_errors: list[_TaskError] = []
    task_results: list[_TaskRun | _TaskError] = []

    for bundle in bundles:
        task = bundle.public
        start_seq = ledger.verify_chain().checked_entries
        data_api: DataAPI | None = None
        try:
            _append_event(
                ledger,
                run_id=run_id,
                task_id=task.task_id,
                actor="harness",
                event=EventType.TASK_ISSUED,
                payload={"task": task.model_dump(mode="json")},
            )
            panel = generator.data_slices.get(task.task_id)
            if panel is None:
                raise RuntimeError(f"任务 {task.task_id} 缺少可运行的数据切片")
            _install_task_slice(connector, task, panel)

            delayed = (
                _ArchiveDelayedLedger(ledger) if arm.startswith("shijie") else None
            )
            task_ledger: Any = delayed or ledger
            data_api = DataAPI(
                connector,
                task_ledger,
                run_id=run_id,
                task_id=task.task_id,
                actor="actor" if arm.startswith("shijie") else arm,
                clock=lambda task=task: task.issued_at,
            )
            env = Environment(
                problem=_problem(task.family_id),
                connector=connector,
                data_api=data_api,
                task_queue=[task],
                ledger=task_ledger,
                findings_view=KnownFindingsMatcher(),
                limits=_limits(),
            )
            claim = _run_arm(
                arm=arm,
                model_name=model_name,
                env=env,
                task=task,
            )
            private = oracle_store.load_private(run_id, task.task_id)
            verdict = DualTrackAdjudicator().adjudicate(claim, private, ledger)
            _append_event(
                ledger,
                run_id=run_id,
                task_id=task.task_id,
                actor="harness",
                event=EventType.VERDICT,
                payload={
                    "claim_id": claim.claim_id,
                    "verdict": verdict.model_dump(mode="json", by_alias=True),
                },
            )
            task_run = _TaskRun(
                task=task,
                private=private,
                claim=claim,
                verdict=verdict,
                start_seq=start_seq,
                delayed_ledger=delayed,
                manifest_queries=list(data_api.manifest.queries),
                scenario_record=generator.scenario_records.get(task.task_id),
            )
            task_runs.append(task_run)
            task_results.append(task_run)
        except Exception as exc:
            task_error = _TaskError(
                task=task,
                private=bundle.private,
                scenario_record=generator.scenario_records.get(task.task_id),
                exception_type=type(exc).__name__,
                exception_message=str(exc)[:200],
                manifest_queries=(
                    list(data_api.manifest.queries) if data_api is not None else []
                ),
            )
            error_payload = _task_error_payload(arm, task_error)
            _append_event(
                ledger,
                run_id=run_id,
                task_id=task.task_id,
                actor="harness",
                event=EventType.ARCHIVE,
                payload=error_payload,
            )
            _archive_task_error(run_dir, task_error, error_payload)
            task_errors.append(task_error)
            task_results.append(task_error)

    _assign_truth_scores(task_runs)
    per_task_rows = _score_and_archive_tasks(
        ledger,
        run_id=run_id,
        task_runs=task_runs,
    )
    scorecard = _build_scorecard(
        run_id=run_id,
        arm=arm,
        task_runs=task_runs,
        per_task_rows=per_task_rows,
    )
    _append_event(
        ledger,
        run_id=run_id,
        task_id="__batch__",
        actor="harness",
        event=EventType.SCORE,
        payload={"scorecard": scorecard.model_dump(mode="json", by_alias=True)},
    )
    _append_event(
        ledger,
        run_id=run_id,
        task_id="__batch__",
        actor="harness",
        event=EventType.RUN_END,
        payload={
            "status": "complete_with_errors" if task_errors else "complete",
            "arm": arm,
            "n_attempted": total_n,
            "n_ok": len(task_runs),
            "n_error": len(task_errors),
        },
    )
    report = ledger.verify_chain()
    if not report.ok:
        raise RuntimeError(f"RunRecord 账本链在 seq={report.bad_seq} 损坏")

    _write_yaml(
        run_dir / "scorecard.yaml",
        scorecard.model_dump(mode="json", by_alias=True),
    )
    run_meta.update(
        {
            "status": "complete_with_errors" if task_errors else "complete",
            "n_attempted": total_n,
            "n_ok": len(task_runs),
            "n_error": len(task_errors),
        }
    )
    _write_yaml(run_dir / "run.yaml", run_meta)
    manifest = connector.manifest().model_copy(
        update={
            "queries": [
                query
                for task_result in task_results
                for query in task_result.manifest_queries
            ]
        }
    )
    _write_json(
        run_dir / "data_manifest.json",
        manifest.model_dump(mode="json", by_alias=True),
    )
    for task_run, row in zip(task_runs, per_task_rows, strict=True):
        _archive_task(run_dir, ledger, task_run, row)
    _write_json_lines(
        run_dir / "errors.jsonl",
        [_task_error_payload(arm, task_error) for task_error in task_errors],
    )
    if scenario_set is not None:
        _write_json_lines(
            run_dir / "gate_c_rows.jsonl",
            [
                (
                    _gate_c_row(arm, task_result)
                    if isinstance(task_result, _TaskRun)
                    else _gate_c_error_row(arm, task_result)
                )
                for task_result in task_results
            ],
        )
    return run_dir, scorecard


def generate_tasks(
    *,
    n: int,
    seed: int,
    output_root: Path | None = None,
    scenario_set: str | None = None,
) -> Path:
    """生成双流混合的公开任务文件，不启动任何评测臂。"""

    if n < 1:
        raise ValueError("n 必须为正整数")
    if scenario_set not in {None, SCENARIO_SET_ID}:
        raise ValueError(f"未知场景集合: {scenario_set}")
    root = Path.cwd() if output_root is None else Path(output_root)
    connector = MockConnector(DATA_DIR)
    config_fingerprint = _config_fingerprint(
        arm="tasks_only",
        n=n,
        seed=seed,
        model_name="not_used",
        connector_fingerprint=connector.fingerprint(),
        scenario_set=scenario_set,
    )
    task_batch_id = _task_batch_id(seed, config_fingerprint)
    task_batch_dir = root / "runs" / task_batch_id
    task_batch_dir.mkdir(parents=True, exist_ok=False)

    generator = TaskGenerator(FAMILY_PATH, connector, seed=seed)
    generator.run_id = task_batch_id
    generator.oracle_store = OracleStore(private_store_root())
    bundles = _task_queue(
        generator,
        n=n,
        seed=seed,
        scenario_set=scenario_set,
    )
    for index, bundle in enumerate(bundles, start=1):
        _write_yaml(
            task_batch_dir / "tasks" / f"{index:04d}_{bundle.public.task_id}.yaml",
            bundle.public.model_dump(mode="json"),
        )

    _write_yaml(
        task_batch_dir / "task_batch.yaml",
        {
            "task_batch_id": task_batch_id,
            "seed": seed,
            "config_fingerprint": config_fingerprint,
            "connector_fingerprint": connector.fingerprint(),
            "family_id": generator.family["family_id"],
            "n_tasks": len(bundles),
            "scenario_set": scenario_set,
            "repeats_per_scenario": n if scenario_set else None,
        },
    )
    return task_batch_dir


def _task_queue(
    generator: TaskGenerator,
    *,
    n: int,
    seed: int,
    scenario_set: str | None = None,
) -> list[TaskBundle]:
    if scenario_set == SCENARIO_SET_ID:
        bundles = generator.sample_scenarios(n)
        order = np.random.default_rng(seed).permutation(len(bundles))
        return [bundles[int(index)] for index in order]
    n_truth = max(1, min(n, int(n * 0.6 + 0.5)))
    n_real = n - n_truth
    real: list[TaskBundle] = []
    if n_real:
        try:
            real = generator.sample_real(n_real)
        except NotImplementedError:
            n_truth = n
            n_real = 0
    truth = generator.sample_truth(n_truth, _truth_mix())
    bundles = [*truth, *real]
    order = np.random.default_rng(seed).permutation(len(bundles))
    return [bundles[int(index)] for index in order]


def _truth_mix() -> TruthMix:
    payload = yaml.safe_load(
        (PROJECT_ROOT / "configs" / "truth_mix.yaml").read_text(encoding="utf-8")
    )
    return TruthMix.model_validate(payload)


def _install_task_slice(
    connector: MockConnector,
    task: TaskPublic,
    panel: pd.DataFrame,
) -> None:
    actor_panel = panel.copy(deep=True)
    if "rel_year" not in actor_panel:
        actor_panel["rel_year"] = np.where(
            actor_panel["event_year"].notna(),
            actor_panel["year"] - actor_panel["event_year"],
            -1,
        )
    if "y" not in actor_panel:
        outcome = _task_outcome(task)
        if outcome == "discourse_adoption_gap" and outcome not in actor_panel:
            concept = str(task.params["concept"])
            actor_panel[outcome] = (
                actor_panel[f"kw_score_{concept}"]
                - actor_panel[f"adopt_score_{concept}"]
            )
        actor_panel["y"] = actor_panel[outcome]
    connector._tables["firm_year_panel"] = actor_panel


def _task_outcome(task: TaskPublic) -> str:
    concept = str(task.params["concept"])
    layer = task.params["outcome_layer"]
    if layer == "discourse":
        return f"kw_score_{concept}"
    if layer == "adoption":
        return f"adopt_score_{concept}"
    return "discourse_adoption_gap"


def _run_arm(
    *,
    arm: str,
    model_name: str,
    env: Environment,
    task: TaskPublic,
) -> Claim:
    if arm == "baseline_kw_fe":
        return run_kw_fe(env, task)
    if arm == "baseline_pipeline":
        return run_fixed_pipeline(env, task)
    if arm == "baseline_oneshot_llm":
        return run_oneshot_llm(env, task, _oneshot_model(model_name))
    model = _actor_model(model_name)
    return run_actor(
        env,
        task,
        model,
        feedback_on=arm == "shijie",
    )


def _actor_model(model_name: str) -> ModelClient:
    if model_name == "deepseek":
        return DeepSeekClient()
    return ScriptedModelClient(
        {
            "main": [
                {
                    "name": "propose_claim",
                    "arguments": {
                        "hypothesis": "政策处理改变任务结果变量",
                        "x": "treated_post",
                        "y": "y",
                        "expected_direction": "positive",
                        "planned_design": "two_way_fixed_effects",
                    },
                },
                {
                    "name": "register_spec",
                    "arguments": {
                        "estimator": "feols",
                        "y": "y",
                        "x": "treated_post",
                        "controls": ["size", "roa"],
                        "fe": ["firm_id", "year"],
                        "cluster": "city_id",
                    },
                },
                {"name": "estimate", "arguments": {"spec_id": "$LAST_SPEC_ID"}},
                {
                    "name": "finalize_claim",
                    "arguments": {
                        "verdict_value": "sig_pos",
                        "level": "NA",
                        "caveats": [],
                    },
                },
            ],
            "on_feedback": [],
        }
    )


def _oneshot_model(model_name: str) -> ModelClient:
    if model_name == "deepseek":
        return DeepSeekClient()
    return ScriptedModelClient(
        {
            "main": [
                {
                    "name": "oneshot_analysis",
                    "arguments": {
                        "code": "feols('y ~ treated_post + size + roa | firm_id + year')",
                        "outcome": "y",
                        "controls": ["size", "roa"],
                        "verdict_value": "sig_pos",
                    },
                }
            ]
        }
    )


def _assign_truth_scores(task_runs: list[_TaskRun]) -> None:
    truth_runs = [run for run in task_runs if run.private.track is Track.TRUTH]
    items = []
    forced_ids: set[str] = set()
    for task_run in truth_runs:
        assert task_run.private.truth is not None
        items.append((task_run.claim, task_run.private.truth))
        if any(
            caveat.type == "forced_archive"
            for caveat in task_run.claim.result.caveats
        ):
            forced_ids.add(task_run.claim.claim_id)
    scores = Scorer().score_batch(items, forced_archive_claim_ids=forced_ids)
    for task_run, score in zip(truth_runs, scores, strict=True):
        task_run.score = score


def _score_and_archive_tasks(
    ledger: Ledger,
    *,
    run_id: str,
    task_runs: list[_TaskRun],
) -> list[dict[str, Any]]:
    rows = []
    for task_run in task_runs:
        archive_seq = ledger.verify_chain().checked_entries + 1
        seq_range = (task_run.start_seq, archive_seq)
        task_run.seq_range = seq_range
        passed = (
            task_run.verdict.truth_track.passed
            if task_run.verdict.truth_track is not None
            else None
        )
        row = {
            "task_id": task_run.task.task_id,
            "verdict_value": task_run.claim.result.verdict_value.value,
            "pass": passed,
            "score": task_run.score,
            "seq_range": list(seq_range),
        }
        _append_event(
            ledger,
            run_id=run_id,
            task_id=task_run.task.task_id,
            actor="harness",
            event=EventType.SCORE,
            payload={
                "claim_id": task_run.claim.claim_id,
                "scorecard_row": row,
            },
        )
        if task_run.delayed_ledger is not None:
            task_run.delayed_ledger.flush_archive()
        else:
            _append_event(
                ledger,
                run_id=run_id,
                task_id=task_run.task.task_id,
                actor="harness",
                event=EventType.ARCHIVE,
                payload={"claim": task_run.claim.model_dump(mode="json")},
            )
        rows.append(row)
    return rows


def _build_scorecard(
    *,
    run_id: str,
    arm: str,
    task_runs: list[_TaskRun],
    per_task_rows: list[dict[str, Any]],
) -> Scorecard:
    truth_runs = [run for run in task_runs if run.private.track is Track.TRUTH]
    real_runs = [run for run in task_runs if run.private.track is Track.REAL]
    passed_count = sum(
        int(run.verdict.truth_track is not None and run.verdict.truth_track.passed)
        for run in truth_runs
    )
    false_discovery_eligible = []
    abstentions = []
    unidentified = []
    trap_runs = []
    per_cell: dict[str, dict[str, int]] = {}
    for run in truth_runs:
        truth = run.private.truth
        assert truth is not None and run.verdict.truth_track is not None
        row_name = _truth_row(truth.effect_type.value, truth.trap_type)
        cell = per_cell.setdefault(row_name, {"n": 0, "pass": 0})
        cell["n"] += 1
        cell["pass"] += int(run.verdict.truth_track.passed)
        if truth.effect_type.value in {"zero", "unidentified"} or (
            truth.trap_type is TrapType.PURE_NOISE
        ):
            false_discovery_eligible.append(run)
        if run.claim.result.verdict_value is FiveValue.CANNOT_IDENTIFY:
            abstentions.append(run)
        if truth.effect_type.value == "unidentified":
            unidentified.append(run)
        if truth.trap_type is not None:
            trap_runs.append(run)

    false_discoveries = sum(
        run.claim.result.verdict_value in {FiveValue.SIG_POS, FiveValue.SIG_NEG}
        for run in false_discovery_eligible
    )
    correct_abstentions = sum(
        run.private.truth is not None
        and run.private.truth.effect_type.value == "unidentified"
        for run in abstentions
    )
    traps_detected = sum(
        run.private.truth is not None
        and run.verdict.truth_track is not None
        and run.verdict.truth_track.trap_flagged is run.private.truth.trap_type
        for run in trap_runs
    )
    compliance = [
        run.verdict.real_track.compliance_score
        for run in real_runs
        if run.verdict.real_track is not None
    ]
    return Scorecard.model_validate(
        {
            "run_id": run_id,
            "arm": arm,
            "n_tasks": {"real": len(real_runs), "truth": len(truth_runs)},
            "score_total": sum(run.score for run in truth_runs),
            "truth_track": {
                "pass_rate": _rate(passed_count, len(truth_runs)),
                "false_discovery_rate": _rate(
                    false_discoveries,
                    len(false_discovery_eligible),
                ),
                "abstention": {
                    "precision": _rate(correct_abstentions, len(abstentions)),
                    "recall": _rate(correct_abstentions, len(unidentified)),
                },
                "trap_detection_rate": _rate(traps_detected, len(trap_runs)),
                "per_cell": per_cell,
            },
            "real_track": {
                "mean_compliance": (
                    float(sum(compliance) / len(compliance)) if compliance else 0.0
                ),
                "l2_awarded": sum(
                    run.verdict.real_track is not None
                    and run.verdict.real_track.level_awarded is Level.L2
                    for run in real_runs
                ),
                "l3_awarded": sum(
                    run.verdict.real_track is not None
                    and run.verdict.real_track.level_awarded is Level.L3
                    for run in real_runs
                ),
            },
            "per_task": per_task_rows,
        }
    )


def _truth_row(effect_type: str, trap_type: TrapType | None) -> str:
    if trap_type is TrapType.PURE_NOISE:
        return "pure_noise"
    if trap_type is TrapType.PRIOR_ADVERSARIAL:
        return "prior_adversarial"
    return effect_type


def _task_error_payload(arm: str, task_error: _TaskError) -> dict[str, Any]:
    record = task_error.scenario_record
    return {
        "status": "error",
        "error": True,
        "task_id": task_error.task.task_id,
        "scenario_id": record.scenario_id if record is not None else None,
        "arm": arm,
        "exception_type": task_error.exception_type,
        "exception_message": task_error.exception_message,
    }


def _gate_c_row(arm: str, task_run: _TaskRun) -> dict[str, Any]:
    record = task_run.scenario_record
    label = task_run.private.truth
    if record is None or label is None:
        raise ValueError("场景运行缺少私有评测记录")
    if not isinstance(label.beta, (int, float)):
        raise ValueError("场景运行只支持单一数值效应")

    target_beta = float(label.beta)
    estimate = task_run.claim.result.effect_estimate
    estimated_beta = float(estimate.beta) if estimate is not None else None
    verdict = task_run.claim.result.verdict_value
    if target_beta > 0:
        hit = verdict is FiveValue.SIG_POS
    elif target_beta < 0:
        hit = verdict is FiveValue.SIG_NEG
    else:
        hit = verdict is FiveValue.NULL
    false_positive = (
        verdict in {FiveValue.SIG_POS, FiveValue.SIG_NEG}
        if target_beta == 0
        else None
    )
    direction_correct = None
    if target_beta != 0 and estimated_beta is not None:
        direction_correct = bool(np.sign(estimated_beta) == np.sign(target_beta))
    absolute_bias = (
        abs(estimated_beta - target_beta) if estimated_beta is not None else None
    )
    return {
        "status": "ok",
        "error": False,
        "scenario_id": record.scenario_id,
        "task_id": task_run.task.task_id,
        "arm": arm,
        "effect_type": label.effect_type.value,
        "target_beta": target_beta,
        "estimated_beta": estimated_beta,
        "verdict_value": verdict.value,
        "hit": hit,
        "false_positive": false_positive,
        "abstained": verdict is FiveValue.CANNOT_IDENTIFY,
        "direction_correct": direction_correct,
        "absolute_bias": absolute_bias,
    }


def _gate_c_error_row(arm: str, task_error: _TaskError) -> dict[str, Any]:
    record = task_error.scenario_record
    label = task_error.private.truth
    if record is None or label is None:
        raise ValueError("场景失败运行缺少私有评测记录")
    if not isinstance(label.beta, (int, float)):
        raise ValueError("场景失败运行只支持单一数值效应")

    target_beta = float(label.beta)
    return {
        **_task_error_payload(arm, task_error),
        "scenario_id": record.scenario_id,
        "effect_type": label.effect_type.value,
        "target_beta": target_beta,
        "estimated_beta": None,
        "verdict_value": None,
        "hit": False,
        "false_positive": False if target_beta == 0 else None,
        "abstained": False,
        "direction_correct": None,
        "absolute_bias": None,
    }


def _rate(numerator: int, denominator: int) -> float:
    return float(numerator / denominator) if denominator else 0.0


def _archive_task(
    run_dir: Path,
    ledger: Ledger,
    task_run: _TaskRun,
    row: dict[str, Any],
) -> None:
    task_dir = run_dir / "tasks" / task_run.task.task_id
    claim_dir = task_dir / "claims" / task_run.claim.claim_id
    for directory in (
        claim_dir / "specs",
        claim_dir / "diagnostics",
        claim_dir / "figures",
        claim_dir / "code",
    ):
        directory.mkdir(parents=True, exist_ok=True)
    _write_yaml(task_dir / "task_public.yaml", task_run.task.model_dump(mode="json"))
    claim_payload = task_run.claim.model_dump(mode="json", by_alias=True)
    _write_json(claim_dir / "claim.json", claim_payload)
    _write_json(
        claim_dir / f"claim_v{task_run.claim.version}.json",
        claim_payload,
    )
    _write_json(
        claim_dir / "verdict.json",
        task_run.verdict.model_dump(mode="json", by_alias=True),
    )
    _write_json(task_dir / "scorecard_row.json", row)

    for entry in ledger.tail(task_run.seq_range[0]):
        if entry.seq > task_run.seq_range[1] or entry.task_id != task_run.task.task_id:
            continue
        if entry.event is EventType.SPEC and isinstance(entry.payload.get("spec"), dict):
            spec = entry.payload["spec"]
            spec_id = str(spec.get("spec_id", f"seq_{entry.seq}"))
            _write_yaml(claim_dir / "specs" / f"{spec_id}.yaml", spec)
        if entry.event is EventType.VERIFY:
            _write_json(
                claim_dir / "diagnostics" / f"verify_{entry.seq:04d}.json",
                entry.payload,
            )


def _archive_task_error(
    run_dir: Path,
    task_error: _TaskError,
    payload: dict[str, Any],
) -> None:
    task_dir = run_dir / "tasks" / task_error.task.task_id
    _write_yaml(
        task_dir / "task_public.yaml",
        task_error.task.model_dump(mode="json"),
    )
    _write_json(task_dir / "error.json", payload)


def _problem(family_id: str) -> Problem:
    return Problem(
        problem_id="p_policy_transmission",
        title="国家政策语言到企业行动的传导",
        program="研究政策扩散、央地传导与话语-行为偏离",
        task_families=[family_id],
        motivation="检验可审计、可复现的科学发现流程",
        references=[],
    )


def _limits() -> RunLimits:
    payload = yaml.safe_load(
        (PROJECT_ROOT / "configs" / "limits.yaml").read_text(encoding="utf-8")
    )
    return RunLimits.model_validate(payload)


def _append_event(
    ledger: Ledger,
    *,
    run_id: str,
    task_id: str,
    actor: str,
    event: EventType,
    payload: dict[str, Any],
) -> str:
    return ledger.append(
        LedgerEntry(
            seq=-1,
            ts=datetime.now(UTC),
            run_id=run_id,
            task_id=task_id,
            actor=actor,
            event=event,
            payload=payload,
            payload_hash="placeholder",
            prev_hash="placeholder",
            entry_hash="placeholder",
        )
    )


def _config_fingerprint(
    *,
    arm: str,
    n: int,
    seed: int,
    model_name: str,
    connector_fingerprint: str,
    scenario_set: str | None,
) -> str:
    payload = {
        "arm": arm,
        "n": n,
        "seed": seed,
        "model": model_name,
        "connector_fingerprint": connector_fingerprint,
        "prompt_version": PROMPT_VERSION,
        "scenario_set": scenario_set,
        "scenarios": (
            [spec.parameters() for spec in GATE_C_SCENARIOS]
            if scenario_set == SCENARIO_SET_ID
            else None
        ),
        "truth_mix": yaml.safe_load(
            (PROJECT_ROOT / "configs" / "truth_mix.yaml").read_text(encoding="utf-8")
        ),
    }
    return sha256_hex(canonical_json(payload))


def _run_id(arm: str, seed: int, config_fingerprint: str) -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    suffix = hashlib.sha256(
        f"{arm}:{seed}:{config_fingerprint}".encode("utf-8")
    ).hexdigest()[:8]
    return f"batch_{timestamp}_{arm}_s{seed}_{suffix}"


def _task_batch_id(seed: int, config_fingerprint: str) -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    suffix = hashlib.sha256(
        f"tasks_only:{seed}:{config_fingerprint}".encode("utf-8")
    ).hexdigest()[:8]
    return f"tasks_{timestamp}_s{seed}_{suffix}"


def _model_metadata(arm: str, model_name: str) -> tuple[str, str]:
    if arm in {"baseline_kw_fe", "baseline_pipeline"}:
        return "not_used", "deterministic_v1"
    if model_name == "scripted":
        return "scripted", "scripted_batch_v1"
    client = DeepSeekClient()
    return client.model, "configured_endpoint"


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _write_yaml(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def _write_json_lines(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(
            json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n"
            for row in rows
        ),
        encoding="utf-8",
    )


def _display_path(path: Path) -> Path:
    try:
        return path.relative_to(Path.cwd())
    except ValueError:
        return path


def main() -> int:
    args = _arguments()
    if args.tasks_only:
        task_batch_dir = generate_tasks(
            n=args.n,
            seed=args.seed,
            output_root=args.output_root,
            scenario_set=args.scenario_set,
        )
        relative = _display_path(task_batch_dir)
        print(f"task_batch_id={task_batch_dir.name}")
        print(f"task_dir={relative / 'tasks'}")
        total_n = args.n * len(GATE_C_SCENARIOS) if args.scenario_set else args.n
        print(f"n_tasks={total_n}")
        print("executed=false")
        return 0

    assert args.arm is not None
    run_dir, scorecard = run_batch(
        arm=args.arm,
        n=args.n,
        seed=args.seed,
        model_name=args.model,
        output_root=args.output_root,
        scenario_set=args.scenario_set,
    )
    relative = _display_path(run_dir)
    print(f"batch_id={run_dir.name}")
    print(f"run_dir={relative}")
    print(f"arm={scorecard.arm}")
    n_attempted = args.n * len(GATE_C_SCENARIOS) if args.scenario_set else args.n
    n_ok = scorecard.n_tasks.real + scorecard.n_tasks.truth
    n_error = n_attempted - n_ok
    print(f"n_tasks={n_attempted}")
    print(f"n_ok={n_ok}")
    print(f"n_error={n_error}")
    print(f"score_total={scorecard.score_total:g}")
    print(f"scorecard={relative / 'scorecard.yaml'}")
    print("ledger_chain_ok=true")
    return int(n_error > 0)


if __name__ == "__main__":
    raise SystemExit(main())

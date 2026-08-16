from __future__ import annotations

import copy
import fcntl
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


@dataclass(frozen=True)
class _CallCheckpoint:
    ledger_size: int
    pending_archive: Any | None
    owner: int


class _SessionLedger:
    """Serialize actor ledger writes with session archival."""

    def __init__(self, ledger: Any) -> None:
        self._ledger = ledger
        self._pending_archive: Any | None = None
        self._condition = threading.Condition(threading.RLock())
        self._active_calls = 0
        self._closing = False
        self._closed = False
        self._closing_owner: int | None = None
        self._failure: BaseException | None = None

    @property
    def path(self) -> Path:
        return self._ledger.path

    @property
    def closing(self) -> bool:
        with self._condition:
            return self._closing

    @property
    def closed(self) -> bool:
        with self._condition:
            return self._closed

    def begin_call(self) -> _CallCheckpoint:
        with self._condition:
            if self._closing:
                raise RuntimeError("研究会话已经进入归档终态")
            self._active_calls += 1
            ledger_size = self.path.stat().st_size if self.path.exists() else 0
            return _CallCheckpoint(
                ledger_size=ledger_size,
                pending_archive=copy.deepcopy(self._pending_archive),
                owner=threading.get_ident(),
            )

    def end_call(
        self,
        checkpoint: _CallCheckpoint,
        *,
        rollback: Callable[[], None],
    ) -> bool:
        with self._condition:
            if self._active_calls <= 0:
                raise RuntimeError("研究调用计数失衡")
            committed = not self._closing or self._closing_owner == checkpoint.owner
            if not committed:
                self._truncate(checkpoint.ledger_size)
                self._pending_archive = copy.deepcopy(checkpoint.pending_archive)
                rollback()
            self._active_calls -= 1
            if self._active_calls == 0:
                self._condition.notify_all()
            return committed

    def begin_close(self, *, from_active_call: bool = False) -> bool:
        with self._condition:
            owner = threading.get_ident() if from_active_call else None
            if self._closing:
                if from_active_call:
                    return self._closing_owner == owner and owner is not None
                while not self._closed:
                    self._condition.wait()
                if self._failure is not None:
                    raise RuntimeError("研究会话归档失败") from self._failure
                return False
            self._closing = True
            self._closing_owner = owner
            active_floor = 1 if from_active_call else 0
            while self._active_calls > active_floor:
                self._condition.wait()
            return True

    def mark_closed(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    def mark_failed(self, error: BaseException) -> None:
        with self._condition:
            self._failure = error
            self._closed = True
            self._condition.notify_all()

    def append(self, entry: Any) -> str:
        from shijie.core.schemas import EventType

        with self._condition:
            if self._closed:
                raise RuntimeError("RUN_END 后禁止追加账本事件")
            if entry.actor == "actor" and entry.event is EventType.ARCHIVE:
                if self._pending_archive is not None:
                    raise RuntimeError("一次任务只能延后一个 Actor ARCHIVE 事件")
                self._pending_archive = entry
                return "pending:actor_archive"
            return self._ledger.append(entry)

    def verify_chain(self) -> Any:
        with self._condition:
            return self._ledger.verify_chain()

    def tail(self, from_seq: int) -> Any:
        with self._condition:
            return iter(list(self._ledger.tail(from_seq)))

    def flush_archive(self) -> str:
        with self._condition:
            if self._closed:
                raise RuntimeError("RUN_END 后禁止追加账本事件")
            if self._pending_archive is None:
                raise RuntimeError("Actor 未产生待归档事件")
            entry = self._pending_archive
            self._pending_archive = None
            return self._ledger.append(entry)

    def _truncate(self, size: int) -> None:
        descriptor = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            os.ftruncate(descriptor, size)
            os.fsync(descriptor)
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)


class ResearchSession:
    """One task-bound actor runtime owned by one RPC service process."""

    def __init__(
        self,
        *,
        workdir: Path,
        run_dir: Path,
        run_id: str,
        source: str,
        task_type: str,
        task: Any,
        connector: Any,
        generator: Any,
        oracle_store: Any,
        ledger: Any,
        actor_ledger: Any,
        data_api: Any,
        runtime: Any,
        initial_materials: dict[str, Any],
    ) -> None:
        self.workdir = workdir
        self.run_dir = run_dir
        self.run_id = run_id
        self.source = source
        self.task_type = task_type
        self.task = task
        self.connector = connector
        self.generator = generator
        self.oracle_store = oracle_store
        self.ledger = ledger
        self.actor_ledger = actor_ledger
        self.data_api = data_api
        self.runtime = runtime
        self.initial_materials = copy.deepcopy(initial_materials)
        self._archive_lock = threading.Lock()
        self._archive_summary: dict[str, Any] | None = None
        self._session_ledger = (
            actor_ledger
            if isinstance(actor_ledger, _SessionLedger)
            else _SessionLedger(ledger)
        )
        self.runtime.env.ledger = self._session_ledger
        self.runtime.data_api._ledger = self._session_ledger
        self.data_api._ledger = self._session_ledger
        self.actor_ledger = self._session_ledger

    @classmethod
    def build(
        cls,
        *,
        workdir: Path,
        connector_name: str,
        task_params_json: str | None,
        task_type: str | None,
        seed: int | None,
    ) -> ResearchSession:
        from scripts import run_task as task_runner
        from shijie.actor.data_api import DataAPI
        from shijie.actor.loop import (
            _ActorRuntime,
            _is_discourse_task,
            _system_message,
        )
        from shijie.actor.skills import default_skills_root, load_catalog
        from shijie.adjudicate.oracle_store import OracleStore
        from shijie.core.environment import Environment
        from shijie.core.ledger import Ledger
        from shijie.core.schemas import EventType
        from shijie.findings.matcher import KnownFindingsMatcher
        from shijie.service.private_store import private_store_root

        if task_params_json is not None and task_type is not None:
            raise ValueError("--task-params-json 与 --task-type 不能同时使用")
        if task_params_json is None and task_type is None:
            raise ValueError("研究服务必须提供 --task-params-json 或 --task-type")
        if connector_name != "mock" and task_type is not None:
            raise ValueError(
                f"--connector {connector_name} 不支持 --task-type：真实数据没有真值标签"
            )

        resolved_seed = seed
        if resolved_seed is None:
            resolved_seed = int(
                task_runner._load_yaml(
                    task_runner.PROJECT_ROOT / "configs" / "run_default.yaml"
                )["seed"]
            )

        if task_params_json is not None:
            resolved_task_type = "real_params"
            task_params = task_runner._parse_params_json(task_params_json)
        else:
            resolved_task_type = str(task_type)
            task_params = None

        config_fingerprint = task_runner._config_fingerprint(
            task_type=resolved_task_type,
            seed=resolved_seed,
            model="dsh",
            script_path=None,
            task_params=task_params,
            connector=connector_name,
        )
        connector, generator = task_runner._build_environment(
            connector_name,
            resolved_seed,
        )
        run_id = task_runner._run_id(
            resolved_task_type,
            resolved_seed,
            config_fingerprint,
        )
        oracle_store = OracleStore(private_store_root())
        generator.run_id = run_id
        generator.oracle_store = oracle_store
        if task_params is not None:
            bundle = generator.from_params(task_params, track="real")
        else:
            bundle = generator.sample_truth(
                1,
                task_runner._truth_mix(resolved_task_type),
            )[0]
        task = bundle.public
        task_slice = generator.data_slices[task.task_id]
        task_runner._install_task_slice(connector, task, task_slice, None)
        source = (
            "taskgen_auto"
            if task.family_id
            in {
                task_runner.AUTO_ENUM_FAMILY_ID,
                task_runner.AUTO_ENUM_FINRATIO_FAMILY_ID,
                task_runner.AUTONOMOUS_DISCOVERY_FAMILY_ID,
            }
            else "manual"
        )

        run_dir = workdir / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=False)
        run_meta = {
            "run_id": run_id,
            "model_id": "dsh",
            "model_version": "dsh_rpc_v1",
            "seed": resolved_seed,
            "config_fingerprint": config_fingerprint,
            "connector_fingerprint": connector.fingerprint(),
            "connector": connector.name,
            "arm": "shijie",
            "prompt_version": task_runner._prompt_version(connector_name),
            "task_type": resolved_task_type,
            "source": source,
        }
        task_runner._write_yaml(run_dir / "run.yaml", run_meta)
        ledger = Ledger(run_dir / "ledger.jsonl", run_meta)
        task_runner._append_event(
            ledger,
            run_id=run_id,
            task_id=task.task_id,
            actor="harness",
            event=EventType.RUN_START,
            payload={
                "config_fingerprint": config_fingerprint,
                "model_id": "dsh",
                "model_resolved": "dsh",
                "seed": resolved_seed,
                "arm": "shijie",
            },
        )
        task_runner._append_event(
            ledger,
            run_id=run_id,
            task_id=task.task_id,
            actor="harness",
            event=EventType.TASK_ISSUED,
            payload={"task": task.model_dump(mode="json"), "source": source},
        )

        actor_ledger = _SessionLedger(ledger)
        data_api = DataAPI(
            connector,
            actor_ledger,
            run_id=run_id,
            task_id=task.task_id,
            actor="actor",
            max_rows=task_runner._data_api_max_rows(task, len(task_slice)),
            clock=lambda: task.issued_at,
        )
        environment = Environment(
            problem=task_runner._problem(task.family_id),
            connector=connector,
            data_api=data_api,
            task_queue=[task],
            ledger=actor_ledger,
            findings_view=KnownFindingsMatcher(),
            limits=task_runner._limits(),
        )
        skills, skill_warnings = load_catalog(default_skills_root())
        runtime = _ActorRuntime(
            environment,
            task,
            feedback_on=True,
            skills=skills,
            skill_warnings=skill_warnings,
        )
        system_message = _system_message(
            environment,
            task,
            skills,
            runtime.dataset_profile,
        )
        if _is_discourse_task(task):
            runtime.record_model_prompt(system_message)
        initial_materials = {
            "system_message": system_message,
            "task": task.model_dump(mode="json"),
            "dataset_profile": runtime.dataset_profile.as_dict(),
        }
        return cls(
            workdir=workdir,
            run_dir=run_dir,
            run_id=run_id,
            source=source,
            task_type=resolved_task_type,
            task=task,
            connector=connector,
            generator=generator,
            oracle_store=oracle_store,
            ledger=ledger,
            actor_ledger=actor_ledger,
            data_api=data_api,
            runtime=runtime,
            initial_materials=initial_materials,
        )

    @property
    def archived(self) -> bool:
        return self._session_ledger.closing

    @property
    def step_limit(self) -> int:
        return min(
            self.runtime.env.limits.max_steps_per_task,
            self.task.budget.max_steps,
        )

    def dispatch(self, call: Any) -> Any:
        checkpoint = self._session_ledger.begin_call()
        state_snapshot = self._snapshot_runtime_state()
        manifest_snapshot = copy.deepcopy(getattr(self.data_api, "_manifest", None))

        def rollback() -> None:
            self.runtime.state = state_snapshot
            if manifest_snapshot is not None:
                self.data_api._manifest = copy.deepcopy(manifest_snapshot)

        try:
            outcome = self.runtime.dispatch(call)
            if outcome.claim is not None:
                if (
                    self._archive(
                        outcome.claim,
                        from_active_call=True,
                    )
                    is None
                ):
                    outcome = None
            elif outcome.force_abstain:
                if (
                    self._archive(
                        self.runtime.forced_abstain(),
                        from_active_call=True,
                    )
                    is None
                ):
                    outcome = None
        except BaseException as exc:
            committed = self._session_ledger.end_call(
                checkpoint,
                rollback=rollback,
            )
            if not committed:
                from shijie.service.methods import SessionTerminatedError

                raise SessionTerminatedError(
                    "工具调用完成时研究会话已归档，结果已丢弃",
                    reason="SESSION_CLOSED_DURING_CALL",
                    details={"tool": str(getattr(call, "name", "unknown"))},
                ) from exc
            raise
        committed = self._session_ledger.end_call(
            checkpoint,
            rollback=rollback,
        )
        if not committed or outcome is None:
            from shijie.service.methods import SessionTerminatedError

            raise SessionTerminatedError(
                "工具调用完成时研究会话已归档，结果已丢弃",
                reason="SESSION_CLOSED_DURING_CALL",
                details={"tool": str(getattr(call, "name", "unknown"))},
            )
        return outcome

    def _snapshot_runtime_state(self) -> Any:
        snapshot = copy.copy(self.runtime.state)
        for field in (
            "specs",
            "estimates",
            "spec_panels",
            "diagnostics",
            "history",
            "loaded_skills",
        ):
            if hasattr(snapshot, field):
                setattr(snapshot, field, copy.copy(getattr(snapshot, field)))
        return snapshot

    def record_foreign_tool_call(
        self,
        *,
        tool: str,
        call_id: str,
        arguments: Any,
    ) -> dict[str, Any]:
        """把本插件之外的工具调用（`bash`/`read`/`write`/`edit`）记进研究账本。

        预注册锁装在公共域服务上，只管得住 `run_python` 要哪些列；`bash` 以 root
        运行、能读整台机器，是那道防线之外的一条明路。用户 2026-08-14 拍板：
        不封禁、不接管，**留痕并当作可裁决的事实**——封禁会让模型失去自查能力，
        接管则要连上游沙箱策略一起重写。

        归档之后一律拒绝：ARCHIVE 必须是终态，否则事后追加会让账本可被改写。
        """

        import json

        from scripts import run_task as task_runner
        from shijie.core.schemas import EventType

        with self._archive_lock:
            if self._archive_summary is not None:
                raise RuntimeError("归档后禁止追加账本事件")
        boundary_breached = (
            getattr(self.task, "family_id", None)
            == task_runner.AUTONOMOUS_DISCOVERY_FAMILY_ID
            and self.runtime.state.prereg is None
        )
        if boundary_breached:
            self.runtime.state.pre_result_boundary_breached = True
        task_runner._append_event(
            self.ledger,
            run_id=self.run_id,
            task_id=self.task.task_id,
            actor="harness",
            event=EventType.EXEC,
            payload={
                "tool": tool,
                "origin": "foreign",
                "call_id": call_id,
                "status": "observed",
                # 参数原样入账才有裁决价值；不可序列化时退成字符串而不是丢掉。
                "arguments": json.loads(json.dumps(arguments, default=str)),
                "prereg": self.runtime.state.prereg is not None,
                "pre_result_boundary_breached": boundary_breached,
            },
        )
        return {"ok": True, "recorded": tool}

    def close(self) -> dict[str, Any]:
        owns_close = self._session_ledger.begin_close()
        try:
            with self._archive_lock:
                if self._archive_summary is not None:
                    return copy.deepcopy(self._archive_summary)
                if not owns_close:
                    raise RuntimeError("研究会话已终止，但归档摘要不可用")
                claim = self.runtime.forced_abstain()
                return self._archive_locked(claim)
        except BaseException as exc:
            self._session_ledger.mark_failed(exc)
            raise

    def _archive(
        self,
        claim: Any,
        *,
        from_active_call: bool = False,
    ) -> dict[str, Any] | None:
        if not self._session_ledger.begin_close(from_active_call=from_active_call):
            return None
        try:
            with self._archive_lock:
                if self._archive_summary is not None:
                    return copy.deepcopy(self._archive_summary)
                return self._archive_locked(claim)
        except BaseException as exc:
            self._session_ledger.mark_failed(exc)
            raise

    def _archive_locked(self, claim: Any) -> dict[str, Any]:
        from scripts import run_task as task_runner
        from shijie.adjudicate.adjudicator import DualTrackAdjudicator
        from shijie.adjudicate.scorer import Scorer
        from shijie.core.schemas import EventType

        private = self.oracle_store.load_private(self.run_id, self.task.task_id)
        verdict = DualTrackAdjudicator().adjudicate(claim, private, self.ledger)
        forced_archive = any(
            caveat.type == "forced_archive" for caveat in claim.result.caveats
        )
        score = (
            Scorer().score(
                claim,
                private.truth,
                forced_archive=forced_archive,
            )
            if private.truth is not None
            else 0.0
        )
        task_runner._append_event(
            self.ledger,
            run_id=self.run_id,
            task_id=self.task.task_id,
            actor="harness",
            event=EventType.VERDICT,
            payload={
                "claim_id": claim.claim_id,
                "verdict": verdict.model_dump(mode="json", by_alias=True),
            },
        )
        propose_seq = next(
            entry.seq
            for entry in self.ledger.tail(0)
            if entry.event is EventType.PROPOSE
        )
        score_seq = self.ledger.verify_chain().checked_entries
        archive_seq = score_seq + 1
        scorecard, scorecard_row = task_runner._scorecard(
            run_id=self.run_id,
            claim=claim,
            verdict=verdict,
            score=score,
            seq_range=(propose_seq, archive_seq),
            effect_type=(
                private.truth.effect_type.value if private.truth is not None else None
            ),
            trap_type=(
                private.truth.trap_type.value
                if private.truth is not None and private.truth.trap_type is not None
                else None
            ),
        )
        task_runner._append_event(
            self.ledger,
            run_id=self.run_id,
            task_id=self.task.task_id,
            actor="harness",
            event=EventType.SCORE,
            payload={
                "claim_id": claim.claim_id,
                "scorecard_row": scorecard_row,
            },
        )
        self.actor_ledger.flush_archive()
        task_runner._append_event(
            self.ledger,
            run_id=self.run_id,
            task_id=self.task.task_id,
            actor="harness",
            event=EventType.RUN_END,
            payload={
                "claim_id": claim.claim_id,
                "status": "complete",
                "model_resolved": "dsh",
            },
        )
        self._session_ledger.mark_closed()
        chain_report = self.ledger.verify_chain()
        if not chain_report.ok:
            raise RuntimeError("RunRecord 账本链校验失败")
        task_runner._archive_runrecord(
            run_dir=self.run_dir,
            task=self.task,
            claim=claim,
            verdict=verdict,
            scorecard=scorecard,
            scorecard_row=scorecard_row,
            data_api=self.data_api,
            ledger=self.ledger,
            promotion=self.runtime.env.promotion,
        )
        self._archive_summary = {
            "ok": True,
            "status": "archived",
            "run_id": self.run_id,
            "run_directory": f"runs/{self.run_dir.name}",
            "task_id": self.task.task_id,
            "claim_id": claim.claim_id,
            "forced": forced_archive,
            "ledger_chain_ok": True,
        }
        return copy.deepcopy(self._archive_summary)


__all__ = ["ResearchSession"]

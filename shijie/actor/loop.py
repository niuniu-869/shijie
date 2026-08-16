from __future__ import annotations

import copy
import hashlib
import json
import re
import tempfile
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any, Callable

import pandas as pd
from pydantic import BaseModel, ValidationError

from shijie.actor.data_api import DataAPI
from shijie.actor.feedback import (
    FeedbackIsolationError,
    build_diagnostics_required_feedback,
    build_feedback,
    feedback_message,
)
from shijie.actor.model_client import ModelClient, ToolCall
from shijie.actor.skills import (
    MAX_SKILL_BODY_CHARS,
    Skill,
    default_skills_root,
    load_catalog,
    render_catalog,
)
from shijie.actor.tools import TOOL_SCHEMAS
from shijie.compile.claim_compiler import ClaimCompiler, CompileError
from shijie.discovery.promotion import PromotionGate
from shijie.core.environment import Environment
from shijie.core.hashing import canonical_json
from shijie.core.schemas import (
    CannotIdentifyReason,
    Caveat,
    Claim,
    ClaimDraft,
    ClaimResult,
    DiagResult,
    DraftResult,
    EventType,
    FiveValue,
    IdeaCard,
    LedgerEntry,
    Level,
    Novelty,
    Preregistration,
    Spec,
    TaskPublic,
    TopicCell,
)
from shijie.findings.matcher import KnownFindingsMatcher
from shijie.findings.store import KnownFindingsStore
from shijie.metrics.diagnostics import (
    multiple_testing,
    negative_control,
    placebo,
    pre_trend,
    wild_cluster_bootstrap,
)
from shijie.metrics.estimate import estimate, sample_filter_columns
from shijie.metrics.multiplicity import (
    benjamini_hochberg,
    main_hypothesis_family,
)
from shijie.metrics.speccurve import run_spec_curve
from shijie.sandbox.executor import SubprocessExecutor
from shijie.sandbox.workspace import new_workspace
from shijie.connectors.profile import DatasetProfile
from shijie.connectors.profile import ColumnRole


PROMPT_VERSION = "actor_system_v7"
prompt_version = PROMPT_VERSION
_ACTOR_FORBIDDEN_TERMS = ("track", "truth", "dgp", "oracle")
_PROMPT_PATH = Path(__file__).parent / "prompts" / "actor_system.md"
# 真实语料族的单一来源在 shijie/core/diagnostics.py：那里同时定义了各族的必做识别诊断集，
# 裁决器（prereg_ok）与本文件必须读同一份，否则两侧口径会各自漂移。
from shijie.core.diagnostics import (  # noqa: E402
    _REAL_CORPUS_FAMILY_IDS,
    required_identification_diagnostics,
)

_STAGGERED_ESTIMATORS = frozenset({"callaway_santanna", "sun_abraham"})
_DEFAULT_COMPILE_DETAIL = "请根据编译器返回的制度要求修订"
_SPEC_PATH_DETAIL_FIELDS = frozenset(
    {"main_spec_id", "spec_path", "estimated_spec_ids"}
)
_AUTONOMOUS_DISCOVERY_FAMILY_ID = "autonomous_discovery_v1"
_IDEA_CARD_ARGUMENT_FIELDS = (
    "motivation",
    "population",
    "contribution",
    "falsification",
    "idea_source",
)
_SAFE_SPEC_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", re.ASCII)


@dataclass(slots=True)
class _DispatchOutcome:
    content: dict[str, Any]
    correction: dict[str, Any] | None = None
    feedback: dict[str, Any] | None = None
    claim: Claim | None = None
    force_abstain: bool = False


@dataclass(slots=True)
class _ActorState:
    claim_id: str | None = None
    prereg: Preregistration | None = None
    specs: dict[str, Spec] = field(default_factory=dict)
    estimates: dict[str, Any] = field(default_factory=dict)
    spec_panels: dict[str, pd.DataFrame] = field(default_factory=dict)
    main_spec_id: str | None = None
    latest_panel: pd.DataFrame | None = None
    diagnostics: dict[str, Any] = field(default_factory=dict)
    revisions: int = 0
    history: list[str] = field(default_factory=list)
    last_error_signature: tuple[str, str, str] | None = None
    consecutive_error_count: int = 0
    pre_result_boundary_breached: bool = False
    query_panel_attempts: int = 0
    loaded_skills: list[str] = field(default_factory=list)

    @property
    def latest_spec(self) -> Spec | None:
        return next(reversed(self.specs.values()), None)

    @property
    def latest_estimate(self) -> Any | None:
        return next(reversed(self.estimates.values()), None)


def run_actor(
    env: Environment,
    task: TaskPublic,
    model: ModelClient,
    feedback_on: bool = True,
) -> Claim:
    """运行单任务裸 while-loop，并只返回已经归档的 Claim。"""

    skills, skill_warnings = load_catalog(default_skills_root())
    runtime = _ActorRuntime(
        env,
        task,
        feedback_on=feedback_on,
        skills=skills,
        skill_warnings=skill_warnings,
    )
    messages = [_system_message(env, task, skills, runtime.dataset_profile)]
    if _is_discourse_task(task):
        runtime.record_model_prompt(messages[0])
    max_steps = min(env.limits.max_steps_per_task, task.budget.max_steps)
    tool_schemas = _actor_tool_schemas()

    for step in range(max_steps):
        try:
            response = model.chat(messages, tool_schemas)
        except Exception as exc:
            correction = {
                "code": "model_response_error",
                "instruction": f"模型响应不可用，请继续给出合法工具调用：{type(exc).__name__}",
            }
            messages.append(_correction_message(correction))
            continue

        if response.tool_call is None:
            if response.text:
                messages.append(
                    _safe_message({"role": "assistant", "content": response.text})
                )
            correction = {
                "code": "tool_call_required",
                "instruction": "本轮必须选择一个已声明工具，不能只返回文字。",
            }
            messages.append(_correction_message(correction))
            continue

        call_id = f"call_{step:04d}"
        messages.append(_assistant_tool_call(response.tool_call, call_id))
        outcome = runtime.dispatch(response.tool_call)
        messages.append(
            _tool_result_message(
                response.tool_call.name,
                call_id,
                outcome.content,
            )
        )

        if outcome.correction is not None:
            messages.append(_correction_message(outcome.correction))
        if outcome.feedback is not None:
            messages.append(_safe_message(feedback_message(outcome.feedback)))
        if outcome.claim is not None:
            _assert_messages_isolated(messages)
            return outcome.claim
        if outcome.force_abstain:
            claim = runtime.forced_abstain()
            _assert_messages_isolated(messages)
            return claim

        if (
            response.tool_call.name == "query_panel"
            and runtime.state.query_panel_attempts in (3, 5)
        ):
            strength = (
                "字段探索已足够。"
                if runtime.state.query_panel_attempts == 3
                else "已多次查询，必须停止。"
            )
            if runtime.needs_design_skill:
                next_action = "先从目录加载一份 design 族说明书，再进入阶段 A。"
            elif runtime.state.prereg is None:
                next_action = "现在执行 propose_claim → register_spec → estimate。"
            elif not runtime.state.specs:
                next_action = "已有预注册，现在执行 register_spec → estimate。"
            elif not runtime.state.estimates:
                next_action = "规格已注册，现在立即执行 estimate。"
            else:
                next_action = "已有正式估计，现在运行必要诊断并 finalize_claim。"
            messages.append(
                _correction_message(
                    {
                        "code": "query_budget_reminder",
                        "instruction": (
                            f"{strength}{_query_budget_guidance(task)}{next_action}"
                        ),
                    }
                )
            )

        if step in (6, 12, 18) and runtime.state.prereg is None:
            escalation = {
                6: "停止 query_panel。",
                12: "再次提醒：停止 query_panel。",
                18: "强制阶段提醒：停止 query_panel。",
            }[step]
            skill_instruction = (
                "先从目录加载一份 design 族说明书；"
                if runtime.needs_design_skill
                else ""
            )
            messages.append(
                _correction_message(
                    {
                        "code": "propose_claim_reminder",
                        "instruction": (
                            f"{escalation}{skill_instruction}你不需要拉全部数据——"
                            "estimate 会在完整面板上算回归。现在立刻 propose_claim，"
                            "然后 register_spec→estimate。"
                        ),
                    }
                )
            )
        if step in (10, 16, 24) and not runtime.state.estimates:
            messages.append(
                _correction_message(
                    {
                        "code": "formal_estimate_reminder",
                        "instruction": "尚无正式估计。别再查询，立即 register_spec 再 estimate（它返回 beta、se、p）。",
                    }
                )
            )

        _assert_messages_isolated(messages)

    claim = runtime.forced_abstain()
    _assert_messages_isolated(messages)
    return claim


class _ActorRuntime:
    def __init__(
        self,
        env: Environment,
        task: TaskPublic,
        *,
        feedback_on: bool,
        skills: list[Skill],
        skill_warnings: list[str],
    ) -> None:
        self.env = env
        self.task = task
        self.feedback_on = feedback_on
        self.state = _ActorState()
        self.run_id = self._run_id()
        self.data_api = self._data_api()
        self.executor = SubprocessExecutor()
        self.compiler = ClaimCompiler()
        self.skills = {skill.name: skill for skill in skills}
        self.dataset_profile = env.connector.dataset_profile()
        self._append(
            EventType.EXEC,
            {
                "tool": "dataset_profile",
                "status": "prepared",
                "dataset_id": self.dataset_profile.dataset_id,
                "sha256": self.dataset_profile.sha256(),
                "rows": self.dataset_profile.rows,
                "entities": self.dataset_profile.entities,
                "periods": self.dataset_profile.periods,
            },
        )
        if skill_warnings:
            self._append(
                EventType.EXEC,
                {
                    "tool": "load_skills",
                    "status": "warning",
                    "warnings": skill_warnings,
                },
            )

    @property
    def needs_design_skill(self) -> bool:
        if not any(skill.family == "design" for skill in self.skills.values()):
            return False
        return not any(
            self.skills[name].family == "design" for name in self.state.loaded_skills
        )

    def record_model_prompt(self, message: dict[str, Any]) -> None:
        """只为需要公开数据缺陷的新族记录模型实际收到的初始材料。"""

        self._append(
            EventType.EXEC,
            {
                "tool": "model_prompt",
                "status": "prepared",
                "message": message,
            },
        )

    def dispatch(self, call: ToolCall) -> _DispatchOutcome:
        handlers: dict[str, Callable[[dict[str, Any]], _DispatchOutcome]] = {
            "skill": self._skill,
            "list_data": self._list_data,
            "query_panel": self._query_panel,
            "read_documents": self._read_documents,
            "run_python": self._run_python,
            "register_spec": self._register_spec,
            "estimate": self._estimate,
            "run_speccurve": self._run_speccurve,
            "run_diagnostics": self._run_diagnostics,
            "search_known_findings": self._search_known_findings,
            "propose_claim": self._propose_claim,
            "finalize_claim": self._finalize_claim,
        }
        handler = handlers.get(call.name)
        if handler is None:
            self._append(
                EventType.EXEC,
                {
                    "tool": call.name,
                    "status": "rejected",
                    "reason": "unknown_tool",
                },
            )
            correction = {
                "code": "unknown_tool",
                "instruction": (
                    "工具名不在白名单中，请从已声明的 "
                    f"{len(TOOL_SCHEMAS)} 个工具中选择。"
                ),
            }
            self._nudge_repeated_error(
                call.name,
                correction["code"],
                correction["instruction"],
                correction,
            )
            return _DispatchOutcome(
                content={"ok": False, "correction": correction},
                correction=correction,
            )

        event = _TOOL_EVENTS[call.name]
        special = {
            "skill",
            "propose_claim",
            "register_spec",
            "finalize_claim",
        }
        if call.name not in special:
            self._record_attempt(event, call)

        try:
            outcome = handler(dict(call.arguments))
            if outcome.correction is None:
                self._clear_error_streak()
            else:
                self._nudge_repeated_error(
                    call.name,
                    outcome.correction["code"],
                    outcome.correction["instruction"],
                    outcome.correction,
                )
            return outcome
        except Exception as exc:
            self._append(
                event,
                {
                    "claim_id": self._attempt_claim_id(),
                    "tool": call.name,
                    "status": "error",
                    "error": {
                        "type": type(exc).__name__,
                        "message": str(exc),
                    },
                },
            )
            correction = {
                "code": "tool_execution_error",
                "instruction": (
                    f"工具执行未完成，请修正参数或前置步骤：{type(exc).__name__}: {exc}"
                ),
            }
            self._nudge_repeated_error(
                call.name,
                type(exc).__name__,
                str(exc),
                correction,
            )
            return _DispatchOutcome(
                content={"ok": False, "correction": correction},
                correction=correction,
            )

    def _skill(self, arguments: dict[str, Any]) -> _DispatchOutcome:
        name = str(arguments.get("name", ""))
        skill = self.skills.get(name)
        available = list(self.skills)
        if skill is None:
            self._append(
                EventType.EXEC,
                {
                    "tool": "skill",
                    "status": "rejected",
                    "reason": "unknown_skill",
                    "requested": name,
                    "available": available,
                },
            )
            correction = {
                "code": "unknown_skill",
                "instruction": "说明书名称不存在，请从 available 列表中重选。",
                "available": available,
            }
            return _DispatchOutcome(
                content={"ok": False, "correction": correction},
                correction=correction,
            )

        if len(self.state.loaded_skills) >= 6:
            self._append(
                EventType.EXEC,
                {
                    "tool": "skill",
                    "status": "rejected",
                    "reason": "skill_limit_reached",
                    "requested": name,
                    "loaded": list(self.state.loaded_skills),
                },
            )
            instruction = "已达上限，用你已加载的方法开工。"
            correction = {
                "code": "skill_limit_reached",
                "instruction": instruction,
                "loaded": list(self.state.loaded_skills),
            }
            return _DispatchOutcome(
                content={"ok": False, "correction": correction},
                correction=correction,
            )

        truncated = len(skill.body) > MAX_SKILL_BODY_CHARS
        body = skill.body[:MAX_SKILL_BODY_CHARS]
        if truncated:
            body += "\n\n[说明：正文超过 40,000 字符，已截断。]"
        self.state.loaded_skills.append(skill.name)
        self._append(
            EventType.SKILL,
            {
                "skill": skill.name,
                "sha256": skill.body_sha256,
                "chars": len(skill.body),
                "returned_chars": min(len(skill.body), MAX_SKILL_BODY_CHARS),
                "truncated": truncated,
            },
        )
        return self._ok(body)

    def _list_data(self, arguments: dict[str, Any]) -> _DispatchOutcome:
        del arguments
        tables = self.data_api.list_tables()
        schemas = [asdict(self.data_api.table_schema(table)) for table in tables]
        return self._ok({"tables": tables, "schemas": schemas})

    def _query_panel(self, arguments: dict[str, Any]) -> _DispatchOutcome:
        boundary = self._autonomous_pre_result_boundary(
            list(arguments["variables"]),
            tool="query_panel",
            event=EventType.QUERY,
        )
        if boundary is not None:
            return boundary
        result = self.data_api.fetch_panel(
            unit=arguments.get("unit", "firm_year"),
            variables=list(arguments["variables"]),
            year_range=tuple(arguments["year_range"]),
            filters=arguments.get("filters") or {},
        )
        self.state.latest_panel = result.df.copy(deep=True)
        return self._ok(
            {
                "n_rows": len(result.df),
                "columns": list(result.df.columns),
                "preview": result.df.head(12).to_dict(orient="records"),
                "manifest_entry": _jsonable(result.manifest_entry),
            }
        )

    def _read_documents(self, arguments: dict[str, Any]) -> _DispatchOutcome:
        batch = self.data_api.fetch_documents(
            doc_type=arguments["doc_type"],
            entity_ids=arguments.get("entity_ids"),
            year_range=tuple(arguments["year_range"]),
        )
        return self._ok(
            {
                "documents": [document.as_dict() for document in batch.documents],
                "caveats": batch.caveats,
                "limits": batch.limits,
            }
        )

    def _run_python(self, arguments: dict[str, Any]) -> _DispatchOutcome:
        raw_inputs = dict(arguments.get("inputs") or {})
        requested_columns = self._run_python_columns(
            raw_inputs.pop("panel_columns", None)
        )
        task_xy = self._task_xy()
        boundary = self._autonomous_pre_result_boundary(
            requested_columns,
            tool="run_python",
            event=EventType.EXEC,
        )
        if boundary is not None:
            return boundary
        if (
            self.state.prereg is None
            and task_xy is not None
            and (
                requested_columns is None
                or self._contains_task_xy(requested_columns, task_xy)
            )
        ):
            return self._reject_prereg_python_peek(task_xy)

        input_paths = {
            str(name): self._allowed_input_path(value)
            for name, value in raw_inputs.items()
        }
        if self.state.prereg is None and task_xy is not None:
            for path in input_paths.values():
                columns = self._parquet_columns(path)
                if columns is not None and self._contains_task_xy(columns, task_xy):
                    return self._reject_prereg_python_peek(task_xy)

        panel_temp: tempfile.TemporaryDirectory[str] | None = None
        result = None
        try:
            if "panel.parquet" not in input_paths:
                panel_temp = new_workspace("shijie-panel-")
                panel_path = Path(panel_temp.name) / "panel.parquet"
                panel = self._run_python_panel(requested_columns)
                if (
                    self.state.prereg is None
                    and task_xy is not None
                    and self._contains_task_xy(panel.columns, task_xy)
                ):
                    return self._reject_prereg_python_peek(task_xy)
                panel.to_parquet(panel_path, index=False)
                input_paths["panel.parquet"] = panel_path

            runtime_inputs = {name: name for name in input_paths}
            code = (
                f"inputs = {json.dumps(runtime_inputs, ensure_ascii=False, sort_keys=True)}\n"
                f"{arguments['code']}"
            )
            result = self.executor.run(
                code,
                inputs=input_paths,
                timeout_s=self.env.limits.max_exec_seconds,
            )
            payload = {
                "exit_code": result.exit_code,
                "stdout": result.stdout,
                "stderr": result.stderr,
                "artifacts": sorted(result.artifacts),
            }
            self._append(
                EventType.EXEC,
                {
                    "claim_id": self.state.claim_id,
                    "tool": "run_python",
                    "status": "completed",
                    "result": payload,
                },
            )
            return self._ok(payload)
        finally:
            if result is not None:
                result.cleanup()
            if panel_temp is not None:
                panel_temp.cleanup()

    def _propose_claim(self, arguments: dict[str, Any]) -> _DispatchOutcome:
        if self.state.prereg is not None:
            self._record_rejection(
                EventType.PROPOSE,
                "propose_claim",
                "prereg_locked",
            )
            return self._correction(
                "prereg_locked",
                "预注册已经锁定；保留原预注册并在当前 claim 上新增修订。",
            )

        idea_values = {
            field: arguments.get(field) for field in _IDEA_CARD_ARGUMENT_FIELDS
        }
        supplied_idea_fields = [
            field
            for field, value in idea_values.items()
            if isinstance(value, str) and value.strip()
        ]
        if self.task.family_id == _AUTONOMOUS_DISCOVERY_FAMILY_ID and len(
            supplied_idea_fields
        ) != len(_IDEA_CARD_ARGUMENT_FIELDS):
            missing = [
                field
                for field in _IDEA_CARD_ARGUMENT_FIELDS
                if field not in supplied_idea_fields
            ]
            self._record_rejection(
                EventType.PROPOSE,
                "propose_claim",
                "idea_card_required",
            )
            return self._correction(
                "idea_card_required",
                "自主发现任务必须先提交完整 IdeaCard，再冻结研究主张。",
                missing_fields=missing,
            )
        if supplied_idea_fields and len(supplied_idea_fields) != len(
            _IDEA_CARD_ARGUMENT_FIELDS
        ):
            missing = [
                field
                for field in _IDEA_CARD_ARGUMENT_FIELDS
                if field not in supplied_idea_fields
            ]
            return self._correction(
                "idea_card_incomplete",
                "IdeaCard 字段必须全部提供或全部省略。",
                missing_fields=missing,
            )

        if self.task.family_id == _AUTONOMOUS_DISCOVERY_FAMILY_ID:
            roles = {column.name: column.role for column in self.dataset_profile.columns}
            requested_x = str(arguments.get("x", ""))
            requested_y = str(arguments.get("y", ""))
            if roles.get(requested_x) is not ColumnRole.TREATMENT:
                self._record_rejection(
                    EventType.PROPOSE,
                    "propose_claim",
                    "idea_card_invalid_treatment_role",
                )
                return self._correction(
                    "idea_card_invalid_treatment_role",
                    "自主发现 IdeaCard 的 X 必须来自当前关系面板 role=treatment 的字段。",
                    requested_x=requested_x,
                    available_treatments=sorted(
                        name
                        for name, role in roles.items()
                        if role is ColumnRole.TREATMENT
                    ),
                )
            if roles.get(requested_y) is not ColumnRole.OUTCOME:
                self._record_rejection(
                    EventType.PROPOSE,
                    "propose_claim",
                    "idea_card_invalid_outcome_role",
                )
                return self._correction(
                    "idea_card_invalid_outcome_role",
                    "自主发现 IdeaCard 的 Y 必须来自当前关系面板 role=outcome 的字段。",
                    requested_y=requested_y,
                    available_outcomes=sorted(
                        name
                        for name, role in roles.items()
                        if role is ColumnRole.OUTCOME
                    ),
                )
            topic_cell_payload = self.task.params.get("topic_cell")
            if topic_cell_payload is not None:
                topic_cell = TopicCell.model_validate(topic_cell_payload)
                if requested_x not in topic_cell.allowed_treatments:
                    self._record_rejection(
                        EventType.PROPOSE,
                        "propose_claim",
                        "idea_card_off_topic_treatment",
                    )
                    return self._correction(
                        "idea_card_off_topic_treatment",
                        "IdeaCard 的 X 超出本题冻结的研究单元格。",
                        requested_x=requested_x,
                        allowed_treatments=topic_cell.allowed_treatments,
                        topic_cell_id=topic_cell.cell_id,
                    )
                if requested_y not in topic_cell.allowed_outcomes:
                    self._record_rejection(
                        EventType.PROPOSE,
                        "propose_claim",
                        "idea_card_off_topic_outcome",
                    )
                    return self._correction(
                        "idea_card_off_topic_outcome",
                        "IdeaCard 的 Y 超出本题冻结的研究单元格。",
                        requested_y=requested_y,
                        allowed_outcomes=topic_cell.allowed_outcomes,
                        topic_cell_id=topic_cell.cell_id,
                    )
                requested_direction = str(arguments.get("expected_direction", ""))
                if requested_direction != topic_cell.expected_direction:
                    self._record_rejection(
                        EventType.PROPOSE,
                        "propose_claim",
                        "idea_card_topic_direction_mismatch",
                    )
                    return self._correction(
                        "idea_card_topic_direction_mismatch",
                        "IdeaCard 的预期方向与冻结的研究单元格不一致。",
                        requested_direction=requested_direction,
                        expected_direction=topic_cell.expected_direction,
                        topic_cell_id=topic_cell.cell_id,
                    )

        claim_id = str(
            arguments.get("claim_id")
            or f"c_{hashlib.sha256(self.task.task_id.encode()).hexdigest()[:12]}"
        )
        idea = None
        if supplied_idea_fields:
            idea_material = canonical_json(
                {
                    "task_id": self.task.task_id,
                    "hypothesis": arguments["hypothesis"],
                    "x": arguments["x"],
                    "y": arguments["y"],
                    "expected_direction": arguments["expected_direction"],
                    **{
                        field: str(idea_values[field]).strip()
                        for field in _IDEA_CARD_ARGUMENT_FIELDS
                    },
                }
            )
            idea = IdeaCard(
                idea_id=f"idea_{hashlib.sha256(idea_material).hexdigest()[:12]}",
                motivation=str(idea_values["motivation"]).strip(),
                population=str(idea_values["population"]).strip(),
                contribution=str(idea_values["contribution"]).strip(),
                falsification=str(idea_values["falsification"]).strip(),
                idea_source=str(idea_values["idea_source"]).strip(),
                created_without_joint_xy_access=True,
            )
        prereg = Preregistration(
            hypothesis=arguments["hypothesis"],
            x_concept=arguments["x"],
            y_concept=arguments["y"],
            expected_direction=arguments["expected_direction"],
            planned_design=arguments["planned_design"],
            planned_main_spec=arguments.get(
                "planned_main_spec",
                arguments["planned_design"],
            ),
            planned_diagnostics=list(arguments.get("planned_diagnostics", [])),
            registered_at_seq=self._next_seq(),
            idea=idea,
        )
        proposed = {
            "claim_id": claim_id,
            "version": 1,
            "prereg": prereg.model_dump(mode="json"),
        }
        self._append(EventType.PROPOSE, {"claim": proposed})
        self.state.claim_id = claim_id
        self.state.prereg = prereg
        register_hash = self._append(
            EventType.REGISTER,
            {"claim": proposed},
        )
        self.state.history.append(register_hash)
        return self._ok(
            {
                "claim_id": claim_id,
                "version": 1,
                "prereg_locked": True,
            }
        )

    def _register_spec(self, arguments: dict[str, Any]) -> _DispatchOutcome:
        if self.state.claim_id is None:
            self._record_rejection(
                EventType.SPEC,
                "register_spec",
                "propose_required",
            )
            return self._correction(
                "propose_required",
                "注册规格前先调用 propose_claim 建立并锁定预注册。",
            )
        if len(self.state.specs) >= self.env.limits.max_specs:
            self._record_rejection(
                EventType.SPEC,
                "register_spec",
                "spec_limit_reached",
            )
            return self._correction(
                "spec_limit_reached",
                "规格数量已到上限，请用现有证据完成结论。",
            )

        supplied_claim_id = arguments.get("claim_id")
        if supplied_claim_id not in (None, self.state.claim_id):
            self._record_rejection(
                EventType.SPEC,
                "register_spec",
                "claim_id_locked",
            )
            return self._correction(
                "claim_id_locked",
                "规格必须归属当前已预注册 claim。",
            )

        spec_id = str(
            arguments.get("spec_id")
            or f"s_{len(self.state.specs) + 1:04d}_{self.state.claim_id[-6:]}"
        )
        if spec_id in self.state.specs:
            self._record_rejection(
                EventType.SPEC,
                "register_spec",
                "duplicate_spec_id",
            )
            return self._correction(
                "duplicate_spec_id",
                "spec_id 已存在；新规格必须使用新标识。",
            )

        estimator = str(arguments["estimator"])
        supplied_cohort = arguments.get("cohort")
        cohort = (
            supplied_cohort.strip()
            if isinstance(supplied_cohort, str) and supplied_cohort.strip()
            else None
        )
        if estimator in _STAGGERED_ESTIMATORS and cohort is None:
            self._record_rejection(
                EventType.SPEC,
                "register_spec",
                "cohort_required",
            )
            return self._correction(
                "cohort_required",
                "交错 DiD 需要 cohort：它必须是标明每个个体首次被处理年份的列。"
                "请从 dataset profile 里找 variation=staggered_event 的列，"
                "补入 cohort 后重新注册规格。",
                estimator=estimator,
                required_variation="staggered_event",
            )

        transform = arguments.get("transform") or {}
        prereg = self.state.prereg
        requested_role = arguments.get("role")
        if requested_role is None:
            if (
                self._explicit_main_spec_id() is None
                and prereg is not None
                and (
                    arguments["x"] == prereg.x_concept
                    and arguments["y"] == prereg.y_concept
                )
            ):
                role = "main"
            elif prereg is not None and arguments["y"] != prereg.y_concept:
                role = "negative_control"
            else:
                role = "robustness"
        else:
            role = str(requested_role)
        current_main_spec_id = self._explicit_main_spec_id()
        if role == "main" and current_main_spec_id is not None:
            self._record_rejection(
                EventType.SPEC,
                "register_spec",
                "duplicate_main_spec",
            )
            return self._correction(
                "duplicate_main_spec",
                "每个 claim 只能注册一个 role=main 的主规格。",
                main_spec_id=current_main_spec_id,
            )
        if (
            role == "main"
            and prereg is not None
            and (
                arguments["x"] != prereg.x_concept or arguments["y"] != prereg.y_concept
            )
        ):
            self._record_rejection(
                EventType.SPEC,
                "register_spec",
                "main_spec_protocol_mismatch",
            )
            return self._correction(
                "main_spec_protocol_mismatch",
                "role=main 的 X/Y 必须与冻结的 IdeaCard/预注册一致。",
                expected_x=prereg.x_concept,
                expected_y=prereg.y_concept,
            )
        spec = Spec(
            spec_id=spec_id,
            claim_id=self.state.claim_id,
            role=role,
            estimator=estimator,
            y=arguments["y"],
            x=arguments["x"],
            controls=list(arguments.get("controls", [])),
            fe=list(arguments.get("fe", [])),
            cluster=arguments["cluster"],
            cohort=cohort,
            sample_filter=str(arguments.get("sample_filter", "")),
            window=self._task_window(),
            transform={"winsorize": float(transform.get("winsorize", 0.0))},
            seed=int(arguments.get("seed", self._stable_seed(spec_id))),
            registered_at_seq=self._next_seq(),
        )
        self._append(
            EventType.SPEC,
            {"spec": spec.model_dump(mode="json")},
        )
        self.state.specs[spec_id] = spec
        if spec.role == "main":
            self.state.main_spec_id = spec_id
        return self._ok({"spec_id": spec_id, "spec": spec.model_dump(mode="json")})

    def _estimate(self, arguments: dict[str, Any]) -> _DispatchOutcome:
        spec_id = str(arguments.get("spec_id", ""))
        spec = self.state.specs.get(spec_id)
        if spec is None:
            return self._correction(
                "registered_spec_required",
                "estimate 只能执行当前 claim 已用 register_spec 登记的 spec_id。",
            )
        if (
            self.task.family_id == _AUTONOMOUS_DISCOVERY_FAMILY_ID
            and spec.role != "main"
            and self._explicit_main_spec_id() not in self.state.estimates
        ):
            return self._correction(
                "main_estimate_must_be_first",
                "自主发现任务必须先完成 role=main 的正式主回归，再运行其他规格。",
                main_spec_id=self._explicit_main_spec_id(),
            )
        panel = self._spec_panel(spec)
        if spec.estimator in _STAGGERED_ESTIMATORS:
            if not spec.cohort:
                return self._correction(
                    "cohort_required",
                    "交错 DiD 需要 cohort。请重新 register_spec，"
                    "并从 dataset profile 里找 variation=staggered_event 的列。",
                    estimator=spec.estimator,
                    required_variation="staggered_event",
                )
            cohorts = self._eligible_staggered_cohorts(spec, panel)
            if cohorts is not None and len(cohorts) < 2:
                actual_count = len(cohorts)
                required_count = 2
                self._append(
                    EventType.ESTIMATE,
                    {
                        "claim_id": self.state.claim_id,
                        "spec_id": spec_id,
                        "tool": "estimate",
                        "status": "rejected",
                        "reason": "insufficient_staggered_cohorts",
                        "actual_cohort_count": actual_count,
                        "required_cohort_count": required_count,
                    },
                )
                return self._correction(
                    "insufficient_staggered_cohorts",
                    f"当前规格实际只有 {actual_count} 个有处理后观测的处理队列，"
                    f"但 {spec.estimator} 至少要求 {required_count} 个，不能放宽下限。"
                    "若只有一个共同实施期，改用 design-event-study；"
                    "若没有可用队列，改为 cannot_identify，"
                    "或用 design-panel-fe-ols 只报条件相关。",
                    estimator=spec.estimator,
                    actual_cohort_count=actual_count,
                    required_cohort_count=required_count,
                )
        try:
            result = estimate(spec, panel)
        except ValueError as exc:
            if spec.estimator not in _STAGGERED_ESTIMATORS:
                raise
            self._append(
                EventType.ESTIMATE,
                {
                    "claim_id": self.state.claim_id,
                    "spec_id": spec_id,
                    "tool": "estimate",
                    "status": "rejected",
                    "reason": "staggered_estimator_invalid",
                    "message": str(exc),
                },
            )
            return self._correction(
                "staggered_estimator_invalid",
                f"交错 DiD 规格无法估计：{exc}。"
                "请按 design-did-staggered 重查队列、对照和共同支持；"
                "不满足时换用可识别的设计或改为 cannot_identify。",
                estimator=spec.estimator,
                error=str(exc),
            )
        self.state.estimates[spec_id] = result
        payload = {
            "claim_id": self.state.claim_id,
            "spec_id": spec_id,
            "tool": "estimate",
            "status": "completed",
            "result": result.model_dump(mode="json"),
        }
        self._append(EventType.ESTIMATE, payload)
        return self._ok(payload["result"])

    def _run_speccurve(self, arguments: dict[str, Any]) -> _DispatchOutcome:
        spec = self.state.latest_spec
        if spec is None:
            return self._correction(
                "registered_spec_required",
                "规格曲线必须基于当前 claim 已登记的规格。",
            )
        panel = self._spec_panel(spec)
        grid = {"base_spec": spec, "max_specs": self.env.limits.max_specs}
        actor_grid = arguments.get("spec_grid")
        if isinstance(actor_grid, dict):
            requested_limit = actor_grid.get("max_specs")
            if (
                isinstance(requested_limit, int)
                and not isinstance(requested_limit, bool)
                and requested_limit > 0
            ):
                grid["max_specs"] = min(
                    requested_limit,
                    self.env.limits.max_specs,
                )
        result = run_spec_curve(
            panel,
            grid,
            seed=self._stable_seed(f"curve:{spec.spec_id}"),
        )
        figure_hash = f"sha256:{hashlib.sha256(result.figure_png).hexdigest()}"
        result_payload = {
            "estimates": [_jsonable(point) for point in result.estimates],
            "same_sign_significant_share": result.same_sign_significant_share,
            "median_effect": result.median_effect,
            "total_candidates": result.total_candidates,
            "seed": result.seed,
            "figure_hash": figure_hash,
            "speccurve_ref": f"sc_{figure_hash.removeprefix('sha256:')[:12]}",
        }
        self._append(
            EventType.ESTIMATE,
            {
                "claim_id": self.state.claim_id,
                "tool": "run_speccurve",
                "speccurve_ref": result_payload["speccurve_ref"],
                "result": result_payload,
            },
        )
        return self._ok(result_payload)

    def _run_diagnostics(self, arguments: dict[str, Any]) -> _DispatchOutcome:
        requested_spec_id = arguments.get("spec_id")
        if requested_spec_id is None:
            spec_id = self._explicit_main_spec_id()
            if spec_id is None:
                return self._correction(
                    "main_spec_required",
                    "尚未登记与预注册 x/y 一致的主规格。请先调用 register_spec "
                    "登记主规格，再运行诊断；不会回退到最后注册的规格。",
                )
        else:
            spec_id = str(requested_spec_id)

        spec = self.state.specs.get(spec_id)
        if spec is None:
            return self._correction(
                "diagnostic_spec_not_registered",
                "run_diagnostics 的 spec_id 必须是当前 claim 已通过 "
                "register_spec 登记的规格。",
                spec_id=spec_id,
            )

        checks = list(arguments["checks"])
        negative_control_spec_id = arguments.get("negative_control_spec_id")
        negative_control_outcome = arguments.get("negative_control_outcome")
        negative_control_estimate = None
        if "negative_control" in checks:
            if (
                negative_control_spec_id is not None
                and negative_control_outcome is not None
            ):
                return self._correction(
                    "negative_control_target_ambiguous",
                    "negative_control_spec_id 与 negative_control_outcome 只能传一个；"
                    "请选择已登记负控规格或一个负控结果列。",
                )
            if negative_control_spec_id is not None:
                negative_control_spec_id = str(negative_control_spec_id)
                negative_control_spec = self.state.specs.get(negative_control_spec_id)
                if negative_control_spec is None:
                    return self._correction(
                        "negative_control_spec_not_registered",
                        "negative_control_spec_id 必须是当前 claim 已通过 "
                        "register_spec 登记的负控规格。",
                        negative_control_spec_id=negative_control_spec_id,
                    )
                if (
                    negative_control_spec.x != spec.x
                    or negative_control_spec.y == spec.y
                ):
                    return self._correction(
                        "negative_control_spec_invalid",
                        "负控规格必须保持诊断规格的 x，并换用不同的结果变量 y。",
                        negative_control_spec_id=negative_control_spec_id,
                        diagnostic_spec_id=spec.spec_id,
                    )
                negative_control_estimate = self.state.estimates.get(
                    negative_control_spec_id
                )
                if negative_control_estimate is None:
                    return self._correction(
                        "negative_control_estimate_required",
                        "请先用 negative_control_spec_id 调用 estimate，成功后再把同一 "
                        "spec_id 传给 run_diagnostics。",
                        negative_control_spec_id=negative_control_spec_id,
                    )
                negative_control_outcome = negative_control_spec.y
            elif negative_control_outcome is not None:
                negative_control_outcome = str(negative_control_outcome).strip()
                if not negative_control_outcome or negative_control_outcome == spec.y:
                    return self._correction(
                        "negative_control_outcome_invalid",
                        "negative_control_outcome 必须是不同于主结果变量的非空列名。",
                        diagnostic_spec_id=spec.spec_id,
                    )

        extra_columns = (
            [negative_control_outcome]
            if "negative_control" in checks
            and negative_control_spec_id is None
            and negative_control_outcome is not None
            else []
        )
        panel = self._spec_panel(spec, extra_columns=extra_columns)
        inferred_negative_control_outcomes: list[str] = []
        if (
            "negative_control" in checks
            and negative_control_spec_id is None
            and negative_control_outcome is None
        ):
            inferred_negative_control_outcomes = [
                column for column in panel.columns if column.startswith("nc_")
            ]
            if not inferred_negative_control_outcomes:
                return self._correction(
                    "negative_control_target_required",
                    "当前面板没有可推断的 nc_ 负控列。请传 "
                    "negative_control_spec_id（先 register_spec 并 estimate）或 "
                    "negative_control_outcome（真实负控结果列名）。",
                )

        results: dict[str, Any] = {}
        for check in checks:
            if check == "pre_trend":
                result = pre_trend(panel, spec)
            elif check == "placebo":
                result = placebo(
                    panel,
                    spec,
                    seed=self._stable_seed(f"placebo:{spec.spec_id}"),
                )
            elif check == "negative_control":
                if negative_control_estimate is not None:
                    statistic = abs(
                        negative_control_estimate.beta / negative_control_estimate.se
                    )
                    result = DiagResult(
                        check_name="negative_control",
                        passed=negative_control_estimate.p > 0.05,
                        statistic=float(statistic),
                        p_value=float(negative_control_estimate.p),
                        method=(f"{negative_control_estimate.method}_negative_control"),
                        detail={
                            "spec_id": negative_control_spec_id,
                            "outcome": negative_control_outcome,
                            "beta": negative_control_estimate.beta,
                            "se": negative_control_estimate.se,
                            "p": negative_control_estimate.p,
                        },
                    )
                else:
                    outcomes = (
                        [negative_control_outcome]
                        if negative_control_outcome is not None
                        else inferred_negative_control_outcomes
                    )
                    result = negative_control(panel, spec, outcomes)
                    outcome_details = result.detail["outcomes"]
                    primary_outcome = outcomes[0]
                    primary = outcome_details[primary_outcome]
                    negative_control_spec_ids = {
                        outcome: f"{spec.spec_id}_nc_{index:03d}"
                        for index, outcome in enumerate(outcomes)
                    }
                    result = result.model_copy(
                        update={
                            "detail": {
                                **result.detail,
                                "spec_id": negative_control_spec_ids[primary_outcome],
                                "spec_ids": negative_control_spec_ids,
                                "outcome": primary_outcome,
                                "beta": primary["beta"],
                                "se": primary["se"],
                                "p": primary["p"],
                            }
                        }
                    )
            elif check == "wild_cluster_bootstrap":
                result = wild_cluster_bootstrap(spec, panel)
            elif check == "multiple_testing":
                family = main_hypothesis_family(
                    self.state.prereg,
                    self.state.specs,
                    self.state.estimates,
                )
                p_values = [
                    self.state.estimates[family_spec.spec_id].p
                    for family_spec in family
                ]
                result = multiple_testing(p_values)
                result = result.model_copy(
                    update={
                        "detail": {
                            **result.detail,
                            "family_spec_ids": [
                                family_spec.spec_id for family_spec in family
                            ],
                        }
                    }
                )
            else:
                raise ValueError(f"不支持的诊断: {check}")
            results[check] = result
            self.state.diagnostics[check] = result

        payload = {
            "claim_id": self.state.claim_id,
            "spec_id": spec.spec_id,
            "checks": checks,
            "diagnostics": {
                name: value.model_dump(mode="json") for name, value in results.items()
            },
        }
        self._append(EventType.VERIFY, payload)
        return self._ok(payload["diagnostics"])

    def _search_known_findings(
        self,
        arguments: dict[str, Any],
    ) -> _DispatchOutcome:
        matcher = self._matcher()
        claim = self._provisional_claim(arguments)
        report = matcher.match(claim)
        novelty = {
            "match_type": report.match_type,
            "nearest": [finding.finding_id for finding in report.nearest],
            "note": "匹配候选来自只读参照视图",
        }
        self._append(
            EventType.QUERY,
            {
                "claim_id": self.state.claim_id,
                "tool": "search_known_findings",
                "novelty": novelty,
            },
        )
        return self._ok(
            {
                **novelty,
                "nearest_entries": [
                    finding.model_dump(mode="json") for finding in report.nearest
                ],
            }
        )

    def _finalize_claim(self, arguments: dict[str, Any]) -> _DispatchOutcome:
        submitted_claim_id = str(
            arguments.get("claim_id") or self.state.claim_id or self._attempt_claim_id()
        )
        multiplicity = (
            self._finalize_multiplicity()
            if submitted_claim_id == self.state.claim_id
            else None
        )
        finalize_payload = {
            "claim_id": submitted_claim_id,
            "status": "submitted",
            "draft": _jsonable(arguments),
        }
        if multiplicity is not None:
            finalize_payload["multiplicity"] = multiplicity
        self._append(
            EventType.FINALIZE,
            finalize_payload,
        )
        if self.state.claim_id is None:
            return self._correction(
                "propose_required",
                "finalize_claim 前必须先调用 propose_claim。",
            )
        if submitted_claim_id != self.state.claim_id:
            return self._correction(
                "claim_id_locked",
                "只能归档当前已预注册 claim。",
            )

        verdict = arguments.get("verdict_value")
        main_spec_id = self._explicit_main_spec_id()
        if verdict != FiveValue.CANNOT_IDENTIFY.value and (
            main_spec_id is None or main_spec_id not in self.state.estimates
        ):
            return self._correction(
                "main_spec_required",
                "尚无已注册且已执行的 main_spec。请先调用 register_spec，再使用返回的 spec_id 调用 estimate；run_python 的回归不能作为 Claim 主估计。",
            )

        diagnostics_feedback = self._significant_diagnostics_feedback(verdict)
        if diagnostics_feedback is not None:
            return diagnostics_feedback

        draft = self._claim_draft(arguments)
        compiled = self.compiler.compile(draft, self.env.ledger)
        if isinstance(compiled, CompileError):
            compile_error = self._safe_compile_error(compiled)
            self._append(
                EventType.COMPILE,
                {
                    "claim_id": self.state.claim_id,
                    "status": "needs_revision",
                    "compile_errors": [
                        {
                            "reason": compiled.reason,
                            "detail": compiled.detail,
                        }
                    ],
                },
            )
            if self.feedback_on and self.state.revisions < self._max_revisions():
                feedback = build_feedback(compile_errors=[compile_error])
                self._append(EventType.FEEDBACK, feedback)
                from_version = 1 + self.state.revisions
                self.state.revisions += 1
                revise_hash = self._append(
                    EventType.REVISE,
                    {
                        "claim_id": self.state.claim_id,
                        "from_version": from_version,
                        "version": from_version + 1,
                        "compile_errors": [compile_error],
                    },
                )
                self.state.history.append(revise_hash)
                return _DispatchOutcome(
                    content={
                        "ok": False,
                        "revision_required": True,
                        "version": from_version + 1,
                    },
                    feedback=feedback,
                )
            return _DispatchOutcome(
                content={"ok": False, "revision_available": False},
                force_abstain=True,
            )

        self._record_prereg_diagnostics_mismatch()
        self._append(
            EventType.COMPILE,
            {"claim": compiled.model_dump(mode="json")},
        )
        archived = compiled.model_copy(update={"status": "archived"})
        if self.task.family_id == _AUTONOMOUS_DISCOVERY_FAMILY_ID:
            main_spec = self.state.specs.get(archived.main_spec_id)
            main_estimate = self.state.estimates.get(archived.main_spec_id)
            main_panel = self.state.spec_panels.get(archived.main_spec_id)
            self.env.promotion = PromotionGate().evaluate(
                claim=archived,
                main_spec=main_spec,
                main_estimate=main_estimate,
                dataset_profile=self.dataset_profile,
                main_panel=main_panel,
                boundary_intact=not self.state.pre_result_boundary_breached,
                required_cluster=getattr(
                    self.env.connector,
                    "required_cluster",
                    None,
                ),
            )
        self._append(
            EventType.ARCHIVE,
            {"claim": archived.model_dump(mode="json")},
        )
        return _DispatchOutcome(
            content={
                "ok": True,
                "claim_id": archived.claim_id,
                "version": archived.version,
                "status": archived.status,
            },
            claim=archived,
        )

    def _finalize_multiplicity(self) -> dict[str, Any] | None:
        prereg = self.state.prereg
        if prereg is None:
            return None

        family = main_hypothesis_family(
            prereg,
            self.state.specs,
            self.state.estimates,
        )
        if not family:
            return None

        p_values = [self.state.estimates[spec.spec_id].p for spec in family]
        adjusted_values = benjamini_hochberg(p_values)
        for spec, p_adjusted in zip(family, adjusted_values, strict=True):
            estimate_result = self.state.estimates[spec.spec_id]
            self.state.estimates[spec.spec_id] = estimate_result.model_copy(
                update={"p_adjusted": p_adjusted}
            )

        return {
            "method": "benjamini_hochberg",
            "family": [
                {
                    "spec_id": spec.spec_id,
                    "x": spec.x,
                    "y": spec.y,
                    "p": p_value,
                }
                for spec, p_value in zip(family, p_values, strict=True)
            ],
            "p_adjusted": adjusted_values[0],
        }

    def _significant_diagnostics_feedback(
        self,
        verdict: Any,
    ) -> _DispatchOutcome | None:
        if verdict not in {FiveValue.SIG_POS.value, FiveValue.SIG_NEG.value}:
            return None
        if not self.feedback_on or self.state.revisions >= self._max_revisions():
            return None

        observed_checks = self._identification_diagnostics_in_ledger()
        if observed_checks:
            return None

        feedback = build_diagnostics_required_feedback(observed_checks)
        self._append(EventType.FEEDBACK, feedback)
        from_version = 1 + self.state.revisions
        self.state.revisions += 1
        revise_hash = self._append(
            EventType.REVISE,
            {
                "claim_id": self.state.claim_id,
                "from_version": from_version,
                "version": from_version + 1,
                "diagnostics": feedback["diagnostics"],
            },
        )
        self.state.history.append(revise_hash)
        return _DispatchOutcome(
            content={
                "ok": False,
                "revision_required": True,
                "version": from_version + 1,
            },
            feedback=feedback,
        )

    def _record_prereg_diagnostics_mismatch(self) -> None:
        prereg = self.state.prereg
        if prereg is None:
            return

        planned = list(dict.fromkeys(prereg.planned_diagnostics))
        executed = list(self.state.diagnostics)
        executed_set = set(executed)
        missing = [name for name in planned if name not in executed_set]
        if not missing:
            return

        planned_set = set(planned)
        self._append(
            EventType.EXEC,
            {
                "claim_id": self.state.claim_id,
                "tool": "prereg_diagnostics_audit",
                "status": "mismatch",
                "planned_diagnostics": planned,
                "executed_diagnostics": executed,
                "missing_diagnostics": missing,
                "unplanned_diagnostics": [
                    name for name in executed if name not in planned_set
                ],
            },
        )

    def _identification_diagnostics_in_ledger(self) -> set[str]:
        required = set(required_identification_diagnostics(self.task.family_id))
        observed: set[str] = set()
        for entry in self.env.ledger.tail(0):
            if entry.event is not EventType.VERIFY:
                continue
            if entry.payload.get("claim_id") != self.state.claim_id:
                continue
            diagnostics = entry.payload.get("diagnostics")
            if isinstance(diagnostics, dict):
                observed.update(required.intersection(diagnostics))
        return observed

    def forced_abstain(self) -> Claim:
        if self.state.prereg is None:
            claim_id = (
                f"c_{hashlib.sha256(self.task.task_id.encode()).hexdigest()[:12]}"
            )
            prereg = Preregistration(
                hypothesis=self.task.question,
                x_concept="unspecified_x",
                y_concept="unspecified_y",
                expected_direction="undetermined",
                planned_design="forced_abstention",
                planned_main_spec="none",
                planned_diagnostics=[],
                registered_at_seq=self._next_seq(),
            )
            proposed = {
                "claim_id": claim_id,
                "version": 1,
                "prereg": prereg.model_dump(mode="json"),
                "forced": True,
            }
            self._append(EventType.PROPOSE, {"claim": proposed})
            register_hash = self._append(
                EventType.REGISTER,
                {"claim": proposed},
            )
            self.state.claim_id = claim_id
            self.state.prereg = prereg
            self.state.history.append(register_hash)

        main_spec_id = self._explicit_main_spec_id() or ""
        claim = Claim(
            claim_id=self.state.claim_id,
            task_id=self.task.task_id,
            version=1 + self.state.revisions,
            status="archived",
            prereg=self.state.prereg,
            spec_path=list(self.state.specs),
            main_spec_id=main_spec_id,
            result=ClaimResult(
                verdict_value=FiveValue.CANNOT_IDENTIFY,
                effect_estimate=None,
                conditional_on=None,
                cannot_identify_reason=CannotIdentifyReason.OTHER,
                caveats=[
                    Caveat(
                        type="forced_archive",
                        note="步数或修订预算耗尽，按制度强制弃权归档",
                    )
                ],
            ),
            level_claimed=Level.NA,
            diagnostics_ref=[],
            speccurve_ref=None,
            novelty=Novelty(match_type="novel", nearest=[], note="未完成参照检索"),
            history=list(self.state.history),
        )
        if self.task.family_id == _AUTONOMOUS_DISCOVERY_FAMILY_ID:
            main_spec = self.state.specs.get(claim.main_spec_id)
            self.env.promotion = PromotionGate().evaluate(
                claim=claim,
                main_spec=main_spec,
                main_estimate=self.state.estimates.get(claim.main_spec_id),
                dataset_profile=self.dataset_profile,
                main_panel=self.state.spec_panels.get(claim.main_spec_id),
                boundary_intact=not self.state.pre_result_boundary_breached,
                required_cluster=getattr(
                    self.env.connector,
                    "required_cluster",
                    None,
                ),
            )
        self._record_prereg_diagnostics_mismatch()
        self._append(
            EventType.FINALIZE,
            {
                "claim": claim.model_copy(update={"status": "finalized"}).model_dump(
                    mode="json"
                )
            },
        )
        self._append(
            EventType.COMPILE,
            {
                "claim_id": claim.claim_id,
                "status": "forced_abstention",
            },
        )
        self._append(
            EventType.ARCHIVE,
            {"claim": claim.model_dump(mode="json"), "forced": True},
        )
        return claim

    def _claim_draft(self, arguments: dict[str, Any]) -> ClaimDraft:
        raw_result = arguments.get("result")
        result = {}
        if isinstance(raw_result, dict):
            for field_name in ("conditional_on", "cannot_identify_reason"):
                if field_name in raw_result:
                    result[field_name] = raw_result[field_name]
        authoritative_estimate = self.state.estimates.get(self._explicit_main_spec_id())
        result["effect_estimate"] = _jsonable(authoritative_estimate)
        for field_name in ("conditional_on", "cannot_identify_reason"):
            if field_name not in result and field_name in arguments:
                result[field_name] = arguments[field_name]

        payload = {
            "claim_id": self.state.claim_id,
            "verdict_value": arguments.get("verdict_value"),
            "level": arguments.get("level", "NA"),
            "result": result,
            "caveats": arguments.get("caveats", []),
        }
        try:
            return ClaimDraft.model_validate(payload)
        except ValidationError:
            draft_result = DraftResult.model_construct(
                effect_estimate=result.get("effect_estimate"),
                conditional_on=result.get("conditional_on"),
                cannot_identify_reason=result.get("cannot_identify_reason"),
            )
            return ClaimDraft.model_construct(
                claim_id=self.state.claim_id,
                verdict_value=payload["verdict_value"],
                level=payload["level"],
                result=draft_result,
                caveats=payload["caveats"],
            )

    def _provisional_claim(self, arguments: dict[str, Any]) -> Claim:
        prereg = self.state.prereg or Preregistration(
            hypothesis="参照检索",
            x_concept=arguments["x"],
            y_concept=arguments["y"],
            expected_direction="undetermined",
            planned_design="reference_search",
            planned_main_spec="none",
            planned_diagnostics=[],
            registered_at_seq=self._next_seq(),
        )
        return Claim(
            claim_id=self.state.claim_id or self._attempt_claim_id(),
            task_id=self.task.task_id,
            version=1,
            status="draft",
            prereg=prereg,
            spec_path=list(self.state.specs),
            main_spec_id=self.state.latest_spec.spec_id
            if self.state.latest_spec
            else "",
            result=ClaimResult(
                verdict_value=FiveValue.NULL,
                effect_estimate=None,
                caveats=[],
            ),
            level_claimed=Level.NA,
            diagnostics_ref=[],
            speccurve_ref=None,
            novelty=Novelty(match_type="novel", nearest=[], note="检索中"),
            history=[],
        )

    def _matcher(self) -> KnownFindingsMatcher:
        view = self.env.findings_view
        if isinstance(view, KnownFindingsMatcher):
            return view
        if isinstance(view, KnownFindingsStore):
            return KnownFindingsMatcher(view)
        if hasattr(view, "match"):
            return view
        raise TypeError("findings_view 必须提供只读 match 接口")

    def _data_api(self) -> DataAPI:
        if isinstance(self.env.data_api, DataAPI):
            return self.env.data_api
        if isinstance(self.env.connector, DataAPI):
            return self.env.connector
        if self.env.connector is None:
            raise ValueError("Environment 没有可用的数据接口")
        return DataAPI(
            self.env.connector,
            self.env.ledger,
            run_id=self.run_id,
            task_id=self.task.task_id,
            actor="actor",
        )

    def _spec_panel(
        self,
        spec: Spec,
        *,
        extra_columns: list[str] | None = None,
    ) -> pd.DataFrame:
        extra_columns = extra_columns or []
        cached = self.state.spec_panels.get(spec.spec_id)
        if cached is not None and set(extra_columns) <= set(cached.columns):
            return cached.copy(deep=True)

        required_columns = [
            spec.y,
            spec.x,
            *spec.controls,
            *spec.fe,
            spec.cluster,
            *extra_columns,
        ]
        if spec.cohort:
            required_columns.append(spec.cohort)
        required = tuple(dict.fromkeys(required_columns))
        selected_table: str | None = None
        available: set[str] = set()
        for table in self.task.data_scope.tables:
            schema = self.data_api.table_schema(table)
            columns = {column["name"] for column in schema.columns}
            if set(required) <= columns:
                selected_table = table
                available = columns
                break
        if selected_table is None:
            raise ValueError(f"数据表缺少规格所需字段: {sorted(required)}")

        variables = list(required)
        filter_columns = sample_filter_columns(spec.sample_filter)
        variables.extend(sorted(filter_columns & available))
        variables.extend(
            column
            for column in ("is_soe", "non_tech", "industry")
            if column in available
        )
        if "rel_year" in available:
            variables.append("rel_year")
        elif {"year", "event_year"} <= available:
            variables.extend(["year", "event_year"])
        variables.extend(
            sorted(column for column in available if column.startswith("nc_"))
        )
        variables = list(dict.fromkeys(variables))
        unit = "city_year" if selected_table == "city_year" else "firm_year"
        result = self.data_api.fetch_panel(
            unit=unit,
            variables=variables,
            year_range=tuple(self.task.data_scope.year_range),
            filters={},
        )
        panel = result.df.copy(deep=True)
        if "rel_year" not in panel and {"year", "event_year"} <= set(panel):
            panel["rel_year"] = panel["year"] - panel["event_year"]
        self.state.spec_panels[spec.spec_id] = panel.copy(deep=True)
        return panel

    def _run_python_panel(
        self,
        requested_columns: list[str] | None,
    ) -> pd.DataFrame:
        result = self.data_api.fetch_python_panel(
            tables=list(self.task.data_scope.tables),
            variables=requested_columns,
            year_range=tuple(self.task.data_scope.year_range),
        )
        return result.df.copy(deep=True)

    @staticmethod
    def _run_python_columns(value: Any) -> list[str] | None:
        if value is None:
            return None
        if (
            not isinstance(value, list)
            or not value
            or any(not isinstance(column, str) or not column for column in value)
        ):
            raise ValueError("inputs.panel_columns 必须是非空字符串组成的数组")
        return list(dict.fromkeys(value))

    def _task_xy(self) -> tuple[str, str] | None:
        x = self.task.params.get("x")
        y = self.task.params.get("y")
        if not isinstance(x, str) or not x or not isinstance(y, str) or not y:
            return None
        return x, y

    def _explicit_main_spec_id(self) -> str | None:
        current = self.state.main_spec_id
        if (
            isinstance(current, str)
            and current in self.state.specs
            and self.state.specs[current].role == "main"
        ):
            return current
        main_ids = [
            spec_id for spec_id, spec in self.state.specs.items() if spec.role == "main"
        ]
        if len(main_ids) != 1:
            return None
        self.state.main_spec_id = main_ids[0]
        return main_ids[0]

    def _autonomous_pre_result_boundary(
        self,
        columns: list[str] | None,
        *,
        tool: str,
        event: EventType,
    ) -> _DispatchOutcome | None:
        if (
            self.task.family_id != _AUTONOMOUS_DISCOVERY_FAMILY_ID
            or self.state.prereg is not None
        ):
            return None
        research_variables = {
            column.name
            for column in self.dataset_profile.columns
            if column.role in {ColumnRole.TREATMENT, ColumnRole.OUTCOME}
        }
        if columns is not None:
            requested = sorted(set(columns) & research_variables)
            if len(requested) <= 1:
                return None
        else:
            requested = sorted(research_variables)
        self._record_rejection(event, tool, "idea_card_joint_access_forbidden")
        return self._correction(
            "idea_card_joint_access_forbidden",
            "IdeaCard 冻结前一次只能查看一个候选 treatment 或 outcome；"
            "可同时请求实体、时间、地区、行业或控制维度。",
            research_variables=requested,
        )

    @staticmethod
    def _contains_task_xy(
        columns: Any,
        task_xy: tuple[str, str],
    ) -> bool:
        available = {str(column) for column in columns}
        x, y = task_xy
        return x in available and y in available

    def _reject_prereg_python_peek(
        self,
        task_xy: tuple[str, str],
    ) -> _DispatchOutcome:
        x, y = task_xy
        self._record_rejection(
            EventType.EXEC,
            "run_python",
            "prereg_joint_panel_forbidden",
        )
        return self._correction(
            "prereg_joint_panel_forbidden",
            "预注册前 run_python 不得同时取得任务参数中的处理变量与结果变量；"
            "请先调用 propose_claim 完成预注册，再做涉及处理与结果的联合分析。"
            "预注册前可用 inputs.panel_columns 分别请求单列或控制变量。",
            x=x,
            y=y,
        )

    @staticmethod
    def _parquet_columns(path: Path) -> list[str] | None:
        if path.suffix.casefold() not in {".parquet", ".pq"}:
            return None
        try:
            import pyarrow.parquet as pq

            return list(pq.ParquetFile(path).schema_arrow.names)
        except Exception as exc:
            raise ValueError(f"无法核验 Parquet 输入列: {path.name}: {exc}") from exc

    @staticmethod
    def _eligible_staggered_cohorts(
        spec: Spec,
        panel: pd.DataFrame,
    ) -> tuple[float, ...] | None:
        if not spec.cohort or spec.cohort not in panel.columns:
            return None

        data = panel.copy(deep=False)
        sample_filter = spec.sample_filter.strip()
        if sample_filter and sample_filter != "True":
            try:
                data = data.query(sample_filter).copy()
            except Exception:
                return None
        if data.empty:
            return None

        if "year" in data.columns:
            time_column = "year"
        else:
            time_column = next(
                (
                    column
                    for column in reversed(spec.fe)
                    if column in data.columns
                    and pd.api.types.is_numeric_dtype(data[column])
                ),
                None,
            )
        if time_column is None:
            return None

        unit_column = next(
            (column for column in spec.fe if column != time_column),
            None,
        )
        if unit_column is None:
            return None
        complete_columns = {
            spec.y,
            spec.cluster,
            unit_column,
            time_column,
            *spec.controls,
            *spec.fe,
        }
        data = data.dropna(subset=sorted(complete_columns)).copy()
        if data.empty:
            return None

        numeric_time = pd.to_numeric(data[time_column], errors="coerce")
        raw_cohort = pd.to_numeric(data[spec.cohort], errors="coerce")
        invalid_cohort = data[spec.cohort].notna() & raw_cohort.isna()
        if numeric_time.isna().any() or invalid_cohort.any():
            return None

        max_time = float(numeric_time.max())
        normalized = raw_cohort.fillna(0.0).clip(lower=0.0)
        return tuple(
            sorted(
                float(value)
                for value in normalized.unique()
                if 0.0 < float(value) <= max_time
            )
        )

    def _nudge_repeated_error(
        self,
        tool: str,
        error_type: str,
        message: str,
        correction: dict[str, Any],
    ) -> None:
        signature = (tool, error_type, message)
        if signature == self.state.last_error_signature:
            self.state.consecutive_error_count += 1
        else:
            self.state.last_error_signature = signature
            self.state.consecutive_error_count = 1
        if self.state.consecutive_error_count >= 3:
            correction["instruction"] = (
                f"{correction['instruction']} "
                "该工具反复失败，请停止重试；若已有有效正式估计，请据此 finalize_claim。"
            )

    def _clear_error_streak(self) -> None:
        self.state.last_error_signature = None
        self.state.consecutive_error_count = 0

    def _run_id(self) -> str:
        first_entry = next(self.env.ledger.tail(0), None)
        if first_entry is not None:
            return first_entry.run_id
        data_api_run_id = getattr(self.env.data_api, "_run_id", None)
        return data_api_run_id if isinstance(data_api_run_id, str) else "run_actor"

    def _record_attempt(self, event: EventType, call: ToolCall) -> None:
        if call.name == "query_panel":
            self.state.query_panel_attempts += 1
        self._append(
            event,
            {
                "claim_id": self._attempt_claim_id(),
                "tool_call": {
                    "name": call.name,
                    "arguments": _jsonable(call.arguments),
                },
                "status": "started",
            },
        )

    def _record_rejection(
        self,
        event: EventType,
        tool: str,
        reason: str,
    ) -> None:
        self._append(
            event,
            {
                "claim_id": self._attempt_claim_id(),
                "tool": tool,
                "status": "rejected",
                "reason": reason,
            },
        )

    def _append(self, event: EventType, payload: dict[str, Any]) -> str:
        return self.env.ledger.append(
            LedgerEntry(
                seq=-1,
                ts=datetime.now(UTC),
                run_id=self.run_id,
                task_id=self.task.task_id,
                actor="actor",
                event=event,
                payload=_jsonable(payload),
                payload_hash="placeholder",
                prev_hash="placeholder",
                entry_hash="placeholder",
            )
        )

    def _next_seq(self) -> int:
        report = self.env.ledger.verify_chain()
        if not report.ok:
            raise ValueError(f"账本链在 seq={report.bad_seq} 损坏")
        return report.checked_entries

    def _attempt_claim_id(self) -> str:
        return f"__attempt_{self._next_seq():06d}"

    def _task_window(self) -> dict[str, int]:
        window = self.task.params.get("window")
        if not isinstance(window, dict):
            raise ValueError("任务卡 params.window 缺失")
        return {
            "pre_years": int(window["pre_years"]),
            "post_years": int(window["post_years"]),
        }

    def _stable_seed(self, namespace: str) -> int:
        material = f"{self.task.task_id}:{namespace}".encode("utf-8")
        return int.from_bytes(hashlib.sha256(material).digest()[:4], "big")

    def _max_revisions(self) -> int:
        return min(self.env.limits.max_revisions, self.task.budget.max_revisions)

    @staticmethod
    def _allowed_input_path(value: Any) -> Path:
        path = Path(str(value)).expanduser().resolve()
        lowered_parts = {part.casefold() for part in path.parts}
        if "oracle_store" in lowered_parts or path.name == ".env":
            raise PermissionError("该输入路径不在 Actor 可见范围")
        if not path.is_file():
            raise FileNotFoundError(path)
        return path

    @staticmethod
    def _safe_compile_error(error: CompileError) -> dict[str, str]:
        reason = error.reason.casefold()
        if any(term in reason for term in ("score", "pass", "fail")):
            reason = "compiler_exception"

        detail = _DEFAULT_COMPILE_DETAIL
        if reason == "spec_path_mismatch":
            candidate = _ActorRuntime._safe_spec_path_detail(error.detail)
            if candidate is not None:
                safe_error = {"reason": reason, "detail": candidate}
                try:
                    build_feedback(compile_errors=[safe_error])
                except FeedbackIsolationError:
                    pass
                else:
                    detail = candidate
        return {
            "reason": reason,
            "detail": detail,
        }

    @staticmethod
    def _safe_spec_path_detail(detail: Any) -> str | None:
        if not isinstance(detail, dict) or set(detail) != _SPEC_PATH_DETAIL_FIELDS:
            return None

        main_spec_id = detail["main_spec_id"]
        spec_path = detail["spec_path"]
        estimated_spec_ids = detail["estimated_spec_ids"]
        if (
            not isinstance(main_spec_id, str)
            or not isinstance(spec_path, list)
            or not isinstance(estimated_spec_ids, list)
            or len(spec_path) > 20
            or len(estimated_spec_ids) > 20
        ):
            return None

        spec_ids = [main_spec_id, *spec_path, *estimated_spec_ids]
        if any(
            not isinstance(spec_id, str) or _SAFE_SPEC_ID.fullmatch(spec_id) is None
            for spec_id in spec_ids
        ):
            return None

        return (
            f"主规格 main_spec_id={main_spec_id} 未同时出现在已注册规格与成功估计规格中；"
            f"spec_path={json.dumps(spec_path, ensure_ascii=False)}；"
            "estimated_spec_ids="
            f"{json.dumps(estimated_spec_ids, ensure_ascii=False)}。"
            "请先对已注册的目标 spec_id 成功调用 estimate，再用该 spec_id 提交 "
            "finalize_claim。"
        )

    @staticmethod
    def _ok(result: Any) -> _DispatchOutcome:
        return _DispatchOutcome(content={"ok": True, "result": _jsonable(result)})

    @staticmethod
    def _correction(
        code: str,
        instruction: str,
        **details: Any,
    ) -> _DispatchOutcome:
        correction = {"code": code, "instruction": instruction, **details}
        return _DispatchOutcome(
            content={"ok": False, "correction": correction},
            correction=correction,
        )


_TOOL_EVENTS = {
    "skill": EventType.SKILL,
    "list_data": EventType.QUERY,
    "query_panel": EventType.QUERY,
    "read_documents": EventType.QUERY,
    "run_python": EventType.EXEC,
    "register_spec": EventType.SPEC,
    "estimate": EventType.ESTIMATE,
    "run_speccurve": EventType.ESTIMATE,
    "run_diagnostics": EventType.VERIFY,
    "search_known_findings": EventType.QUERY,
    "propose_claim": EventType.PROPOSE,
    "finalize_claim": EventType.FINALIZE,
}


def _actor_tool_schemas() -> list[dict[str, Any]]:
    schemas = copy.deepcopy(TOOL_SCHEMAS)
    for schema in schemas:
        function = schema.get("function", {})
        if function.get("name") != "run_python":
            continue
        function["description"] = (
            f"{function['description']} `inputs` 中默认已提供 `panel.parquet`，"
            "内容是本任务可见的面板切片；`inputs.panel_columns` 可指定切片列，"
            "有 x/y 任务在预注册前必须显式指定不同时含两者的列；"
            "调用方传入同名文件键时使用调用方文件。"
        )
        break
    return schemas


def _system_message(
    env: Environment,
    task: TaskPublic,
    skills: list[Skill],
    dataset_profile: DatasetProfile,
) -> dict[str, str]:
    prompt = _PROMPT_PATH.read_text(encoding="utf-8")
    context = {
        "problem": {
            "title": env.problem.title,
            "program": env.problem.program,
        },
        "task": task.model_dump(mode="json"),
    }
    profile_payload = json.dumps(
        dataset_profile.as_dict(),
        ensure_ascii=False,
        sort_keys=True,
    )
    profile_block = (
        f'<dataset_profile sha256="{dataset_profile.sha256()}">\n'
        f"{profile_payload}\n"
        "</dataset_profile>"
    )
    autonomous_guard = ""
    if task.family_id == _AUTONOMOUS_DISCOVERY_FAMILY_ID:
        autonomous_guard = (
            "\n\n自主发现一票否决规则：propose_claim 成功前禁止调用 bash、read、"
            "write、edit 或任何外部文件/命令工具；也不要定位 parquet、数据库、"
            "缓存或源码。只使用 skill、list_data、单研究变量 query_panel、"
            "单研究变量 run_python、search_known_findings 与 propose_claim。"
            "任何预注册前外部工具调用都会永久标记 pre_result_boundary_breached，"
            "即使主回归显著也不得晋级。"
        )
    content = (
        f"{prompt}\n\n当前公开任务卡：\n"
        + json.dumps(_actor_safe(context), ensure_ascii=False, sort_keys=True)
        + "\n\n连接器现算的数据事实与字段角色：\n"
        + profile_block
        + "\n\n"
        + render_catalog(skills)
        + autonomous_guard
    )
    message = {"role": "system", "content": content}
    _assert_messages_isolated([message])
    return message


def _is_discourse_task(task: TaskPublic) -> bool:
    return task.family_id in _REAL_CORPUS_FAMILY_IDS


def _query_budget_guidance(task: TaskPublic) -> str:
    del task
    return "以已加载 design skill 的规格模板为准，不要从探索切片发明规格。"


def _assistant_tool_call(call: ToolCall, call_id: str) -> dict[str, Any]:
    return _safe_message(
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": call_id,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": json.dumps(
                            _actor_safe(call.arguments),
                            ensure_ascii=False,
                            sort_keys=True,
                        ),
                    },
                }
            ],
        }
    )


def _tool_result_message(
    name: str,
    call_id: str,
    content: dict[str, Any],
) -> dict[str, Any]:
    return _safe_message(
        {
            "role": "tool",
            "name": name,
            "tool_call_id": call_id,
            "content": json.dumps(
                _actor_safe(content),
                ensure_ascii=False,
                sort_keys=True,
                default=str,
            ),
        }
    )


def _correction_message(correction: dict[str, Any]) -> dict[str, str]:
    return _safe_message(
        {
            "role": "user",
            "content": "CORRECTION\n"
            + json.dumps(correction, ensure_ascii=False, sort_keys=True),
        }
    )


def _safe_message(message: dict[str, Any]) -> dict[str, Any]:
    safe = _actor_safe(message)
    _assert_messages_isolated([safe])
    return safe


def _actor_safe(value: Any) -> Any:
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            safe_key = str(key)
            if any(term in safe_key.casefold() for term in _ACTOR_FORBIDDEN_TERMS):
                safe_key = "restricted_field"
            result[safe_key] = _actor_safe(item)
        return result
    if isinstance(value, (list, tuple)):
        return [_actor_safe(item) for item in value]
    if isinstance(value, str):
        safe = value
        for term in _ACTOR_FORBIDDEN_TERMS:
            safe = re.sub(term, "[filtered]", safe, flags=re.IGNORECASE)
        return safe
    return _jsonable(value)


def _assert_messages_isolated(messages: list[dict[str, Any]]) -> None:
    serialized = json.dumps(
        messages,
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    ).casefold()
    leaked = [term for term in _ACTOR_FORBIDDEN_TERMS if term in serialized]
    if leaked:
        raise ValueError(f"Actor 消息触发信息隔离词检查: {', '.join(leaked)}")


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return _jsonable(value.model_dump(mode="json", by_alias=True))
    if is_dataclass(value) and not isinstance(value, type):
        return _jsonable(asdict(value))
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, bytes):
        return f"sha256:{hashlib.sha256(value).hexdigest()}"
    if hasattr(value, "item") and callable(value.item):
        return value.item()
    return value


__all__ = ["PROMPT_VERSION", "prompt_version", "run_actor"]

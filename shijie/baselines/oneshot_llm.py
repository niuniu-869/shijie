from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

from shijie.actor.model_client import ModelClient
from shijie.core.environment import Environment
from shijie.core.schemas import Claim, EventType, FiveValue, TaskPublic
from shijie.baselines.kw_fe import (
    _append_event,
    _claim_id,
    _estimate_registered_spec,
    _fetch_panel,
    _make_claim,
    _make_spec,
    _next_seq,
    _placeholder_preregistration,
    _record_final_claim,
)


ARM = "baseline_oneshot_llm"
ONESHOT_TOOL = {
    "type": "function",
    "function": {
        "name": "oneshot_analysis",
        "description": "一次性提交回归代码、规格与结论",
        "parameters": {
            "type": "object",
            "properties": {
                "code": {"type": "string"},
                "outcome": {"type": "string"},
                "controls": {"type": "array", "items": {"type": "string"}},
                "verdict_value": {
                    "type": "string",
                    "enum": ["sig_pos", "sig_neg", "null"],
                },
            },
            "required": ["code", "outcome", "controls", "verdict_value"],
            "additionalProperties": False,
        },
    },
}


def run_oneshot_llm(
    env: Environment,
    task: TaskPublic,
    model: ModelClient,
) -> Claim:
    """只调用模型一次，并按其同次返回的代码规格与结论归档。"""

    available_data = _available_data(env)
    response = model.chat(
        [
            {
                "role": "system",
                "content": (
                    "一次性给出一条双向固定效应回归代码、结构化规格和五值结论。"
                    "只能使用 available_data 中列出的真实列名，不要猜测字段。"
                ),
            },
            {
                "role": "user",
                # content 必须是字符串：真实模型端点会把 dict 直接判 400
                # （"content should be a string or a list"）。这条 baseline 在
                # 2026-08-10 的第一次真实四臂对照里才暴露出来——此前它只跑过
                # scripted，等于从未真正调用过模型。
                "content": json.dumps(
                    {
                        "task_id": task.task_id,
                        "question": task.question,
                        "available_outcome": "y",
                        "available_data": available_data,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
            },
        ],
        [ONESHOT_TOOL],
    )
    if response.tool_call is None or response.tool_call.name != "oneshot_analysis":
        raise ValueError("一次性模型必须返回 oneshot_analysis 工具调用")
    arguments = _validate_arguments(response.tool_call.arguments)
    claim_id = _claim_id(task, ARM)
    _append_event(
        env,
        actor=ARM,
        event=EventType.EXEC,
        payload={
            "claim_id": claim_id,
            "tool": "oneshot_analysis",
            "status": "completed",
            "generated_code": arguments["code"],
            "generated_verdict": arguments["verdict_value"],
        },
    )

    outcome = arguments["outcome"]
    controls = arguments["controls"]
    prereg = _placeholder_preregistration(
        task,
        outcome=outcome,
        design="oneshot_generated_two_way_fe",
        diagnostics=[],
        registered_at_seq=_next_seq(env),
    )
    panel = _fetch_panel(env, task, outcomes=[outcome])
    spec = _make_spec(
        env,
        task,
        claim_id=claim_id,
        spec_id=f"s_oneshot_{claim_id[-8:]}",
        outcome=outcome,
        controls=controls,
        namespace=ARM,
    )
    result = _estimate_registered_spec(env, spec, panel, actor=ARM)
    claim = _make_claim(
        task=task,
        claim_id=claim_id,
        prereg=prereg,
        specs=[spec],
        result=result,
        verdict_value=FiveValue(arguments["verdict_value"]),
        diagnostics_ref=[],
        note="模型一次性生成代码与结论",
    )
    _record_final_claim(env, claim, actor=ARM)
    return claim


def _available_data(env: Environment) -> dict[str, Any]:
    if env.data_api is None:
        raise ValueError("一次性 baseline 缺少 DataAPI")
    tables = env.data_api.list_tables()
    schemas = [asdict(env.data_api.table_schema(table)) for table in tables]
    return {"tables": tables, "schemas": schemas}


def _validate_arguments(arguments: dict[str, Any]) -> dict[str, Any]:
    code = arguments.get("code")
    outcome = arguments.get("outcome", "y")
    controls = arguments.get("controls", [])
    verdict_value = arguments.get("verdict_value")
    if not isinstance(code, str) or not code.strip():
        raise ValueError("一次性输出缺少代码")
    if not isinstance(outcome, str) or not outcome:
        raise ValueError("一次性输出缺少结果变量")
    if not isinstance(controls, list) or any(
        not isinstance(value, str) for value in controls
    ):
        raise ValueError("一次性输出 controls 无效")
    if verdict_value not in {"sig_pos", "sig_neg", "null"}:
        raise ValueError("一次性输出 verdict_value 无效")
    return {
        "code": code,
        "outcome": outcome,
        "controls": controls,
        "verdict_value": verdict_value,
    }


__all__ = ["ONESHOT_TOOL", "run_oneshot_llm"]

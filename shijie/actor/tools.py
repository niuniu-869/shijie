from __future__ import annotations

from typing import Any

from shijie.core.schemas import ClaimDraft, Spec


JsonSchema = dict[str, Any]


def _object_schema(
    properties: dict[str, JsonSchema],
    required: list[str] | None = None,
) -> JsonSchema:
    schema: JsonSchema = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return schema


def _function_schema(
    name: str,
    description: str,
    parameters: JsonSchema,
) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": parameters,
        },
    }


def _register_spec_schema() -> JsonSchema:
    schema = Spec.model_json_schema()
    schema["properties"]["sample_filter"]["description"] = (
        "样本过滤表达式，仅允许引用面板中存在的列。可用子群列包括 "
        "is_soe、non_tech、industry；size 是连续变量。留空表示不过滤。"
    )
    schema["properties"]["role"]["description"] = (
        "规格身份。主回归使用 main；负控、稳健性和敏感性规格必须显式标注。"
    )
    return schema


_YEAR_RANGE_SCHEMA: JsonSchema = {
    "type": "array",
    "items": {"type": "integer"},
    "minItems": 2,
    "maxItems": 2,
}

_DIAGNOSTIC_NAMES = (
    "pre_trend",
    "placebo",
    "negative_control",
    "wild_cluster_bootstrap",
    "multiple_testing",
)


TOOL_SCHEMAS: list[dict[str, Any]] = [
    _function_schema(
        "skill",
        "按名称加载一份研究方法说明书的正文。目录见系统提示词的 <available_skills>。",
        _object_schema(
            {"name": {"type": "string"}},
            ["name"],
        ),
    ),
    _function_schema(
        "list_data",
        "列出当前任务可用的数据表及字段字典。",
        _object_schema({}),
    ),
    _function_schema(
        "query_panel",
        "返回抽样且可能被行数上限截断的面板数据切片，仅供了解字段与取值；不要用它拉全量数据自行计算回归。",
        _object_schema(
            {
                "variables": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                },
                "year_range": _YEAR_RANGE_SCHEMA,
                "filters": {"type": "object", "additionalProperties": True},
            },
            ["variables", "year_range", "filters"],
        ),
    ),
    _function_schema(
        "read_documents",
        "读取指定类型、实体和年份范围的文本证据。",
        _object_schema(
            {
                "doc_type": {
                    "type": "string",
                    "enum": ["annual_report", "gov_report"],
                },
                "entity_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "year_range": _YEAR_RANGE_SCHEMA,
            },
            ["doc_type", "entity_ids", "year_range"],
        ),
    ),
    _function_schema(
        "run_python",
        "仅用于轻量探索与数据核对；此处的回归或统计不作为 Claim 主估计，主估计必须走 register_spec → estimate。",
        _object_schema(
            {
                "code": {"type": "string"},
                "inputs": {"type": "object", "additionalProperties": True},
            },
            ["code", "inputs"],
        ),
    ),
    _function_schema(
        "register_spec",
        "注册带明确 role 的规格；随后 estimate 会在完整数据上执行它。",
        _register_spec_schema(),
    ),
    _function_schema(
        "estimate",
        "在完整面板上运行已注册规格并返回 beta、se、p，是 Claim 主估计唯一合法来源；无需自己准备数据。",
        _object_schema(
            {"spec_id": {"type": "string"}},
            ["spec_id"],
        ),
    ),
    _function_schema(
        "run_speccurve",
        "提交规格网格并批量执行规格曲线。",
        _object_schema(
            {"spec_grid": {"type": "object", "additionalProperties": True}},
            ["spec_grid"],
        ),
    ),
    _function_schema(
        "run_diagnostics",
        "默认对预注册主规格运行诊断；可显式指定当前 claim 已登记的规格。负控可引用已估计的负控规格或结果列。",
        _object_schema(
            {
                "checks": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                },
                "spec_id": {
                    "type": "string",
                    "description": "可选；当前 claim 已登记的诊断规格。省略时锁定预注册主规格。",
                },
                "negative_control_spec_id": {
                    "type": "string",
                    "description": "可选；已登记且已估计的负控规格，其 x 应与诊断规格一致、y 应不同。",
                },
                "negative_control_outcome": {
                    "type": "string",
                    "description": "可选；面板中的真实负控结果列名。与 negative_control_spec_id 二选一。",
                },
            },
            ["checks"],
        ),
    ),
    _function_schema(
        "search_known_findings",
        "按解释变量、结果变量和关键词检索已知发现的只读视图。",
        _object_schema(
            {
                "x": {"type": "string"},
                "y": {"type": "string"},
                "keywords": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
            ["x", "y", "keywords"],
        ),
    ),
    _function_schema(
        "propose_claim",
        "必须在 finalize_claim 前调用且应尽早调用；登记假说、变量、预期方向、设计与计划诊断，提交后预注册锁定。",
        _object_schema(
            {
                "hypothesis": {"type": "string"},
                "x": {"type": "string"},
                "y": {"type": "string"},
                "expected_direction": {"type": "string"},
                "planned_design": {"type": "string"},
                "motivation": {
                    "type": "string",
                    "description": "该研究主张对应的现实问题与重要性。自主发现任务必填。",
                },
                "population": {
                    "type": "string",
                    "description": "IdeaCard 的目标总体。自主发现任务必填。",
                },
                "contribution": {
                    "type": "string",
                    "description": "若主回归支持预期方向，本研究新增什么知识。自主发现任务必填。",
                },
                "falsification": {
                    "type": "string",
                    "description": "什么主回归结果会推翻或不支持该主张。自主发现任务必填。",
                },
                "idea_source": {
                    "type": "string",
                    "description": "形成 IdeaCard 使用的非 X-Y 联合结果证据。自主发现任务必填。",
                },
                "planned_diagnostics": {
                    "type": "array",
                    "description": (
                        "预注册时承诺后续会通过 run_diagnostics 执行的诊断；"
                        "至少选择一项，只声明确实计划运行的诊断。"
                    ),
                    "items": {
                        "type": "string",
                        "enum": list(_DIAGNOSTIC_NAMES),
                    },
                    "minItems": 1,
                    "uniqueItems": True,
                },
            },
            [
                "hypothesis",
                "x",
                "y",
                "expected_direction",
                "planned_design",
                "planned_diagnostics",
            ],
        ),
    ),
    _function_schema(
        "finalize_claim",
        "按冻结的 ClaimDraft 契约提交最终结论。",
        ClaimDraft.model_json_schema(),
    ),
]


def tool_names() -> list[str]:
    """按向模型暴露的顺序返回全部工具名。"""

    return [schema["function"]["name"] for schema in TOOL_SCHEMAS]


__all__ = ["TOOL_SCHEMAS", "tool_names"]

from __future__ import annotations

import copy
import json
from typing import Any, Final

from shijie.actor.tools import TOOL_SCHEMAS as ACTOR_TOOL_SCHEMAS


_LEGACY_TOOL_NAMES = frozenset({"list_data", "query_panel", "read_documents"})


def _actor_parameter_schemas() -> dict[str, dict[str, Any]]:
    return {
        str(schema["function"]["name"]): copy.deepcopy(
            schema["function"]["parameters"]
        )
        for schema in ACTOR_TOOL_SCHEMAS
        if schema["function"]["name"] not in _LEGACY_TOOL_NAMES
    }


def _research_output_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "result": {},
            "correction": {"type": "object", "additionalProperties": True},
            "feedback": {"type": "object", "additionalProperties": True},
            "error": {"type": "object", "additionalProperties": True},
        },
        "required": ["ok"],
        "additionalProperties": True,
    }


TOOL_PARAMETER_SCHEMAS: Final[dict[str, dict[str, Any]]] = {
    "list_data": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
    "query_panel": {
        "type": "object",
        "properties": {
            "unit": {
                "type": "string",
                "enum": ["firm_year", "city_year"],
            },
            "variables": {
                "type": "array",
                "items": {"type": "string"},
            },
            "year_range": {
                "type": "array",
                "items": {"type": "integer"},
            },
            "filters": {
                "type": "object",
                "additionalProperties": True,
            },
        },
        "required": ["unit", "variables", "year_range", "filters"],
        "additionalProperties": False,
    },
    "read_documents": {
        "type": "object",
        "properties": {
            "doc_type": {
                "type": "string",
                "enum": ["annual_report", "gov_report"],
            },
            "entity_ids": {
                "type": "array",
                "items": {"type": "string"},
            },
            "year_range": {
                "type": "array",
                "items": {"type": "integer"},
            },
            "limit": {"type": "integer"},
            "max_chars": {"type": "integer"},
        },
        "required": ["doc_type", "entity_ids", "year_range"],
        "additionalProperties": False,
    },
    **_actor_parameter_schemas(),
}

TOOL_OUTPUT_SCHEMAS: Final[dict[str, dict[str, Any]]] = {
    "list_data": {
        "type": "object",
        "properties": {
            "tables": {"type": "array", "items": {"type": "string"}},
            "schemas": {"type": "array", "items": {}},
            "connectors": {"type": "array", "items": {}},
        },
        "required": ["tables", "schemas"],
        "additionalProperties": True,
    },
    "query_panel": {
        "type": "object",
        "properties": {
            "n_rows": {"type": "integer"},
            "columns": {"type": "array", "items": {"type": "string"}},
            "statistics": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": True,
                },
            },
            "result_hash": {"type": "string"},
            "manifest_entry": {
                "type": "object",
                "additionalProperties": True,
            },
        },
        "required": [
            "n_rows",
            "columns",
            "statistics",
            "result_hash",
            "manifest_entry",
        ],
        "additionalProperties": True,
    },
    "read_documents": {
        "type": "object",
        "properties": {
            "documents": {"type": "array", "items": {}},
            "limit": {"type": "integer"},
            "max_chars": {"type": "integer"},
        },
        "required": ["documents"],
        "additionalProperties": True,
    },
    **{
        name: _research_output_schema()
        for name in _actor_parameter_schemas()
    },
}


def parameter_schema(method: str) -> dict[str, Any]:
    """Return a defensive copy of the public method's parameter contract."""

    return copy.deepcopy(TOOL_PARAMETER_SCHEMAS[method])


# dsh 的 assertSupportedJsonSchema 只认这个子集（外加 title/description/default 这类注解）。
_DSH_SUPPORTED_KEYWORDS: Final[frozenset[str]] = frozenset(
    {
        "type",
        "oneOf",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "enum",
        "const",
        "title",
        "description",
        "default",
    }
)

# 需要在喂给 dsh 前丢掉的校验关键字。丢掉它们**不降低校验强度**：
# 真正的参数校验发生在 Python 服务侧的 dispatch 里（pydantic 模型仍用原始 schema），
# 这份只是给模型看的工具面。
_JSON_SCHEMA_KEYWORDS: Final[frozenset[str]] = frozenset(
    {
        "minItems",
        "maxItems",
        "uniqueItems",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "minLength",
        "maxLength",
        "pattern",
        "format",
        "multipleOf",
        "minProperties",
        "maxProperties",
        "allOf",
        "not",
        "if",
        "then",
        "else",
        "$defs",
        "definitions",
        "$schema",
        "$id",
        "$comment",
        "examples",
        "deprecated",
        "readOnly",
        "writeOnly",
        "propertyNames",
        "patternProperties",
        "dependentRequired",
        "dependentSchemas",
        "unevaluatedProperties",
        "unevaluatedItems",
        "prefixItems",
        "contains",
    }
)


def _flatten_for_dsh(node: Any, defs: dict[str, Any]) -> Any:
    """把 pydantic 生成的 schema 压成 dsh 支持的子集。

    dsh 的工具面只接受 type/oneOf/properties/required/additionalProperties/items/enum/const
    （`packages/core/tools` 的 assertSupportedJsonSchema），而 pydantic 会产出
    `$defs` / `$ref` / `anyOf`。三条转换：
      - `$ref` 就地内联（递归），随后删掉顶层 `$defs`；
      - `anyOf: [X, {"type": "null"}]` 是 pydantic 的可空写法，压成 X；
      - 其余 `anyOf` 改写成 `oneOf`。
    Python actor 侧仍用原始 schema，这里只改喂给 dsh 的那一份。
    """

    if isinstance(node, list):
        return [_flatten_for_dsh(item, defs) for item in node]
    if not isinstance(node, dict):
        return node

    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        target = defs.get(ref.split("/")[-1], {})
        merged = {**copy.deepcopy(target), **{k: v for k, v in node.items() if k != "$ref"}}
        return _flatten_for_dsh(merged, defs)

    options = node.get("anyOf")
    if isinstance(options, list):
        rest = {k: v for k, v in node.items() if k != "anyOf"}
        concrete = [o for o in options if o.get("type") != "null"]
        if len(concrete) == 1:
            return _flatten_for_dsh({**concrete[0], **rest}, defs)
        rest["oneOf"] = [_flatten_for_dsh(o, defs) for o in concrete]
        return rest

    return {
        key: _flatten_for_dsh(value, defs)
        for key, value in node.items()
        if key in _DSH_SUPPORTED_KEYWORDS or key not in _JSON_SCHEMA_KEYWORDS
    }


def dsh_tool_schemas(schemas: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """返回 dsh 可直接加载的 schema 副本（不改动传入对象）。"""

    flattened: dict[str, dict[str, Any]] = {}
    for name, schema in schemas.items():
        defs = schema.get("$defs", {})
        flattened[name] = _flatten_for_dsh(copy.deepcopy(schema), defs)
    return flattened


def rendered_tool_schemas() -> str:
    """Render the checked-in artifact consumed by the dsh tools plugin."""

    payload = {
        "version": 1,
        "parameters": dsh_tool_schemas(TOOL_PARAMETER_SCHEMAS),
        "outputs": dsh_tool_schemas(TOOL_OUTPUT_SCHEMAS),
    }
    return json.dumps(
        payload,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ) + "\n"


__all__ = [
    "TOOL_PARAMETER_SCHEMAS",
    "TOOL_OUTPUT_SCHEMAS",
    "parameter_schema",
    "rendered_tool_schemas",
]

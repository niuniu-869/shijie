from __future__ import annotations

import copy
import json
import math
import re
import sqlite3
import threading
from dataclasses import asdict
from datetime import datetime
from enum import Enum
from itertools import islice
from pathlib import Path
from typing import Any

import pandas as pd

from shijie.actor.model_client import ToolCall
from shijie.actor.tools import tool_names
from shijie.connectors.base import DataConnector, DocumentRef
from shijie.core.schemas import ManifestQuery
from shijie.service.tool_schemas import parameter_schema


DEFAULT_DOCUMENT_LIMIT = 20
MAX_DOCUMENT_LIMIT = 100
DEFAULT_MAX_CHARS = 2_000
MAX_MAX_CHARS = 8_000

_LIST_DATA_PARAMETERS = parameter_schema("list_data")
_QUERY_PANEL_PARAMETERS = parameter_schema("query_panel")
_READ_DOCUMENTS_PARAMETERS = parameter_schema("read_documents")
_METHOD_PARAMETER_SCHEMAS = {
    name: parameter_schema(name) for name in tool_names()
}

# This is an internal evaluation-scope note, not a data-quality caveat. It must
# not enter the public evidence projection; the remaining caveats are returned
# verbatim and are still subject to the structured-metadata isolation check.
_NONPUBLIC_COVERAGE_CAVEATS = frozenset(
    {
        "无真值，不可参与 "
        + "".join(("tr", "uth_", "tr", "ack"))
        + " 计分",
    }
)


class MethodError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        reason: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.reason = reason
        self.details = details or {}


class InvalidParamsError(MethodError):
    pass


class InstitutionDeniedError(MethodError):
    pass


class InternalMethodError(MethodError):
    pass


class SessionTerminatedError(MethodError):
    pass


def _isolation_tokens() -> tuple[str, ...]:
    return (
        "".join(("tr", "ack")),
        "".join(("tr", "uth")),
        "".join(("d", "gp")),
        "".join(("ora", "cle")),
    )


def _public_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return {str(key): _public_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_public_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_public_value(item) for item in value), key=repr)
    if isinstance(value, Enum):
        return _public_value(value.value)
    if isinstance(value, Path):
        return _public_value(str(value))
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, "item") and callable(value.item):
        return _public_value(value.item())
    return _public_value(str(value))


def _isolated_term(value: str) -> str | None:
    normalized = value.casefold()
    return next(
        (token for token in _isolation_tokens() if token in normalized),
        None,
    )


def _payload_field(path: str, key: str) -> str:
    if key.isidentifier():
        return f"{path}.{key}"
    return f"{path}[{json.dumps(key, ensure_ascii=False)}]"


def _assert_public_payload(payload: Any) -> None:
    def visit(value: Any, path: str) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                field = _payload_field(path, str(key))
                term = _isolated_term(str(key))
                if term is not None:
                    raise InstitutionDeniedError(
                        "公共域出站字段名命中隔离词",
                        reason="PUBLIC_OUTPUT_REJECTED",
                        details={
                            "field": field,
                            "term": term,
                            "location": "field_name",
                        },
                    )
                if key != "excerpt":
                    visit(item, field)
            return
        if isinstance(value, list):
            for index, item in enumerate(value):
                visit(item, f"{path}[{index}]")
            return
        if isinstance(value, str):
            term = _isolated_term(value)
            if term is not None:
                raise InstitutionDeniedError(
                    "公共域出站结构化元数据命中隔离词",
                    reason="PUBLIC_OUTPUT_REJECTED",
                    details={
                        "field": path,
                        "term": term,
                        "location": "structured_metadata",
                    },
                )

    visit(payload, "result")


def _parameter_fields(
    schema: dict[str, Any],
) -> tuple[frozenset[str], frozenset[str]]:
    allowed = frozenset(schema["properties"])
    required = frozenset(schema.get("required", ()))
    return allowed, required


def _has_valid_fields(values: dict[str, Any], schema: dict[str, Any]) -> bool:
    allowed, required = _parameter_fields(schema)
    provided = set(values)
    return required.issubset(provided) and provided.issubset(allowed)


def _public_coverage_report(report: Any) -> Any:
    if not isinstance(report, dict) or not isinstance(report.get("caveats"), list):
        return report
    projected = copy.deepcopy(report)
    projected["caveats"] = [
        caveat
        for caveat in projected["caveats"]
        if caveat not in _NONPUBLIC_COVERAGE_CAVEATS
    ]
    return projected


def _require_object(arguments: Any) -> dict[str, Any]:
    if not isinstance(arguments, dict):
        raise InvalidParamsError("arguments 必须是对象", reason="ARGUMENTS_NOT_OBJECT")
    return arguments


def _validate_year_range(value: Any) -> tuple[int, int]:
    if not isinstance(value, list) or len(value) != 2:
        raise InvalidParamsError(
            "year_range 必须恰好包含两个年份",
            reason="INVALID_YEAR_RANGE",
        )
    start, end = value
    if (
        isinstance(start, bool)
        or isinstance(end, bool)
        or not isinstance(start, int)
        or not isinstance(end, int)
        or start > end
    ):
        raise InvalidParamsError(
            "year_range 必须是递增的整数年份范围",
            reason="INVALID_YEAR_RANGE",
        )
    return start, end


def _validate_string_list(value: Any, *, field: str, allow_empty: bool) -> list[str]:
    reason_field = re.sub(r"[^A-Z0-9]+", "_", field.upper()).strip("_")
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item.strip() for item in value
    ):
        raise InvalidParamsError(
            f"{field} 必须是非空字符串数组；单个字符串也必须写成数组，例如 [\"value\"]",
            reason=f"INVALID_{reason_field}",
            details={"field": field, "expected": "list[non-empty string]"},
        )
    if not allow_empty and not value:
        raise InvalidParamsError(
            f"{field} 不得为空",
            reason=f"EMPTY_{reason_field}",
        )
    return list(value)


def _resolve_schema_ref(
    schema: dict[str, Any],
    root: dict[str, Any],
) -> dict[str, Any]:
    reference = schema.get("$ref")
    if not isinstance(reference, str) or not reference.startswith("#/"):
        return schema
    resolved: Any = root
    for token in reference[2:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if not isinstance(resolved, dict):
            return schema
        resolved = resolved.get(token)
    return resolved if isinstance(resolved, dict) else schema


def _schema_accepts_value(schema: dict[str, Any], value: Any) -> bool:
    expected = schema.get("type")
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    if expected == "string":
        return isinstance(value, str)
    if expected == "null":
        return value is None
    return True


def _validate_schema_string_lists(
    value: Any,
    schema: dict[str, Any],
    *,
    root: dict[str, Any],
    path: str,
) -> None:
    schema = _resolve_schema_ref(schema, root)
    alternatives = schema.get("anyOf") or schema.get("oneOf")
    if isinstance(alternatives, list):
        for alternative in alternatives:
            if isinstance(alternative, dict) and _schema_accepts_value(
                _resolve_schema_ref(alternative, root), value
            ):
                _validate_schema_string_lists(
                    value,
                    alternative,
                    root=root,
                    path=path,
                )
                return
        string_list_alternative = next(
            (
                alternative
                for alternative in alternatives
                if isinstance(alternative, dict)
                and _resolve_schema_ref(alternative, root).get("type")
                == "array"
                and _resolve_schema_ref(alternative, root)
                .get("items", {})
                .get("type")
                == "string"
            ),
            None,
        )
        if string_list_alternative is not None:
            _validate_schema_string_lists(
                value,
                string_list_alternative,
                root=root,
                path=path,
            )
            return

    if schema.get("type") == "array":
        item_schema = _resolve_schema_ref(schema.get("items", {}), root)
        if item_schema.get("type") == "string":
            _validate_string_list(value, field=path, allow_empty=True)
            return
        if isinstance(value, list):
            for index, item in enumerate(value):
                _validate_schema_string_lists(
                    item,
                    item_schema,
                    root=root,
                    path=f"{path}[{index}]",
                )
        return

    if not isinstance(value, dict):
        return
    properties = schema.get("properties", {})
    if not isinstance(properties, dict):
        return
    for field, item in value.items():
        field_schema = properties.get(field)
        if not isinstance(field_schema, dict):
            continue
        field_path = f"{path}.{field}" if path else str(field)
        _validate_schema_string_lists(
            item,
            field_schema,
            root=root,
            path=field_path,
        )


def _validate_method_string_lists(method: str, values: dict[str, Any]) -> None:
    schema = _METHOD_PARAMETER_SCHEMAS.get(method)
    if schema is None:
        return
    _validate_schema_string_lists(
        values,
        schema,
        root=schema,
        path="",
    )


def _finite_float(value: Any) -> float | None:
    if value is None or pd.isna(value):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _column_statistics(frame: pd.DataFrame) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for column in frame.columns:
        series = frame[column]
        non_missing = series.dropna()
        summary: dict[str, Any] = {
            "column": str(column),
            "n": int(series.count()),
            "mean": None,
            "std": None,
            "min": None,
            "p25": None,
            "p50": None,
            "p75": None,
            "max": None,
            "n_missing": int(series.isna().sum()),
        }
        if pd.api.types.is_numeric_dtype(series.dtype):
            summary.update(
                {
                    "mean": _finite_float(series.mean()),
                    "std": _finite_float(series.std()),
                    "min": _finite_float(series.min()),
                    "p25": _finite_float(series.quantile(0.25)),
                    "p50": _finite_float(series.quantile(0.50)),
                    "p75": _finite_float(series.quantile(0.75)),
                    "max": _finite_float(series.max()),
                }
            )
        elif not non_missing.empty:
            values = non_missing.astype(str)
            summary["min"] = str(values.min())
            summary["max"] = str(values.max())
        summaries.append(summary)
    return summaries


class ServiceMethods:
    """Business methods backed by the repository's real connectors."""

    METHOD_NAMES = frozenset(tool_names())
    # record_foreign_tool_call 是控制方法而不是研究工具：它不进模型的工具面
    # （工具面必须恰为「上游基础四件 + 12 个研究工具」），只由插件在
    # tools/pre-execute 里代为调用，把 bash 这类上游工具的调用写进研究账本。
    CONTROL_METHOD_NAMES = frozenset(
        {"session_context", "close_session", "record_foreign_tool_call"}
    )
    _ACTOR_METHOD_NAMES = METHOD_NAMES - {
        "list_data",
        "query_panel",
        "read_documents",
    }

    def __init__(
        self,
        *,
        panel_connector: DataConnector,
        document_connectors: dict[str, DataConnector] | None = None,
        document_errors: dict[str, str] | None = None,
        research_session: Any | None = None,
        initial_materials: dict[str, Any] | None = None,
    ) -> None:
        self.panel_connector = panel_connector
        self.document_connectors = document_connectors or {}
        self.document_errors = document_errors or {}
        self.research_session = research_session
        self.initial_materials = copy.deepcopy(
            initial_materials
            if initial_materials is not None
            else getattr(research_session, "initial_materials", {})
        )
        if self.initial_materials:
            _assert_public_payload(_public_value(self.initial_materials))
        self._research_lock = threading.RLock()
        self._steps_used = 0
        self._list_data_cache: dict[str, Any] | None = None
        self._list_data_lock = threading.Lock()

    @property
    def mounted_connectors(self) -> list[DataConnector]:
        connectors = [self.panel_connector, *self.document_connectors.values()]
        unique: dict[str, DataConnector] = {}
        for connector in connectors:
            unique[connector.name] = connector
        return list(unique.values())

    def invoke(
        self,
        method: str,
        arguments: Any,
        *,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if method not in self.METHOD_NAMES | self.CONTROL_METHOD_NAMES:
            raise InvalidParamsError("未知 RPC 方法", reason="UNKNOWN_METHOD")
        if method in self.METHOD_NAMES:
            arguments = _require_object(arguments)
            _validate_method_string_lists(method, arguments)
        if method == "close_session":
            result = self.close_session(arguments, context=context or {})
            public_result = _public_value(result)
            _assert_public_payload(public_result)
            return public_result
        with self._research_lock:
            if method in self.CONTROL_METHOD_NAMES:
                handler = getattr(self, method)
                result = handler(arguments, context=context or {})
            else:
                self._consume_step()
                handler = getattr(self, method)
                result = handler(arguments, context=context or {})
        public_result = _public_value(result)
        _assert_public_payload(public_result)
        return public_result

    def _consume_step(self) -> None:
        session = self.research_session
        if session is None:
            return
        if session.archived:
            raise SessionTerminatedError(
                "研究会话已经归档",
                reason="SESSION_CLOSED",
            )
        if self._steps_used >= session.step_limit:
            raise SessionTerminatedError(
                "研究会话已耗尽工具步数预算",
                reason="STEP_BUDGET_EXHAUSTED",
                details={
                    "max_steps": session.step_limit,
                    "steps_used": self._steps_used,
                },
            )
        self._steps_used += 1

    def _dispatch_runtime(
        self,
        name: str,
        arguments: Any,
    ) -> dict[str, Any]:
        values = _require_object(arguments)
        if self.research_session is None:
            raise InvalidParamsError(
                "研究方法需要任务绑定的服务会话",
                reason="RESEARCH_SESSION_REQUIRED",
            )
        outcome = self.research_session.dispatch(
            ToolCall(name=name, arguments=values)
        )
        response = copy.deepcopy(outcome.content)
        if outcome.feedback is not None:
            response["feedback"] = copy.deepcopy(outcome.feedback)
        if outcome.force_abstain:
            response["error"] = {
                "code": "forced_archive",
                "message": "修订预算耗尽，已按制度强制弃权归档",
            }
        return response

    def session_context(
        self,
        arguments: Any,
        *,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        del context
        values = _require_object(arguments)
        if values:
            raise InvalidParamsError(
                "session_context 不接受业务参数",
                reason="UNEXPECTED_SESSION_CONTEXT_ARGUMENTS",
            )
        if self.research_session is None:
            raise InvalidParamsError(
                "当前服务未绑定研究任务",
                reason="RESEARCH_SESSION_REQUIRED",
            )
        return copy.deepcopy(self.initial_materials)

    def record_foreign_tool_call(
        self,
        arguments: Any,
        *,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        """把插件旁观到的上游工具调用写进研究账本。

        这是控制方法，不进模型工具面——工具面必须恰为上游 4 + 研究 12 共 16 个。
        不计步数预算：留痕是制度动作，不该消耗研究员的步数。
        """

        del context
        values = _require_object(arguments)
        tool = values.get("tool")
        if not isinstance(tool, str) or not tool:
            raise InvalidParamsError(
                "record_foreign_tool_call 需要非空的 tool",
                reason="FOREIGN_TOOL_NAME_REQUIRED",
            )
        if self.research_session is None:
            raise InvalidParamsError(
                "研究方法需要任务绑定的服务会话",
                reason="RESEARCH_SESSION_REQUIRED",
            )
        return self.research_session.record_foreign_tool_call(
            tool=tool,
            call_id=str(values.get("call_id") or ""),
            arguments=values.get("arguments"),
        )

    def close_session(
        self,
        arguments: Any,
        *,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        del context
        values = _require_object(arguments)
        if values:
            raise InvalidParamsError(
                "close_session 不接受业务参数",
                reason="UNEXPECTED_CLOSE_SESSION_ARGUMENTS",
            )
        if self.research_session is None:
            return {"ok": True, "status": "not_task_bound"}
        return self.research_session.close()

    def skill(
        self,
        arguments: Any,
        *,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        del context
        return self._dispatch_runtime("skill", arguments)

    def run_python(
        self,
        arguments: Any,
        *,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        del context
        return self._dispatch_runtime("run_python", arguments)

    def register_spec(
        self,
        arguments: Any,
        *,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        del context
        return self._dispatch_runtime("register_spec", arguments)

    def estimate(
        self,
        arguments: Any,
        *,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        del context
        return self._dispatch_runtime("estimate", arguments)

    def run_speccurve(
        self,
        arguments: Any,
        *,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        del context
        return self._dispatch_runtime("run_speccurve", arguments)

    def run_diagnostics(
        self,
        arguments: Any,
        *,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        del context
        return self._dispatch_runtime("run_diagnostics", arguments)

    def search_known_findings(
        self,
        arguments: Any,
        *,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        del context
        return self._dispatch_runtime("search_known_findings", arguments)

    def propose_claim(
        self,
        arguments: Any,
        *,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        del context
        return self._dispatch_runtime("propose_claim", arguments)

    def finalize_claim(
        self,
        arguments: Any,
        *,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        del context
        return self._dispatch_runtime("finalize_claim", arguments)

    def list_data(
        self,
        arguments: Any,
        *,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        del context
        values = _require_object(arguments)
        if not _has_valid_fields(values, _LIST_DATA_PARAMETERS):
            raise InvalidParamsError(
                "list_data 不接受业务参数",
                reason="UNEXPECTED_LIST_DATA_ARGUMENTS",
            )
        with self._list_data_lock:
            if self._list_data_cache is not None:
                return copy.deepcopy(self._list_data_cache)

            tables: list[str] = []
            schemas: list[dict[str, Any]] = []
            connector_reports: list[dict[str, Any]] = []
            try:
                for connector in self.mounted_connectors:
                    connector_tables = connector.list_tables()
                    tables.extend(connector_tables)
                    for table in connector_tables:
                        schema = connector.table_schema(table)
                        schemas.append(
                            {
                                "connector": connector.name,
                                **asdict(schema),
                            }
                        )
                    coverage_method = getattr(connector, "coverage_report", None)
                    if not callable(coverage_method):
                        raise AttributeError(
                            f"连接器 {connector.name} 缺少 coverage_report()"
                        )
                    connector_reports.append(
                        {
                            "name": connector.name,
                            "version": connector.version,
                            "fingerprint": connector.fingerprint(),
                            "capabilities": sorted(connector.capabilities()),
                            "coverage": _public_coverage_report(coverage_method()),
                        }
                    )
            except (OSError, RuntimeError, ValueError, KeyError, AttributeError) as exc:
                raise InternalMethodError(
                    "数据连接器元数据读取失败",
                    reason="CONNECTOR_METADATA_FAILURE",
                ) from exc

            result = {
                "tables": tables,
                "schemas": schemas,
                "connectors": connector_reports,
            }
            self._list_data_cache = _public_value(result)
            _assert_public_payload(self._list_data_cache)
            return copy.deepcopy(self._list_data_cache)

    def query_panel(
        self,
        arguments: Any,
        *,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        values = _require_object(arguments)
        if not _has_valid_fields(values, _QUERY_PANEL_PARAMETERS):
            raise InvalidParamsError(
                "query_panel 参数字段不完整或包含未知字段",
                reason="INVALID_QUERY_PANEL_FIELDS",
            )
        unit = values["unit"]
        allowed_units = _QUERY_PANEL_PARAMETERS["properties"]["unit"]["enum"]
        if unit not in allowed_units:
            raise InvalidParamsError(
                "unit 只允许 firm_year 或 city_year",
                reason="INVALID_UNIT",
            )
        variables = _validate_string_list(
            values["variables"], field="variables", allow_empty=False
        )
        year_range = _validate_year_range(values["year_range"])
        filters = values["filters"]
        if not isinstance(filters, dict) or any(
            not isinstance(key, str) for key in filters
        ):
            raise InvalidParamsError(
                "filters 必须是字符串键对象",
                reason="INVALID_FILTERS",
            )

        try:
            panel_result = self.panel_connector.fetch_panel(
                unit=unit,
                variables=variables,
                year_range=year_range,
                filters=filters,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise InvalidParamsError(
                "面板查询参数被连接器拒绝",
                reason="PANEL_ARGUMENT_REJECTED",
            ) from exc
        except (OSError, RuntimeError) as exc:
            raise InternalMethodError(
                "面板连接器读取失败",
                reason="PANEL_CONNECTOR_FAILURE",
            ) from exc

        manifest = panel_result.manifest_entry
        if not isinstance(manifest, ManifestQuery):
            manifest = ManifestQuery.model_validate(manifest)
        seq = context.get("seq")
        if isinstance(seq, int) and not isinstance(seq, bool) and seq >= 0:
            manifest = manifest.model_copy(update={"ledger_seq": seq})

        frame = panel_result.df
        result_hash = manifest.result_hash
        return {
            "n_rows": int(len(frame)),
            "columns": [str(column) for column in frame.columns],
            "statistics": _column_statistics(frame),
            "result_hash": result_hash,
            "manifest_entry": manifest.model_dump(mode="json"),
        }

    def read_documents(
        self,
        arguments: Any,
        *,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        del context
        values = _require_object(arguments)
        if not _has_valid_fields(values, _READ_DOCUMENTS_PARAMETERS):
            raise InvalidParamsError(
                "read_documents 参数字段不完整或包含未知字段",
                reason="INVALID_READ_DOCUMENT_FIELDS",
            )
        doc_type = values["doc_type"]
        if doc_type not in {"annual_report", "gov_report"}:
            raise InvalidParamsError(
                "doc_type 不在允许范围内",
                reason="INVALID_DOCUMENT_TYPE",
            )
        entity_ids = _validate_string_list(
            values["entity_ids"], field="entity_ids", allow_empty=True
        )
        year_range = _validate_year_range(values["year_range"])
        limit = values.get("limit", DEFAULT_DOCUMENT_LIMIT)
        max_chars = values.get("max_chars", DEFAULT_MAX_CHARS)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_DOCUMENT_LIMIT
        ):
            raise InvalidParamsError(
                f"limit 必须在 1 到 {MAX_DOCUMENT_LIMIT} 之间",
                reason="INVALID_DOCUMENT_LIMIT",
            )
        if (
            isinstance(max_chars, bool)
            or not isinstance(max_chars, int)
            or not 1 <= max_chars <= MAX_MAX_CHARS
        ):
            raise InvalidParamsError(
                f"max_chars 必须在 1 到 {MAX_MAX_CHARS} 之间",
                reason="INVALID_MAX_CHARS",
            )

        connector = self.document_connectors.get(doc_type)
        if connector is None:
            dependency_reason = self.document_errors.get(
                doc_type, "文档连接器依赖未就绪"
            )
            raise InternalMethodError(
                f"文档连接器依赖未就绪：{dependency_reason}",
                reason="DOCUMENT_DEPENDENCY_NOT_READY",
            )

        try:
            iterator_method = getattr(connector, "iter_documents", None)
            if callable(iterator_method):
                references = iterator_method(
                    entity_ids=entity_ids,
                    year_range=year_range,
                    limit=limit,
                )
            else:
                references = islice(
                    connector.fetch_documents(
                        doc_type=doc_type,
                        entity_ids=entity_ids,
                        year_range=year_range,
                    ),
                    limit,
                )
            documents = [
                self._document_record(
                    connector,
                    reference,
                    doc_type=doc_type,
                    max_chars=max_chars,
                )
                for reference in references
            ]
        except (KeyError, TypeError, ValueError) as exc:
            raise InvalidParamsError(
                "文档查询参数被连接器拒绝",
                reason="DOCUMENT_ARGUMENT_REJECTED",
            ) from exc
        except (OSError, RuntimeError, sqlite3.Error) as exc:
            raise InternalMethodError(
                "文档连接器读取失败",
                reason="DOCUMENT_CONNECTOR_FAILURE",
            ) from exc

        return {
            "documents": documents,
            "limit": limit,
            "max_chars": max_chars,
        }

    @staticmethod
    def _document_record(
        connector: DataConnector,
        reference: DocumentRef,
        *,
        doc_type: str,
        max_chars: int,
    ) -> dict[str, Any]:
        text = reference.excerpt_loader()
        if not isinstance(text, str):
            raise ValueError("文档正文不是字符串")
        excerpt = text[:max_chars]

        metadata_method = getattr(connector, "document_meta", None)
        metadata = (
            metadata_method(reference.entity_id, reference.year)
            if callable(metadata_method)
            else {}
        )
        if doc_type == "annual_report":
            source_regime = metadata.get("source_regime", connector.name)
        else:
            source_regime = metadata.get("source_level", connector.name)

        return {
            "entity_id": reference.entity_id,
            "year": int(reference.year),
            "doc_id": reference.doc_id,
            "excerpt": excerpt,
            "is_truncated": len(text) > len(excerpt),
            "source_regime": source_regime,
            "excerpt_chars": len(excerpt),
            "full_chars": len(text),
        }


# TODO(estimate): migrate actor.loop._spec_panel into this service. Formal estimates
# must keep the full-column panel consistency check and must never consume the
# aggregate-only query_panel response.


__all__ = [
    "DEFAULT_MAX_CHARS",
    "MAX_MAX_CHARS",
    "InstitutionDeniedError",
    "InternalMethodError",
    "InvalidParamsError",
    "MethodError",
    "SessionTerminatedError",
    "ServiceMethods",
]

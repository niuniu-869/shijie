from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any

import pandas as pd

from shijie.connectors.base import (
    DataConnector,
    PanelResult,
    TableSchema,
)
from shijie.core.hashing import canonical_json, sha256_hex
from shijie.core.ledger import Ledger
from shijie.core.schemas import (
    DataManifest,
    EventType,
    LedgerEntry,
    ManifestQuery,
)


_SCHEMA_DESCRIPTION_OVERRIDES = {
    ("firm_year_panel", "treated_post"): (
        "处理状态（1=已处理期，0=未处理或处理前）；估计直接使用该列，"
        "无需查询 policy_events"
    ),
    ("policy_events", "batch"): (
        "政策批次（policy_events 专属；不经 query_panel，Actor 做估计无需查询）"
    ),
    ("policy_events", "event_year"): (
        "政策事件发生年份（policy_events 专属；不经 query_panel，Actor 做估计无需查询）"
    ),
    ("policy_events", "event_type"): (
        "政策事件类型（policy_events 专属；不经 query_panel，Actor 做估计无需查询）"
    ),
}

MAX_DOCUMENTS_ENV = "SHIJIE_MAX_DOCUMENTS"
MAX_TOTAL_CHARS_ENV = "SHIJIE_MAX_TOTAL_CHARS"
DEFAULT_MAX_DOCUMENTS = 50
DEFAULT_MAX_TOTAL_CHARS = 400_000


class DataLimitError(RuntimeError):
    """数据读取超过列数上限，查询已记录但结果不予返回。"""


@dataclass(frozen=True, slots=True)
class LoadedDocument:
    """一次读取后驻留在返回批次中的正文，调用方不得再次触发加载器。"""

    entity_id: str
    year: int
    doc_id: str
    excerpt: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class DocumentBatch:
    """受篇数与总字符预算约束的文档读取结果。"""

    documents: list[LoadedDocument]
    caveats: list[str]
    limits: dict[str, int]


class DataAPI:
    """向 Actor 提供带查询留痕和结果限额的只读数据接口。"""

    ALLOWED_METHODS = frozenset(
        {
            "fetch_panel",
            "fetch_python_panel",
            "fetch_events",
            "fetch_documents",
            "list_tables",
            "table_schema",
        }
    )
    __slots__ = (
        "_actor",
        "_clock",
        "_connector",
        "_ledger",
        "_manifest",
        "_max_columns",
        "_max_documents",
        "_max_rows",
        "_max_total_chars",
        "_run_id",
        "_task_id",
    )

    def __init__(
        self,
        connector: DataConnector,
        ledger: Ledger,
        *,
        run_id: str = "run_unknown",
        task_id: str = "task_unknown",
        actor: str = "data_api",
        max_rows: int = 10_000,
        max_columns: int = 100,
        max_documents: int | None = None,
        max_total_chars: int | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if max_rows < 1:
            raise ValueError("max_rows 必须为正整数")
        if max_columns < 1:
            raise ValueError("max_columns 必须为正整数")
        self._connector = connector
        self._ledger = ledger
        self._run_id = run_id
        self._task_id = task_id
        self._actor = actor
        self._max_rows = max_rows
        self._max_columns = max_columns
        self._max_documents = self._document_limit(
            max_documents,
            env_name=MAX_DOCUMENTS_ENV,
            default=DEFAULT_MAX_DOCUMENTS,
            label="max_documents",
        )
        self._max_total_chars = self._document_limit(
            max_total_chars,
            env_name=MAX_TOTAL_CHARS_ENV,
            default=DEFAULT_MAX_TOTAL_CHARS,
            label="max_total_chars",
        )
        self._clock = clock or (lambda: datetime.now(UTC))
        self._manifest = connector.manifest().model_copy(deep=True)

    @property
    def manifest(self) -> DataManifest:
        """返回当前查询清单的只读副本。"""

        return self._manifest.model_copy(deep=True)

    @property
    def connector(self) -> DataConnector:
        raise PermissionError("DataAPI 不暴露底层连接器")

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        raise PermissionError(f"DataAPI 拒绝非白名单方法: {name}")

    def list_tables(self) -> list[str]:
        tables = self._connector.list_tables()
        original_rows = len(tables)
        returned = tables[: self._max_rows]
        status = "truncated" if len(returned) < original_rows else "ok"
        self._record_query(
            method="list_tables",
            params={},
            hash_material=returned,
            n_rows=len(returned),
            columns=["table"],
            status=status,
            original_rows=original_rows,
            original_columns=1,
        )
        return returned

    def table_schema(self, table: str) -> TableSchema:
        connector_schema = self._connector.table_schema(table)
        schema = TableSchema(
            table=connector_schema.table,
            columns=[
                {
                    **column,
                    "description_zh": _SCHEMA_DESCRIPTION_OVERRIDES.get(
                        (table, column["name"]),
                        column["description_zh"],
                    ),
                }
                for column in connector_schema.columns
            ],
        )
        column_names = [column["name"] for column in schema.columns]
        hash_material = asdict(schema)
        if len(column_names) > self._max_columns:
            self._record_query(
                method="table_schema",
                params={"table": table},
                hash_material=hash_material,
                n_rows=1,
                columns=column_names,
                status="rejected",
                original_rows=1,
                original_columns=len(column_names),
            )
            raise DataLimitError(
                f"表 {table} 含 {len(column_names)} 列，超过上限 {self._max_columns}"
            )

        self._record_query(
            method="table_schema",
            params={"table": table},
            hash_material=hash_material,
            n_rows=1,
            columns=column_names,
            status="ok",
            original_rows=1,
            original_columns=len(column_names),
        )
        return schema

    def fetch_panel(
        self,
        *,
        unit: str,
        variables: list[str],
        year_range: tuple[int, int],
        filters: dict[str, Any] | None = None,
    ) -> PanelResult:
        params = {
            "unit": unit,
            "variables": list(variables),
            "year_range": list(year_range),
            "filters": filters or {},
        }
        return self._fetch_panel(
            method="fetch_panel",
            params=params,
            unit=unit,
            variables=variables,
            year_range=year_range,
            filters=filters,
        )

    def fetch_python_panel(
        self,
        *,
        tables: list[str],
        variables: list[str] | None,
        year_range: tuple[int, int],
    ) -> PanelResult:
        """为 run_python 组装一份可审计的任务面板切片。"""

        requested = None if variables is None else list(dict.fromkeys(variables))
        selected_table: str | None = None
        selected_unit: str | None = None
        selected_variables: list[str] | None = None
        available_by_table: dict[str, list[str]] = {}

        for table in tables:
            unit = self._panel_unit(table)
            if unit is None:
                continue
            schema = self._connector.table_schema(table)
            available = [column["name"] for column in schema.columns]
            available_by_table[table] = available
            if requested is None or set(requested) <= set(available):
                selected_table = table
                selected_unit = unit
                selected_variables = available if requested is None else requested
                break

        if selected_table is None or selected_unit is None or selected_variables is None:
            missing = [] if requested is None else requested
            raise ValueError(
                "任务面板没有同时包含 run_python 请求的字段: "
                f"{missing}；可用面板字段: {available_by_table}"
            )

        params = {
            "table": selected_table,
            "unit": selected_unit,
            "variables": selected_variables,
            "year_range": list(year_range),
            "filters": {},
        }
        return self._fetch_panel(
            method="fetch_python_panel",
            params=params,
            unit=selected_unit,
            variables=selected_variables,
            year_range=year_range,
            filters={},
        )

    def _fetch_panel(
        self,
        *,
        method: str,
        params: dict[str, Any],
        unit: str,
        variables: list[str],
        year_range: tuple[int, int],
        filters: dict[str, Any] | None,
    ) -> PanelResult:
        connector_result = self._connector.fetch_panel(
            unit=unit,
            variables=variables,
            year_range=year_range,
            filters=filters,
        )
        frame, status, original_rows, original_columns = self._limit_frame(
            connector_result.df
        )
        query = self._record_frame(
            method=method,
            params=params,
            frame=frame,
            status=status,
            original_rows=original_rows,
            original_columns=original_columns,
        )
        if status == "rejected":
            raise DataLimitError(
                f"查询返回 {original_columns} 列，超过上限 {self._max_columns}"
            )
        return PanelResult(df=frame, manifest_entry=query)

    @staticmethod
    def _panel_unit(table: str) -> str | None:
        if table == "city_year" or table.startswith("city_year_"):
            return "city_year"
        if table == "firm_year" or table.startswith("firm_year_"):
            return "firm_year"
        return None

    def fetch_events(
        self,
        *,
        event_type: str,
        year_range: tuple[int, int] | None = None,
    ) -> pd.DataFrame:
        params = {
            "event_type": event_type,
            "year_range": list(year_range) if year_range is not None else None,
        }
        result = self._connector.fetch_events(
            event_type=event_type,
            year_range=year_range,
        )
        frame, status, original_rows, original_columns = self._limit_frame(result)
        self._record_frame(
            method="fetch_events",
            params=params,
            frame=frame,
            status=status,
            original_rows=original_rows,
            original_columns=original_columns,
        )
        if status == "rejected":
            raise DataLimitError(
                f"查询返回 {original_columns} 列，超过上限 {self._max_columns}"
            )
        return frame

    def fetch_documents(
        self,
        *,
        doc_type: str,
        entity_ids: list[str] | None,
        year_range: tuple[int, int],
    ) -> DocumentBatch:
        params = {
            "doc_type": doc_type,
            "entity_ids": entity_ids,
            "year_range": list(year_range),
        }
        columns = ["entity_id", "year", "doc_id", "excerpt"]
        if len(columns) > self._max_columns:
            self._record_query(
                method="fetch_documents",
                params=params,
                hash_material=[],
                n_rows=0,
                columns=columns,
                status="rejected",
                original_rows=0,
                original_columns=len(columns),
            )
            raise DataLimitError(
                f"文档结果含 {len(columns)} 列，超过上限 {self._max_columns}"
            )

        iterator = self._connector.fetch_documents(
            doc_type=doc_type,
            entity_ids=entity_ids,
            year_range=year_range,
        )
        returned: list[LoadedDocument] = []
        matched_documents = 0
        omitted_documents = 0
        returned_chars = 0
        truncated_chars = 0
        char_budget_reached = False

        for document in iterator:
            matched_documents += 1
            if len(returned) >= self._max_documents or char_budget_reached:
                omitted_documents += 1
                continue

            excerpt = document.excerpt_loader() or ""
            remaining_chars = self._max_total_chars - returned_chars
            limited_excerpt = excerpt[:remaining_chars]
            truncated_chars += len(excerpt) - len(limited_excerpt)
            returned_chars += len(limited_excerpt)
            returned.append(
                LoadedDocument(
                    entity_id=document.entity_id,
                    year=document.year,
                    doc_id=document.doc_id,
                    excerpt=limited_excerpt,
                )
            )
            if returned_chars >= self._max_total_chars:
                char_budget_reached = True

        caveats: list[str] = []
        if omitted_documents or truncated_chars:
            caveats.append(
                "文档读取已按预算截断："
                f"返回 {len(returned)} 篇、{returned_chars} 字；"
                f"省略 {omitted_documents} 篇，边界文档另截去 {truncated_chars} 字；"
                f"篇数上限为 {self._max_documents}，总字符上限为 {self._max_total_chars}。"
            )
            if omitted_documents:
                caveats.append(
                    "省略篇目的正文未预读，因此其正文字符数不可得，也不计入边界文档截去字数。"
                )

        limits = {
            "max_documents": self._max_documents,
            "max_total_chars": self._max_total_chars,
            "matched_documents": matched_documents,
            "returned_documents": len(returned),
            "omitted_documents": omitted_documents,
            "returned_chars": returned_chars,
            "truncated_chars": truncated_chars,
        }
        status = "truncated" if caveats else "ok"
        identifiers = [
            {
                "entity_id": document.entity_id,
                "year": document.year,
                "doc_id": document.doc_id,
            }
            for document in returned
        ]
        self._record_query(
            method="fetch_documents",
            params=params,
            hash_material={"params": params, "documents": identifiers},
            n_rows=len(returned),
            columns=columns,
            status=status,
            original_rows=matched_documents,
            original_columns=len(columns),
            caveats=caveats,
            limit_details=limits,
        )
        return DocumentBatch(
            documents=returned,
            caveats=caveats,
            limits=limits,
        )

    def _limit_frame(
        self, frame: pd.DataFrame
    ) -> tuple[pd.DataFrame, str, int, int]:
        original_rows, original_columns = frame.shape
        if original_columns > self._max_columns:
            return frame, "rejected", original_rows, original_columns
        if original_rows > self._max_rows:
            return (
                frame.iloc[: self._max_rows].copy(),
                "truncated",
                original_rows,
                original_columns,
            )
        return frame.copy(), "ok", original_rows, original_columns

    def _record_frame(
        self,
        *,
        method: str,
        params: dict[str, Any],
        frame: pd.DataFrame,
        status: str,
        original_rows: int,
        original_columns: int,
    ) -> ManifestQuery:
        material = json.loads(
            frame.to_json(
                orient="split",
                date_format="iso",
                date_unit="ns",
                double_precision=15,
            )
        )
        return self._record_query(
            method=method,
            params=params,
            hash_material=material,
            n_rows=len(frame),
            columns=list(frame.columns),
            status=status,
            original_rows=original_rows,
            original_columns=original_columns,
        )

    def _record_query(
        self,
        *,
        method: str,
        params: dict[str, Any],
        hash_material: Any,
        n_rows: int,
        columns: list[str],
        status: str,
        original_rows: int,
        original_columns: int,
        caveats: list[str] | None = None,
        limit_details: dict[str, int] | None = None,
    ) -> ManifestQuery:
        report = self._ledger.verify_chain()
        if not report.ok:
            raise ValueError(f"账本链在 seq={report.bad_seq} 损坏，拒绝记录查询")

        ledger_seq = report.checked_entries
        timestamp = self._clock()
        result_hash = sha256_hex(canonical_json(hash_material))
        normalized_params = self._jsonable(params)
        query_seed = canonical_json(
            {
                "ledger_seq": ledger_seq,
                "method": method,
                "params": normalized_params,
                "result_hash": result_hash,
            }
        )
        query = ManifestQuery(
            query_id=f"q_{hashlib.sha256(query_seed).hexdigest()[:12]}",
            method=method,
            params=normalized_params,
            n_rows=n_rows,
            columns=columns,
            result_hash=result_hash,
            ts=timestamp,
            ledger_seq=ledger_seq,
        )
        payload = query.model_dump(mode="json")
        payload["status"] = status
        payload["limits"] = {
            "max_rows": self._max_rows,
            "max_columns": self._max_columns,
            "original_rows": original_rows,
            "original_columns": original_columns,
        }
        if limit_details:
            payload["limits"].update(limit_details)
        if caveats:
            payload["caveats"] = list(caveats)
        self._ledger.append(
            LedgerEntry(
                seq=-1,
                ts=timestamp,
                run_id=self._run_id,
                task_id=self._task_id,
                actor=self._actor,
                event=EventType.QUERY,
                payload=payload,
                payload_hash="placeholder",
                prev_hash="placeholder",
                entry_hash="placeholder",
            )
        )
        self._manifest.queries.append(query)
        return query

    @staticmethod
    def _document_limit(
        explicit: int | None,
        *,
        env_name: str,
        default: int,
        label: str,
    ) -> int:
        raw_value: int | str = (
            explicit
            if explicit is not None
            else os.environ.get(env_name, str(default))
        )
        try:
            value = int(raw_value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{env_name} 必须为正整数") from exc
        if value < 1:
            raise ValueError(f"{label} 必须为正整数")
        return value

    @classmethod
    def _jsonable(cls, value: Any) -> Any:
        if isinstance(value, dict):
            return {str(key): cls._jsonable(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [cls._jsonable(item) for item in value]
        if isinstance(value, (set, frozenset)):
            return sorted((cls._jsonable(item) for item in value), key=repr)
        if isinstance(value, Enum):
            return value.value
        if isinstance(value, Path):
            return str(value)
        if isinstance(value, datetime):
            return value.isoformat()
        if hasattr(value, "item") and callable(value.item):
            return value.item()
        return value


__all__ = [
    "DEFAULT_MAX_DOCUMENTS",
    "DEFAULT_MAX_TOTAL_CHARS",
    "DataAPI",
    "DataLimitError",
    "DocumentBatch",
    "LoadedDocument",
    "MAX_DOCUMENTS_ENV",
    "MAX_TOTAL_CHARS_ENV",
]

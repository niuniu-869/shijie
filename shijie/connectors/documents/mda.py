"""上市公司年报 MD&A 全文的只读文档连接器。"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
from collections.abc import Collection, Iterator, Sequence
from functools import partial
from pathlib import Path
from typing import Any

import pandas as pd

from shijie.connectors.base import (
    DataConnector,
    DocumentRef,
    PanelResult,
    TableSchema,
)
from shijie.core.schemas import DataManifest


MDA_DB_ENV = "SHIJIE_MDA_DB"
TABLE_NAMES = ("mda_reports",)

# 2010-2023 的正文长度在约 33,800 字处形成硬上限；2021-2023 有 4,683
# 条集中在 32,000-33,999 字，34,000 字以上仅 1 条，故以 33,000 字作守恒判据。
TRUNCATION_CHAR_THRESHOLD = 33_000
SOURCE_REGIME_CSMAR = "csmar_csv_2010_2023"
SOURCE_REGIME_ALT = "alt_source_2024_2025"
_CSMAR_LAST_YEAR = 2023
_MAX_IN_PARAMS = 900

_CAVEAT_TRUNCATION = (
    "2010–2023 的正文在约 33,800 字处被硬截断。证据：2021–2023 的字符长度"
    "直方图在 32,000–33,999 档堆了 4,683 条，34,000 以上只有 1 条，36,000 "
    "以上 0 条；而 2024–2025 在 36,000 以上有 4,143 条且平滑衰减。逐年截断率"
    "（mda_chars>=33000 占比）：2010 5.6%、2011 20.8%、2012 4.8%、2013 "
    "5.6%、2014 8.4%、2015 3.3%、2016 4.5%、2017 4.7%、2018 5.4%、2019 "
    "5.6%、2020 5.7%、2021 25.0%、2022 28.6%、2023 31.5%、2024 44.6%"
    "（这一年起不是截断，是天然长文）、2025 47.7%。随库的 README_MDA_DATABASE.md "
    "声称 untruncated，是错的。"
)
_CAVEAT_SOURCE_REGIME = (
    "2024–2025 与 2010–2023 不是同一个文本来源：换行密度 813/万字 vs "
    "203/万字，半角空格 925 vs 591/万字。metadata.source_filename 写的是 "
    "管理层信息披露情感分析_2010_2023.csv，只覆盖到 2023。跨 2023/2024 "
    "边界的任何文本长度类指标不可比。"
)

_NUMERIC_TEXT_COLUMNS = {
    "positive_vocabulary_num",
    "negative_vocabulary_num",
    "total_words_num",
    "sentences_num",
    "words_num",
    "emotion_tone1",
    "emotion_tone2",
    "textual_similarity",
}
_DESCRIPTIONS = {
    "record_id": "记录主键",
    "symbol": "A 股六位证券代码，可直接关联企业面板 firm_id",
    "year": "报告年度",
    "enddate": "报告期末日",
    "short_name": "证券简称",
    "industry_code": "行业代码",
    "industry_name": "行业名称",
    "industry_code_level1": "一级行业代码",
    "industry_name_level1": "一级行业名称",
    "mda_text": "管理层讨论与分析正文",
    "mda_chars": "正文字数",
    "mda_utf8_bytes": "正文 UTF-8 字节数",
    "mda_sha256": "正文 UTF-8 字节的 SHA-256",
}
_UNITS = {
    "year": "年",
    "mda_chars": "字符",
    "mda_utf8_bytes": "字节",
}


def resolve_mda_db(db_path: str | Path | None = None) -> Path:
    """定位 MD&A 数据库：显式参数 > 环境变量。不猜测默认路径。"""
    candidate = db_path or os.environ.get(MDA_DB_ENV)
    if not candidate:
        raise FileNotFoundError(
            f"未指定 MD&A 数据库：请传入 db_path 或设置环境变量 {MDA_DB_ENV}。"
        )
    path = Path(candidate).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"MD&A 数据库不存在: {path}")
    return path.resolve()


def _source_regime(year: int) -> str:
    if year <= _CSMAR_LAST_YEAR:
        return SOURCE_REGIME_CSMAR
    return SOURCE_REGIME_ALT


def _validate_year_range(year_range: tuple[int, int]) -> tuple[int, int]:
    start_year, end_year = year_range
    if isinstance(start_year, bool) or isinstance(end_year, bool):
        raise ValueError("year_range 必须使用整数年份")
    if not isinstance(start_year, int) or not isinstance(end_year, int):
        raise ValueError("year_range 必须使用整数年份")
    if start_year > end_year:
        raise ValueError("year_range 起始年份不得晚于结束年份")
    return start_year, end_year


def _normalize_symbol(symbol: str) -> str:
    if not isinstance(symbol, str) or len(symbol) != 6 or not symbol.isdigit():
        raise ValueError("symbol 必须是六位数字字符串")
    return symbol


class MdaDocumentStore(DataConnector):
    """通过惰性只读 SQLite 连接提供 MD&A 全文。"""

    name = "mda_documents"
    version = "0.1.0"

    def __init__(self, db_path: str | Path | None = None):
        self.db_path = resolve_mda_db(db_path)
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.RLock()
        self._fingerprint: str | None = None

    def _get_connection(self) -> sqlite3.Connection:
        with self._lock:
            if self._conn is None:
                self._conn = sqlite3.connect(
                    f"file:{self.db_path}?mode=ro",
                    uri=True,
                    check_same_thread=False,
                )
                self._conn.row_factory = sqlite3.Row
                self._conn.execute("PRAGMA query_only = ON")
            return self._conn

    def _fetchone(
        self, sql: str, params: Sequence[object] = ()
    ) -> sqlite3.Row | None:
        with self._lock:
            cursor = self._get_connection().execute(sql, params)
            try:
                return cursor.fetchone()
            finally:
                cursor.close()

    def _fetchall(
        self, sql: str, params: Sequence[object] = ()
    ) -> list[sqlite3.Row]:
        with self._lock:
            cursor = self._get_connection().execute(sql, params)
            try:
                return cursor.fetchall()
            finally:
                cursor.close()

    def close(self) -> None:
        """关闭当前只读连接；后续读取会按需重新建立。"""
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def __enter__(self) -> MdaDocumentStore:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    def manifest(self) -> DataManifest:
        return DataManifest(
            connector=self.name,
            connector_version=self.version,
            snapshot_fingerprint=self.fingerprint(),
            queries=[],
        )

    def list_tables(self) -> list[str]:
        return list(TABLE_NAMES)

    def table_schema(self, table: str) -> TableSchema:
        if table not in TABLE_NAMES:
            raise KeyError(table)
        rows = self._fetchall("PRAGMA table_info(mda_reports)")
        columns = []
        for row in rows:
            name = str(row["name"])
            description = _DESCRIPTIONS.get(name, name)
            if name in _NUMERIC_TEXT_COLUMNS:
                description = f"{description}（SQLite TEXT；使用前需将非空值转数值）"
            columns.append(
                {
                    "name": name,
                    "dtype": str(row["type"]),
                    "unit": _UNITS.get(name),
                    "missing_codes": [""] if name in _NUMERIC_TEXT_COLUMNS else [],
                    "description_zh": description,
                }
            )
        return TableSchema(table=table, columns=columns)

    def fetch_panel(
        self,
        *,
        unit: str,
        variables: list[str],
        year_range: tuple[int, int],
        filters: dict[str, Any] | None = None,
    ) -> PanelResult:
        raise NotImplementedError("MD&A 文档连接器不提供企业或城市面板")

    def fetch_events(
        self,
        *,
        event_type: str,
        year_range: tuple[int, int] | None = None,
    ) -> pd.DataFrame:
        raise NotImplementedError("MD&A 文档连接器不提供政策事件表")

    def fetch_documents(
        self,
        *,
        doc_type: str,
        entity_ids: list[str] | None,
        year_range: tuple[int, int],
    ) -> Iterator[DocumentRef]:
        if doc_type != "annual_report":
            raise ValueError(f"不支持的文档类型: {doc_type}")
        return self.iter_documents(
            entity_ids=entity_ids,
            year_range=year_range,
        )

    def link_table(self, *, kind: str) -> pd.DataFrame:
        raise NotImplementedError("MD&A 文档连接器不提供企业所在地映射表")

    def capabilities(self) -> set[str]:
        return {"documents"}

    def iter_documents(
        self,
        *,
        entity_ids: Collection[str] | None,
        year_range: tuple[int, int],
        limit: int | None = None,
    ) -> Iterator[DocumentRef]:
        """迭代轻量引用；只有调用 ``excerpt_loader`` 时才读取正文。"""
        start_year, end_year = _validate_year_range(year_range)
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
                raise ValueError("limit 必须是非负整数或 None")
            if limit == 0:
                return

        selected_symbols: set[str] | None = None
        if entity_ids is not None:
            if isinstance(entity_ids, (str, bytes)):
                raise ValueError("entity_ids 必须是证券代码集合或 None")
            selected_symbols = {_normalize_symbol(value) for value in entity_ids}
            if not selected_symbols:
                return

        params: list[object] = [start_year, end_year]
        sql = "SELECT symbol, year FROM mda_reports WHERE year BETWEEN ? AND ?"
        filter_in_python = False
        if selected_symbols is not None and len(selected_symbols) <= _MAX_IN_PARAMS:
            ordered_symbols = sorted(selected_symbols)
            placeholders = ", ".join("?" for _ in ordered_symbols)
            sql += f" AND symbol IN ({placeholders})"
            params.extend(ordered_symbols)
        elif selected_symbols is not None:
            filter_in_python = True
        sql += " ORDER BY symbol, year"
        if limit is not None and not filter_in_python:
            sql += " LIMIT ?"
            params.append(limit)

        with self._lock:
            cursor = self._get_connection().execute(sql, params)
        yielded = 0
        try:
            while True:
                with self._lock:
                    row = cursor.fetchone()
                if row is None:
                    break
                symbol = str(row["symbol"])
                if filter_in_python and symbol not in selected_symbols:
                    continue
                year = int(row["year"])
                yield DocumentRef(
                    entity_id=symbol,
                    year=year,
                    doc_id=f"mda:{symbol}:{year}",
                    excerpt_loader=partial(self.document_text, symbol, year),
                )
                yielded += 1
                if limit is not None and yielded >= limit:
                    break
        finally:
            with self._lock:
                cursor.close()

    def document_text(self, symbol: str, year: int) -> str:
        """原样返回一篇 MD&A 正文，不做 strip、换行或编码变换。"""
        symbol = _normalize_symbol(symbol)
        if isinstance(year, bool) or not isinstance(year, int):
            raise ValueError("year 必须是整数")
        row = self._fetchone(
            "SELECT mda_text FROM mda_reports WHERE symbol = ? AND year = ?",
            (symbol, year),
        )
        if row is None:
            raise KeyError(f"未找到 MD&A 文档: {symbol}/{year}")
        text = row["mda_text"]
        if not isinstance(text, str):
            raise ValueError(f"MD&A 正文不是文本: {symbol}/{year}")
        return text

    def document_meta(self, symbol: str, year: int) -> dict[str, Any]:
        """返回文档身份、长度、摘要与已编码的数据质量标记。"""
        symbol = _normalize_symbol(symbol)
        if isinstance(year, bool) or not isinstance(year, int):
            raise ValueError("year 必须是整数")
        row = self._fetchone(
            """
            SELECT symbol, year, enddate, short_name, industry_code, industry_name,
                   industry_code_level1, industry_name_level1, mda_chars,
                   mda_utf8_bytes, mda_sha256
            FROM mda_reports
            WHERE symbol = ? AND year = ?
            """,
            (symbol, year),
        )
        if row is None:
            raise KeyError(f"未找到 MD&A 文档: {symbol}/{year}")
        report_year = int(row["year"])
        mda_chars = int(row["mda_chars"])
        return {
            "symbol": str(row["symbol"]),
            "year": report_year,
            "enddate": str(row["enddate"]),
            "short_name": row["short_name"],
            "industry_code": row["industry_code"],
            "industry_name": row["industry_name"],
            "industry_code_level1": row["industry_code_level1"],
            "industry_name_level1": row["industry_name_level1"],
            "mda_chars": mda_chars,
            "mda_utf8_bytes": int(row["mda_utf8_bytes"]),
            "mda_sha256": str(row["mda_sha256"]),
            "is_truncated": (
                report_year <= _CSMAR_LAST_YEAR
                and mda_chars >= TRUNCATION_CHAR_THRESHOLD
            ),
            "source_regime": _source_regime(report_year),
        }

    def coverage_report(self) -> dict[str, Any]:
        """按年报告覆盖、33,000 字阈值占比与不可忽略的来源缺陷。"""
        rows = self._fetchall(
            """
            SELECT year,
                   COUNT(*) AS n_reports,
                   COUNT(DISTINCT symbol) AS n_firms,
                   AVG(
                       CASE WHEN CAST(mda_chars AS INTEGER) >= ? THEN 1.0 ELSE 0.0 END
                   ) AS truncated_share
            FROM mda_reports
            GROUP BY year
            ORDER BY year
            """,
            (TRUNCATION_CHAR_THRESHOLD,),
        )
        by_year = {
            int(row["year"]): {
                "n_reports": int(row["n_reports"]),
                "n_firms": int(row["n_firms"]),
                "truncated_share": round(float(row["truncated_share"]), 4),
                "source_regime": _source_regime(int(row["year"])),
            }
            for row in rows
        }
        total_reports = sum(item["n_reports"] for item in by_year.values())
        firm_row = self._fetchone("SELECT COUNT(DISTINCT symbol) AS n FROM mda_reports")
        assert firm_row is not None
        return {
            "connector": self.name,
            "connector_version": self.version,
            "snapshot_fingerprint": self.fingerprint(),
            "year_range": [min(by_year), max(by_year)] if by_year else [],
            "n_reports": total_reports,
            "n_firms": int(firm_row["n"]),
            "truncated_share_definition": (
                "mda_chars >= 33000；2024–2025 仅表示长文占比，不代表截断"
            ),
            "by_year": by_year,
            "caveats": [_CAVEAT_TRUNCATION, _CAVEAT_SOURCE_REGIME],
        }

    def fingerprint(self) -> str:
        """返回元数据与文件属性摘要；这不是 3.87 GB 数据库的全文件哈希。"""
        if self._fingerprint is None:
            rows = self._fetchall(
                """
                SELECT key, value
                FROM metadata
                WHERE key IN ('source_sha256', 'report_count', 'schema_version')
                """
            )
            metadata = {str(row["key"]): str(row["value"]) for row in rows}
            required = {"source_sha256", "report_count", "schema_version"}
            missing = sorted(required - metadata.keys())
            if missing:
                raise ValueError(f"metadata 缺少指纹字段: {', '.join(missing)}")
            stat = self.db_path.stat()
            payload = "\n".join(
                [
                    f"source_sha256={metadata['source_sha256']}",
                    f"report_count={metadata['report_count']}",
                    f"schema_version={metadata['schema_version']}",
                    f"file_size={stat.st_size}",
                    f"file_mtime_ns={stat.st_mtime_ns}",
                ]
            )
            self._fingerprint = f"sha256:{hashlib.sha256(payload.encode()).hexdigest()}"
        return self._fingerprint

    def link_report(self, panel_firm_ids: set[str]) -> dict[str, int]:
        """实测企业面板与 MD&A 语料按六位证券代码的可关联性。"""
        if isinstance(panel_firm_ids, (str, bytes)):
            raise ValueError("panel_firm_ids 必须是证券代码集合")
        panel_ids = {_normalize_symbol(value) for value in panel_firm_ids}
        rows = self._fetchall("SELECT DISTINCT symbol FROM mda_reports")
        document_ids = {str(row["symbol"]) for row in rows}
        return {
            "panel_firms": len(panel_ids),
            "mda_firms": len(document_ids),
            "intersection_firms": len(panel_ids & document_ids),
            "panel_firms_without_text": len(panel_ids - document_ids),
            "mda_firms_outside_panel": len(document_ids - panel_ids),
        }


__all__ = [
    "MDA_DB_ENV",
    "SOURCE_REGIME_ALT",
    "SOURCE_REGIME_CSMAR",
    "TABLE_NAMES",
    "TRUNCATION_CHAR_THRESHOLD",
    "MdaDocumentStore",
    "resolve_mda_db",
]

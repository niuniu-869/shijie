"""地方政府工作报告全文与衍生指标的只读连接器。"""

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
from shijie.connectors.documents.city_align import MUNICIPALITIES, normalize_city
from shijie.core.schemas import DataManifest


GOV_REPORT_DIR_ENV = "SHIJIE_GOV_REPORT_DIR"
DOCUMENT_DB_NAME = "government_reports_cleaned_2002_2025_fixed.db"
METRICS_DB_RELATIVE_PATH = Path("metrics") / "output" / "metrics.db"

DOCUMENT_TABLES = ("city_reports", "province_reports")
METRIC_TABLES = (
    "m_basic_info",
    "m_fulfillment",
    "m_pilot_count",
    "m_pilot_sentence",
    "m_sentiment",
    "m_similarity",
    "m_similarity_emb",
    "m_similarity_emb_crosscheck",
    "m_slogan",
    "m_slogan_count",
    "m_topic",
)
TABLE_NAMES = (*DOCUMENT_TABLES, *METRIC_TABLES)

_METRIC_YEAR_COLUMNS = {
    "m_basic_info": "year",
    "m_fulfillment": "year_review",
    "m_pilot_count": "year",
    "m_pilot_sentence": "year",
    "m_sentiment": "year",
    "m_similarity": "year",
    "m_slogan": "year",
    "m_slogan_count": "year",
    "m_topic": "year",
}
_AGGREGATE_METRIC_TABLES = frozenset(
    {"m_similarity_emb", "m_similarity_emb_crosscheck"}
)
_DB_LEVEL_BY_SOURCE = {
    "city": "city",
    "province_as_municipality": "provincial",
}

_TOPIC_CAVEAT = (
    "m_topic 时代错置：主题标签会把后来的政策概念套到早年报告上；"
    "不要把其水平值当作历史原文事实，请改用 GovReportStore.keyword_counts "
    "进行原文关键词计数。"
)
_ALIGNMENT_CAVEAT = (
    "四类未命中：直辖市改从 province_reports 读取；民族自治州先剥离明确"
    "民族名再匹配；仙桃、天门、潜江、济源、德清、澄迈县等省直管县级"
    "地区在原文库真实缺失；双河、可克达拉、图木舒克、铁门关等新疆兵团"
    "师市在原文库真实缺失。"
)
_DIRTY_PANEL_CAVEAT = (
    "面板脏值：firm_id='600630' 的 city_id='纺织业'，province 为经营范围"
    "文本，共 16 行；对齐时必须显式报告，不可静默丢弃。"
)


def _validate_year_range(year_range: tuple[int, int]) -> tuple[int, int]:
    start_year, end_year = year_range
    if isinstance(start_year, bool) or isinstance(end_year, bool):
        raise ValueError("year_range 必须使用整数年份")
    if not isinstance(start_year, int) or not isinstance(end_year, int):
        raise ValueError("year_range 必须使用整数年份")
    if start_year > end_year:
        raise ValueError("year_range 起始年份不得晚于结束年份")
    return start_year, end_year


def _resolved_file(path: str | Path, *, label: str) -> Path:
    resolved = Path(path).expanduser()
    if not resolved.is_file():
        raise FileNotFoundError(f"{label}不存在: {resolved}")
    return resolved.resolve()


def resolve_gov_report_paths(
    data_dir: str | Path | None = None,
    *,
    document_db_path: str | Path | None = None,
    metrics_db_path: str | Path | None = None,
) -> tuple[Path, Path]:
    """定位两个数据库：显式文件/目录参数优先，其次读取环境变量。"""
    needs_root = document_db_path is None or metrics_db_path is None
    root_candidate = (
        data_dir or os.environ.get(GOV_REPORT_DIR_ENV) if needs_root else None
    )
    root = Path(root_candidate).expanduser() if root_candidate else None
    if root is not None and not root.is_dir():
        raise FileNotFoundError(f"政府工作报告数据目录不存在: {root}")

    if document_db_path is None:
        if root is None:
            raise FileNotFoundError(
                "未指定政府工作报告原文库：请传入 data_dir/document_db_path "
                f"或设置环境变量 {GOV_REPORT_DIR_ENV}。"
            )
        document_db_path = root / DOCUMENT_DB_NAME
    if metrics_db_path is None:
        if root is None:
            raise FileNotFoundError(
                "未指定政府工作报告指标库：请传入 data_dir/metrics_db_path "
                f"或设置环境变量 {GOV_REPORT_DIR_ENV}。"
            )
        metrics_db_path = root / METRICS_DB_RELATIVE_PATH

    return (
        _resolved_file(document_db_path, label="政府工作报告原文库"),
        _resolved_file(metrics_db_path, label="政府工作报告指标库"),
    )


class GovReportStore(DataConnector):
    """通过惰性只读 SQLite 连接提供政府工作报告全文与衍生指标。"""

    name = "gov_report_documents"
    version = "0.1.0"

    def __init__(
        self,
        data_dir: str | Path | None = None,
        *,
        document_db_path: str | Path | None = None,
        metrics_db_path: str | Path | None = None,
    ):
        self.document_db_path, self.metrics_db_path = resolve_gov_report_paths(
            data_dir,
            document_db_path=document_db_path,
            metrics_db_path=metrics_db_path,
        )
        self._document_conn: sqlite3.Connection | None = None
        self._metrics_conn: sqlite3.Connection | None = None
        self._lock = threading.RLock()
        self._fingerprint: str | None = None
        self._city_index: dict[str, str] | None = None
        self._municipality_index: dict[str, str] | None = None

    @staticmethod
    def _connect(path: Path) -> sqlite3.Connection:
        connection = sqlite3.connect(
            f"{path.as_uri()}?mode=ro",
            uri=True,
            check_same_thread=False,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        return connection

    def _get_document_connection(self) -> sqlite3.Connection:
        with self._lock:
            if self._document_conn is None:
                self._document_conn = self._connect(self.document_db_path)
            return self._document_conn

    def _get_metrics_connection(self) -> sqlite3.Connection:
        with self._lock:
            if self._metrics_conn is None:
                self._metrics_conn = self._connect(self.metrics_db_path)
            return self._metrics_conn

    def _fetchone(
        self,
        connection: sqlite3.Connection,
        sql: str,
        params: Sequence[object] = (),
    ) -> sqlite3.Row | None:
        with self._lock:
            cursor = connection.execute(sql, params)
            try:
                return cursor.fetchone()
            finally:
                cursor.close()

    def _fetchall(
        self,
        connection: sqlite3.Connection,
        sql: str,
        params: Sequence[object] = (),
    ) -> list[sqlite3.Row]:
        with self._lock:
            cursor = connection.execute(sql, params)
            try:
                return cursor.fetchall()
            finally:
                cursor.close()

    def close(self) -> None:
        """关闭当前只读连接；后续读取会按需重新建立。"""
        with self._lock:
            if self._document_conn is not None:
                self._document_conn.close()
                self._document_conn = None
            if self._metrics_conn is not None:
                self._metrics_conn.close()
                self._metrics_conn = None

    def __enter__(self) -> GovReportStore:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    def _load_region_indexes(self) -> None:
        with self._lock:
            if self._city_index is not None and self._municipality_index is not None:
                return
            connection = self._get_document_connection()
            city_rows = self._fetchall(
                connection, "SELECT DISTINCT city_name FROM city_reports"
            )
            province_rows = self._fetchall(
                connection, "SELECT DISTINCT province_name FROM province_reports"
            )

            city_index: dict[str, str] = {}
            for row in city_rows:
                raw_name = str(row["city_name"])
                normalized = normalize_city(raw_name)
                existing = city_index.get(normalized)
                if existing is not None and existing != raw_name:
                    raise ValueError(
                        f"市级公文归一化后存在一对多冲突: {normalized}"
                    )
                city_index[normalized] = raw_name

            municipality_index: dict[str, str] = {}
            for row in province_rows:
                raw_name = str(row["province_name"])
                normalized = normalize_city(raw_name)
                if normalized in MUNICIPALITIES:
                    municipality_index[normalized] = raw_name
            self._city_index = city_index
            self._municipality_index = municipality_index

    def _resolve_region(self, city: str) -> tuple[str, str, str]:
        if not isinstance(city, str):
            raise TypeError("city 必须是字符串")
        normalized = normalize_city(city)
        if not normalized:
            raise ValueError("city 不得为空")
        self._load_region_indexes()
        assert self._city_index is not None
        assert self._municipality_index is not None
        if normalized in MUNICIPALITIES:
            raw_name = self._municipality_index.get(normalized)
            if raw_name is not None:
                return normalized, raw_name, "province_as_municipality"
        raw_name = self._city_index.get(normalized)
        if raw_name is not None:
            return normalized, raw_name, "city"
        raise KeyError(f"政府工作报告原文库没有城市: {city}")

    @staticmethod
    def _validate_year(year: int) -> int:
        if isinstance(year, bool) or not isinstance(year, int):
            raise ValueError("year 必须是整数")
        return year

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
        connection = (
            self._get_document_connection()
            if table in DOCUMENT_TABLES
            else self._get_metrics_connection()
        )
        rows = self._fetchall(connection, f"PRAGMA table_info({table})")
        columns = [
            {
                "name": str(row["name"]),
                "dtype": str(row["type"]),
                "unit": None,
                "missing_codes": [],
                "description_zh": str(row["name"]),
            }
            for row in rows
        ]
        return TableSchema(table=table, columns=columns)

    def fetch_panel(
        self,
        *,
        unit: str,
        variables: list[str],
        year_range: tuple[int, int],
        filters: dict[str, Any] | None = None,
    ) -> PanelResult:
        raise NotImplementedError("政府工作报告连接器不提供企业或城市数值面板")

    def fetch_events(
        self,
        *,
        event_type: str,
        year_range: tuple[int, int] | None = None,
    ) -> pd.DataFrame:
        raise NotImplementedError("政府工作报告连接器不提供政策事件表")

    def fetch_documents(
        self,
        *,
        doc_type: str,
        entity_ids: list[str] | None,
        year_range: tuple[int, int],
    ) -> Iterator[DocumentRef]:
        if doc_type != "gov_report":
            raise ValueError(f"不支持的文档类型: {doc_type}")
        return self.iter_documents(
            entity_ids=entity_ids,
            year_range=year_range,
        )

    def link_table(self, *, kind: str) -> pd.DataFrame:
        raise NotImplementedError("政府工作报告连接器不提供企业所在地历史映射")

    def capabilities(self) -> set[str]:
        return {"documents", "document_metrics"}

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
        if isinstance(entity_ids, (str, bytes)):
            raise ValueError("entity_ids 必须是城市名集合或 None")

        selected: dict[str, tuple[str, str]] = {}
        if entity_ids is not None:
            for city in entity_ids:
                normalized, raw_name, source_level = self._resolve_region(city)
                selected[normalized] = (raw_name, source_level)
        else:
            self._load_region_indexes()
            assert self._city_index is not None
            assert self._municipality_index is not None
            selected.update(
                {key: (value, "city") for key, value in self._city_index.items()}
            )
            selected.update(
                {
                    key: (value, "province_as_municipality")
                    for key, value in self._municipality_index.items()
                }
            )

        connection = self._get_document_connection()
        yielded = 0
        for city in sorted(selected):
            raw_name, source_level = selected[city]
            if source_level == "city":
                rows = self._fetchall(
                    connection,
                    """
                    SELECT year
                    FROM city_reports
                    WHERE city_name = ? AND year BETWEEN ? AND ?
                    ORDER BY year
                    """,
                    (raw_name, start_year, end_year),
                )
            else:
                rows = self._fetchall(
                    connection,
                    """
                    SELECT year
                    FROM province_reports
                    WHERE province_name = ? AND year BETWEEN ? AND ?
                    ORDER BY year
                    """,
                    (raw_name, start_year, end_year),
                )
            for row in rows:
                year = int(row["year"])
                yield DocumentRef(
                    entity_id=city,
                    year=year,
                    doc_id=f"gov:{city}:{year}",
                    excerpt_loader=partial(self.document_text, city, year),
                )
                yielded += 1
                if limit is not None and yielded >= limit:
                    return

    def document_text(self, city: str, year: int) -> str:
        """原样返回一篇政府工作报告正文，不做 strip 或换行变换。"""
        year = self._validate_year(year)
        _, raw_name, source_level = self._resolve_region(city)
        connection = self._get_document_connection()
        if source_level == "city":
            row = self._fetchone(
                connection,
                "SELECT content FROM city_reports WHERE city_name = ? AND year = ?",
                (raw_name, year),
            )
        else:
            row = self._fetchone(
                connection,
                """
                SELECT content
                FROM province_reports
                WHERE province_name = ? AND year = ?
                """,
                (raw_name, year),
            )
        if row is None:
            raise KeyError(f"未找到政府工作报告: {city}/{year}")
        text = row["content"]
        if not isinstance(text, str):
            raise ValueError(f"政府工作报告正文不是文本: {city}/{year}")
        return text

    def document_meta(self, city: str, year: int) -> dict[str, Any]:
        """返回文档来源层级、原始地区名与字符数。"""
        year = self._validate_year(year)
        normalized, raw_name, source_level = self._resolve_region(city)
        connection = self._get_document_connection()
        if source_level == "city":
            row = self._fetchone(
                connection,
                """
                SELECT raw_name, length(content) AS char_count
                FROM city_reports
                WHERE city_name = ? AND year = ?
                """,
                (raw_name, year),
            )
        else:
            row = self._fetchone(
                connection,
                """
                SELECT raw_name, length(content) AS char_count
                FROM province_reports
                WHERE province_name = ? AND year = ?
                """,
                (raw_name, year),
            )
        if row is None:
            raise KeyError(f"未找到政府工作报告: {city}/{year}")
        return {
            "city": normalized,
            "year": year,
            "source_level": source_level,
            "raw_name": row["raw_name"],
            "char_count": int(row["char_count"]),
        }

    def _metric_region_conditions(
        self, regions: Collection[str] | None
    ) -> tuple[str, list[object]]:
        self._load_region_indexes()
        assert self._municipality_index is not None
        if regions is None:
            municipality_names = sorted(self._municipality_index.values())
            placeholders = ", ".join("?" for _ in municipality_names)
            clause = (
                "(level = ? OR (level = ? AND region IN "
                f"({placeholders})))"
            )
            return clause, ["city", "provincial", *municipality_names]
        if isinstance(regions, (str, bytes)):
            raise ValueError("regions 必须是城市名集合或 None")

        resolved: set[tuple[str, str]] = set()
        for city in regions:
            _, raw_name, source_level = self._resolve_region(city)
            resolved.add((_DB_LEVEL_BY_SOURCE[source_level], raw_name))
        if not resolved:
            return "0", []
        clauses = []
        params: list[object] = []
        for level, raw_name in sorted(resolved):
            clauses.append("(level = ? AND region = ?)")
            params.extend([level, raw_name])
        return f"({' OR '.join(clauses)})", params

    def metrics(
        self,
        table: str,
        *,
        regions: Collection[str] | None,
        year_range: tuple[int, int],
    ) -> pd.DataFrame:
        """受控查询指标表，并把地区转成面板口径的裸城市名。

        ``m_topic`` 存在时代错置：后来的政策概念可能被套到早年报告上。
        需要可审计的历史话语强度时，改用 :meth:`keyword_counts` 对原文计数；
        查询 ``m_topic`` 时同一警告也会写入返回 DataFrame 的 ``caveats`` 属性。
        """
        if table not in METRIC_TABLES:
            raise KeyError(f"指标表不在白名单中: {table}")
        start_year, end_year = _validate_year_range(year_range)
        connection = self._get_metrics_connection()

        if table in _AGGREGATE_METRIC_TABLES:
            if regions is not None:
                raise ValueError(f"{table} 是全局汇总表，不含地区与年份维度")
            with self._lock:
                frame = pd.read_sql_query(f"SELECT * FROM {table}", connection)
            frame.insert(0, "year", pd.Series(pd.NA, index=frame.index, dtype="Int64"))
            frame.insert(0, "region", pd.Series(pd.NA, index=frame.index, dtype="string"))
            frame.insert(0, "level", "aggregate")
            frame.attrs["caveats"] = [
                f"{table} 是全局汇总表，原库没有 level/region/year 三键；"
                f"请求的 {start_year}–{end_year} 年范围未用于筛选。"
            ]
            return frame

        year_column = _METRIC_YEAR_COLUMNS[table]
        region_clause, region_params = self._metric_region_conditions(regions)
        select_clause = "*, year_review AS year" if table == "m_fulfillment" else "*"
        sql = (
            f"SELECT {select_clause} FROM {table} "
            f"WHERE {year_column} BETWEEN ? AND ? AND {region_clause} "
            f"ORDER BY region, {year_column}"
        )
        params: list[object] = [start_year, end_year, *region_params]
        with self._lock:
            frame = pd.read_sql_query(sql, connection, params=params)
        if "region" in frame.columns:
            frame["region"] = frame["region"].map(normalize_city)
        if table == "m_topic":
            frame.attrs["caveats"] = [_TOPIC_CAVEAT]
            frame.attrs["alternative"] = "GovReportStore.keyword_counts"
        return frame

    def keyword_counts(
        self,
        *,
        keywords: Collection[str],
        regions: Collection[str] | None,
        year_range: tuple[int, int],
    ) -> pd.DataFrame:
        """直接对原文做精确关键词计数，作为 ``m_topic`` 的替代路径。"""
        if isinstance(keywords, (str, bytes)):
            raise ValueError("keywords 必须是关键词集合")
        selected_keywords = sorted(set(keywords))
        if not selected_keywords or any(
            not isinstance(keyword, str) or not keyword for keyword in selected_keywords
        ):
            raise ValueError("keywords 必须包含非空字符串")

        records: list[dict[str, object]] = []
        for reference in self.iter_documents(
            entity_ids=regions,
            year_range=year_range,
        ):
            text = reference.excerpt_loader()
            for keyword in selected_keywords:
                records.append(
                    {
                        "region": reference.entity_id,
                        "year": reference.year,
                        "keyword": keyword,
                        "count": text.count(keyword),
                    }
                )
        frame = pd.DataFrame.from_records(
            records, columns=["region", "year", "keyword", "count"]
        )
        frame.attrs["caveats"] = [
            "按原文逐字计数；同义词、简称和分词变体需要调用方显式列入 keywords。"
        ]
        return frame

    def coverage_report(self) -> dict[str, Any]:
        """逐年返回市级篇数、可用的面板口径城市键与数据限制。"""
        connection = self._get_document_connection()
        city_rows = self._fetchall(
            connection,
            "SELECT city_name, year FROM city_reports ORDER BY year, city_name",
        )
        municipality_names = sorted(MUNICIPALITIES)
        placeholders = ", ".join("?" for _ in municipality_names)
        municipality_rows = self._fetchall(
            connection,
            "SELECT province_name, year FROM province_reports "
            f"WHERE province_name IN ({placeholders}) ORDER BY year, province_name",
            municipality_names,
        )

        city_counts: dict[int, int] = {}
        covered_keys: dict[int, set[str]] = {}
        for row in city_rows:
            year = int(row["year"])
            city_counts[year] = city_counts.get(year, 0) + 1
            covered_keys.setdefault(year, set()).add(
                normalize_city(str(row["city_name"]))
            )
        for row in municipality_rows:
            year = int(row["year"])
            covered_keys.setdefault(year, set()).add(
                normalize_city(str(row["province_name"]))
            )

        years = sorted(set(city_counts) | set(covered_keys))
        by_year = {
            year: {
                "n_city_reports": city_counts.get(year, 0),
                "n_panel_cities_covered": len(covered_keys.get(year, set())),
            }
            for year in years
        }
        return {
            "connector": self.name,
            "connector_version": self.version,
            "snapshot_fingerprint": self.fingerprint(),
            "year_range": [min(years), max(years)] if years else [],
            "by_year": by_year,
            "coverage_basis": (
                "city_reports 的归一化城市键，加当年可用的四个直辖市省级报告"
            ),
            "caveats": [
                _TOPIC_CAVEAT,
                _ALIGNMENT_CAVEAT,
                _DIRTY_PANEL_CAVEAT,
            ],
        }

    def fingerprint(self) -> str:
        """返回文件属性与关键行数摘要；这不是两个数据库的全文件哈希。"""
        if self._fingerprint is None:
            document_stat = self.document_db_path.stat()
            metrics_stat = self.metrics_db_path.stat()
            document_row = self._fetchone(
                self._get_document_connection(),
                "SELECT COUNT(*) AS n FROM city_reports",
            )
            metrics_row = self._fetchone(
                self._get_metrics_connection(),
                "SELECT COUNT(*) AS n FROM m_basic_info",
            )
            assert document_row is not None
            assert metrics_row is not None
            payload = "\n".join(
                [
                    f"document_size={document_stat.st_size}",
                    f"document_mtime_ns={document_stat.st_mtime_ns}",
                    f"city_reports_rows={int(document_row['n'])}",
                    f"metrics_size={metrics_stat.st_size}",
                    f"metrics_mtime_ns={metrics_stat.st_mtime_ns}",
                    f"m_basic_info_rows={int(metrics_row['n'])}",
                ]
            )
            digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
            self._fingerprint = f"sha256:{digest}"
        return self._fingerprint


__all__ = [
    "DOCUMENT_DB_NAME",
    "DOCUMENT_TABLES",
    "GOV_REPORT_DIR_ENV",
    "METRICS_DB_RELATIVE_PATH",
    "METRIC_TABLES",
    "TABLE_NAMES",
    "GovReportStore",
    "resolve_gov_report_paths",
]

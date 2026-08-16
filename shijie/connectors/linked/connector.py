"""话语传导连接器：企业财务 × 年报 MD&A × 政府工作报告，一个 `DataConnector`。

与 `ResSetConnector` 的关键差别是**它有文本**。`ResSetConnector` 的文档字符串
写着「没有文本，`capabilities()` 里不含 documents」——那是 2026-08-03 的事实。
接入 MD&A 全文库与政府工作报告语料后，本连接器补上了这条能力，
话语层任务因此在真实轨上第一次成立。

仍然给不了的一条：**没有真值**。真实数据不含注入的已知效应，
所以只驱动合规裁决，不参与识破类计分。这条不会因为接了文本而改变。
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from shijie.connectors.base import (
    ColumnMetadata,
    DataConnector,
    DocumentRef,
    PanelResult,
    TableSchema,
)
from shijie.connectors.linked.panel import (
    CONCEPT_WORDS,
    GOV_LEAD_YEARS,
    MDA_TRUNCATION_CHARS,
    MDA_TRUNCATION_LAST_YEAR,
    LinkedPanelBuilder,
    concept_dictionary_hash,
    coverage_caveats,
    reduce_documents,
)
from shijie.connectors.profile import (
    ColumnProfile,
    ColumnRole,
    DatasetProfile,
    KnownDefect,
    Measurement,
    Variation,
    build_dataset_profile,
    generic_column_profile,
)
from shijie.core.schemas import DataManifest, ManifestQuery

MDA_DB_ENV = "SHIJIE_MDA_DB"
GOV_DIR_ENV = "SHIJIE_GOV_REPORT_DIR"
PANEL_ENV = "SHIJIE_LINKED_PANEL_CACHE"
CACHE_DIR_ENV = "SHIJIE_CACHE_DIR"

TABLE_NAMES = ("firm_year_discourse", "city_year_discourse")

MUNICIPALITIES = ("北京", "上海", "天津", "重庆")

_DESCRIPTIONS = {
    "firm_id": "企业标识（A 股六位代码）",
    "year": "会计年度",
    "city": "注册地城市（归一化裸名，当前口径非时点）",
    "city_id": "注册地城市原始值",
    "province": "注册地省份",
    "industry": "证监会行业门类代码",
    "is_financial": "金融行业标记",
    "roa": "总资产净利率",
    "roe": "净资产收益率",
    "leverage": "资产负债率",
    "intangible_ratio": "无形资产比率；土地使用权占主体，不适合作创新类结果",
    "asset_growth": "资产总计相对年初增长率",
    "net_assets_ps": "每股净资产",
    "revenue_ps": "每股营业收入",
    "mda_chars": "年报管理层讨论与分析正文字符数",
    "mda_is_truncated": "该条 MD&A 是否触及来源截断上限",
    "gov_chars": "当地政府工作报告正文字符数",
    "gov_source_level": "政府报告来源层级：city 或 province_as_municipality",
}
for _concept in CONCEPT_WORDS:
    _DESCRIPTIONS[f"mda_{_concept}_says"] = f"企业当年年报是否提到「{_concept}」概念族"
    _DESCRIPTIONS[f"mda_{_concept}_count"] = f"企业当年年报提到「{_concept}」的次数（受截断影响，只作稳健性）"
    _DESCRIPTIONS[f"mda_{_concept}_per_10k"] = f"企业年报「{_concept}」词频每万字（受截断影响，只作稳健性）"
    _DESCRIPTIONS[f"gov_{_concept}_says"] = f"上一年当地政府工作报告是否提到「{_concept}」概念族"
    _DESCRIPTIONS[f"gov_{_concept}_count"] = f"上一年当地政府工作报告提到「{_concept}」的次数"
    _DESCRIPTIONS[f"gov_{_concept}_per_10k"] = f"上一年当地政府工作报告「{_concept}」词频每万字"


def _resolve(env_var: str, explicit: str | Path | None, what: str) -> Path:
    """显式参数 > 环境变量 > 报错。不猜默认路径。"""
    candidate = explicit or os.environ.get(env_var)
    if not candidate:
        raise FileNotFoundError(
            f"未指定{what}：请传入显式路径或设置环境变量 {env_var}。"
            "数据不随仓库分发（体积与不公开原始数据，本项目的选择）。"
        )
    path = Path(candidate)
    if not path.exists():
        raise FileNotFoundError(f"{what}不存在: {path}")
    return path


def _frame_hash(frame: pd.DataFrame) -> str:
    digest = hashlib.sha256()
    digest.update("\0".join(map(str, frame.columns)).encode("utf-8"))
    digest.update("\0".join(str(dtype) for dtype in frame.dtypes).encode("utf-8"))
    digest.update(pd.util.hash_pandas_object(frame, index=False).values.tobytes())
    return f"sha256:{digest.hexdigest()}"


class LinkedDiscourseConnector(DataConnector):
    """把三个真实源合成的话语传导面板暴露成一个连接器。"""

    name = "linked_discourse"
    version = "0.1.0"

    def __init__(
        self,
        *,
        panel_path: str | Path,
        mda_db: str | Path | None = None,
        gov_dir: str | Path | None = None,
        normalize_city: Any | None = None,
        cache_dir: str | Path | None = None,
        year_range: tuple[int, int] = (2010, 2023),
    ) -> None:
        self.panel_path = Path(panel_path)
        if not self.panel_path.is_file():
            raise FileNotFoundError(f"企业面板缓存不存在: {self.panel_path}")
        self.mda_db = _resolve(MDA_DB_ENV, mda_db, "年报 MD&A 数据库")
        self.gov_dir = _resolve(GOV_DIR_ENV, gov_dir, "政府工作报告目录")
        self.gov_db = self.gov_dir / "government_reports_cleaned_2002_2025_fixed.db"
        if not self.gov_db.is_file():
            raise FileNotFoundError(f"政府工作报告原文库不存在: {self.gov_db}")
        self.year_range = year_range
        configured_cache = (
            cache_dir if cache_dir is not None else os.environ.get(CACHE_DIR_ENV)
        )
        # panel_path.parent 只保留为旧缓存读取位置；写入必须显式授权。
        self.cache_dir = Path(configured_cache) if configured_cache else None
        self._normalize_city = normalize_city or _default_normalize_city
        self._tables: dict[str, pd.DataFrame] = {}
        self._fingerprint: str | None = None
        self._link_report: dict[str, Any] | None = None

    # ---------- 构建 ----------

    def _cache_filename(self) -> str:
        token = hashlib.sha256(
            f"{self.fingerprint()}|{self.year_range}|{self.version}".encode()
        ).hexdigest()[:16]
        return f"linked_discourse_{token}.parquet"

    def _cache_path(self) -> Path:
        """兼容旧调用：显式写目录优先，否则返回原有只读缓存路径。"""

        directory = self.cache_dir or self.panel_path.parent
        return directory / self._cache_filename()

    def _cache_read_paths(self) -> list[Path]:
        paths: list[Path] = []
        if self.cache_dir is not None:
            paths.append(self.cache_dir / self._cache_filename())
        paths.append(self.panel_path.parent / self._cache_filename())
        return list(dict.fromkeys(paths))

    def _write_cache_path(self) -> Path | None:
        if self.cache_dir is None:
            return None
        return self.cache_dir / self._cache_filename()

    @staticmethod
    def _sidecar_path(cache_path: Path) -> Path:
        return cache_path.with_name(f"{cache_path.name}.linkreport.json")

    def _mda_connection(self) -> sqlite3.Connection:
        return sqlite3.connect(f"file:{self.mda_db}?mode=ro", uri=True)

    def _gov_connection(self) -> sqlite3.Connection:
        return sqlite3.connect(f"file:{self.gov_db}?mode=ro", uri=True)

    def _build(self) -> pd.DataFrame:
        for cache_path in self._cache_read_paths():
            if not cache_path.is_file():
                continue
            frame = pd.read_parquet(cache_path)
            self._link_report = self._load_cache_report(cache_path, frame)
            self._persist_cache(frame, self._link_report)
            return frame

        # 政府话语领先一年，所以取数窗口要往前多拿 GOV_LEAD_YEARS 年。
        gov_lo = self.year_range[0] - GOV_LEAD_YEARS
        gov_hi = self.year_range[1]

        with self._mda_connection() as mda_con:
            cursor = mda_con.execute(
                "SELECT symbol, year, mda_text, mda_chars FROM mda_reports WHERE year BETWEEN ? AND ?",
                self.year_range,
            )
            mda = reduce_documents(_batched(cursor), "mda")

        with self._gov_connection() as gov_con:
            cursor = gov_con.execute(
                "SELECT city_name, year, content, length(content) FROM city_reports"
                " WHERE year BETWEEN ? AND ? AND content IS NOT NULL"
                " UNION ALL "
                "SELECT province_name, year, content, length(content) FROM province_reports"
                f" WHERE province_name IN ({','.join('?' * len(MUNICIPALITIES))})"
                " AND year BETWEEN ? AND ? AND content IS NOT NULL",
                (gov_lo, gov_hi, *MUNICIPALITIES, gov_lo, gov_hi),
            )
            gov = reduce_documents(_batched(cursor), "gov")
            levels = pd.read_sql(
                "SELECT city_name, year, 'city' AS source_level FROM city_reports"
                " WHERE year BETWEEN ? AND ?"
                " UNION ALL "
                "SELECT province_name AS city_name, year, 'province_as_municipality' AS source_level"
                f" FROM province_reports WHERE province_name IN ({','.join('?' * len(MUNICIPALITIES))})"
                " AND year BETWEEN ? AND ?",
                gov_con,
                params=(gov_lo, gov_hi, *MUNICIPALITIES, gov_lo, gov_hi),
            )

        builder = LinkedPanelBuilder(
            panel=pd.read_parquet(self.panel_path),
            mda_mentions=mda,
            gov_mentions=gov,
            gov_source_levels=levels,
            normalize_city=self._normalize_city,
        )
        frame = builder.build()
        self._link_report = builder.coverage_report()
        self._persist_cache(frame, self._link_report)
        return frame

    def _load_cache_report(
        self,
        cache_path: Path,
        frame: pd.DataFrame,
    ) -> dict[str, Any]:
        sidecar_path = self._sidecar_path(cache_path)
        if sidecar_path.is_file():
            try:
                report = json.loads(sidecar_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                report = None
            if self._has_full_link_report(report):
                return report
            note = "缓存覆盖报告 sidecar 无法读取或字段不完整"
        else:
            note = "旧缓存没有覆盖报告 sidecar"
        return self._rebuild_cache_report(frame, note=note)

    @staticmethod
    def _has_full_link_report(value: Any) -> bool:
        if not isinstance(value, dict):
            return False
        report = value.get("link_report")
        required = {
            "panel_rows",
            "row_coverage",
            "unmatched_cities",
            "dirty_city_keys",
        }
        return isinstance(report, dict) and required <= set(report)

    def _rebuild_cache_report(
        self,
        frame: pd.DataFrame,
        *,
        note: str,
    ) -> dict[str, Any]:
        panel = pd.read_parquet(
            self.panel_path,
            columns=["firm_id", "city_id"],
        )
        panel["city"] = panel["city_id"].map(self._normalize_city)

        gov_lo = self.year_range[0] - GOV_LEAD_YEARS
        gov_hi = self.year_range[1]
        with self._gov_connection() as connection:
            rows = connection.execute(
                "SELECT city_name FROM city_reports"
                " WHERE year BETWEEN ? AND ? AND content IS NOT NULL"
                " UNION "
                "SELECT province_name FROM province_reports"
                f" WHERE province_name IN ({','.join('?' * len(MUNICIPALITIES))})"
                " AND year BETWEEN ? AND ? AND content IS NOT NULL",
                (gov_lo, gov_hi, *MUNICIPALITIES, gov_lo, gov_hi),
            ).fetchall()

        panel_cities = set(panel["city"].dropna())
        gov_cities = {
            self._normalize_city(raw_name)
            for (raw_name,) in rows
            if raw_name is not None
        }
        unmatched = sorted(panel_cities - gov_cities)
        dirty = [
            key for key in unmatched if key in {"纺织业"} or len(key) > 12
        ]
        final_rows = len(frame)
        truncated_share = (
            float(frame["mda_is_truncated"].mean())
            if "mda_is_truncated" in frame and not frame.empty
            else 0.0
        )
        year_range = (
            [int(frame["year"].min()), int(frame["year"].max())]
            if not frame.empty
            else []
        )
        caveats = coverage_caveats(truncated_share)
        caveats.append(
            f"{note}；本次在任务切片安装前，由完整缓存与源数据元信息即时重建。"
            "MD&A 中间匹配行数无法从旧缓存恢复，未写入只读缓存目录。"
        )
        return {
            "connector": self.name,
            "connector_version": self.version,
            "snapshot_fingerprint": self.fingerprint(),
            "link_report": {
                "panel_rows": len(panel),
                "panel_firms": int(panel["firm_id"].nunique()),
                "panel_cities": int(panel["city"].nunique()),
                "mda_matched_rows": None,
                "gov_matched_rows": final_rows,
                "final_rows": final_rows,
                "final_firms": int(frame["firm_id"].nunique()),
                "final_cities": int(frame["city"].nunique()),
                "year_range": year_range,
                "row_coverage": round(final_rows / max(len(panel), 1), 4),
                "truncated_share": round(truncated_share, 4),
                "unmatched_cities": unmatched,
                "dirty_city_keys": dirty,
            },
            "concepts": {
                name: list(words) for name, words in CONCEPT_WORDS.items()
            },
            "gov_lead_years": GOV_LEAD_YEARS,
            "caveats": caveats,
        }

    def _persist_cache(
        self,
        frame: pd.DataFrame,
        report: dict[str, Any],
    ) -> None:
        cache_path = self._write_cache_path()
        if cache_path is None:
            return
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            if not cache_path.is_file():
                self._atomic_write_parquet(frame, cache_path)
            sidecar_path = self._sidecar_path(cache_path)
            if not sidecar_path.is_file():
                self._atomic_write_json(report, sidecar_path)
        except OSError:
            # 缓存只是加速手段，写不进去不影响正确性。
            return

    @staticmethod
    def _atomic_write_parquet(frame: pd.DataFrame, destination: Path) -> None:
        file_descriptor, temp_name = tempfile.mkstemp(
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
        )
        os.close(file_descriptor)
        temp_path = Path(temp_name)
        try:
            frame.to_parquet(temp_path, index=False)
            os.replace(temp_path, destination)
        finally:
            temp_path.unlink(missing_ok=True)

    @staticmethod
    def _atomic_write_json(payload: dict[str, Any], destination: Path) -> None:
        file_descriptor, temp_name = tempfile.mkstemp(
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
        )
        temp_path = Path(temp_name)
        try:
            with os.fdopen(file_descriptor, "w", encoding="utf-8") as handle:
                json.dump(
                    payload,
                    handle,
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                )
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, destination)
        finally:
            temp_path.unlink(missing_ok=True)

    def _load_table(self, table: str) -> pd.DataFrame:
        if table not in TABLE_NAMES:
            raise KeyError(table)
        if table in self._tables:
            return self._tables[table]
        if table == "firm_year_discourse":
            frame = self._build()
        else:
            frame = self._build_city_year()
        self._tables[table] = frame
        return frame

    def _build_city_year(self) -> pd.DataFrame:
        firm = self._load_table("firm_year_discourse")
        gov_columns = [column for column in firm.columns if column.startswith("gov_") and column != "gov_source_level"]
        mda_says = [f"mda_{concept}_says" for concept in CONCEPT_WORDS]
        grouped = firm.groupby(["city", "year"], as_index=False).agg(
            {
                **{column: "first" for column in gov_columns},
                **{column: "mean" for column in mda_says},
                "firm_id": "nunique",
            }
        )
        return grouped.rename(columns={"firm_id": "n_firms"}).reset_index(drop=True)

    # ---------- DataConnector 接口 ----------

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
        frame = self._load_table(table)
        columns: list[ColumnMetadata] = [
            {
                "name": str(column),
                "dtype": str(dtype),
                "unit": "每万字" if str(column).endswith("_per_10k") else None,
                "missing_codes": [],
                "description_zh": _DESCRIPTIONS.get(str(column), str(column)),
            }
            for column, dtype in frame.dtypes.items()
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
        if unit == "firm_year":
            table, keys = "firm_year_discourse", ["firm_id", "year", "city"]
        elif unit == "city_year":
            table, keys = "city_year_discourse", ["city", "year"]
        else:
            raise ValueError(f"不支持的面板单位: {unit}")
        if year_range[0] > year_range[1]:
            raise ValueError("year_range 起始年份不得晚于结束年份")

        source = self._load_table(table)
        unknown = sorted(set(variables) - set(source.columns))
        if unknown:
            raise KeyError(
                f"未知字段: {', '.join(unknown)}；本连接器可用字段: {', '.join(map(str, source.columns))}"
            )
        selected = source.loc[source["year"].between(*year_range)].copy()
        for column, value in (filters or {}).items():
            if column not in source.columns:
                raise KeyError(f"未知筛选字段: {column}")
            if value is None:
                selected = selected.loc[selected[column].isna()]
            elif isinstance(value, (list, tuple, set, frozenset)):
                selected = selected.loc[selected[column].isin(value)]
            else:
                selected = selected.loc[selected[column].eq(value)]

        output_columns = list(dict.fromkeys([*keys, *variables]))
        selected = selected.loc[:, output_columns].reset_index(drop=True)
        result_hash = _frame_hash(selected)
        params = {
            "unit": unit,
            "variables": list(variables),
            "year_range": list(year_range),
            "filters": filters or {},
        }
        entry = ManifestQuery(
            query_id=f"q_{hashlib.sha256(repr((params, result_hash)).encode()).hexdigest()[:12]}",
            method="fetch_panel",
            params=params,
            n_rows=len(selected),
            columns=list(selected.columns),
            result_hash=result_hash,
            ts=datetime.now(UTC),
            ledger_seq=0,
        )
        return PanelResult(df=selected, manifest_entry=entry)

    def fetch_events(self, *, event_type: str, year_range: tuple[int, int] | None = None) -> pd.DataFrame:
        raise NotImplementedError(
            "话语传导连接器不提供离散政策事件表：本设定的自变量是连续的政府话语强度，"
            "不是某个批复年份。要做试验区 DiD 请用 resset 连接器。"
        )

    def fetch_documents(
        self,
        *,
        doc_type: str,
        entity_ids: list[str] | None,
        year_range: tuple[int, int],
    ) -> Iterator[DocumentRef]:
        """惰性返回文本证据。正文只在调用 `excerpt_loader` 时才去库里取。"""
        if entity_ids is not None and not entity_ids:
            return
        if doc_type == "annual_report":
            yield from self._iter_mda(entity_ids, year_range)
        elif doc_type == "gov_report":
            yield from self._iter_gov(entity_ids, year_range)
        else:
            raise ValueError(f"不支持的文档类型: {doc_type}")

    def _iter_mda(self, entity_ids: list[str] | None, year_range: tuple[int, int]) -> Iterator[DocumentRef]:
        sql = "SELECT symbol, year FROM mda_reports WHERE year BETWEEN ? AND ?"
        params: list[Any] = [year_range[0], year_range[1]]
        if entity_ids is not None:
            if not entity_ids:
                return
            sql += f" AND symbol IN ({','.join('?' * len(entity_ids))})"
            params.extend(entity_ids)
        with self._mda_connection() as con:
            rows = con.execute(sql + " ORDER BY symbol, year", params).fetchall()
        for symbol, year in rows:
            yield DocumentRef(
                entity_id=symbol,
                year=int(year),
                doc_id=f"mda:{symbol}:{year}",
                excerpt_loader=_make_mda_loader(self.mda_db, symbol, int(year)),
            )

    def _iter_gov(self, entity_ids: list[str] | None, year_range: tuple[int, int]) -> Iterator[DocumentRef]:
        if entity_ids is not None and not entity_ids:
            return
        with self._gov_connection() as con:
            rows = con.execute(
                "SELECT city_name, year FROM city_reports WHERE year BETWEEN ? AND ?"
                " UNION ALL "
                "SELECT province_name, year FROM province_reports"
                f" WHERE province_name IN ({','.join('?' * len(MUNICIPALITIES))}) AND year BETWEEN ? AND ?",
                (year_range[0], year_range[1], *MUNICIPALITIES, year_range[0], year_range[1]),
            ).fetchall()
        wanted = set(entity_ids) if entity_ids is not None else None
        for raw_name, year in rows:
            city = self._normalize_city(raw_name)
            if wanted is not None and city not in wanted:
                continue
            yield DocumentRef(
                entity_id=city,
                year=int(year),
                doc_id=f"gov:{city}:{year}",
                excerpt_loader=_make_gov_loader(self.gov_db, raw_name, int(year)),
            )

    def link_table(self, *, kind: str) -> pd.DataFrame:
        if kind != "firm_city_history":
            raise ValueError(f"不支持的链接表类型: {kind}")
        frame = self._load_table("firm_year_discourse")
        mapping = frame[["firm_id", "city"]].drop_duplicates("firm_id").copy()
        mapping["start_year"] = self.year_range[0]
        mapping["end_year"] = self.year_range[1]
        # 注册地是当前口径，无法还原迁址历史。
        mapping["is_point_in_time"] = False
        return mapping.reset_index(drop=True)

    def fingerprint(self) -> str:
        """三个源的稳定摘要。不对 3.87 GB 全文件做 sha256——太慢，也没必要。

        指纹必须覆盖**一切会改变面板内容的东西**，不只是源文件。
        2026-08-14 踩过：改了概念词表（列名跟着变）又把 MD&A 的 inner join
        改成 left join，指纹却纹丝不动，于是新代码读到 inner-join 时代的旧缓存，
        枚举出来的题目一半列名不存在——错得很吵，但下次可能错得很安静。
        `panel_build` 这一位就是给「拼接语义变了」留的。
        """
        if self._fingerprint is None:
            digest = hashlib.sha256()
            for path in (self.panel_path, self.mda_db, self.gov_db):
                stat = path.stat()
                digest.update(f"{path.name}|{stat.st_size}|{int(stat.st_mtime)}".encode())
            digest.update(f"|lead={GOV_LEAD_YEARS}|v={self.version}".encode())
            digest.update(f"|dict={concept_dictionary_hash()}".encode())
            digest.update(b"|panel_build=mda_left_join_v2")
            self._fingerprint = f"sha256:{digest.hexdigest()}"
        return self._fingerprint

    def capabilities(self) -> set[str]:
        # 含 documents：这是本连接器相对 ResSetConnector 的实质增量。
        return {"real_world_data", "documents"}

    def coverage_report(self) -> dict[str, Any]:
        self._load_table("firm_year_discourse")
        if self._link_report is None:
            # 仅在外部直接注入切片、绕过 _build 时进入；明确标成切片口径。
            frame = self._load_table("firm_year_discourse")
            truncated_share = float(frame["mda_is_truncated"].mean())
            self._link_report = {
                "connector": self.name,
                "connector_version": self.version,
                "snapshot_fingerprint": self.fingerprint(),
                "link_report": {
                    "panel_rows": len(frame),
                    "final_rows": len(frame),
                    "final_firms": int(frame["firm_id"].nunique()),
                    "final_cities": int(frame["city"].nunique()),
                    "year_range": [int(frame["year"].min()), int(frame["year"].max())],
                    "row_coverage": 1.0,
                    "truncated_share": round(truncated_share, 4),
                    "unmatched_cities": [],
                    "dirty_city_keys": [],
                    "coverage_scope": "task_slice",
                },
                "concepts": {name: list(words) for name, words in CONCEPT_WORDS.items()},
                "gov_lead_years": GOV_LEAD_YEARS,
                "caveats": [
                    *coverage_caveats(truncated_share),
                    "本次覆盖报告仅按任务切片计算，全库口径不可得；"
                    "unmatched_cities 与 dirty_city_keys 仅保留空占位，不代表全库没有缺失或脏键。",
                ],
            }
        return self._link_report

    @classmethod
    def profile_column_names(cls) -> set[str]:
        return {
            *_DESCRIPTIONS,
            "industry_name",
            "intangible_ratio",
            "n_firms",
        }

    def dataset_profile(self, sample_filter: str = "") -> DatasetProfile:
        panel = self._load_table("firm_year_discourse")
        columns = [self._column_profile(str(name), panel[name]) for name in panel]
        report = self.coverage_report()["link_report"]
        base_layers: list[tuple[str, int, str]] = [
            (
                "financial_panel",
                int(report["panel_rows"]),
                "连接前的企业财务面板",
            )
        ]
        if isinstance(report.get("mda_matched_rows"), int):
            base_layers.append(
                (
                    "annual_report_match",
                    int(report["mda_matched_rows"]),
                    "匹配到企业年度管理层讨论文本",
                )
            )
        base_layers.append(
            (
                "government_report_match",
                int(report["final_rows"]),
                "继续匹配到对应地区的政府工作报告",
            )
        )

        defects = [
            KnownDefect(
                description=(
                    f"管理层讨论文本在 {MDA_TRUNCATION_LAST_YEAR} 年及以前约 "
                    f"{MDA_TRUNCATION_CHARS:,} 字处硬截断；该结束年源文本截断率为 "
                    "31.5%，会漏掉截断点后的首次提及并使估计向零偏。"
                ),
                impact_direction="toward_zero",
            ),
            KnownDefect(
                description=(
                    "企业侧“说”按提没提到计，不按词频；二值提及用于主结果，"
                    "次数与每万字强度只作稳健性。"
                ),
                impact_direction="measurement_error_if_substituted",
            ),
            KnownDefect(
                description="无形资产比率中土地使用权占 89%–92%，不适合作创新类结果变量。",
                impact_direction="construct_mismatch",
            ),
            KnownDefect(
                description="盈利、杠杆和增长类财务结果可能在处理之后形成，不得作为同期控制。",
                impact_direction="post_treatment_bias",
            ),
            KnownDefect(
                description="注册地采用当前口径，迁址企业的历史城市归属可能错配。",
                impact_direction="assignment_misclassification_unknown",
            ),
            KnownDefect(
                description="直辖市政府报告来自省级语料，来源层级已逐行标记。",
                impact_direction="source_level_heterogeneity",
            ),
            KnownDefect(
                description=(
                    "政府侧二值提及自 2018 年后饱和，年度提及率由 0.931 升至 "
                    "0.998，连续强度仍保留变异。"
                ),
                impact_direction="power_loss",
            ),
        ]
        return build_dataset_profile(
            dataset_id=f"{self.name}@{self.version}",
            frame=panel,
            columns=columns,
            known_defects=defects,
            base_layers=base_layers,
            sample_filter=sample_filter,
        )

    @staticmethod
    def _column_profile(name: str, series: pd.Series) -> ColumnProfile:
        unit = "每万字" if name.endswith("_per_10k") else None
        description = _DESCRIPTIONS.get(name, name)
        if name in {"industry", "industry_name", "is_financial"}:
            return ColumnProfile(
                name=name,
                role=ColumnRole.SECTOR,
                measurement=(
                    Measurement.BINARY
                    if name == "is_financial"
                    else Measurement.CATEGORICAL
                ),
                variation=Variation.NONE,
                unit=unit,
                description=description,
            )
        if name in {
            "roa",
            "roe",
            "leverage",
            "asset_growth",
            "net_assets_ps",
            "revenue_ps",
        }:
            return ColumnProfile(
                name=name,
                role=ColumnRole.OUTCOME,
                measurement=(
                    Measurement.RATIO
                    if name not in {"net_assets_ps", "revenue_ps"}
                    else Measurement.INTENSITY
                ),
                variation=Variation.CONTINUOUS,
                unit=unit,
                description=description,
            )
        if name == "intangible_ratio":
            return ColumnProfile(
                name=name,
                role=ColumnRole.EXCLUDED,
                measurement=Measurement.RATIO,
                variation=Variation.CONTINUOUS,
                unit=unit,
                description=description,
            )
        if name.startswith("mda_"):
            role = ColumnRole.OUTCOME
            if name.endswith("_says"):
                measurement, variation = Measurement.BINARY, Variation.DISCRETE
            elif name.endswith("_count"):
                measurement, variation = Measurement.COUNT, Variation.DISCRETE
            elif name.endswith("_per_10k"):
                measurement, variation = Measurement.INTENSITY, Variation.CONTINUOUS
            else:
                role = ColumnRole.EXCLUDED
                measurement = (
                    Measurement.BINARY
                    if name == "mda_is_truncated"
                    else Measurement.TEXT_LENGTH
                )
                variation = (
                    Variation.DISCRETE
                    if name == "mda_is_truncated"
                    else Variation.CONTINUOUS
                )
            return ColumnProfile(
                name=name,
                role=role,
                measurement=measurement,
                variation=variation,
                unit=unit,
                description=description,
            )
        if name.startswith("gov_"):
            role = ColumnRole.TREATMENT
            if name.endswith("_says"):
                measurement, variation = Measurement.BINARY, Variation.DISCRETE
            elif name.endswith("_count"):
                measurement, variation = Measurement.COUNT, Variation.DISCRETE
            elif name.endswith("_per_10k"):
                measurement, variation = Measurement.INTENSITY, Variation.CONTINUOUS
            else:
                role = ColumnRole.EXCLUDED
                measurement = (
                    Measurement.TEXT_LENGTH
                    if name == "gov_chars"
                    else Measurement.CATEGORICAL
                )
                variation = (
                    Variation.CONTINUOUS
                    if name == "gov_chars"
                    else Variation.NONE
                )
            return ColumnProfile(
                name=name,
                role=role,
                measurement=measurement,
                variation=variation,
                unit=unit,
                description=description,
            )
        return generic_column_profile(
            name=name,
            series=series,
            unit=unit,
            description=description,
        )


def _batched(cursor: sqlite3.Cursor, size: int = 300) -> Iterator[tuple[Any, ...]]:
    """按批取，正文不在内存里堆积。"""
    while True:
        batch = cursor.fetchmany(size)
        if not batch:
            return
        yield from batch


def _make_mda_loader(db: Path, symbol: str, year: int):
    def load() -> str:
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as con:
            row = con.execute(
                "SELECT mda_text FROM mda_reports WHERE symbol = ? AND year = ?", (symbol, year)
            ).fetchone()
        return row[0] if row else ""

    return load


def _make_gov_loader(db: Path, raw_name: str, year: int):
    def load() -> str:
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as con:
            row = con.execute(
                "SELECT content FROM city_reports WHERE city_name = ? AND year = ?", (raw_name, year)
            ).fetchone()
            if row is None:
                row = con.execute(
                    "SELECT content FROM province_reports WHERE province_name = ? AND year = ?",
                    (raw_name, year),
                ).fetchone()
        return row[0] if row and row[0] else ""

    return load


# 民族自治地方的名称在两侧写法不一：面板给「大理白族自治州」，公文给「大理自治州」。
# 剥民族名成分后再去后缀才能对上。这份表由 documents.city_align 接管后本处删除。
_ETHNIC_TOKENS = (
    "哈萨克族", "维吾尔族", "柯尔克孜族", "塔吉克族", "土家族", "布依族", "哈尼族",
    "傈僳族", "仫佬族", "毛南族", "撒拉族", "东乡族", "保安族", "裕固族", "独龙族",
    "景颇族", "德昂族", "阿昌族", "普米族", "基诺族", "布朗族", "仡佬族", "门巴族",
    "珞巴族", "锡伯族", "朝鲜族", "蒙古族", "回族", "藏族", "彝族", "白族", "壮族",
    "苗族", "羌族", "黎族", "傣族", "纳西族", "拉祜族", "佤族", "怒族", "水族",
    "京族", "瑶族", "侗族", "畲族", "满族", "土族",
    # 少数地名只写族名不带「族」字，例如「伊犁哈萨克自治州」「巴音郭楞蒙古自治州」。
    "哈萨克", "维吾尔", "蒙古",
)
_CITY_SUFFIXES = ("自治州", "自治县", "地区", "盟", "市", "县", "区")


def _default_normalize_city(name: Any) -> str:
    text = str(name).strip()
    for token in _ETHNIC_TOKENS:
        text = text.replace(token, "")
    for suffix in _CITY_SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix):
            return text[: -len(suffix)]
    return text


__all__ = [
    "GOV_DIR_ENV",
    "MDA_DB_ENV",
    "PANEL_ENV",
    "TABLE_NAMES",
    "LinkedDiscourseConnector",
]

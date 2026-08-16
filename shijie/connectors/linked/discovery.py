"""Relation-aware panels for autonomous discovery.

The linked connector was originally built for one direction only: lagged local
government discourse as X and firm outcomes as Y.  This adapter keeps the same
three source assets, but exposes a relation-specific panel and DatasetProfile so
the actor can form IdeaCards for firm-internal, government-internal, and
firm-to-government questions without pretending every variable has one global
role.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import pandas as pd

from shijie.connectors.base import (
    ColumnMetadata,
    DataConnector,
    DocumentRef,
    PanelResult,
    TableSchema,
)
from shijie.connectors.linked.connector import LinkedDiscourseConnector, _frame_hash
from shijie.connectors.linked.panel import CONCEPT_WORDS, count_concepts
from shijie.connectors.profile import (
    ColumnProfile,
    ColumnRole,
    DatasetProfile,
    KnownDefect,
    build_dataset_profile,
    generic_column_profile,
)
from shijie.core.schemas import DataManifest, ManifestQuery


ResearchRelation = Literal[
    "government_to_firm",
    "firm_internal",
    "government_internal",
    "firm_to_government",
]
GovernmentLevel = Literal["not_applicable", "central_to_province", "province_to_city"]

RELATIONS: tuple[ResearchRelation, ...] = (
    "government_to_firm",
    "firm_internal",
    "government_internal",
    "firm_to_government",
)
GOVERNMENT_LEVELS: tuple[GovernmentLevel, ...] = (
    "not_applicable",
    "central_to_province",
    "province_to_city",
)

_FIRM_FINANCIALS = (
    "roa",
    "roe",
    "leverage",
    "asset_growth",
    "net_assets_ps",
    "revenue_ps",
)
_MDA_MAIN = tuple(f"mda_{concept}_says" for concept in CONCEPT_WORDS)
_MDA_OUTCOMES = tuple(
    f"mda_{concept}_{measure}"
    for concept in CONCEPT_WORDS
    for measure in ("says", "count", "per_10k")
)
_GOV_MEASURES = tuple(
    f"gov_{concept}_{measure}"
    for concept in CONCEPT_WORDS
    for measure in ("says", "count", "per_10k")
)
_DERIVATION_VERSION = "relation_panels_v1"


def build_firm_internal_panel(frame: pd.DataFrame) -> pd.DataFrame:
    """Use t-1 firm states/disclosures as treatments for firm outcomes at t."""

    required = {"firm_id", "year", "city", "province", "industry", "is_financial"}
    missing = sorted(required - set(frame))
    if missing:
        raise ValueError(f"企业内部面板缺少字段: {missing}")
    source_columns = [column for column in (*_FIRM_FINANCIALS, *_MDA_MAIN) if column in frame]
    outcome_columns = [column for column in (*_FIRM_FINANCIALS, *_MDA_OUTCOMES) if column in frame]
    ordered = frame.sort_values(["firm_id", "year"], kind="stable").copy()
    for column in source_columns:
        ordered[f"lag1_{column}"] = ordered.groupby("firm_id", sort=False)[column].shift(1)
    keep = [
        "firm_id",
        "year",
        "city",
        "province",
        "industry",
        "is_financial",
        *[f"lag1_{column}" for column in source_columns],
        *outcome_columns,
    ]
    result = ordered.loc[:, list(dict.fromkeys(keep))]
    lag_columns = [column for column in result if column.startswith("lag1_")]
    result = result.loc[result[lag_columns].notna().any(axis=1)]
    return result.reset_index(drop=True)


def build_firm_to_government_panel(
    firm_frame: pd.DataFrame,
    city_government: pd.DataFrame,
) -> pd.DataFrame:
    """Aggregate firm state in t-1 and link it to the city's report in t."""

    required = {"city", "province", "year", "firm_id", *_FIRM_FINANCIALS}
    missing = sorted(required - set(firm_frame))
    if missing:
        raise ValueError(f"企业到政府面板缺少企业字段: {missing}")
    aggregation: dict[str, str] = {column: "mean" for column in _FIRM_FINANCIALS}
    aggregation.update({column: "mean" for column in _MDA_MAIN if column in firm_frame})
    aggregation["firm_id"] = "nunique"
    grouped = (
        firm_frame.groupby(["city", "province", "year"], as_index=False)
        .agg(aggregation)
        .rename(columns={"firm_id": "lag1_city_listed_firms"})
    )
    renames = {
        **{column: f"lag1_city_mean_{column}" for column in _FIRM_FINANCIALS},
    }
    financial = grouped.loc[
        :,
        ["city", "province", "year", "lag1_city_listed_firms", *_FIRM_FINANCIALS],
    ].rename(columns=renames)
    financial["year"] = financial["year"] + 1

    discourse_columns = [column for column in _MDA_MAIN if column in grouped]
    discourse = grouped.loc[:, ["city", "province", "year", *discourse_columns]].rename(
        columns={
            column: f"lag2_city_share_{column.removeprefix('mda_').removesuffix('_says')}"
            for column in discourse_columns
        }
    )
    # Fiscal-year MD&A for t is normally disclosed during t+1.  Use the t+2
    # government report so the firm text is observably available first.
    discourse["year"] = discourse["year"] + 2
    predictors = financial.merge(
        discourse,
        on=["city", "province", "year"],
        how="outer",
        validate="one_to_one",
    )
    government_outcomes = city_government.drop(columns="province", errors="ignore")
    result = predictors.merge(
        government_outcomes,
        on=["city", "year"],
        how="inner",
        validate="one_to_one",
    )
    return result.sort_values(["city", "year"], kind="stable").reset_index(drop=True)


def build_central_to_province_panel(
    central: pd.DataFrame,
    provinces: pd.DataFrame,
) -> pd.DataFrame:
    """Link the central report in t-1 to province reports in t."""

    parent = central.copy()
    parent["year"] = parent["year"] + 1
    parent = parent.rename(
        columns={
            column: f"lag1_central_{column.removeprefix('gov_')}"
            for column in parent
            if column.startswith("gov_")
        }
    )
    local = provinces.rename(
        columns={
            column: f"province_{column.removeprefix('gov_')}"
            for column in provinces
            if column.startswith("gov_")
        }
    )
    result = local.merge(parent, on="year", how="inner", validate="many_to_one")
    return result.sort_values(["province", "year"], kind="stable").reset_index(drop=True)


def build_province_to_city_panel(
    provinces: pd.DataFrame,
    cities: pd.DataFrame,
) -> pd.DataFrame:
    """Link the province report in t-1 to subordinate city reports in t."""

    parent = provinces.copy()
    parent["year"] = parent["year"] + 1
    parent = parent.rename(
        columns={
            column: f"lag1_province_{column.removeprefix('gov_')}"
            for column in parent
            if column.startswith("gov_")
        }
    )
    local = cities.rename(
        columns={
            column: f"city_{column.removeprefix('gov_')}"
            for column in cities
            if column.startswith("gov_")
        }
    )
    result = local.merge(
        parent,
        on=["province", "year"],
        how="inner",
        validate="many_to_one",
    )
    return result.sort_values(["city", "year"], kind="stable").reset_index(drop=True)


class AgendaDiscoveryConnector(DataConnector):
    """Expose one research direction at a time over the linked source assets."""

    name = "agenda_discovery"
    version = "0.1.0"

    def __init__(self, base: LinkedDiscourseConnector) -> None:
        self.base = base
        self.relation: ResearchRelation = "government_to_firm"
        self.government_level: GovernmentLevel = "not_applicable"
        self.sample_domain = "all"
        self._tables: dict[str, pd.DataFrame] = {}
        self._government_frames: dict[str, pd.DataFrame] | None = None

    def configure_autonomous_relation(
        self,
        *,
        relation: str,
        government_level: str,
        sample_domain: str,
    ) -> None:
        if relation not in RELATIONS:
            raise ValueError(f"未知研究关系: {relation!r}")
        if government_level not in GOVERNMENT_LEVELS:
            raise ValueError(f"未知政府层级关系: {government_level!r}")
        if relation == "government_internal" and government_level == "not_applicable":
            raise ValueError("government_internal 必须指定中央到省或省到市")
        if relation != "government_internal" and government_level != "not_applicable":
            raise ValueError("只有 government_internal 可以指定 government_level")
        self.relation = relation  # type: ignore[assignment]
        self.government_level = government_level  # type: ignore[assignment]
        self.sample_domain = sample_domain
        self._tables.clear()

    @property
    def required_cluster(self) -> str:
        if self.relation == "government_to_firm":
            return "city"
        if self.relation == "firm_internal":
            return "firm_id"
        if self.relation == "firm_to_government":
            return "city"
        return "province"

    @property
    def table_name(self) -> str:
        if self.relation in {"government_to_firm", "firm_internal"}:
            return "firm_year_autonomous_discovery"
        return "city_year_autonomous_discovery"

    def manifest(self) -> DataManifest:
        return DataManifest(
            connector=self.name,
            connector_version=self.version,
            snapshot_fingerprint=self.fingerprint(),
            queries=[],
        )

    def list_tables(self) -> list[str]:
        return [self.table_name]

    def table_schema(self, table: str) -> TableSchema:
        if table != self.table_name:
            raise KeyError(table)
        frame = self._active_frame()
        descriptions = {profile.name: profile.description for profile in self._profiles(frame)}
        columns: list[ColumnMetadata] = [
            {
                "name": str(column),
                "dtype": str(dtype),
                "unit": "每万字" if str(column).endswith("_per_10k") else None,
                "missing_codes": [],
                "description_zh": descriptions.get(str(column), str(column)),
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
        if unit not in {"firm_year", "city_year"}:
            raise ValueError(f"不支持的面板单位: {unit}")
        if year_range[0] > year_range[1]:
            raise ValueError("year_range 起始年份不得晚于结束年份")
        source = self._active_frame()
        unknown = sorted(set(variables) - set(source))
        if unknown:
            raise KeyError(f"未知字段: {', '.join(unknown)}")
        selected = source.loc[source["year"].between(*year_range)].copy()
        for column, value in (filters or {}).items():
            if column not in selected:
                raise KeyError(f"未知筛选字段: {column}")
            selected = selected.loc[selected[column].eq(value)]
        keys = self._key_columns(source)
        output = selected.loc[:, list(dict.fromkeys([*keys, *variables]))].reset_index(drop=True)
        result_hash = _frame_hash(output)
        params = {
            "unit": unit,
            "variables": list(variables),
            "year_range": list(year_range),
            "filters": filters or {},
            "research_relation": self.relation,
            "government_level": self.government_level,
        }
        return PanelResult(
            df=output,
            manifest_entry=ManifestQuery(
                query_id=f"q_{hashlib.sha256(repr((params, result_hash)).encode()).hexdigest()[:12]}",
                method="fetch_panel",
                params=params,
                n_rows=len(output),
                columns=list(output.columns),
                result_hash=result_hash,
                ts=datetime.now(UTC),
                ledger_seq=0,
            ),
        )

    def fetch_events(
        self,
        *,
        event_type: str,
        year_range: tuple[int, int] | None = None,
    ) -> pd.DataFrame:
        raise NotImplementedError(
            f"关系面板不提供离散事件表: {event_type}, {year_range}"
        )

    def fetch_documents(
        self,
        *,
        doc_type: str,
        entity_ids: list[str] | None,
        year_range: tuple[int, int],
    ) -> Iterator[DocumentRef]:
        return self.base.fetch_documents(
            doc_type=doc_type,
            entity_ids=entity_ids,
            year_range=year_range,
        )

    def link_table(self, *, kind: str) -> pd.DataFrame:
        return self.base.link_table(kind=kind)

    def fingerprint(self) -> str:
        material = json.dumps(
            {
                "base": self.base.fingerprint(),
                "derivation": _DERIVATION_VERSION,
                "relation": self.relation,
                "government_level": self.government_level,
                "sample_domain": self.sample_domain,
            },
            sort_keys=True,
        )
        return f"sha256:{hashlib.sha256(material.encode()).hexdigest()}"

    def capabilities(self) -> set[str]:
        return self.base.capabilities()

    def coverage_report(self) -> dict[str, Any]:
        profile = self.dataset_profile()
        return {
            "connector": self.name,
            "connector_version": self.version,
            "snapshot_fingerprint": self.fingerprint(),
            "research_relation": self.relation,
            "government_level": self.government_level,
            "sample_domain": self.sample_domain,
            "required_cluster": self.required_cluster,
            "rows": profile.rows,
            "entities": profile.entities,
            "period_range": list(profile.period_range)
            if profile.period_range is not None
            else None,
            "caveats": [defect.description for defect in profile.known_defects],
        }

    def dataset_profile(self, sample_filter: str = "") -> DatasetProfile:
        frame = self._active_frame()
        defects = self._known_defects()
        return build_dataset_profile(
            dataset_id=(
                f"{self.name}@{self.version}:{self.relation}:{self.government_level}"
            ),
            frame=frame,
            columns=self._profiles(frame),
            known_defects=defects,
            sample_filter=sample_filter,
            entity_column=self._entity_column(),
            time_column="year",
        )

    def _active_frame(self) -> pd.DataFrame:
        cached = self._tables.get(self.table_name)
        if cached is not None:
            return cached
        if self.relation == "government_to_firm":
            frame = self.base._load_table("firm_year_discourse").copy()
            frame = _apply_industry_scope(frame, self.sample_domain)
        elif self.relation == "firm_internal":
            base = _apply_industry_scope(
                self.base._load_table("firm_year_discourse"), self.sample_domain
            )
            frame = build_firm_internal_panel(base)
        elif self.relation == "firm_to_government":
            base = _apply_industry_scope(
                self.base._load_table("firm_year_discourse"), self.sample_domain
            )
            city_government = self._government_data()["city"]
            frame = build_firm_to_government_panel(base, city_government)
        else:
            government = self._government_data()
            if self.government_level == "central_to_province":
                frame = build_central_to_province_panel(
                    government["central"], government["province"]
                )
            else:
                frame = build_province_to_city_panel(
                    government["province"], government["city"]
                )
        if frame.empty:
            raise ValueError("研究关系配置没有可用面板观测")
        self._tables[self.table_name] = frame.reset_index(drop=True)
        return self._tables[self.table_name]

    def _government_data(self) -> dict[str, pd.DataFrame]:
        if self._government_frames is not None:
            return self._government_frames
        db = Path(self.base.gov_db)
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as connection:
            central_rows = connection.execute(
                "SELECT 'central', year, content, length(content) FROM central_reports"
                " WHERE content IS NOT NULL"
            ).fetchall()
            province_rows = connection.execute(
                "SELECT province_name, year, content, length(content) FROM province_reports"
                " WHERE content IS NOT NULL"
            ).fetchall()
            city_rows = connection.execute(
                "SELECT city_name, province_name, year, content, length(content)"
                " FROM city_reports WHERE content IS NOT NULL"
            ).fetchall()
        central = _reduce_government_rows(
            central_rows,
            key_names=("central",),
        ).drop(columns="central")
        province = _reduce_government_rows(
            province_rows,
            key_names=("province",),
        )
        city = _reduce_government_rows(
            city_rows,
            key_names=("city", "province"),
        )
        city["city"] = city["city"].map(self.base._normalize_city)
        province["province"] = province["province"].map(_normalize_province)
        city["province"] = city["province"].map(_normalize_province)
        province = province.loc[province["province"].ne("全国")]
        central = central.drop_duplicates("year", keep="first")
        province = province.drop_duplicates(["province", "year"], keep="first")
        city = city.drop_duplicates(["city", "year"], keep="first")
        self._government_frames = {
            "central": central.reset_index(drop=True),
            "province": province.reset_index(drop=True),
            "city": city.reset_index(drop=True),
        }
        return self._government_frames

    def _profiles(self, frame: pd.DataFrame) -> list[ColumnProfile]:
        treatment_names, outcome_names = self._role_names(frame)
        profiles: list[ColumnProfile] = []
        for name in frame:
            if name == self._entity_column():
                role = ColumnRole.ENTITY
            elif name == "year":
                role = ColumnRole.TIME
            elif name in {"city", "province"}:
                role = ColumnRole.GEO
            elif name in {"industry", "is_financial"}:
                role = ColumnRole.SECTOR
            elif name in treatment_names:
                role = ColumnRole.TREATMENT
            elif name in outcome_names:
                role = ColumnRole.OUTCOME
            else:
                role = ColumnRole.EXCLUDED
            base = generic_column_profile(
                name=name,
                series=frame[name],
                unit="每万字" if name.endswith("_per_10k") else None,
                description=_description(name),
            )
            profiles.append(replace(base, role=role, description=_description(name)))
        return profiles

    def _role_names(self, frame: pd.DataFrame) -> tuple[set[str], set[str]]:
        if self.relation == "government_to_firm":
            return set(_GOV_MEASURES) & set(frame), set((*_FIRM_FINANCIALS, *_MDA_OUTCOMES)) & set(frame)
        if self.relation == "firm_internal":
            return (
                {name for name in frame if name.startswith("lag1_")},
                set((*_FIRM_FINANCIALS, *_MDA_OUTCOMES)) & set(frame),
            )
        if self.relation == "firm_to_government":
            return (
                {
                    name
                    for name in frame
                    if name.startswith(("lag1_city_", "lag2_city_"))
                },
                set(_GOV_MEASURES) & set(frame),
            )
        if self.government_level == "central_to_province":
            return (
                {name for name in frame if name.startswith("lag1_central_")},
                {name for name in frame if name.startswith("province_")},
            )
        return (
            {name for name in frame if name.startswith("lag1_province_")},
            {name for name in frame if name.startswith("city_")},
        )

    def _known_defects(self) -> list[KnownDefect]:
        common = [
            KnownDefect(
                description="所有关系均为观察性面板关系，显著结果不自动具有因果含义。",
                impact_direction="endogeneity_unknown",
            )
        ]
        if self.relation == "government_to_firm":
            return [*self.base.dataset_profile().known_defects, *common]
        if self.relation == "firm_internal":
            return [
                *common,
                KnownDefect(
                    description="企业内部 X 使用上一年度值，但持续性、遗漏冲击和动态反向选择仍可能造成相关。",
                    impact_direction="dynamic_endogeneity_unknown",
                ),
                KnownDefect(
                    description="企业年报文本在 2010–2023 年存在来源截断；二值提及仍可能漏记。",
                    impact_direction="toward_zero",
                ),
            ]
        if self.relation == "firm_to_government":
            return [
                *common,
                KnownDefect(
                    description="城市企业指标只覆盖 A 股上市公司，不代表当地全部企业或就业主体。",
                    impact_direction="external_validity_limited",
                ),
                KnownDefect(
                    description="企业指标使用 t-1 聚合预测 t 年政府报告，但政府预期、共同冲击和政策反馈仍可能存在。",
                    impact_direction="reverse_causality_reduced_not_removed",
                ),
            ]
        if self.government_level == "central_to_province":
            return [
                *common,
                KnownDefect(
                    description="中央报告的年度值对所有省份相同，不能与完整年份固定效应同时识别；结果只表示时间序列协同。",
                    impact_direction="common_time_confounding",
                ),
                KnownDefect(
                    description="使用中央 t-1 对省级 t，避免把通常晚于地方两会的同年中央报告误作前因。",
                    impact_direction="timing_aligned",
                ),
            ]
        return [
            *common,
            KnownDefect(
                description="使用省级 t-1 对地市 t；仍可能受省内共同冲击和文件层级模仿影响。",
                impact_direction="province_year_confounding_unknown",
            ),
        ]

    def _key_columns(self, frame: pd.DataFrame) -> list[str]:
        ordered = [self._entity_column(), "year", self.required_cluster, "city", "province"]
        return [column for column in dict.fromkeys(ordered) if column in frame]

    def _entity_column(self) -> str:
        if self.relation in {"government_to_firm", "firm_internal"}:
            return "firm_id"
        if self.relation == "firm_to_government":
            return "city"
        return "province" if self.government_level == "central_to_province" else "city"


def _reduce_government_rows(
    rows: list[tuple[Any, ...]],
    *,
    key_names: tuple[str, ...],
) -> pd.DataFrame:
    records: list[dict[str, Any]] = []
    for row in rows:
        keys = row[: len(key_names)]
        year, text, chars = row[len(key_names) :]
        text = text or ""
        counts = count_concepts(text)
        record = {name: value for name, value in zip(key_names, keys, strict=True)}
        record["year"] = int(year)
        for concept, count in counts.items():
            record[f"gov_{concept}_says"] = int(count > 0)
            record[f"gov_{concept}_count"] = int(count)
            record[f"gov_{concept}_per_10k"] = count / max(int(chars or len(text)), 1) * 10_000
        records.append(record)
    return pd.DataFrame.from_records(records)


def _description(name: str) -> str:
    if name.startswith("lag1_city_mean_"):
        return f"上一年度当地 A 股上市公司{name.removeprefix('lag1_city_mean_')}均值"
    if name.startswith("lag1_city_share_"):
        return f"上一年度当地上市公司年报提及{name.removeprefix('lag1_city_share_')}的企业占比"
    if name.startswith("lag2_city_share_"):
        return f"前两年度当地上市公司年报提及{name.removeprefix('lag2_city_share_')}的企业占比"
    if name.startswith("lag1_central_"):
        return f"上一年度中央政府工作报告{name.removeprefix('lag1_central_')}指标"
    if name.startswith("lag1_province_"):
        return f"上一年度省级政府工作报告{name.removeprefix('lag1_province_')}指标"
    if name.startswith("lag1_"):
        return f"企业上一年度{name.removeprefix('lag1_')}"
    if name.startswith("province_"):
        return f"省级政府当年报告{name.removeprefix('province_')}指标"
    if name.startswith("city_"):
        return f"地市政府当年报告{name.removeprefix('city_')}指标"
    if name.startswith("gov_"):
        return f"当地政府工作报告{name.removeprefix('gov_')}指标"
    if name.startswith("mda_"):
        return f"企业年报管理层讨论与分析{name.removeprefix('mda_')}指标"
    return name


def _apply_industry_scope(frame: pd.DataFrame, scope: str) -> pd.DataFrame:
    """Mirror the existing linked-task sample domains without a taskgen dependency."""

    if scope == "manufacturing":
        mask = frame["industry"].astype(str).str.startswith("C")
        return frame.loc[mask].copy()
    if scope == "tech_services":
        mask = frame["industry"].astype(str).str.startswith(("I", "M"))
        return frame.loc[mask].copy()
    if scope == "non_financial":
        return frame.loc[~frame["is_financial"].fillna(False)].copy()
    return frame.copy()


def _normalize_province(value: Any) -> str:
    text = str(value or "").strip()
    aliases = {
        "内蒙古自治区": "内蒙古",
        "广西壮族自治区": "广西",
        "西藏自治区": "西藏",
        "宁夏回族自治区": "宁夏",
        "新疆维吾尔自治区": "新疆",
    }
    if text in aliases:
        return aliases[text]
    for suffix in ("特别行政区", "省", "市"):
        if text.endswith(suffix):
            return text[: -len(suffix)]
    return text


__all__ = [
    "AgendaDiscoveryConnector",
    "GOVERNMENT_LEVELS",
    "RELATIONS",
    "build_central_to_province_panel",
    "build_firm_internal_panel",
    "build_firm_to_government_panel",
    "build_province_to_city_panel",
]

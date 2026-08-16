"""RESSET 真实上市公司数据连接器。

与合成连接器的三处本质差异，调用方必须知道：

1. **没有真值**。真实数据不含注入的已知效应，因此只能驱动 `real_track`
   （合规裁决），不能参与 `truth_track` 的 FDR 与陷阱识破计分。
2. **没有文本**。不提供 `fetch_documents`，`capabilities()` 里不含
   `documents`，依赖话语层/行为层打分的任务族在本连接器上不可用。
3. **注册地不是时点口径**。RESSET 只给当前注册地，`link_table` 返回的
   映射对迁址企业不准确，输出里以 `is_point_in_time=False` 显式标记。
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from shijie.connectors.base import (
    DataConnector,
    DocumentRef,
    PanelResult,
    TableSchema,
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
from shijie.connectors.resset.loader import (
    LoadReport,
    build_firm_year_panel,
    source_fingerprint,
)
from shijie.connectors.resset.zones import build_policy_events, excluded_zones
from shijie.core.schemas import DataManifest, ManifestQuery


DATA_DIR_ENV = "SHIJIE_RESSET_DIR"
PILOT_FIRST_YEAR_COLUMN = "pilot_first_year"

TABLE_NAMES = ("firm_year_panel", "city_year", "policy_events", "firm_city_map")

_DESCRIPTIONS = {
    "firm_id": "企业标识（A 股六位代码）",
    "year": "会计年度",
    "city_id": "注册地城市（当前口径，非时点）",
    "province": "注册地省份（当前口径，非时点）",
    "industry": "证监会行业门类代码",
    "industry_name": "证监会行业门类名称",
    "is_financial": "金融行业标记",
    PILOT_FIRST_YEAR_COLUMN: "企业注册地试验区的首次可核实批复年份；0 表示从未处理",
    "roa": "总资产净利率（不含少数股东损益）",
    "roe": "净资产收益率",
    "leverage": "资产负债率",
    "intangible_ratio": "无形资产比率",
    "asset_growth": "资产总计相对年初增长率",
    "net_assets_ps": "每股净资产",
    "revenue_ps": "每股营业收入",
    "n_firms": "该城市该年度的样本企业数",
    "event_type": "政策事件类型",
    "event_year": "政策批复年份",
    "batch": "政策批次",
    "start_year": "映射覆盖起始年份",
    "end_year": "映射覆盖结束年份",
    "is_point_in_time": "映射是否为时点口径",
}
_UNITS = {
    "year": "年",
    PILOT_FIRST_YEAR_COLUMN: "年",
    "event_year": "年",
    "start_year": "年",
    "end_year": "年",
    "roa": "比例",
    "roe": "比例",
    "leverage": "比例",
    "intangible_ratio": "比例",
    "asset_growth": "比例",
    "net_assets_ps": "元/股",
    "revenue_ps": "元/股",
    "n_firms": "家",
}

# 城市—年度表由企业面板聚合而来，只含真实可算的量，不补 GDP 等外部指标。
_CITY_AGGREGATES = ("roa", "roe", "leverage", "intangible_ratio", "asset_growth")


def _frame_hash(frame: pd.DataFrame) -> str:
    digest = hashlib.sha256()
    digest.update("\0".join(frame.columns).encode("utf-8"))
    digest.update("\0".join(str(dtype) for dtype in frame.dtypes).encode("utf-8"))
    digest.update(pd.util.hash_pandas_object(frame, index=False).values.tobytes())
    return f"sha256:{digest.hexdigest()}"


def resolve_data_dir(data_dir: str | Path | None = None) -> Path:
    """定位授权数据目录：显式参数 > 环境变量。不做默认路径猜测。"""
    candidate = data_dir or os.environ.get(DATA_DIR_ENV)
    if not candidate:
        raise FileNotFoundError(
            f"未指定 RESSET 数据目录：请传入 data_dir 或设置环境变量 {DATA_DIR_ENV}。"
            # 数据为自购，没有外部授权红线。不随仓库分发是本项目自己的选择
            # （体积，以及不公开原始数据），不是供应商强制。
            # 2026-08-09 用户拍板更正，见 docs/design/backend-dsh-v1.md 第 2 节第 4/5 条。
            "数据不随仓库分发（体积与不公开原始数据，本项目的选择）。"
        )
    path = Path(candidate)
    if not path.is_dir():
        raise FileNotFoundError(f"RESSET 数据目录不存在: {path}")
    return path


class ResSetConnector(DataConnector):
    name = "resset"
    version = "0.1.0"

    def __init__(
        self,
        data_dir: str | Path | None = None,
        *,
        pilot_zones_path: str | Path,
        year_range: tuple[int, int] = (2008, 2023),
        cache_dir: str | Path | None = None,
    ):
        self.data_dir = resolve_data_dir(data_dir)
        self.pilot_zones_path = Path(pilot_zones_path)
        if not self.pilot_zones_path.is_file():
            raise FileNotFoundError(f"试验区名单不存在: {self.pilot_zones_path}")
        self.year_range = year_range
        # 缓存写在数据目录旁，绝不落进仓库工作树。
        self.cache_dir = Path(cache_dir) if cache_dir else self.data_dir.parent / "cache"
        self._tables: dict[str, pd.DataFrame] = {}
        self._fingerprint: str | None = None
        self._load_report: LoadReport | None = None

    @property
    def load_report(self) -> LoadReport:
        """面板构建的可核查记录；未构建时先触发构建。"""
        if self._load_report is None:
            self._load_table("firm_year_panel")
        assert self._load_report is not None
        return self._load_report

    def _cache_path(self) -> Path:
        token = hashlib.sha256(
            f"{self.fingerprint()}|{self.year_range}|{self.version}".encode()
        ).hexdigest()[:16]
        return self.cache_dir / f"firm_year_panel_{token}.parquet"

    def _build_panel(self) -> pd.DataFrame:
        cache_path = self._cache_path()
        if cache_path.is_file():
            panel = pd.read_parquet(cache_path)
            self._load_report = LoadReport(
                panel_rows=len(panel), panel_firms=int(panel["firm_id"].nunique())
            )
        else:
            panel, report = build_firm_year_panel(
                self.data_dir, year_range=self.year_range
            )
            self._load_report = report
            panel = self._attach_pilot_first_year(panel)
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                panel.to_parquet(cache_path, index=False)
            except OSError:
                # 缓存只是加速手段，写不进去不影响正确性。
                pass
            return panel
        # 旧缓存没有首次处理年；每次读取都按当前公开名单重算，避免静默缺列。
        return self._attach_pilot_first_year(panel)

    def _attach_pilot_first_year(self, panel: pd.DataFrame) -> pd.DataFrame:
        events = build_policy_events(self.pilot_zones_path)
        cohort_by_city = events.set_index("entity_id")["event_year"]
        attached = panel.copy()
        attached[PILOT_FIRST_YEAR_COLUMN] = (
            attached["city_id"].map(cohort_by_city).fillna(0).astype("int64")
        )
        return attached

    def _load_table(self, table: str) -> pd.DataFrame:
        if table not in TABLE_NAMES:
            raise KeyError(table)
        if table in self._tables:
            return self._tables[table]

        if table == "firm_year_panel":
            frame = self._build_panel()
        elif table == "policy_events":
            frame = build_policy_events(self.pilot_zones_path)
        elif table == "city_year":
            frame = self._build_city_year()
        else:
            frame = self._build_firm_city_map()
        self._tables[table] = frame
        return frame

    def _build_city_year(self) -> pd.DataFrame:
        panel = self._load_table("firm_year_panel")
        grouped = panel.groupby(["city_id", "year"], as_index=False).agg(
            {**{column: "mean" for column in _CITY_AGGREGATES}, "firm_id": "nunique"}
        )
        return grouped.rename(columns={"firm_id": "n_firms"}).reset_index(drop=True)

    def _build_firm_city_map(self) -> pd.DataFrame:
        panel = self._load_table("firm_year_panel")
        mapping = panel[["firm_id", "city_id"]].drop_duplicates("firm_id").copy()
        mapping["start_year"] = self.year_range[0]
        mapping["end_year"] = self.year_range[1]
        # RESSET 只提供当前注册地，无法还原迁址历史，此处显式标记。
        mapping["is_point_in_time"] = False
        return mapping.reset_index(drop=True)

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
        columns = [
            {
                "name": str(column),
                "dtype": str(dtype),
                "unit": _UNITS.get(str(column)),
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
            table = "firm_year_panel"
            keys = ["firm_id", "year", "city_id"]
        elif unit == "city_year":
            table = "city_year"
            keys = ["city_id", "year"]
        else:
            raise ValueError(f"不支持的面板单位: {unit}")
        if year_range[0] > year_range[1]:
            raise ValueError("year_range 起始年份不得晚于结束年份")

        source = self._load_table(table)
        unknown_variables = sorted(set(variables) - set(source.columns))
        if unknown_variables:
            raise KeyError(
                f"未知字段: {', '.join(unknown_variables)}；"
                f"本连接器可用字段: {', '.join(map(str, source.columns))}"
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
        query_seed = repr((params, result_hash)).encode("utf-8")
        manifest_entry = ManifestQuery(
            query_id=f"q_{hashlib.sha256(query_seed).hexdigest()[:12]}",
            method="fetch_panel",
            params=params,
            n_rows=len(selected),
            columns=list(selected.columns),
            result_hash=result_hash,
            ts=datetime.now(timezone.utc),
            ledger_seq=0,
        )
        return PanelResult(df=selected, manifest_entry=manifest_entry)

    def fetch_events(
        self,
        *,
        event_type: str,
        year_range: tuple[int, int] | None = None,
    ) -> pd.DataFrame:
        events = self._load_table("policy_events")
        selected = events.loc[events["event_type"].eq(event_type)].copy()
        if year_range is not None:
            if year_range[0] > year_range[1]:
                raise ValueError("year_range 起始年份不得晚于结束年份")
            selected = selected.loc[selected["event_year"].between(*year_range)]
        return selected[
            ["entity_id", "event_type", "event_year", "batch", "meta"]
        ].reset_index(drop=True)

    def fetch_documents(
        self,
        *,
        doc_type: str,
        entity_ids: list[str] | None,
        year_range: tuple[int, int],
    ) -> Iterator[DocumentRef]:
        raise NotImplementedError(
            "RESSET 连接器不提供文本证据：本数据源无年报或政府工作报告全文。"
            "依赖话语层/行为层文本打分的任务族请改用合成连接器。"
        )

    def link_table(self, *, kind: str) -> pd.DataFrame:
        if kind != "firm_city_history":
            raise ValueError(f"不支持的链接表类型: {kind}")
        return self._load_table("firm_city_map").copy()

    def fingerprint(self) -> str:
        if self._fingerprint is None:
            self._fingerprint = source_fingerprint(self.data_dir)
        return self._fingerprint

    def capabilities(self) -> set[str]:
        # 刻意不含 "documents"：本连接器无文本证据。
        return {"real_world_data"}

    def coverage_report(self) -> dict[str, Any]:
        """数据覆盖与口径限制，供披露表与运行记录引用。"""
        panel = self._load_table("firm_year_panel")
        events = self._load_table("policy_events")
        treated = panel.loc[panel["city_id"].isin(events["entity_id"])]
        # 分批次处理组规模差异极大（2019 批含北上深，2021 批只有三座城），
        # 统计功效因此按批次天差地别，必须逐批列出而不是只给合计。
        by_batch = {}
        for batch, group in events.groupby("batch"):
            cities = set(group["entity_id"])
            subset = panel.loc[panel["city_id"].isin(cities)]
            by_batch[str(batch)] = {
                "cities": sorted(cities),
                "firms": int(subset["firm_id"].nunique()),
                "rows": len(subset),
            }
        return {
            "connector": self.name,
            "connector_version": self.version,
            "snapshot_fingerprint": self.fingerprint(),
            "year_range": list(self.year_range),
            "panel_rows": len(panel),
            "panel_firms": int(panel["firm_id"].nunique()),
            "panel_cities": int(panel["city_id"].nunique()),
            "treated_cities": int(events["entity_id"].nunique()),
            "treated_firms": int(treated["firm_id"].nunique()),
            "treated_share": round(
                treated["firm_id"].nunique() / max(panel["firm_id"].nunique(), 1), 4
            ),
            "treated_by_batch": by_batch,
            "excluded_zones_no_year": excluded_zones(self.pilot_zones_path),
            "load_report": self.load_report.as_dict(),
            "caveats": [
                "注册地为当前口径，迁址企业的处理组归属可能错误",
                "无真值，不可参与 truth_track 计分",
                "无文本证据，不支持话语层/行为层任务",
                "批复年份不可核实的试验区已排除，处理组因此偏小",
                "分批次处理组规模悬殊，单批次任务的统计功效可能不足",
            ],
        }

    @classmethod
    def profile_column_names(cls) -> set[str]:
        return {
            *_DESCRIPTIONS,
            "entity_id",
            "meta",
        }

    def dataset_profile(self, sample_filter: str = "") -> DatasetProfile:
        panel = self._load_table("firm_year_panel")
        events = self._load_table("policy_events")
        columns: list[ColumnProfile] = []
        outcomes = {
            "roa",
            "roe",
            "leverage",
            "asset_growth",
            "net_assets_ps",
            "revenue_ps",
        }
        for name in panel.columns:
            base = generic_column_profile(
                name=str(name),
                series=panel[name],
                unit=_UNITS.get(str(name)),
                description=_DESCRIPTIONS.get(str(name), str(name)),
            )
            if name in {"industry", "industry_name", "is_financial"}:
                base = ColumnProfile(
                    name=str(name),
                    role=ColumnRole.SECTOR,
                    measurement=(
                        Measurement.BINARY
                        if name == "is_financial"
                        else Measurement.CATEGORICAL
                    ),
                    variation=Variation.NONE,
                    unit=_UNITS.get(str(name)),
                    description=_DESCRIPTIONS.get(str(name), str(name)),
                )
            elif name in outcomes:
                base = ColumnProfile(
                    name=str(name),
                    role=ColumnRole.OUTCOME,
                    measurement=(
                        Measurement.RATIO
                        if name not in {"net_assets_ps", "revenue_ps"}
                        else Measurement.INTENSITY
                    ),
                    variation=Variation.CONTINUOUS,
                    unit=_UNITS.get(str(name)),
                    description=_DESCRIPTIONS.get(str(name), str(name)),
                )
            elif name == "intangible_ratio":
                base = ColumnProfile(
                    name=str(name),
                    role=ColumnRole.EXCLUDED,
                    measurement=Measurement.RATIO,
                    variation=Variation.CONTINUOUS,
                    unit=_UNITS.get(str(name)),
                    description=(
                        "无形资产比率；土地使用权占主体，不适合作创新类结果"
                    ),
                )
            elif name == PILOT_FIRST_YEAR_COLUMN:
                base = ColumnProfile(
                    name=str(name),
                    role=ColumnRole.TREATMENT,
                    measurement=Measurement.CATEGORICAL,
                    variation=Variation.STAGGERED_EVENT,
                    unit=_UNITS[PILOT_FIRST_YEAR_COLUMN],
                    description=_DESCRIPTIONS[PILOT_FIRST_YEAR_COLUMN],
                )
            columns.append(base)

        report = self.load_report
        excluded = excluded_zones(self.pilot_zones_path)
        cohort_years = sorted(events["event_year"].astype(int).unique())
        base_layers: list[tuple[str, int, str]] = []
        if report.finratio_rows_total:
            base_layers.append(
                (
                    "finratio_source_rows",
                    report.finratio_rows_total,
                    "原始财务比率记录",
                )
            )
        base_layers.append(
            (
                "connector_panel",
                len(panel),
                "保留年报、有效股票代码、年份窗口、公司匹配与有效注册地",
            )
        )
        return build_dataset_profile(
            dataset_id=f"{self.name}@{self.version}",
            frame=panel,
            columns=columns,
            known_defects=[
                KnownDefect(
                    description="注册地采用当前口径，迁址企业的历史城市归属可能错配。",
                    impact_direction="assignment_misclassification_unknown",
                ),
                KnownDefect(
                    description="无形资产比率中土地使用权占主体，不适合作创新类结果变量。",
                    impact_direction="construct_mismatch",
                ),
                KnownDefect(
                    description="盈利、杠杆和增长类财务结果可能在处理之后形成，不得作为同期控制。",
                    impact_direction="post_treatment_bias",
                ),
                KnownDefect(
                    description=(
                        f"公司信息源有 {report.cinfo_rows_dropped} 行未通过列宽与标识格式校验。"
                    ),
                    impact_direction="sample_selection_unknown",
                ),
                KnownDefect(
                    description=(
                        f"试验区名单中只有 {events['entity_id'].nunique()} 个城市有可核实批复年份；"
                        f"另 {len(excluded)} 个城市（{'、'.join(excluded)}）因年份不可核实被排除。"
                        "可用队列很少，交错 DiD 的统计功效很低。"
                    ),
                    impact_direction="few_cohorts_low_power",
                ),
                KnownDefect(
                    description=(
                        "可核实批复年份只跨 "
                        f"{' / '.join(str(year) for year in cohort_years)} 三年，处理后期数很短。"
                    ),
                    impact_direction="short_post_window",
                ),
                KnownDefect(
                    description=(
                        "名单来源是科技部公开批复，不是全国所有试验区的完备名单。"
                    ),
                    impact_direction="incomplete_policy_frame",
                ),
            ],
            base_layers=base_layers,
            sample_filter=sample_filter,
        )


__all__ = [
    "DATA_DIR_ENV",
    "PILOT_FIRST_YEAR_COLUMN",
    "ResSetConnector",
    "TABLE_NAMES",
    "resolve_data_dir",
]

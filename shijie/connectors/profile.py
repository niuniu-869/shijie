from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any

import pandas as pd


class ColumnRole(str, Enum):
    ENTITY = "entity"
    TIME = "time"
    GEO = "geo"
    SECTOR = "sector"
    OUTCOME = "outcome"
    TREATMENT = "treatment"
    CONTROL_CANDIDATE = "control_candidate"
    EXCLUDED = "excluded"


class Measurement(str, Enum):
    BINARY = "binary"
    COUNT = "count"
    RATIO = "ratio"
    INTENSITY = "intensity"
    TEXT_LENGTH = "text_length"
    CATEGORICAL = "categorical"


class Variation(str, Enum):
    CONTINUOUS = "continuous"
    DISCRETE = "discrete"
    STAGGERED_EVENT = "staggered_event"
    NONE = "none"


@dataclass(frozen=True, slots=True)
class ColumnProfile:
    name: str
    role: ColumnRole
    measurement: Measurement
    variation: Variation
    unit: str | None
    description: str


@dataclass(frozen=True, slots=True)
class KnownDefect:
    description: str
    impact_direction: str


@dataclass(frozen=True, slots=True)
class LayerCount:
    name: str
    rows: int
    dropped_from_previous: int | None
    rule: str


@dataclass(frozen=True, slots=True)
class Saturation:
    column: str
    start_period: int
    end_period: int
    criterion: str
    minimum_dominant_share: float
    maximum_dominant_share: float


@dataclass(frozen=True, slots=True)
class DatasetProfile:
    dataset_id: str
    rows: int
    entities: int
    periods: int
    period_range: tuple[int, int] | None
    columns: tuple[ColumnProfile, ...]
    known_defects: tuple[KnownDefect, ...]
    layer_counts: tuple[LayerCount, ...]
    saturation: tuple[Saturation, ...]

    def as_dict(self) -> dict[str, Any]:
        return _enum_values(asdict(self))

    def sha256(self) -> str:
        payload = json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return f"sha256:{hashlib.sha256(payload).hexdigest()}"


def build_dataset_profile(
    *,
    dataset_id: str,
    frame: pd.DataFrame,
    columns: list[ColumnProfile],
    known_defects: list[KnownDefect] | None = None,
    base_layers: list[tuple[str, int, str]] | None = None,
    sample_filter: str = "",
    entity_column: str | None = None,
    time_column: str | None = None,
) -> DatasetProfile:
    """从连接器当前可见面板现算规模、筛选层级与饱和区间。"""

    visible = frame.copy(deep=False)
    layers = _layer_counts(base_layers or [], visible_rows=len(visible))
    if sample_filter.strip():
        previous = len(visible)
        visible = visible.query(sample_filter, engine="python")
        layers.append(
            LayerCount(
                name="sample_filter",
                rows=len(visible),
                dropped_from_previous=previous - len(visible),
                rule=sample_filter,
            )
        )

    entity = entity_column or _first_role(columns, ColumnRole.ENTITY)
    time = time_column or _first_role(columns, ColumnRole.TIME)
    entities = (
        int(visible[entity].nunique(dropna=True))
        if entity and entity in visible
        else 0
    )
    periods = (
        int(visible[time].nunique(dropna=True))
        if time and time in visible
        else 0
    )
    period_range = None
    if time and time in visible and not visible.empty:
        numeric_time = pd.to_numeric(visible[time], errors="coerce").dropna()
        if not numeric_time.empty:
            period_range = (int(numeric_time.min()), int(numeric_time.max()))

    return DatasetProfile(
        dataset_id=dataset_id,
        rows=len(visible),
        entities=entities,
        periods=periods,
        period_range=period_range,
        columns=tuple(columns),
        known_defects=tuple(known_defects or []),
        layer_counts=tuple(layers),
        saturation=tuple(_detect_saturation(visible, columns, time)),
    )


def generic_column_profile(
    *,
    name: str,
    series: pd.Series,
    unit: str | None,
    description: str,
) -> ColumnProfile:
    role = _infer_role(name)
    measurement = (
        Measurement.CATEGORICAL
        if role in {ColumnRole.ENTITY, ColumnRole.TIME, ColumnRole.GEO, ColumnRole.SECTOR}
        else _infer_measurement(name, series)
    )
    variation = _infer_variation(name, series, role)
    return ColumnProfile(
        name=name,
        role=role,
        measurement=measurement,
        variation=variation,
        unit=unit,
        description=description,
    )


def registered_profile_column_names() -> set[str]:
    """返回内置连接器会公开到 profile 的具体列名，供静态检查器使用。"""

    from shijie.connectors.finratio.connector import FinRatioConnector
    from shijie.connectors.linked.connector import LinkedDiscourseConnector
    from shijie.connectors.mock.connector import MockConnector
    from shijie.connectors.resset.connector import ResSetConnector

    names: set[str] = set()
    for connector in (
        MockConnector,
        ResSetConnector,
        LinkedDiscourseConnector,
        FinRatioConnector,
    ):
        names.update(connector.profile_column_names())
    return names


def _layer_counts(
    base_layers: list[tuple[str, int, str]],
    *,
    visible_rows: int,
) -> list[LayerCount]:
    layers: list[LayerCount] = []
    previous: int | None = None
    for name, rows, rule in base_layers:
        current = int(rows)
        if layers and current == previous and name == layers[-1].name:
            continue
        layers.append(
            LayerCount(
                name=name,
                rows=current,
                dropped_from_previous=(previous - current) if previous is not None else None,
                rule=rule,
            )
        )
        previous = current
    if previous != visible_rows:
        layers.append(
            LayerCount(
                name="connector_visible_panel",
                rows=visible_rows,
                dropped_from_previous=(previous - visible_rows) if previous is not None else None,
                rule="连接器当前向任务暴露的面板",
            )
        )
    if not layers:
        layers.append(
            LayerCount(
                name="connector_visible_panel",
                rows=visible_rows,
                dropped_from_previous=None,
                rule="连接器当前向任务暴露的面板",
            )
        )
    return layers


def _detect_saturation(
    frame: pd.DataFrame,
    columns: list[ColumnProfile],
    time_column: str | None,
    *,
    threshold: float = 0.90,
) -> list[Saturation]:
    if not time_column or time_column not in frame or frame.empty:
        return []
    results: list[Saturation] = []
    for column in columns:
        if (
            column.role not in {ColumnRole.OUTCOME, ColumnRole.TREATMENT}
            or column.measurement is not Measurement.BINARY
            or column.name not in frame
        ):
            continue
        annual: list[tuple[int, float]] = []
        for period, group in frame[[time_column, column.name]].dropna().groupby(time_column):
            shares = group[column.name].value_counts(normalize=True)
            if not shares.empty:
                annual.append((int(period), float(shares.iloc[0])))
        annual.sort()
        if len(annual) < 2:
            continue
        start_index: int | None = None
        for index in range(len(annual) - 1):
            if all(share >= threshold for _, share in annual[index:]):
                start_index = index
                break
        if start_index is None:
            continue
        tail = annual[start_index:]
        results.append(
            Saturation(
                column=column.name,
                start_period=tail[0][0],
                end_period=tail[-1][0],
                criterion=f"年度最高频值占比 >= {threshold:.2f}",
                minimum_dominant_share=round(min(value for _, value in tail), 4),
                maximum_dominant_share=round(max(value for _, value in tail), 4),
            )
        )
    return results


def _infer_role(name: str) -> ColumnRole:
    lowered = name.casefold()
    if lowered in {"firm_id", "entity_id", "company_id", "id"}:
        return ColumnRole.ENTITY
    if lowered in {"year", "period", "date", "event_year", "start_year", "end_year"}:
        return ColumnRole.TIME
    if lowered in {"city", "city_id", "province", "region", "geo_id"}:
        return ColumnRole.GEO
    if lowered in {"industry", "industry_name", "sector"}:
        return ColumnRole.SECTOR
    if lowered in {"treated_post", "treatment", "exposure"} or lowered.startswith("gov_"):
        return ColumnRole.TREATMENT
    if lowered.startswith(("x_", "rel_")) or lowered.endswith(("_chars", "_truncated")):
        return ColumnRole.EXCLUDED
    if lowered.startswith(("kw_score_", "adopt_score_", "nc_")):
        return ColumnRole.OUTCOME
    return ColumnRole.CONTROL_CANDIDATE


def _infer_measurement(name: str, series: pd.Series) -> Measurement:
    lowered = name.casefold()
    if lowered.endswith(("_chars", "_length")):
        return Measurement.TEXT_LENGTH
    if lowered.endswith(("_per_10k", "_intensity")):
        return Measurement.INTENSITY
    if lowered.endswith(("_count", "_cnt", "_rows", "_firms")):
        return Measurement.COUNT
    unique = series.dropna().nunique()
    if unique <= 2:
        return Measurement.BINARY
    if any(token in lowered for token in ("ratio", "rate", "share", "roa", "roe", "leverage")):
        return Measurement.RATIO
    if pd.api.types.is_numeric_dtype(series):
        return Measurement.RATIO
    return Measurement.CATEGORICAL


def _infer_variation(
    name: str,
    series: pd.Series,
    role: ColumnRole,
) -> Variation:
    if role in {ColumnRole.ENTITY, ColumnRole.TIME, ColumnRole.GEO, ColumnRole.SECTOR}:
        return Variation.NONE
    if name.casefold() in {"treated_post", "event_year"}:
        return Variation.STAGGERED_EVENT
    unique = series.dropna().nunique()
    if unique <= 1:
        return Variation.NONE
    if pd.api.types.is_numeric_dtype(series) and unique > 20:
        return Variation.CONTINUOUS
    return Variation.DISCRETE


def _first_role(columns: list[ColumnProfile], role: ColumnRole) -> str | None:
    return next((column.name for column in columns if column.role is role), None)


def _enum_values(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(key): _enum_values(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_enum_values(item) for item in value]
    return value


__all__ = [
    "ColumnProfile",
    "ColumnRole",
    "DatasetProfile",
    "KnownDefect",
    "LayerCount",
    "Measurement",
    "Saturation",
    "Variation",
    "build_dataset_profile",
    "generic_column_profile",
    "registered_profile_column_names",
]

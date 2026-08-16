"""国家新一代人工智能创新发展试验区名单 → 政策事件表。

名单来源为 `shijie/demo/static/data/pilot_zones.json`（科技部公开批复，
经核实的真实公开事实）。本模块只做两件事：把名单里可核实批复年份的城市
转成事件表，以及把 RESSET 注册地城市名归一化到同一套城市键。

未标注批复年份的城市不进入事件表——处理时点不可核实的城市不能进 DiD。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd


# 直辖市在 RESSET 中按「市辖区 / 市辖县」登记，需要并回直辖市本身。
_MUNICIPALITY_SUFFIXES = ("市辖区", "市辖县", "市区")
_MUNICIPALITIES = ("北京", "上海", "天津", "重庆")

# 德清是全国唯一的县域试验区，RESSET 的城市名记作「湖州市」，
# 只能靠区县名识别，不能按城市名匹配。
_COUNTY_ZONES = {"德清县": "德清"}


def normalize_city(city_name: str | None, region_name: str | None = None) -> str:
    """把 RESSET 的注册地城市名归一化为试验区名单使用的城市键。"""
    region = (region_name or "").strip()
    if region in _COUNTY_ZONES:
        return _COUNTY_ZONES[region]

    city = (city_name or "").strip()
    if not city:
        return ""
    for municipality in _MUNICIPALITIES:
        if city.startswith(municipality):
            return municipality
    for suffix in _MUNICIPALITY_SUFFIXES:
        if city.endswith(suffix):
            return city[: -len(suffix)]
    if city.endswith("市"):
        return city[:-1]
    return city


def batch_of(approved_year: int) -> str:
    """批复年份 → 政策批次标签，与合成环境的批次命名保持一致。"""
    return f"batch_{approved_year}"


def load_zone_records(pilot_zones_path: str | Path) -> list[dict[str, Any]]:
    """读取试验区名单原文，返回全部条目（含无批复年份的）。"""
    payload = json.loads(Path(pilot_zones_path).read_text(encoding="utf-8"))
    zones = payload.get("zones", [])
    if not zones:
        raise ValueError(f"试验区名单为空: {pilot_zones_path}")
    return list(zones)


def build_policy_events(
    pilot_zones_path: str | Path,
    *,
    event_type: str = "pilot_zone_ai",
) -> pd.DataFrame:
    """构造政策事件表，列与合成连接器的 `fetch_events` 输出一致。

    只保留 `approved_year` 可核实的城市；被排除的城市记在 `meta` 里以外的
    渠道（见 `excluded_zones`），调用方须在披露中说明。
    """
    records = []
    for zone in load_zone_records(pilot_zones_path):
        approved_year = zone.get("approved_year")
        if approved_year is None:
            continue
        records.append(
            {
                "entity_id": str(zone["name"]),
                "event_type": event_type,
                "event_year": int(approved_year),
                "batch": batch_of(int(approved_year)),
                "meta": {
                    "source": "pilot_zones.json",
                    "authority": "中华人民共和国科学技术部",
                    "confidence": zone.get("confidence", "unknown"),
                    "province": zone.get("province"),
                },
            }
        )
    if not records:
        raise ValueError("试验区名单中没有可核实批复年份的城市")
    return pd.DataFrame.from_records(records).reset_index(drop=True)


def excluded_zones(pilot_zones_path: str | Path) -> list[str]:
    """返回因批复年份不可核实而被排除的城市名，供披露表引用。"""
    return [
        str(zone["name"])
        for zone in load_zone_records(pilot_zones_path)
        if zone.get("approved_year") is None
    ]


__all__ = [
    "batch_of",
    "build_policy_events",
    "excluded_zones",
    "load_zone_records",
    "normalize_city",
]

"""政府工作报告与企业面板之间的城市键对齐。"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal, TypedDict


SourceLevel = Literal["city", "province_as_municipality"]


class AlignmentMatch(TypedDict):
    gov_name: str
    source_level: SourceLevel


@dataclass(frozen=True, slots=True)
class Alignment:
    """城市对齐结果。

    ``matched`` 同时保留输入面板名和归一化后的裸城市别名，方便文档读取与
    面板查询共用同一张查找表。``unmatched_panel`` 记录四类已知差异，其中
    前两类已经通过专门规则解决，后两类是原文库真实缺失。
    """

    matched: dict[str, AlignmentMatch]
    unmatched_panel: dict[str, list[str]]
    unmatched_gov: list[str]
    dirty_panel_keys: list[str]


# 只列行政区名称中真实出现、且本连接器需要剥离的民族名。删除时只匹配这些
# 明确常量，不使用“族”字前后的宽泛正则。
ETHNIC_GROUP_NAMES = (
    "哈萨克族",
    "维吾尔族",
    "蒙古族",
    "朝鲜族",
    "土家族",
    "布依族",
    "达斡尔族",
    "鄂温克族",
    "东乡族",
    "撒拉族",
    "保安族",
    "藏族",
    "彝族",
    "白族",
    "回族",
    "壮族",
    "苗族",
    "羌族",
    "黎族",
    "傣族",
    "哈尼族",
    "锡伯族",
    "裕固族",
    "纳西族",
    "拉祜族",
    "佤族",
    "景颇族",
    "傈僳族",
    "怒族",
    "独龙族",
    "普米族",
    "阿昌族",
    "德昂族",
    "基诺族",
    "布朗族",
    "水族",
    "仡佬族",
    "毛南族",
    "京族",
    "瑶族",
    "侗族",
    "仫佬族",
    "畲族",
    "满族",
    "土族",
    "门巴族",
    "珞巴族",
)

# 伊犁、巴音郭楞的面板名称省略了“族”字。这两个别名只在自治州/自治县
# 后缀之前、且位于名称末尾时删除，避免误伤普通地名。
ETHNIC_SUFFIX_ALIASES = ("哈萨克", "蒙古")

ADMIN_SUFFIXES = (
    "市辖区",
    "市辖县",
    "自治州",
    "自治县",
    "地区",
    "林区",
    "新区",
    "盟",
    "市",
    "县",
    "区",
)

MUNICIPALITIES = frozenset({"北京", "上海", "天津", "重庆"})
PROVINCE_ADMINISTERED_MISSING = frozenset(
    {"仙桃", "天门", "潜江", "济源", "德清", "澄迈县"}
)
CORPS_CITY_MISSING = frozenset({"双河", "可克达拉", "图木舒克", "铁门关"})


def _strip_admin_suffix(name: str) -> tuple[str, str | None]:
    for suffix in ADMIN_SUFFIXES:
        if name.endswith(suffix) and len(name) > len(suffix):
            return name[: -len(suffix)], suffix
    return name, None


def _normalize_without_ethnic_names(name: str) -> str:
    value, _ = _strip_admin_suffix(name.strip())
    return value


def normalize_city(name: str) -> str:
    """转成企业面板使用的裸城市名，并精确剥离民族名成分。"""
    if not isinstance(name, str):
        raise TypeError("name 必须是字符串")
    value = name.strip()
    if not value:
        return ""

    value, removed_suffix = _strip_admin_suffix(value)
    for ethnic_name in ETHNIC_GROUP_NAMES:
        value = value.replace(ethnic_name, "")
    if removed_suffix in {"自治州", "自治县"}:
        for alias in ETHNIC_SUFFIX_ALIASES:
            if value.endswith(alias) and len(value) > len(alias):
                value = value[: -len(alias)]
                break

    # 对“民族名 + 自治州”先删民族名时可能留下自治后缀；精确再剥一次。
    value, _ = _strip_admin_suffix(value)
    return value


def _unique_index(names: set[str], *, label: str) -> dict[str, str]:
    grouped: dict[str, list[str]] = {}
    for raw_name in sorted(names):
        key = normalize_city(raw_name)
        if key:
            grouped.setdefault(key, []).append(raw_name)
    collisions = {key: values for key, values in grouped.items() if len(values) > 1}
    if collisions:
        details = "; ".join(
            f"{key}={','.join(values)}" for key, values in collisions.items()
        )
        raise ValueError(f"{label} 归一化后存在一对多冲突: {details}")
    return {key: values[0] for key, values in grouped.items()}


def _put_match(
    matched: dict[str, AlignmentMatch],
    key: str,
    match: AlignmentMatch,
) -> None:
    existing = matched.get(key)
    if existing is not None and existing != match:
        raise ValueError(f"城市别名 {key!r} 对应多个公文地区")
    matched[key] = match


def _name_set(values: Iterable[str], *, label: str) -> set[str]:
    names: set[str] = set()
    for value in values:
        if not isinstance(value, str):
            raise TypeError(f"{label} 只能包含字符串")
        cleaned = value.strip()
        if cleaned:
            names.add(cleaned)
    return names


def build_alignment(
    panel_cities: Iterable[str],
    gov_cities: Iterable[str],
    province_cities: Iterable[str],
) -> Alignment:
    """构建面板城市到公文原始地区名的确定性对齐表。"""
    if isinstance(panel_cities, (str, bytes)):
        raise TypeError("panel_cities 必须是城市名集合")
    if isinstance(gov_cities, (str, bytes)):
        raise TypeError("gov_cities 必须是城市名集合")
    if isinstance(province_cities, (str, bytes)):
        raise TypeError("province_cities 必须是省级地区名集合")

    panel_names = _name_set(panel_cities, label="panel_cities")
    gov_names = _name_set(gov_cities, label="gov_cities")
    province_names = _name_set(province_cities, label="province_cities")

    gov_index = _unique_index(gov_names, label="市级公文")
    province_index = _unique_index(province_names, label="省级公文")
    naive_gov_keys = {_normalize_without_ethnic_names(name) for name in gov_names}

    matched: dict[str, AlignmentMatch] = {}
    used_gov_names: set[str] = set()
    municipality_matches: list[str] = []
    ethnic_matches: list[str] = []
    province_missing: list[str] = []
    corps_missing: list[str] = []
    dirty_panel_keys: list[str] = []

    for panel_name in sorted(panel_names):
        normalized = normalize_city(panel_name)
        if normalized in MUNICIPALITIES and normalized in province_index:
            match: AlignmentMatch = {
                "gov_name": province_index[normalized],
                "source_level": "province_as_municipality",
            }
            municipality_matches.append(panel_name)
        elif normalized in gov_index:
            match = {
                "gov_name": gov_index[normalized],
                "source_level": "city",
            }
            if _normalize_without_ethnic_names(panel_name) not in naive_gov_keys:
                ethnic_matches.append(panel_name)
        else:
            if panel_name in PROVINCE_ADMINISTERED_MISSING:
                province_missing.append(panel_name)
            elif panel_name in CORPS_CITY_MISSING:
                corps_missing.append(panel_name)
            else:
                dirty_panel_keys.append(panel_name)
            continue

        _put_match(matched, panel_name, match)
        _put_match(matched, normalized, match)
        used_gov_names.add(match["gov_name"])

    return Alignment(
        matched=matched,
        unmatched_panel={
            "municipalities_resolved": municipality_matches,
            "ethnic_autonomous_regions_resolved": ethnic_matches,
            "province_administered_missing": province_missing,
            "corps_cities_missing": corps_missing,
        },
        unmatched_gov=sorted(gov_names - used_gov_names),
        dirty_panel_keys=sorted(dirty_panel_keys),
    )


__all__ = [
    "ADMIN_SUFFIXES",
    "Alignment",
    "AlignmentMatch",
    "CORPS_CITY_MISSING",
    "ETHNIC_GROUP_NAMES",
    "ETHNIC_SUFFIX_ALIASES",
    "MUNICIPALITIES",
    "PROVINCE_ADMINISTERED_MISSING",
    "SourceLevel",
    "build_alignment",
    "normalize_city",
]

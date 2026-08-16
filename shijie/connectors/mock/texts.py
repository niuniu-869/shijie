from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any


CONCEPT_LABELS = {
    "ai": "人工智能",
    "digital_economy": "数字经济",
    "zhuanjingtexin": "专精特新",
    "green_transition": "绿色转型",
    "carbon_neutral": "碳中和",
    "new_quality_productivity": "新质生产力",
}
CONCEPTS = tuple(CONCEPT_LABELS)


_ANNUAL_TEMPLATES = {
    ("low", "low"): (
        "公司本年度未将{concept}列为重点议题，相关投入仍处于观察阶段。",
        "报告期内，{concept}尚未进入公司的主要经营安排。",
    ),
    ("medium", "low"): (
        "公司持续关注{concept}的发展，现阶段以调研和小范围论证为主。",
        "管理层在报告中讨论了{concept}，但尚未形成明确的实施计划。",
    ),
    ("high", "low"): (
        "公司多次强调{concept}的重要性，相关方案仍处于前期验证阶段。",
        "围绕{concept}，公司已形成较充分的讨论，实际投入尚待推进。",
    ),
    ("low", "medium"): (
        "公司在部分环节试用{concept}相关方案，报告中的专门表述较少。",
        "{concept}已进入局部流程测试，尚未成为年度叙述重点。",
    ),
    ("medium", "medium"): (
        "公司积极探索{concept}技术在生产与管理环节的应用，并开展试点。",
        "围绕{concept}，公司同步推进制度准备和小规模应用验证。",
    ),
    ("high", "medium"): (
        "公司将{concept}列为重点方向，已在若干经营环节开展试点应用。",
        "报告期内，公司持续部署{concept}项目，实施范围仍在逐步扩大。",
    ),
    ("low", "high"): (
        "公司已将{concept}嵌入核心流程，相关成果主要体现在实际运营中。",
        "{concept}项目已形成稳定投入和可核验产出，报告表述相对克制。",
    ),
    ("medium", "high"): (
        "公司持续推进{concept}项目，已形成专门投入、人员配置和阶段成果。",
        "{concept}已由试点转入常态化应用，并产生可核验的经营证据。",
    ),
    ("high", "high"): (
        "公司把{concept}纳入核心战略，相关投入、组织安排与实施成果均已落地。",
        "围绕{concept}，公司形成了从战略表述到项目执行的完整部署。",
    ),
}

_GOV_TEMPLATES = (
    "本市将稳步推进{concept}相关试点，结合本地产业基础完善配套措施。",
    "政府工作报告提出加强{concept}项目建设，并按年度目标组织实施。",
    "本市围绕{concept}优化要素配置，推动重点项目分批落地。",
    "报告期内，本市持续跟踪{concept}进展，完善项目评估与执行机制。",
)


def _stable_bytes(*parts: object) -> bytes:
    payload = "|".join(str(part) for part in parts).encode("utf-8")
    return hashlib.sha256(payload).digest()


def _level(value: Any, bounds: tuple[float, float]) -> str:
    if value is None:
        return "low"
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return "low"
    if numeric != numeric:
        return "low"
    if numeric < bounds[0]:
        return "low"
    if numeric < bounds[1]:
        return "medium"
    return "high"


def annual_report_excerpts(
    row: Mapping[str, Any],
    thresholds: Mapping[str, tuple[float, float]],
) -> list[str]:
    """按企业年度的两层得分档位生成 2--4 条确定性文本。"""
    firm_id = str(row["firm_id"])
    year = int(row["year"])
    digest = _stable_bytes("annual_report", firm_id, year)
    count = 2 + digest[0] % 3
    start = digest[1] % len(CONCEPTS)
    concepts = [CONCEPTS[(start + offset) % len(CONCEPTS)] for offset in range(count)]

    excerpts: list[str] = []
    for offset, concept in enumerate(concepts):
        kw_column = f"kw_score_{concept}"
        adopt_column = f"adopt_score_{concept}"
        kw_level = _level(row.get(kw_column), thresholds[kw_column])
        adopt_level = _level(row.get(adopt_column), thresholds[adopt_column])
        choices = _ANNUAL_TEMPLATES[(kw_level, adopt_level)]
        template = choices[digest[2 + offset] % len(choices)]
        excerpts.append(template.format(concept=CONCEPT_LABELS[concept]))
    return excerpts


def gov_report_excerpts(city_id: str, year: int) -> list[str]:
    """生成城市年度政府报告片段，供 gov_report 文档接口读取。"""
    digest = _stable_bytes("gov_report", city_id, year)
    count = 2 + digest[0] % 3
    start = digest[1] % len(CONCEPTS)
    excerpts: list[str] = []
    for offset in range(count):
        concept = CONCEPTS[(start + offset) % len(CONCEPTS)]
        template = _GOV_TEMPLATES[digest[2 + offset] % len(_GOV_TEMPLATES)]
        excerpts.append(template.format(concept=CONCEPT_LABELS[concept]))
    return excerpts


__all__ = [
    "CONCEPT_LABELS",
    "CONCEPTS",
    "annual_report_excerpts",
    "gov_report_excerpts",
]

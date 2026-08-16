#!/usr/bin/env python3
"""Run a quota-balanced autonomous discovery batch until a deadline or target.

The queue is literature-led but still leaves X/Y selection and the IdeaCard to
dsh.  Every task fixes only a relation, a broad agenda, a sample domain, and a
hypothesis family.  The relation-aware connector enforces legal X/Y roles and
the required assignment-level cluster.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from collections import Counter, deque
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from shijie.discovery.registry import RealFindingsRegistry  # noqa: E402
from shijie.metrics.multiplicity import benjamini_hochberg  # noqa: E402


RELATION_TASK_QUOTAS = {
    "government_to_firm": 8,
    "firm_internal": 17,
    "government_internal": 6,
    "firm_to_government": 14,
}
# 真实数据由使用者自备并只读挂载，不随本仓库分发（见 README「数据不开源」）。
REAL_DATA = os.environ.get("SHIJIE_REAL_DATA_DIR", "")
DATA_ENV_DEFAULTS = {
    "SHIJIE_FIRM_PANEL_PARQUET": f"{REAL_DATA}/cache/firm_year_panel_1a1c85385a393935.parquet",
    "SHIJIE_MDA_DB": f"{REAL_DATA}/mda/mda_fulltext_annual_2010_2025.sqlite3",
    "SHIJIE_GOV_REPORT_DIR": f"{REAL_DATA}/gov_report",
    "SHIJIE_CACHE_DIR": f"{REAL_DATA}/cache",
}
RUNNER = PROJECT_ROOT / "engine" / "scripts" / "run_dsh_research.py"
REGISTRY = PROJECT_ROOT / "runs" / "findings" / "real_findings.jsonl"
RUN_ID_RE = re.compile(r"^run_id\s+(run_\S+)$", re.MULTILINE)


@dataclass(frozen=True, slots=True)
class AgendaTask:
    task_key: str
    relation: str
    government_level: str
    sample_domain: str
    hypothesis_family: str
    agenda: str
    seed: int
    topic_cell: dict[str, Any] | None = None

    def params(self) -> dict[str, Any]:
        params = {
            "sample_domain": self.sample_domain,
            "research_relation": self.relation,
            "government_level": self.government_level,
            "agenda": self.agenda,
            "hypothesis_family": self.hypothesis_family,
            "window": {"pre_years": 3, "post_years": 1},
        }
        if self.topic_cell is not None:
            params["topic_cell"] = self.topic_cell
        return params


@dataclass(slots=True)
class RunningTask:
    task: AgendaTask
    process: subprocess.Popen[str]
    log_handle: Any
    log_path: Path
    started_monotonic: float


def _build_literature_topic_cells() -> dict[str, dict[str, Any]]:
    """Freeze machine-checkable cells selected from literature and data fit."""

    cells: dict[str, dict[str, Any]] = {}

    def add(
        task_key: str,
        treatment_topic: str,
        outcome_topic: str,
        treatment: str,
        outcomes: str | tuple[str, ...],
        direction: str = "positive",
    ) -> None:
        allowed_outcomes = [outcomes] if isinstance(outcomes, str) else list(outcomes)
        cells[task_key] = {
            "cell_id": f"lit_{task_key}",
            "treatment_topic": treatment_topic,
            "outcome_topic": outcome_topic,
            "allowed_treatments": [treatment],
            "allowed_outcomes": allowed_outcomes,
            "expected_direction": direction,
        }

    # Government attention -> later firm outcomes/disclosure.  Continuous
    # government intensity avoids the nearly saturated binary mention fields.
    for key, concept, outcome, direction in (
        ("night_003_government_to_firm", "digital_technology", "asset_growth", "positive"),
        ("night_007_government_to_firm", "green_transition", "roa", "negative"),
        ("night_009_government_to_firm", "rnd_innovation", "asset_growth", "positive"),
    ):
        add(
            key,
            f"government_{concept}_attention",
            f"firm_{outcome}",
            f"gov_{concept}_per_10k",
            outcome,
            direction,
        )
    for key, concept in (
        ("night_012_government_to_firm", "digital_technology"),
        ("night_013_government_to_firm", "green_transition"),
        ("night_014_government_to_firm", "rnd_innovation"),
    ):
        add(
            key,
            f"government_{concept}_attention",
            f"firm_{concept}_disclosure",
            f"gov_{concept}_per_10k",
            (f"mda_{concept}_says", f"mda_{concept}_per_10k"),
        )
    for key, treatment, outcome in (
        ("night_015_government_to_firm", "digital_technology", "green_transition"),
        ("night_017_government_to_firm", "green_transition", "digital_technology"),
    ):
        add(
            key,
            f"government_{treatment}_attention",
            f"firm_{outcome}_disclosure",
            f"gov_{treatment}_per_10k",
            (f"mda_{outcome}_says", f"mda_{outcome}_per_10k"),
        )

    # Within-firm dynamics: financial persistence, discourse-performance links,
    # finance-to-strategy responses, and digital/green complementarity.
    for key, treatment, outcome, direction in (
        ("night_045_firm_internal", "leverage", "roa", "negative"),
        ("night_046_firm_internal", "leverage", "asset_growth", "negative"),
        ("night_048_firm_internal", "revenue_ps", "roa", "positive"),
        ("night_056_firm_internal", "roa", "leverage", "negative"),
        ("night_057_firm_internal", "roe", "net_assets_ps", "positive"),
    ):
        add(
            key,
            f"lagged_firm_{treatment}",
            f"firm_{outcome}",
            f"lag1_{treatment}",
            outcome,
            direction,
        )
    for key, concept, outcome, direction in (
        ("night_031_firm_internal", "digital_technology", "asset_growth", "positive"),
        ("night_032_firm_internal", "digital_technology", "roa", "positive"),
        ("night_034_firm_internal", "digital_technology", "leverage", "positive"),
        ("night_035_firm_internal", "green_transition", "asset_growth", "positive"),
        ("night_036_firm_internal", "green_transition", "roa", "negative"),
        ("night_037_firm_internal", "green_transition", "leverage", "positive"),
    ):
        add(
            key,
            f"lagged_firm_{concept}_disclosure",
            f"firm_{outcome}",
            f"lag1_mda_{concept}_says",
            outcome,
            direction,
        )
    for key, treatment, concept in (
        ("night_050_firm_internal", "asset_growth", "digital_technology"),
        ("night_051_firm_internal", "asset_growth", "green_transition"),
        ("night_053_firm_internal", "leverage", "green_transition"),
        ("night_054_firm_internal", "revenue_ps", "digital_technology"),
    ):
        add(
            key,
            f"lagged_firm_{treatment}",
            f"firm_{concept}_disclosure",
            f"lag1_{treatment}",
            (f"mda_{concept}_says", f"mda_{concept}_per_10k"),
        )
    for key, treatment, outcome in (
        ("night_025_firm_internal", "digital_technology", "green_transition"),
        ("night_028_firm_internal", "green_transition", "digital_technology"),
    ):
        add(
            key,
            f"lagged_firm_{treatment}_disclosure",
            f"firm_{outcome}_disclosure",
            f"lag1_mda_{treatment}_says",
            (f"mda_{outcome}_says", f"mda_{outcome}_per_10k"),
        )

    # Government-internal cells are capability audits: central/province and
    # province/city each cover all three topics with continuous intensity.
    for key, level, parent, child, concept in (
        ("night_062_government_internal", "central_to_province", "central", "province", "digital_technology"),
        ("night_065_government_internal", "central_to_province", "central", "province", "green_transition"),
        ("night_068_government_internal", "central_to_province", "central", "province", "rnd_innovation"),
        ("night_077_government_internal", "province_to_city", "province", "city", "digital_technology"),
        ("night_080_government_internal", "province_to_city", "province", "city", "green_transition"),
        ("night_083_government_internal", "province_to_city", "province", "city", "rnd_innovation"),
    ):
        add(
            key,
            f"{level}_{concept}_parent_attention",
            f"{level}_{concept}_child_attention",
            f"lag1_{parent}_{concept}_per_10k",
            f"{child}_{concept}_per_10k",
        )

    # Firm -> government is explicitly local listed-firm conditions preceding
    # later government attention, not lobbying or causal corporate influence.
    for key, treatment, concept, direction in (
        ("night_098_firm_to_government", "asset_growth", "digital_technology", "positive"),
        ("night_099_firm_to_government", "asset_growth", "green_transition", "positive"),
        ("night_100_firm_to_government", "asset_growth", "rnd_innovation", "positive"),
        ("night_101_firm_to_government", "roa", "digital_technology", "positive"),
        ("night_102_firm_to_government", "roa", "rnd_innovation", "positive"),
        ("night_103_firm_to_government", "roa", "green_transition", "negative"),
    ):
        add(
            key,
            f"lagged_city_listed_firm_{treatment}",
            f"local_government_{concept}_attention",
            f"lag1_city_mean_{treatment}",
            f"gov_{concept}_per_10k",
            direction,
        )
    for key, concept in (
        ("night_107_firm_to_government", "digital_technology"),
        ("night_108_firm_to_government", "green_transition"),
        ("night_109_firm_to_government", "rnd_innovation"),
    ):
        add(
            key,
            "lagged_city_listed_firm_scale",
            f"local_government_{concept}_attention",
            "lag1_city_listed_firms",
            f"gov_{concept}_per_10k",
        )
    for key, treatment, outcome in (
        ("night_094_firm_to_government", "digital_technology", "green_transition"),
        ("night_095_firm_to_government", "digital_technology", "rnd_innovation"),
        ("night_097_firm_to_government", "green_transition", "digital_technology"),
    ):
        add(
            key,
            f"lagged_city_firm_{treatment}_disclosure_share",
            f"local_government_{outcome}_attention",
            f"lag2_city_share_{treatment}",
            f"gov_{outcome}_per_10k",
        )
    for key, concept in (
        ("night_091_firm_to_government", "digital_technology"),
        ("night_092_firm_to_government", "green_transition"),
    ):
        add(
            key,
            f"lagged_city_firm_{concept}_disclosure_share",
            f"local_government_{concept}_attention",
            f"lag2_city_share_{concept}",
            f"gov_{concept}_per_10k",
        )
    return cells


LITERATURE_TOPIC_CELLS = _build_literature_topic_cells()
CURATED_TASK_KEYS = tuple(LITERATURE_TOPIC_CELLS)


def build_agenda_tasks() -> list[AgendaTask]:
    """Build a broad preregistered pool without consulting joint X-Y results."""

    tasks: list[AgendaTask] = []
    seed = 2001
    firm_domains = ("non_financial", "all", "manufacturing", "tech_services")

    def add(
        relation: str,
        family: str,
        agenda: str,
        *,
        level: str = "not_applicable",
        domain: str | None = None,
    ) -> None:
        nonlocal seed
        chosen_domain = domain or firm_domains[len(tasks) % len(firm_domains)]
        task_key = f"night_{len(tasks) + 1:03d}_{relation}"
        tasks.append(
            AgendaTask(
                task_key=task_key,
                relation=relation,
                government_level=level,
                sample_domain=chosen_domain,
                hypothesis_family=family,
                agenda=agenda,
                seed=seed,
            )
        )
        seed += 1

    government_to_firm = [
        ("g2f_digital_finance", "地方数字技术话语强度与企业下一期每股净资产的正向系统相关"),
        ("g2f_digital_finance", "地方数字技术话语强度与企业每股营业收入的正向系统相关"),
        ("g2f_digital_finance", "地方数字技术话语强度与企业资产增长的正向系统相关"),
        ("g2f_digital_finance", "地方数字技术话语强度与企业资产负债率的正向系统相关"),
        ("g2f_digital_finance", "地方数字技术话语强度与企业总资产净利率的正向系统相关"),
        ("g2f_green_finance", "地方绿色转型话语与企业资产增长的正向系统相关"),
        ("g2f_green_finance", "地方绿色转型话语与企业总资产净利率的负向系统相关，反映短期转型成本"),
        ("g2f_green_finance", "地方绿色转型话语与企业资产负债率的正向系统相关"),
        ("g2f_innovation_finance", "地方研发创新话语与企业资产增长的正向系统相关"),
        ("g2f_innovation_finance", "地方研发创新话语与企业每股营业收入的正向系统相关"),
        ("g2f_innovation_finance", "地方研发创新话语与企业总资产净利率的正向系统相关"),
        ("g2f_discourse_transmission", "地方数字技术话语与企业数字技术披露的正向议程传导"),
        ("g2f_discourse_transmission", "地方绿色转型话语与企业绿色披露的正向议程传导"),
        ("g2f_discourse_transmission", "地方研发创新话语与企业研发创新披露的正向议程传导"),
        ("g2f_cross_agenda", "地方数字技术话语与企业绿色转型披露的正向交叉议程相关"),
        ("g2f_cross_agenda", "地方数字技术话语与企业研发创新披露的正向交叉议程相关"),
        ("g2f_cross_agenda", "地方绿色转型话语与企业数字技术披露的正向交叉议程相关"),
        ("g2f_cross_agenda", "地方研发创新话语与企业数字技术披露的正向交叉议程相关"),
        ("g2f_measurement", "地方数字技术报告提及次数与企业数字技术披露次数的正向相关"),
        ("g2f_measurement", "地方绿色转型报告每万字强度与企业绿色披露每万字强度的正向相关"),
        ("g2f_measurement", "地方研发创新报告提及次数与企业研发创新披露次数的正向相关"),
        ("g2f_financial_resilience", "地方绿色转型话语与企业每股净资产的正向系统相关"),
        ("g2f_financial_resilience", "地方研发创新话语与企业资产负债率的负向系统相关"),
        ("g2f_financial_resilience", "地方数字技术话语与企业净资产收益率的正向系统相关"),
    ]
    for family, agenda in government_to_firm:
        add("government_to_firm", family, agenda)

    firm_internal = [
        ("f2f_strategy_complementarity", "上一年度企业数字技术披露与本期绿色转型披露的正向互补关系"),
        ("f2f_strategy_complementarity", "上一年度企业数字技术披露与本期研发创新披露的正向互补关系"),
        ("f2f_strategy_complementarity", "上一年度企业研发创新披露与本期数字技术披露的正向互补关系"),
        ("f2f_strategy_complementarity", "上一年度企业绿色转型披露与本期数字技术披露的正向互补关系"),
        ("f2f_strategy_complementarity", "上一年度企业研发创新披露与本期绿色转型披露的正向互补关系"),
        ("f2f_strategy_complementarity", "上一年度企业绿色转型披露与本期研发创新披露的正向互补关系"),
        ("f2f_digital_performance", "上一年度企业数字技术披露与本期资产增长的正向系统相关"),
        ("f2f_digital_performance", "上一年度企业数字技术披露与本期总资产净利率的正向系统相关"),
        ("f2f_digital_performance", "上一年度企业数字技术披露与本期每股营业收入的正向系统相关"),
        ("f2f_digital_performance", "上一年度企业数字技术披露与本期资产负债率的正向系统相关"),
        ("f2f_green_performance", "上一年度企业绿色转型披露与本期资产增长的正向系统相关"),
        ("f2f_green_performance", "上一年度企业绿色转型披露与本期总资产净利率的负向系统相关"),
        ("f2f_green_performance", "上一年度企业绿色转型披露与本期资产负债率的正向系统相关"),
        ("f2f_green_performance", "上一年度企业绿色转型披露与本期每股净资产的正向系统相关"),
        ("f2f_innovation_performance", "上一年度企业研发创新披露与本期资产增长的正向系统相关"),
        ("f2f_innovation_performance", "上一年度企业研发创新披露与本期总资产净利率的负向短期相关"),
        ("f2f_innovation_performance", "上一年度企业研发创新披露与本期每股营业收入的正向系统相关"),
        ("f2f_innovation_performance", "上一年度企业研发创新披露与本期每股净资产的正向系统相关"),
        ("f2f_financial_dynamics", "上一年度总资产净利率与本期资产增长的正向内部资金相关"),
        ("f2f_financial_dynamics", "上一年度净资产收益率与本期资产增长的正向内部资金相关"),
        ("f2f_financial_dynamics", "上一年度资产负债率与本期总资产净利率的负向系统相关"),
        ("f2f_financial_dynamics", "上一年度资产负债率与本期资产增长的负向融资约束相关"),
        ("f2f_financial_dynamics", "上一年度资产增长与本期资产负债率的正向融资需求相关"),
        ("f2f_financial_dynamics", "上一年度每股营业收入与本期总资产净利率的正向经营相关"),
        ("f2f_financial_dynamics", "上一年度每股净资产与本期资产增长的正向资本基础相关"),
        ("f2f_finance_to_strategy", "上一年度资产增长与本期数字技术披露的正向组织升级相关"),
        ("f2f_finance_to_strategy", "上一年度资产增长与本期绿色转型披露的正向投资相关"),
        ("f2f_finance_to_strategy", "上一年度总资产净利率与本期研发创新披露的正向资源余裕相关"),
        ("f2f_finance_to_strategy", "上一年度资产负债率与本期绿色转型披露的正向融资需求相关"),
        ("f2f_finance_to_strategy", "上一年度每股营业收入与本期数字技术披露的正向市场扩张相关"),
        ("f2f_finance_to_strategy", "上一年度每股净资产与本期研发创新披露的正向资本能力相关"),
        ("f2f_financial_resilience", "上一年度总资产净利率与本期资产负债率的负向系统相关"),
        ("f2f_financial_resilience", "上一年度净资产收益率与本期每股净资产的正向系统相关"),
        ("f2f_financial_resilience", "上一年度每股营业收入与本期资产增长的正向系统相关"),
        ("f2f_financial_resilience", "上一年度资产增长与本期每股营业收入的正向系统相关"),
        ("f2f_financial_resilience", "上一年度资产负债率与本期每股净资产的负向系统相关"),
    ]
    for family, agenda in firm_internal:
        add("firm_internal", family, agenda)

    same_topic = (
        ("digital_technology", "数字技术"),
        ("green_transition", "绿色转型"),
        ("rnd_innovation", "研发创新"),
    )
    for level, label in (
        ("central_to_province", "中央上一年度到省级当年"),
        ("province_to_city", "省级上一年度到地市当年"),
    ):
        for concept, concept_label in same_topic:
            for measure in ("提及次数", "每万字强度", "是否提及"):
                add(
                    "government_internal",
                    "g2g_vertical_same_topic",
                    f"{label}{concept_label}{measure}的正向纵向议程传导",
                    level=level,
                    domain="all",
                )
        cross_pairs = (
            ("数字技术", "绿色转型"),
            ("数字技术", "研发创新"),
            ("研发创新", "数字技术"),
            ("绿色转型", "数字技术"),
            ("研发创新", "绿色转型"),
            ("绿色转型", "研发创新"),
        )
        for source, target in cross_pairs:
            add(
                "government_internal",
                "g2g_vertical_cross_topic",
                f"{label}{source}强度与下级{target}议程的正向交叉传导",
                level=level,
                domain="all",
            )

    firm_to_government = [
        ("f2g_text_feedback", "城市企业数字技术披露占比与两年后地方政府数字技术话语的正向反馈"),
        ("f2g_text_feedback", "城市企业绿色转型披露占比与两年后地方政府绿色转型话语的正向反馈"),
        ("f2g_text_feedback", "城市企业研发创新披露占比与两年后地方政府研发创新话语的正向反馈"),
        ("f2g_cross_feedback", "城市企业数字技术披露占比与两年后地方政府绿色转型话语的正向反馈"),
        ("f2g_cross_feedback", "城市企业数字技术披露占比与两年后地方政府研发创新话语的正向反馈"),
        ("f2g_cross_feedback", "城市企业研发创新披露占比与两年后地方政府数字技术话语的正向反馈"),
        ("f2g_cross_feedback", "城市企业绿色转型披露占比与两年后地方政府数字技术话语的正向反馈"),
        ("f2g_financial_feedback", "城市上市公司平均资产增长与下一年地方政府数字技术议程的正向顺势加码相关"),
        ("f2g_financial_feedback", "城市上市公司平均资产增长与下一年地方政府绿色转型议程的正向投资相关"),
        ("f2g_financial_feedback", "城市上市公司平均资产增长与下一年地方政府研发创新议程的正向产业升级相关"),
        ("f2g_financial_feedback", "城市上市公司平均总资产净利率与下一年地方政府数字技术议程的正向顺势加码相关"),
        ("f2g_financial_feedback", "城市上市公司平均总资产净利率与下一年地方政府研发创新议程的正向顺势加码相关"),
        ("f2g_financial_feedback", "城市上市公司平均总资产净利率与下一年地方政府绿色转型议程的负向逆周期相关"),
        ("f2g_risk_feedback", "城市上市公司平均资产负债率与下一年地方政府绿色转型议程的正向融资关注相关"),
        ("f2g_risk_feedback", "城市上市公司平均资产负债率与下一年地方政府研发创新议程的正向融资支持相关"),
        ("f2g_risk_feedback", "城市上市公司平均资产负债率与下一年地方政府数字技术议程的正向产业支持相关"),
        ("f2g_scale_feedback", "城市上市公司数量与下一年地方政府数字技术议程的正向产业基础相关"),
        ("f2g_scale_feedback", "城市上市公司数量与下一年地方政府绿色转型议程的正向治理关注相关"),
        ("f2g_scale_feedback", "城市上市公司数量与下一年地方政府研发创新议程的正向产业基础相关"),
        ("f2g_capital_feedback", "城市上市公司平均每股净资产与下一年地方政府研发创新议程的正向资本基础相关"),
        ("f2g_capital_feedback", "城市上市公司平均每股营业收入与下一年地方政府数字技术议程的正向市场基础相关"),
        ("f2g_capital_feedback", "城市上市公司平均净资产收益率与下一年地方政府绿色转型议程的正向能力相关"),
        ("f2g_measurement", "城市企业数字技术披露占比与两年后地方政府数字技术提及次数的正向相关"),
        ("f2g_measurement", "城市企业绿色转型披露占比与两年后地方政府绿色转型每万字强度的正向相关"),
        ("f2g_measurement", "城市企业研发创新披露占比与两年后地方政府研发创新提及次数的正向相关"),
        ("f2g_financial_feedback", "城市上市公司平均每股营业收入与下一年地方政府研发创新议程的正向产业成熟相关"),
        ("f2g_financial_feedback", "城市上市公司平均每股净资产与下一年地方政府数字技术议程的正向财政基础相关"),
        ("f2g_financial_feedback", "城市上市公司平均净资产收益率与下一年地方政府研发创新议程的正向产业质量相关"),
    ]
    for family, agenda in firm_to_government:
        add("firm_to_government", family, agenda)

    return _interleave_by_relation(tasks)


def _interleave_by_relation(tasks: list[AgendaTask]) -> list[AgendaTask]:
    queues = {
        relation: deque(task for task in tasks if task.relation == relation)
        for relation in RELATION_TASK_QUOTAS
    }
    ordered: list[AgendaTask] = []
    while any(queues.values()):
        for relation in RELATION_TASK_QUOTAS:
            if queues[relation]:
                ordered.append(queues[relation].popleft())
    return ordered


def new_relation_counts(
    findings: list[dict[str, Any]], baseline_ids: set[str]
) -> Counter[str]:
    return Counter(
        finding.get("research_relation", "government_to_firm")
        for finding in findings
        if finding["finding_id"] not in baseline_ids
    )


def quotas_satisfied(counts: Counter[str], quotas: dict[str, int]) -> bool:
    return all(counts[relation] >= target for relation, target in quotas.items())


def select_fixed_agenda_tasks(
    tasks: list[AgendaTask], quotas: dict[str, int]
) -> list[AgendaTask]:
    """Freeze a 45-task budget before any main-regression result is observed."""

    tasks_by_key = {task.task_key: task for task in tasks}
    missing = sorted(set(CURATED_TASK_KEYS) - set(tasks_by_key))
    if missing:
        raise ValueError(f"文献驱动议题在候选池中缺失: {missing}")
    selected = [
        replace(
            tasks_by_key[task_key],
            topic_cell=LITERATURE_TOPIC_CELLS[task_key],
        )
        for task_key in CURATED_TASK_KEYS
    ]
    counts = Counter(task.relation for task in selected)
    if counts != Counter(quotas):
        raise ValueError(
            "文献驱动固定预算与类别配额不一致: "
            f"selected={dict(counts)}, expected={quotas}"
        )
    return _interleave_by_relation(selected)


def adjust_attempt_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Apply BH to all finite main-regression p-values, including failed runs."""

    adjusted = [dict(result) for result in results]
    valid_indexes = [
        index
        for index, result in enumerate(adjusted)
        if isinstance(result.get("p"), (int, float))
        and 0.0 <= float(result["p"]) <= 1.0
    ]
    if valid_indexes:
        global_q = benjamini_hochberg(
            [float(adjusted[index]["p"]) for index in valid_indexes]
        )
        for index, q_value in zip(valid_indexes, global_q, strict=True):
            adjusted[index]["q_global"] = q_value
    families = sorted(
        {
            str(adjusted[index].get("hypothesis_family", "legacy_single_run"))
            for index in valid_indexes
        }
    )
    for family in families:
        family_indexes = [
            index
            for index in valid_indexes
            if adjusted[index].get("hypothesis_family", "legacy_single_run")
            == family
        ]
        family_q = benjamini_hochberg(
            [float(adjusted[index]["p"]) for index in family_indexes]
        )
        for index, q_value in zip(family_indexes, family_q, strict=True):
            adjusted[index]["q_family"] = q_value
    return adjusted


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch-id", default="dsh-discovery-night-20260814")
    parser.add_argument("--deadline", required=True, help="ISO8601, e.g. 2026-08-15T05:00:00+08:00")
    parser.add_argument("--concurrency", type=int, default=5)
    parser.add_argument("--target-results", type=int, default=45)
    parser.add_argument("--task-timeout", type=int, default=900)
    parser.add_argument("--poll-seconds", type=float, default=5.0)
    parser.add_argument("--model", default="deepseek-v4-flash")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.concurrency < 1:
        parser.error("--concurrency 必须大于 0")
    if args.target_results != sum(RELATION_TASK_QUOTAS.values()):
        parser.error(
            "当前类别配额总和固定为 45；--target-results 必须等于 45"
        )
    return args


def _now() -> datetime:
    return datetime.now().astimezone()


def _read_attempt_history(path: Path) -> tuple[set[str], Counter[str]]:
    if not path.is_file():
        return set(), Counter()
    payloads = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    completed = {
        payload["task_key"]
        for payload in payloads
        if payload.get("research_complete") is True
    }
    return completed, Counter(payload["task_key"] for payload in payloads)


def _append_jsonl(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def _write_json(path: Path, payload: Any) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temp, path)


def _available_memory_bytes() -> int:
    for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) * 1024
    return 0


def _admit_launch(running_count: int) -> bool:
    del running_count
    # MemAvailable already reflects current workers.  Keep enough room for one
    # additional dsh+RPC worker and a host reserve before filling a free slot.
    return _available_memory_bytes() >= 2_200_000_000


def _load_findings() -> list[dict[str, Any]]:
    return RealFindingsRegistry(REGISTRY).findings()


def _promotion_for_run(run_id: str | None) -> dict[str, Any] | None:
    if not run_id:
        return None
    matches = list((PROJECT_ROOT / "runs" / run_id).glob("tasks/*/claims/*/promotion.json"))
    if len(matches) != 1:
        return None
    return json.loads(matches[0].read_text(encoding="utf-8"))


def _launch(task: AgendaTask, args: argparse.Namespace, logs_dir: Path) -> RunningTask:
    log_path = logs_dir / f"{task.task_key}.log"
    log_handle = log_path.open("w", encoding="utf-8")
    command = [
        str(PROJECT_ROOT / ".venv" / "bin" / "python"),
        str(RUNNER),
        "--connector",
        "autonomous_discovery",
        "--params-json",
        json.dumps(task.params(), ensure_ascii=False),
        "--seed",
        str(task.seed),
        "--model",
        args.model,
        "--timeout",
        str(args.task_timeout),
        "--keep-session",
    ]
    environment = os.environ.copy()
    for key, value in DATA_ENV_DEFAULTS.items():
        environment.setdefault(key, value)
    process = subprocess.Popen(
        command,
        cwd=PROJECT_ROOT,
        env=environment,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    return RunningTask(
        task=task,
        process=process,
        log_handle=log_handle,
        log_path=log_path,
        started_monotonic=time.monotonic(),
    )


def _stop_process(running: RunningTask) -> None:
    if running.process.poll() is not None:
        return
    os.killpg(running.process.pid, signal.SIGTERM)
    try:
        running.process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        os.killpg(running.process.pid, signal.SIGKILL)
        running.process.wait(timeout=10)


def _result_record(
    item: RunningTask,
    *,
    deadline_stopped: bool = False,
) -> dict[str, Any]:
    log_text = item.log_path.read_text(encoding="utf-8", errors="replace")
    match = RUN_ID_RE.search(log_text)
    run_id = match.group(1) if match else None
    promotion = _promotion_for_run(run_id)
    details = (promotion or {}).get("details") or {}
    infrastructure_failed = (
        "dsh 会话失败：" in log_text
        or "request/header 数 0" in log_text
        or run_id is None
    )
    return {
        "task_key": item.task.task_key,
        "relation": item.task.relation,
        "government_level": item.task.government_level,
        "hypothesis_family": item.task.hypothesis_family,
        "agenda": item.task.agenda,
        "topic_cell_id": (item.task.topic_cell or {}).get("cell_id"),
        "seed": item.task.seed,
        "run_id": run_id,
        "returncode": item.process.returncode,
        "research_complete": bool(promotion is not None and not infrastructure_failed),
        "deadline_stopped": deadline_stopped,
        "promotion_passed": (promotion or {}).get("passed"),
        "promotion_reason": (promotion or {}).get(
            "reason",
            "deadline_stopped" if deadline_stopped else "infrastructure_failure",
        ),
        "p": details.get("p"),
        "beta": details.get("beta"),
        "x": details.get("x"),
        "y": details.get("y"),
        "expected_direction": (item.task.topic_cell or {}).get(
            "expected_direction"
        ),
        "finished_at": _now().isoformat(),
    }


def main() -> int:
    args = _arguments()
    deadline = datetime.fromisoformat(args.deadline)
    if deadline.tzinfo is None:
        raise ValueError("--deadline 必须带时区")
    batch_dir = PROJECT_ROOT / "docs" / "rounds" / args.batch_id
    logs_dir = batch_dir / "logs"
    batch_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    agenda_pool = build_agenda_tasks()
    agendas = select_fixed_agenda_tasks(agenda_pool, RELATION_TASK_QUOTAS)
    _write_json(batch_dir / "agenda_pool.json", [asdict(task) for task in agenda_pool])
    _write_json(batch_dir / "agenda.json", [asdict(task) for task in agendas])
    if args.dry_run:
        print(json.dumps([asdict(task) for task in agendas], ensure_ascii=False, indent=2))
        return 0

    baseline_path = batch_dir / "baseline.json"
    if baseline_path.is_file():
        baseline_ids = set(json.loads(baseline_path.read_text(encoding="utf-8"))["finding_ids"])
    else:
        baseline_ids = {finding["finding_id"] for finding in _load_findings()}
        _write_json(
            baseline_path,
            {"captured_at": _now().isoformat(), "finding_ids": sorted(baseline_ids)},
        )
    results_path = batch_dir / "attempts.jsonl"
    completed, attempt_counts = _read_attempt_history(results_path)
    pending = deque(
        task
        for task in agendas
        if task.task_key not in completed and attempt_counts[task.task_key] < 3
    )
    running: dict[int, RunningTask] = {}
    launch_cutoff = deadline - timedelta(seconds=args.task_timeout)

    while True:
        now = _now()

        if not pending and not running:
            break
        if now >= deadline:
            for item in list(running.values()):
                _stop_process(item)
            break

        completed_pids = [pid for pid, item in running.items() if item.process.poll() is not None]
        for pid in completed_pids:
            item = running.pop(pid)
            item.log_handle.close()
            record = _result_record(item)
            _append_jsonl(results_path, record)
            attempt_counts[item.task.task_key] += 1
            if record["research_complete"]:
                completed.add(item.task.task_key)
            elif attempt_counts[item.task.task_key] < 3:
                pending.append(item.task)

        if now < launch_cutoff:
            while len(running) < args.concurrency and pending:
                task = pending.popleft()
                if not _admit_launch(len(running)):
                    pending.appendleft(task)
                    break
                launched = _launch(task, args, logs_dir)
                running[launched.process.pid] = launched

        completed_counts = Counter(
            task.relation for task in agendas if task.task_key in completed
        )
        findings = _load_findings()
        finding_counts = new_relation_counts(findings, baseline_ids)

        status = {
            "batch_id": args.batch_id,
            "deadline": deadline.isoformat(),
            "updated_at": _now().isoformat(),
            "baseline_findings": len(baseline_ids),
            "fixed_result_budget": len(agendas),
            "completed_results": len(completed),
            "completed_results_by_relation": dict(completed_counts),
            "task_quotas": RELATION_TASK_QUOTAS,
            "new_promoted_candidates": sum(finding_counts.values()),
            "new_promoted_candidates_by_relation": dict(finding_counts),
            "running": [
                {
                    "pid": pid,
                    "task_key": item.task.task_key,
                    "relation": item.task.relation,
                    "elapsed_seconds": round(time.monotonic() - item.started_monotonic, 1),
                }
                for pid, item in running.items()
            ],
            "pending": len(pending),
            "memory_available_bytes": _available_memory_bytes(),
        }
        _write_json(batch_dir / "status.json", status)
        time.sleep(args.poll_seconds)

    for item in list(running.values()):
        if item.process.poll() is None:
            _stop_process(item)
        item.log_handle.close()
        _append_jsonl(
            results_path,
            _result_record(item, deadline_stopped=True),
        )

    raw_results = [
        json.loads(line)
        for line in results_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ] if results_path.is_file() else []
    completed_by_task = {
        result["task_key"]: result
        for result in raw_results
        if result.get("research_complete") is True
    }
    research_results = [
        completed_by_task[task.task_key]
        for task in agendas
        if task.task_key in completed_by_task
    ]
    adjusted = adjust_attempt_results(research_results)
    findings = _load_findings()
    finding_counts = new_relation_counts(findings, baseline_ids)
    completed_counts = Counter(result["relation"] for result in research_results)
    fixed_budget_complete = quotas_satisfied(
        completed_counts,
        RELATION_TASK_QUOTAS,
    )
    summary = {
        "completed_at": _now().isoformat(),
        "deadline": deadline.isoformat(),
        "target_results": args.target_results,
        "completed_results": len(research_results),
        "completed_results_by_relation": dict(completed_counts),
        "task_quotas": RELATION_TASK_QUOTAS,
        "fixed_budget_complete": fixed_budget_complete,
        "new_promoted_candidates": sum(finding_counts.values()),
        "new_promoted_candidates_by_relation": dict(finding_counts),
        "attempts": len(raw_results),
        "family_bh_survivors": sum(
            1 for result in adjusted if float(result.get("q_family", 1.0)) < 0.05
        ),
        "global_bh_survivors": sum(
            1 for result in adjusted if float(result.get("q_global", 1.0)) < 0.05
        ),
        "results": adjusted,
    }
    _write_json(batch_dir / "summary.json", summary)
    return 0 if fixed_budget_complete else 2


if __name__ == "__main__":
    raise SystemExit(main())

"""为 dsh 自主知识发现提供不预先指定 X/Y 的真实任务。"""

from __future__ import annotations

import copy
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from shijie.connectors.base import DataConnector
from shijie.connectors.profile import ColumnRole
from shijie.core.schemas import DataScope, TaskPublic, TopicCell
from shijie.taskgen.registry import TaskGenerator, _choice


FAMILY_ID = "autonomous_discovery_v1"
FAMILY_PATH = (
    Path(__file__).resolve().parents[2] / "tasks" / "families" / f"{FAMILY_ID}.yaml"
)
SAMPLE_DOMAINS = (
    "all",
    "manufacturing",
    "tech_services",
    "non_financial",
)
RESEARCH_RELATIONS = (
    "government_to_firm",
    "firm_internal",
    "government_internal",
    "firm_to_government",
)
GOVERNMENT_LEVELS = (
    "not_applicable",
    "central_to_province",
    "province_to_city",
)
_FIXED_WINDOW = {"pre_years": 3, "post_years": 1}
_DEFAULT_AGENDA = "在该关系方向内自主选择一条有现实意义且可证伪的研究主张"


class AutonomousDiscoveryTaskGenerator(TaskGenerator):
    """生成只冻结数据范围、由研究 Agent 自选 X/Y 的任务。"""

    _LEGACY_FIELDS = {"sample_domain", "window"}
    _FIELDS = {
        "sample_domain",
        "research_relation",
        "government_level",
        "agenda",
        "hypothesis_family",
        "window",
    }
    _LITERATURE_FIELDS = _FIELDS | {"topic_cell"}

    def _validate_params(self, params: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(params, dict):
            raise ValueError("任务参数必须是映射")
        if set(params) == self._LEGACY_FIELDS:
            params = {
                **params,
                "research_relation": "government_to_firm",
                "government_level": "not_applicable",
                "agenda": _DEFAULT_AGENDA,
                "hypothesis_family": "legacy_single_run",
            }
        field_names = frozenset(params)
        if field_names not in {
            frozenset(self._FIELDS),
            frozenset(self._LITERATURE_FIELDS),
        }:
            raise ValueError(
                "任务参数字段必须严格等于开放发现字段，或额外包含 topic_cell"
            )
        sample_domain = params["sample_domain"]
        relation = params["research_relation"]
        government_level = params["government_level"]
        agenda = params["agenda"]
        hypothesis_family = params["hypothesis_family"]
        window = params["window"]
        if sample_domain not in SAMPLE_DOMAINS:
            raise ValueError(f"sample_domain 取值无效: {sample_domain!r}")
        if relation not in RESEARCH_RELATIONS:
            raise ValueError(f"research_relation 取值无效: {relation!r}")
        if government_level not in GOVERNMENT_LEVELS:
            raise ValueError(f"government_level 取值无效: {government_level!r}")
        if relation == "government_internal" and government_level == "not_applicable":
            raise ValueError("government_internal 必须指定中央到省或省到市")
        if relation != "government_internal" and government_level != "not_applicable":
            raise ValueError("只有 government_internal 可以指定 government_level")
        if not isinstance(agenda, str) or not agenda.strip() or len(agenda.strip()) > 300:
            raise ValueError("agenda 必须是 1–300 字符的非空字符串")
        if (
            not isinstance(hypothesis_family, str)
            or not hypothesis_family.strip()
            or len(hypothesis_family.strip()) > 120
        ):
            raise ValueError("hypothesis_family 必须是 1–120 字符的非空字符串")
        if (
            not isinstance(window, dict)
            or set(window) != set(_FIXED_WINDOW)
            or any(
                isinstance(value, bool) or not isinstance(value, int)
                for value in window.values()
            )
            or window != _FIXED_WINDOW
        ):
            raise ValueError(f"window 必须固定为 {_FIXED_WINDOW}")
        normalized = copy.deepcopy(params)
        normalized["agenda"] = agenda.strip()
        normalized["hypothesis_family"] = hypothesis_family.strip()
        if "topic_cell" in params:
            normalized["topic_cell"] = TopicCell.model_validate(
                params["topic_cell"]
            ).model_dump(mode="json")
        return normalized

    def _sample_params(self, rng: np.random.Generator) -> dict[str, Any]:
        relation = _choice(rng, RESEARCH_RELATIONS)
        return {
            "sample_domain": _choice(rng, SAMPLE_DOMAINS),
            "research_relation": relation,
            "government_level": (
                _choice(rng, ("central_to_province", "province_to_city"))
                if relation == "government_internal"
                else "not_applicable"
            ),
            "agenda": _DEFAULT_AGENDA,
            "hypothesis_family": "autonomous_open_discovery",
            "window": dict(_FIXED_WINDOW),
        }

    def iter_params(self) -> Iterator[dict[str, Any]]:
        for sample_domain in SAMPLE_DOMAINS:
            for relation in RESEARCH_RELATIONS:
                levels = (
                    ("central_to_province", "province_to_city")
                    if relation == "government_internal"
                    else ("not_applicable",)
                )
                for government_level in levels:
                    yield {
                        "sample_domain": sample_domain,
                        "research_relation": relation,
                        "government_level": government_level,
                        "agenda": _DEFAULT_AGENDA,
                        "hypothesis_family": "autonomous_open_discovery",
                        "window": dict(_FIXED_WINDOW),
                    }

    def _panel_for(
        self,
        params: dict[str, Any],
    ) -> tuple[pd.DataFrame, tuple[int, int], str]:
        configure = getattr(self.connector, "configure_autonomous_relation", None)
        if configure is not None:
            configure(
                relation=str(params["research_relation"]),
                government_level=str(params["government_level"]),
                sample_domain=str(params["sample_domain"]),
            )
        profile = self.connector.dataset_profile()
        if profile.period_range is None:
            raise ValueError("连接器数据画像缺少有效年份范围")
        topic_cell_payload = params.get("topic_cell")
        if topic_cell_payload is not None:
            topic_cell = TopicCell.model_validate(topic_cell_payload)
            roles = {column.name: column.role for column in profile.columns}
            invalid_treatments = sorted(
                name
                for name in topic_cell.allowed_treatments
                if roles.get(name) is not ColumnRole.TREATMENT
            )
            invalid_outcomes = sorted(
                name
                for name in topic_cell.allowed_outcomes
                if roles.get(name) is not ColumnRole.OUTCOME
            )
            if invalid_treatments or invalid_outcomes:
                raise ValueError(
                    "topic_cell 字段与当前关系面板角色不匹配: "
                    f"treatments={invalid_treatments}, outcomes={invalid_outcomes}"
                )
        variables = [
            column.name
            for column in profile.columns
            if column.role not in {ColumnRole.ENTITY, ColumnRole.TIME, ColumnRole.GEO}
        ]
        panel = self.connector.fetch_panel(
            unit=(
                "firm_year"
                if str(params["research_relation"])
                in {"government_to_firm", "firm_internal"}
                else "city_year"
            ),
            variables=list(dict.fromkeys(variables)),
            year_range=profile.period_range,
            filters={},
        ).df
        entity_candidates = ("firm_id", "city", "province", "year")
        panel = panel.sort_values(
            [column for column in entity_candidates if column in panel],
            kind="stable",
        ).reset_index(drop=True)
        if panel.empty:
            raise ValueError("所选自主发现关系与样本域没有可用观测")
        year_range = (int(panel["year"].min()), int(panel["year"].max()))
        return panel, year_range, ""

    def _public_task(
        self,
        task_id: str,
        params: dict[str, Any],
        year_range: tuple[int, int],
        index: int,
    ) -> TaskPublic:
        task = super()._public_task(task_id, params, year_range, index)
        return task.model_copy(
            update={
                "data_scope": DataScope(
                    tables=self.connector.list_tables(),
                    year_range=year_range,
                )
            }
        )

    def _question(self, params: dict[str, Any]) -> str:
        domain = {
            "all": "全部行业企业",
            "manufacturing": "制造业企业",
            "tech_services": "信息技术与科研服务业企业",
            "non_financial": "非金融企业",
        }[str(params["sample_domain"])]
        relation = {
            "government_to_firm": "政府议程到企业响应",
            "firm_internal": "企业内部状态到后续企业结果",
            "government_internal": (
                "中央到省级政府议程传导"
                if params["government_level"] == "central_to_province"
                else "省级到地市政府议程传导"
            ),
            "firm_to_government": "企业状态到后续地方政府议程反馈",
        }[str(params["research_relation"])]
        cluster = {
            "government_to_firm": "city",
            "firm_internal": "firm_id",
            "government_internal": "province",
            "firm_to_government": "city",
        }[str(params["research_relation"])]
        topic_cell_payload = params.get("topic_cell")
        if topic_cell_payload is None:
            topic_instruction = (
                "议题已经由近期文献与数据可行性预先选定；若其中明确点名了构念和结果，"
                "应优先映射到对应合法字段，只有角色、覆盖或测量缺陷不合规时才改换。"
            )
        else:
            topic_cell = TopicCell.model_validate(topic_cell_payload)
            topic_instruction = (
                f"本题冻结的研究单元格为 {topic_cell.cell_id}；IdeaCard 的 X 必须从 "
                f"{topic_cell.allowed_treatments} 中选择，Y 必须从 "
                f"{topic_cell.allowed_outcomes} 中选择，预期方向必须为 "
                f"{topic_cell.expected_direction}。"
            )
        return (
            f"请在{domain}可用数据资产中，围绕“{params['agenda']}”，在{relation}方向"
            "自主形成一条未预看 X-Y 联合结果的研究主张，并用完整样本主回归检验。"
            f"{topic_instruction}"
            f"主规格的处理赋值层聚类字段固定为 {cluster}。"
            f"该主张预先归入检验族 {params['hypothesis_family']}。"
        )


def build_autonomous_discovery_environment(
    *, seed: int
) -> tuple[DataConnector, AutonomousDiscoveryTaskGenerator]:
    from shijie.connectors.linked.connector import LinkedDiscourseConnector
    from shijie.connectors.linked.discovery import AgendaDiscoveryConnector

    panel_path = os.environ.get("SHIJIE_FIRM_PANEL_PARQUET")
    if not panel_path:
        raise FileNotFoundError(
            "未指定企业面板缓存：请设置环境变量 SHIJIE_FIRM_PANEL_PARQUET"
        )
    base = LinkedDiscourseConnector(
        panel_path=panel_path,
        cache_dir=os.environ.get("SHIJIE_CACHE_DIR"),
    )
    connector = AgendaDiscoveryConnector(base)
    return connector, AutonomousDiscoveryTaskGenerator(
        FAMILY_PATH,
        connector,
        seed=seed,
    )


__all__ = [
    "AutonomousDiscoveryTaskGenerator",
    "FAMILY_ID",
    "FAMILY_PATH",
    "GOVERNMENT_LEVELS",
    "RESEARCH_RELATIONS",
    "SAMPLE_DOMAINS",
    "build_autonomous_discovery_environment",
]

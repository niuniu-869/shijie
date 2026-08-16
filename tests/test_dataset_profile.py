from __future__ import annotations

import os
from pathlib import Path

import pytest

from shijie.connectors.linked.connector import LinkedDiscourseConnector
from shijie.connectors.mock.connector import MockConnector
from shijie.connectors.profile import ColumnRole, Measurement, Variation
from shijie.connectors.resset.connector import ResSetConnector


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MOCK_DATA = PROJECT_ROOT / "data" / "mock_v1"
PILOT_ZONES = (
    PROJECT_ROOT
    / "shijie"
    / "demo"
    / "static"
    / "data"
    / "pilot_zones.json"
)


def _assert_closed_domains(profile) -> None:
    assert profile.columns
    assert {column.role for column in profile.columns} <= set(ColumnRole)
    assert {column.measurement for column in profile.columns} <= set(Measurement)
    assert {column.variation for column in profile.columns} <= set(Variation)
    assert profile.sha256() == profile.sha256()


def test_mock_profile_is_computed_and_filter_changes_layer_counts() -> None:
    connector = MockConnector(MOCK_DATA)

    full = connector.dataset_profile()
    filtered = connector.dataset_profile("year >= 2020")

    _assert_closed_domains(full)
    assert full.rows > filtered.rows > 0
    assert filtered.layer_counts[-1].name == "sample_filter"
    assert filtered.layer_counts[-1].rows == filtered.rows
    assert filtered.layer_counts[-1].dropped_from_previous == full.rows - filtered.rows
    assert any(column.role is ColumnRole.OUTCOME for column in full.columns)


@pytest.mark.skipif(
    not os.environ.get("SHIJIE_RESSET_DIR"),
    reason="需要 SHIJIE_RESSET_DIR",
)
def test_resset_profile_uses_closed_roles_and_discloses_selection() -> None:
    connector = ResSetConnector(pilot_zones_path=PILOT_ZONES)

    profile = connector.dataset_profile()

    _assert_closed_domains(profile)
    assert profile.dataset_id.startswith("resset@")
    assert profile.rows > 0
    assert any("土地使用权" in item.description for item in profile.known_defects)
    assert any("处理之后" in item.description for item in profile.known_defects)
    assert profile.layer_counts[-1].rows == profile.rows


@pytest.mark.skipif(
    not all(
        os.environ.get(name)
        for name in ("SHIJIE_FIRM_PANEL_PARQUET", "SHIJIE_MDA_DB", "SHIJIE_GOV_REPORT_DIR")
    ),
    reason="需要三库合流数据路径",
)
def test_linked_profile_contains_measurement_defects_and_saturation() -> None:
    connector = LinkedDiscourseConnector(
        panel_path=os.environ["SHIJIE_FIRM_PANEL_PARQUET"],
        mda_db=os.environ["SHIJIE_MDA_DB"],
        gov_dir=os.environ["SHIJIE_GOV_REPORT_DIR"],
    )

    profile = connector.dataset_profile()
    defects = "\n".join(item.description for item in profile.known_defects)

    _assert_closed_domains(profile)
    assert profile.dataset_id.startswith("linked_discourse@")
    # 2026-08-14 之前这里钉的是 (39_578, 4_223, 14)。MD&A 由无条件 inner join
    # 改成 left join 之后，不依赖年报文本的研究问题不再被年报可得性筛掉三分之一
    # 样本，面板回到「有政府工作报告的城市 × 全部上市公司」这个应有的范围。
    assert (profile.rows, profile.entities, profile.periods) == (60_681, 5_643, 14)
    assert len(profile.columns) == 37
    assert "31.5%" in defects
    assert "向零偏" in defects
    assert "89%–92%" in defects
    assert "处理之后" in defects
    assert "2018" in defects and "0.931" in defects and "0.998" in defects
    assert any(item.column.startswith("gov_") for item in profile.saturation)


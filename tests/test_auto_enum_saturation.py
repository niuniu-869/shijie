from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from shijie.taskgen.auto_enum import (
    MAX_DOMINANT_SHARE,
    build_auto_enum_environment,
)


PROJECT_ROOT = Path(__file__).parents[1]

# 饱和门槛要在真实 linked 面板上验（阈值咬到的是真实的 gov_*_says 饱和），
# 没有真实数据时跳过而不是失败——与仓库里其余数据依赖测试同口径。
pytestmark = pytest.mark.skipif(
    not os.environ.get("SHIJIE_FIRM_PANEL_PARQUET"),
    reason="需要真实企业面板缓存：未设置 SHIJIE_FIRM_PANEL_PARQUET",
)


@pytest.fixture(scope="module")
def linked_enumeration() -> tuple[object, list[dict[str, object]], dict[str, object]]:
    _, generator = build_auto_enum_environment(seed=42)
    rows, stats = generator.enumerate_queue_rows()
    return generator, rows, stats


def test_linked_enumeration_matches_frozen_reference(
    linked_enumeration: tuple[object, list[dict[str, object]], dict[str, object]],
) -> None:
    """枚举必须是确定性的：同种子同数据，逐行等于冻结基线。

    这条测试原来钉在 `queue/pipeline-batch-1.jsonl` 上，断言「新枚举只因饱和闸
    与新增审计字段而不同于历史队列」。2026-08-14 之后那个锚点失效了：
    概念词表改名（列名跟着变）、MD&A 由 inner join 改成 left join（面板从
    39,578 行变成 60,681 行），历史队列是 inner-join 时代的产物，两边不同口径。
    按「历史作废」的决定，基线改为当前口径下重新冻结的
    `tests/fixtures/queue/linked_enumeration_reference.jsonl`。
    「只因饱和闸而少」这层语义由下一条测试用结构性断言承担，不再依赖历史文件。
    """

    _, rows, _ = linked_enumeration
    reference = [
        json.loads(line)
        for line in (
            PROJECT_ROOT
            / "tests"
            / "fixtures"
            / "queue"
            / "linked_enumeration_reference.jsonl"
        )
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert len(rows) == len(reference)
    assert rows == reference


def test_saturation_gate_removes_exactly_the_saturated_treatments(
    linked_enumeration: tuple[object, list[dict[str, object]], dict[str, object]],
) -> None:
    """被闸掉的条数必须等于「x 落在饱和列上」的候选条数——不靠历史文件对账。"""

    generator, rows, stats = linked_enumeration
    saturation = {
        record.column: float(record.maximum_dominant_share)
        for record in generator._dataset_profile().saturation
    }
    saturated = {
        column
        for column, maximum in saturation.items()
        if maximum >= MAX_DOMINANT_SHARE
    }
    assert saturated, "真实面板上应当存在饱和列，否则这条闸没有被检验到"
    assert stats["rejected"]["saturation"] > 0
    assert not any(row["generator_params"]["x"] in saturated for row in rows)
    # 通过闸的行，其 x 的饱和度要么未测（None），要么严格低于阈值。
    for row in rows:
        share = saturation.get(row["generator_params"]["x"])
        assert share is None or share < MAX_DOMINANT_SHARE


def test_saturated_treatments_are_absent_from_real_queue_rows(
    linked_enumeration: tuple[object, list[dict[str, object]], dict[str, object]],
) -> None:
    generator, rows, _ = linked_enumeration
    saturation = {
        record.column: float(record.maximum_dominant_share)
        for record in generator._dataset_profile().saturation
    }
    saturated = {
        column
        for column, maximum in saturation.items()
        if maximum >= MAX_DOMINANT_SHARE
    }
    queued_x = {row["generator_params"]["x"] for row in rows}

    assert saturation["gov_digital_technology_says"] == pytest.approx(0.9984, abs=1e-4)
    assert saturated == {
        "gov_digital_technology_says",
        "mda_rnd_innovation_says",
        "gov_rnd_innovation_says",
    }
    assert "gov_digital_technology_says" not in queued_x
    assert "gov_rnd_innovation_says" not in queued_x
    assert all(row["prescreen"]["max_dominant_share"] is None for row in rows)

from __future__ import annotations

import importlib.util
import sys
from collections import Counter
from pathlib import Path


def _module():
    path = Path(__file__).resolve().parents[1] / "engine" / "scripts" / "run_discovery_night.py"
    spec = importlib.util.spec_from_file_location("run_discovery_night", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


night = _module()


def test_agenda_pool_covers_each_relation_quota_without_exact_xy_params() -> None:
    tasks = night.build_agenda_tasks()
    keys = {task.task_key for task in tasks}

    assert len(keys) == len(tasks)
    assert [task.relation for task in tasks[:4]] == list(night.RELATION_TASK_QUOTAS)
    for relation, quota in night.RELATION_TASK_QUOTAS.items():
        assert sum(task.relation == relation for task in tasks) >= quota
    for task in tasks:
        assert "x" not in task.params()
        assert "y" not in task.params()
        assert task.hypothesis_family


def test_fixed_agenda_budget_is_frozen_at_45_before_results() -> None:
    selected = night.select_fixed_agenda_tasks(
        night.build_agenda_tasks(),
        night.RELATION_TASK_QUOTAS,
    )

    assert len(selected) == 45
    counts = {relation: 0 for relation in night.RELATION_TASK_QUOTAS}
    for task in selected:
        counts[task.relation] += 1
        assert task.topic_cell is not None
        assert task.params()["topic_cell"] == task.topic_cell
    assert counts == night.RELATION_TASK_QUOTAS


def test_government_internal_agendas_always_fix_a_valid_level() -> None:
    tasks = night.build_agenda_tasks()

    government = [task for task in tasks if task.relation == "government_internal"]
    assert {task.government_level for task in government} == {
        "central_to_province",
        "province_to_city",
    }
    assert all(task.sample_domain == "all" for task in government)


def test_fixed_government_internal_budget_balances_both_levels() -> None:
    selected = night.select_fixed_agenda_tasks(
        night.build_agenda_tasks(),
        night.RELATION_TASK_QUOTAS,
    )
    government = [
        task for task in selected if task.relation == "government_internal"
    ]

    assert Counter(task.government_level for task in government) == {
        "central_to_province": 3,
        "province_to_city": 3,
    }
    for task in government:
        cell = task.topic_cell
        assert cell is not None
        assert all(
            name.endswith("_per_10k")
            for name in [
                *cell["allowed_treatments"],
                *cell["allowed_outcomes"],
            ]
        )


def test_fixed_budget_covers_curated_hypothesis_families() -> None:
    selected = night.select_fixed_agenda_tasks(
        night.build_agenda_tasks(),
        night.RELATION_TASK_QUOTAS,
    )
    families_by_relation = {
        relation: {
            task.hypothesis_family
            for task in selected
            if task.relation == relation
        }
        for relation in night.RELATION_TASK_QUOTAS
    }

    assert len(families_by_relation["government_to_firm"]) >= 3
    assert len(families_by_relation["firm_internal"]) >= 5
    assert families_by_relation["government_internal"] == {
        "g2g_vertical_same_topic"
    }
    assert len(families_by_relation["firm_to_government"]) >= 4


def test_new_relation_counts_ignore_baseline_findings() -> None:
    findings = [
        {"finding_id": "old", "research_relation": "government_to_firm"},
        {"finding_id": "new_1", "research_relation": "firm_internal"},
        {"finding_id": "new_2", "research_relation": "firm_internal"},
    ]

    counts = night.new_relation_counts(findings, {"old"})

    assert counts == {"firm_internal": 2}


def test_bh_adjustment_uses_all_attempts_not_only_promoted_rows() -> None:
    results = [
        {"task_key": "a", "hypothesis_family": "family_a", "p": 0.01, "promotion_passed": True},
        {"task_key": "b", "hypothesis_family": "family_a", "p": 0.04, "promotion_passed": False},
        {"task_key": "c", "hypothesis_family": "family_b", "p": 0.9, "promotion_passed": False},
    ]

    adjusted = night.adjust_attempt_results(results)

    assert adjusted[0]["q_family"] == 0.02
    assert adjusted[1]["q_family"] == 0.04
    assert adjusted[2]["q_family"] == 0.9
    assert all("q_global" in result for result in adjusted)

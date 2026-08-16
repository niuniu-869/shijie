from __future__ import annotations

import random
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
import run_queue  # noqa: E402


REAL_QUEUE = PROJECT_ROOT / "queue" / "pipeline-batch-1.jsonl"
HISTORICAL_BATCHES = [
    PROJECT_ROOT / "docs" / "rounds" / batch_id
    for batch_id in ("pipeline-batch-0", "pipeline-batch-0b", "pipeline-batch-1")
]


def _combination(item: run_queue.QueueItem) -> tuple[str, str, str]:
    combination = run_queue._selection_combination(item)
    assert combination is not None
    return combination


def _distribution(
    items: list[run_queue.QueueItem],
) -> tuple[Counter[str], Counter[str], Counter[str]]:
    concepts: Counter[str] = Counter()
    outcomes: Counter[str] = Counter()
    sample_domains: Counter[str] = Counter()
    for item in items:
        x_name, y_name, sample_domain = _combination(item)
        concepts[run_queue._concept_key(x_name)] += 1
        outcomes[y_name] += 1
        sample_domains[sample_domain] += 1
    return concepts, outcomes, sample_domains


def test_real_queue_diverse_selection_enforces_quotas_and_is_deterministic(
    tmp_path: Path,
) -> None:
    items = run_queue._read_queue(REAL_QUEUE)
    selected = run_queue._select_items(
        items,
        method="diverse",
        offset=0,
        limit=20,
        max_per_concept=3,
        max_per_outcome=3,
    )
    repeated = run_queue._select_items(
        items,
        method="diverse",
        offset=0,
        limit=20,
        max_per_concept=3,
        max_per_outcome=3,
    )

    shuffled_rows = REAL_QUEUE.read_text(encoding="utf-8").splitlines()
    random.Random(20260812).shuffle(shuffled_rows)
    shuffled_path = tmp_path / "shuffled.jsonl"
    shuffled_path.write_text("\n".join(shuffled_rows) + "\n", encoding="utf-8")
    shuffled = run_queue._select_items(
        run_queue._read_queue(shuffled_path),
        method="diverse",
        offset=0,
        limit=20,
        max_per_concept=3,
        max_per_outcome=3,
    )

    task_keys = [item.task_key for item in selected]
    assert task_keys == [item.task_key for item in repeated]
    assert task_keys == [item.task_key for item in shuffled]
    concepts, outcomes, _ = _distribution(selected)
    assert max(concepts.values()) <= 3
    assert max(outcomes.values()) <= 3
    # 真实队列只有 3 个概念，因此概念硬配额将本组上限压到 9 条。
    assert len(selected) == 9
    assert len(concepts) == 3
    assert len(outcomes) == 3


def test_real_historical_batches_exclude_executed_combinations() -> None:
    items = run_queue._read_queue(REAL_QUEUE)
    excluded_combinations = run_queue._load_excluded_combinations(
        HISTORICAL_BATCHES
    )
    candidates, excluded_count = run_queue._exclude_items(
        items,
        excluded_combinations,
    )
    selected = run_queue._select_items(
        candidates,
        method="diverse",
        offset=0,
        limit=20,
        max_per_concept=3,
        max_per_outcome=3,
    )

    assert excluded_count == 30
    assert all(_combination(item) not in excluded_combinations for item in selected)


def test_default_dry_run_is_byte_identical_to_real_queue_prefix() -> None:
    completed = subprocess.run(
        [
            sys.executable,
            str(PROJECT_ROOT / "scripts" / "run_queue.py"),
            str(REAL_QUEUE),
            "--limit",
            "20",
            "--dry-run",
        ],
        cwd=PROJECT_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    expected = "\n".join(
        REAL_QUEUE.read_text(encoding="utf-8").splitlines()[:20]
    ) + "\n"

    assert completed.stdout == expected
    assert "selected_count=20" in completed.stderr


def test_real_batch_report_adds_diversity_without_changing_multiplicity(
    tmp_path: Path,
) -> None:
    batch_path = HISTORICAL_BATCHES[-1] / "batch.jsonl"
    records = run_queue._load_results(batch_path)
    # batch.jsonl 入库，但每行的 run_dir 指向 runs/ 下的落盘 run，而运行产物
    # 不入版本控制。缺了它们，显著性统计只会数出 0，断言 (4, 0) 必然红——
    # 那是数据不在，不是逻辑坏了，所以跳过。
    if not any(
        (PROJECT_ROOT / record["run_dir"]).is_dir()
        for record in records
        if isinstance(record.get("run_dir"), str)
    ):
        pytest.skip("历史批次的 run 未落盘（runs/ 不入库）")
    task_keys = {
        record["task_key"]
        for record in records
        if isinstance(record.get("task_key"), str)
    }
    summary = run_queue._write_reports(
        out_dir=tmp_path,
        queue_path=REAL_QUEUE,
        records=records,
        task_keys=task_keys,
        excluded_count=30,
    )

    diversity = summary["batch_diversity"]
    assert diversity["concept_count"] == 3
    assert diversity["outcome_count"] == 2
    assert diversity["sample_domain_count"] == 2
    assert diversity["excluded_count"] == 30
    scopes = summary["batch_multiplicity"]["scopes"]
    assert (
        scopes["full_batch"]["raw_significant_count"],
        scopes["full_batch"]["surviving_count"],
    ) == (4, 0)
    assert scopes["by_x_sample_domain"]["surviving_count"] == 4
    assert scopes["by_y_sample_domain"]["surviving_count"] == 1
    readme = (tmp_path / "README.md").read_text(encoding="utf-8")
    assert "## 批次选取多样性与排除" in readme
    assert "| 被历史批次排除条数 | 30 |" in readme

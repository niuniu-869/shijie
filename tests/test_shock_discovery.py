from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from engine.scripts import discover_shocks
from shijie.discovery.acquire import SourceSnapshot, stage_raw_sources
from shijie.discovery.candidates import (
    CANDIDATE_COLUMNS,
    SourceDocument,
    extract_candidates_from_documents,
    phrase_rejection_reason,
)
from shijie.discovery.gates import (
    MIN_DISTINCT_CITIES,
    MIN_DISTINCT_TREATMENT_YEARS,
    evaluate_policy_gate,
)


REPO_ROOT = Path(__file__).resolve().parents[1]


def _snapshots() -> list[SourceSnapshot]:
    return [
        SourceSnapshot(
            url=f"https://example.gov.cn/batch-{index}",
            content=f"batch {index}\n".encode(),
            fetched_at="2026-08-10T00:00:00+00:00",
            status_code=200,
            truncated=False,
        )
        for index in range(1, 4)
    ]


def _records(staged, *, cities: int, years: tuple[int, ...]) -> list[dict[str, object]]:
    evidence = list(staged.evidence)
    rows = []
    for index in range(cities):
        item = evidence[index % len(evidence)]
        rows.append(
            {
                "city_normalized": f"城市{index + 1:02d}",
                "first_year_official": years[index % len(years)],
                "official_source": item["url"],
                "official_source_id": item["source_id"],
                "official_source_sha256": item["sha256"],
            }
        )
    return rows


def _candidate_frame(*, cities: int, raw_phrase: str) -> pd.DataFrame:
    records = [
        {
            "candidate_id": f"cand_test_{index + 1:03d}",
            "raw_phrase": raw_phrase,
            "city_normalized": f"城市{index + 1:03d}",
            "report_year": 2015,
            "stated_year": 2012,
            "sentence": f"本市推进{raw_phrase}。",
            "doc_id": f"gov:城市{index + 1:03d}:2015",
            "char_offset": 0,
            "phrase_offset": 4,
        }
        for index in range(cities)
    ]
    return pd.DataFrame.from_records(records, columns=CANDIDATE_COLUMNS)


def test_candidate_extraction_preserves_sentence_offsets_and_stated_year() -> None:
    text = "开头。\n本州2017年报告成功申报为2014年度国家智慧城市试点。"
    frame, stats = extract_candidates_from_documents(
        [
            SourceDocument(
                doc_id="gov:文山:2017",
                city="文山壮族苗族自治州",
                report_year=2017,
                text=text,
            )
        ]
    )

    assert stats.accepted == 1
    row = frame.iloc[0]
    assert row["city_normalized"] == "文山"
    assert row["report_year"] == 2017
    assert row["stated_year"] == 2014
    sentence = row["sentence"]
    offset = int(row["char_offset"])
    phrase_offset = int(row["phrase_offset"])
    assert text[offset : offset + len(sentence)] == sentence
    assert (
        sentence[phrase_offset : phrase_offset + len(row["raw_phrase"])]
        == row["raw_phrase"]
    )


@pytest.mark.parametrize(
    ("phrase", "reason"),
    [
        ("甲", "length_lt_2"),
        ("一二三四五六七八九十一二三", "length_gt_12"),
        ("1234", "numeric_only"),
        ("个省级试点", "garbage_prefix"),
        ("地承包试点", "garbage_prefix"),
        ("其改革示范", "garbage_prefix"),
        ("该先行区", "garbage_prefix"),
        ("等项目试点", "garbage_prefix"),
        ("上述综合改革", "garbage_prefix"),
        ("国家智慧城市试点", None),
    ],
)
def test_candidate_filter_has_fixed_garbage_rules(
    phrase: str,
    reason: str | None,
) -> None:
    assert phrase_rejection_reason(phrase) == reason


def test_candidate_extraction_printable_stats_include_reason_distribution() -> None:
    documents = [
        SourceDocument(
            doc_id="gov:甲:2020",
            city="甲市",
            report_year=2020,
            text="个试点。地示范。其先行区。上述综合改革。有效试点。",
        )
    ]
    frame, stats = extract_candidates_from_documents(documents)

    assert len(frame) == 1
    assert stats.discarded == 4
    assert stats.discarded_reasons == {"garbage_prefix": 4}
    assert "抽到 1 条、丢掉 4 条、丢弃原因分布" in stats.summary()


def test_gate_rejects_29_cities_with_numeric_shortfall(tmp_path: Path) -> None:
    staged = stage_raw_sources(tmp_path, "coverage_case", _snapshots())
    decision = evaluate_policy_gate(
        "候选政策",
        _records(staged, cities=29, years=(2012, 2013, 2014)),
        staged.root,
    )

    assert MIN_DISTINCT_CITIES == 30
    assert not decision.passed
    failure = next(item for item in decision.failures if item.criterion == "coverage")
    assert failure.observed == 29
    assert failure.required == 30
    assert failure.shortfall == 1
    assert "有官方年份的城市只有 29 个" in failure.message


def test_gate_rejects_two_treatment_years_with_numeric_shortfall(
    tmp_path: Path,
) -> None:
    staged = stage_raw_sources(tmp_path, "stagger_case", _snapshots())
    decision = evaluate_policy_gate(
        "候选政策",
        _records(staged, cities=30, years=(2012, 2013)),
        staged.root,
    )

    assert MIN_DISTINCT_TREATMENT_YEARS == 3
    assert not decision.passed
    failure = next(item for item in decision.failures if item.criterion == "staggering")
    assert failure.observed == 2
    assert failure.required == 3
    assert failure.shortfall == 1
    assert "2" in failure.message and "1" in failure.message


def test_gate_rejects_one_missing_official_source_with_count(tmp_path: Path) -> None:
    staged = stage_raw_sources(tmp_path, "source_case", _snapshots())
    rows = _records(staged, cities=30, years=(2012, 2013, 2014))
    rows[-1]["official_source"] = ""
    rows[-1]["official_source_id"] = ""
    rows[-1]["official_source_sha256"] = ""
    decision = evaluate_policy_gate("候选政策", rows, staged.root)

    assert not decision.passed
    failure = next(
        item for item in decision.failures if item.criterion == "verifiability"
    )
    assert failure.observed == 29
    assert failure.required == 30
    assert failure.shortfall == 1
    assert "29/30" in failure.message and "1" in failure.message
    assert "城市30" in failure.affected_items[0]


def test_phrase_contract_expands_full_candidate_table_to_50_cities(
    tmp_path: Path,
) -> None:
    raw_phrase = "新型农村社会养老保险试点"
    candidates = _candidate_frame(cities=50, raw_phrase=raw_phrase)
    official_source = "https://example.gov.cn/official-list"
    payload = {
        "policies": [
            {
                "policy_name": "新型农村社会养老保险试点",
                "raw_phrases": [raw_phrase],
                "official_source": official_source,
                "first_year_official_by_city": {},
                "default_first_year_official": 2012,
                "batch_by_city": {},
            }
        ]
    }
    root, rows, decisions = discover_shocks._finish(
        candidates=candidates,
        payload=payload,
        snapshots=[
            SourceSnapshot(
                url=official_source,
                content=b"official list fixture\n",
                fetched_at="2026-08-10T00:00:00+00:00",
                status_code=200,
                truncated=False,
            )
        ],
        out_root=tmp_path,
        max_policies=1,
        dry_run=False,
        publisher="测试发布机构",
        method="offline fixture",
    )

    stored = pd.read_csv(root / "tables" / "discovered_shocks.csv")
    assert len(rows) == 50
    assert stored["city_normalized"].nunique() == 50
    assert stored["coverage_city_count"].unique().tolist() == [50]
    assert stored["official_source_id"].unique().tolist() == ["source_001"]
    assert decisions["新型农村社会养老保险试点"].distinct_cities == 50


def test_raw_phrase_variants_merge_before_city_expansion(tmp_path: Path) -> None:
    first_phrase = "国市域社会治理现代化试点"
    second_phrase = "进市域社会治理现代化试点"
    first = _candidate_frame(cities=3, raw_phrase=first_phrase)
    second = _candidate_frame(cities=3, raw_phrase=second_phrase)
    second["candidate_id"] = [f"cand_variant_{index}" for index in range(3)]
    second["city_normalized"] = ["城市003", "城市004", "城市005"]
    second["report_year"] = 2016
    candidates = pd.concat([first, second], ignore_index=True)
    official_source = "https://example.gov.cn/governance-list"

    _, rows, _ = discover_shocks._finish(
        candidates=candidates,
        payload={
            "policies": [
                {
                    "policy_name": "全国市域社会治理现代化试点",
                    "raw_phrases": [first_phrase, second_phrase],
                    "official_source": official_source,
                    "first_year_official_by_city": {},
                    "default_first_year_official": 2012,
                    "batch_by_city": {},
                }
            ]
        },
        snapshots=[
            SourceSnapshot(
                url=official_source,
                content=b"governance list fixture\n",
                fetched_at="2026-08-10T00:00:00+00:00",
                status_code=200,
                truncated=False,
            )
        ],
        out_root=tmp_path,
        max_policies=1,
        dry_run=False,
        publisher="测试发布机构",
        method="offline fixture",
    )

    assert rows["city_normalized"].nunique() == 5
    overlap = rows.loc[rows["city_normalized"] == "城市003"].iloc[0]
    assert overlap["raw_phrase"] == first_phrase
    assert overlap["first_year_text"] == 2015


def test_gate_rejects_40_cities_when_only_12_have_official_years(
    tmp_path: Path,
) -> None:
    raw_phrase = "城市更新试点"
    candidates = _candidate_frame(cities=40, raw_phrase=raw_phrase)
    official_source = "https://example.gov.cn/partial-official-list"
    official_year_by_city = {
        f"城市{index + 1:03d}": (2012, 2013, 2014)[index % 3]
        for index in range(12)
    }
    _, rows, decisions = discover_shocks._finish(
        candidates=candidates,
        payload={
            "policies": [
                {
                    "policy_name": "城市更新试点",
                    "raw_phrases": [raw_phrase],
                    "official_source": official_source,
                    "first_year_official_by_city": official_year_by_city,
                    "default_first_year_official": None,
                    "batch_by_city": {},
                }
            ]
        },
        snapshots=[
            SourceSnapshot(
                url=official_source,
                content=b"partial official list fixture\n",
                fetched_at="2026-08-10T00:00:00+00:00",
                status_code=200,
                truncated=False,
            )
        ],
        out_root=tmp_path,
        max_policies=1,
        dry_run=False,
        publisher="测试发布机构",
        method="offline fixture",
    )
    decision = decisions["城市更新试点"]

    assert rows["first_year_official"].notna().sum() == 12
    assert decision.distinct_cities == 40
    assert decision.official_year_city_count == 12
    assert not decision.passed
    failure = next(item for item in decision.failures if item.criterion == "coverage")
    assert failure.observed == 12
    assert failure.required == 30
    assert failure.shortfall == 18
    assert "有官方年份的城市只有 12 个" in failure.message


def test_dry_run_vets_and_detects_raw_byte_tampering(tmp_path: Path) -> None:
    env = os.environ.copy()
    env.pop("DEEPSEEK_API_KEY", None)
    run = subprocess.run(
        [
            str(REPO_ROOT / ".venv" / "bin" / "python"),
            str(REPO_ROOT / "engine" / "scripts" / "discover_shocks.py"),
            "--dry-run",
            "--out-root",
            str(tmp_path),
            "--max-policies",
            "1",
        ],
        cwd=REPO_ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    assert "不一致率=" in run.stdout
    acquisition_line = next(
        line for line in run.stdout.splitlines() if line.startswith("acquisition_dir=")
    )
    acquisition_dir = Path(acquisition_line.split("=", 1)[1])
    manifest = json.loads((acquisition_dir / "manifest.json").read_text())
    assert manifest["dry_run"] is True

    differences = pd.read_csv(acquisition_dir / "tables" / "year_differences.csv")
    assert len(differences) == 1
    assert {"first_year_text", "first_year_official", "year_mismatch"}.issubset(
        differences.columns
    )
    assert "official_source_id" in differences.columns

    vet_command = [
        str(REPO_ROOT / ".venv" / "bin" / "python"),
        str(REPO_ROOT / "engine" / "scripts" / "vet_dataset.py"),
        str(acquisition_dir),
    ]
    before = subprocess.run(
        vet_command,
        cwd=REPO_ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert before.returncode == 0, before.stdout + before.stderr

    raw_path = next((acquisition_dir / "raw").iterdir())
    original = raw_path.read_bytes()
    raw_path.write_bytes(bytes([original[0] ^ 1]) + original[1:])
    after = subprocess.run(
        vet_command,
        cwd=REPO_ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert after.returncode != 0
    assert "sha256 不一致" in after.stdout

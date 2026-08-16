from __future__ import annotations

import json
import sqlite3
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from shijie.adjudicate.oracle_store import OracleStore
from shijie.connectors.profile import registered_profile_column_names
from shijie.findings.store import KnownFinding, KnownFindingsStore
from shijie.taskgen.auto_enum import (
    FAMILY_PATH,
    AutoEnumTaskGenerator,
    build_auto_enum_environment,
)


def _source_environment(root: Path) -> dict[str, str]:
    data_root = root / "linked_sources"
    gov_dir = data_root / "gov_report"
    gov_dir.mkdir(parents=True)
    panel_path = data_root / "firm_year_panel.parquet"
    mda_path = data_root / "mda.sqlite3"
    gov_path = gov_dir / "government_reports_cleaned_2002_2025_fixed.db"

    rng = np.random.default_rng(20260811)
    cities = [f"测试{index:02d}市" for index in range(50)]
    panel_rows: list[dict[str, object]] = []
    mda_rows: list[tuple[str, int, str, int]] = []
    gov_rows: list[tuple[str, int, str]] = []

    for city_index, city in enumerate(cities):
        for year in range(2009, 2023):
            digital_mentions = 1 + (city_index * 3 + year) % 5
            green_mentions = 1 + (city_index + year * 2) % 4
            innovation_mentions = 1 + (city_index * 2 + year * 3) % 3
            content = (
                "数字经济" * digital_mentions
                + "绿色低碳" * green_mentions
                + "专精特新" * innovation_mentions
                + " 稳增长促就业" * 40
            )
            gov_rows.append((city, year, content))

        for firm_index in range(24):
            firm_id = f"{city_index + 1:02d}{firm_index:04d}"
            industry = ("C", "I", "J")[firm_index % 3]
            firm_effect = (firm_index - 11.5) * 0.001
            for year in range(2010, 2024):
                exposure = 1 + (city_index * 3 + year - 1) % 5
                concepts = []
                if (firm_index + city_index + year + exposure) % 4 != 0:
                    concepts.append("数字经济与智能制造")
                if (firm_index * 2 + city_index + year) % 5 != 0:
                    concepts.append("绿色低碳")
                if (firm_index + city_index * 2 + year) % 3 != 0:
                    concepts.append("专精特新与技术创新")
                mda_text = "。".join(concepts) or "公司坚持稳健经营"
                mda_chars = 34_000 if (firm_index + year) % 7 == 0 else 8_000
                mda_rows.append((firm_id, year, mda_text, mda_chars))
                panel_rows.append(
                    {
                        "firm_id": firm_id,
                        "year": year,
                        "city_id": city,
                        "province": f"测试省{city_index % 5}",
                        "industry": industry,
                        "industry_name": {
                            "C": "制造业",
                            "I": "信息技术服务业",
                            "J": "金融业",
                        }[industry],
                        "is_financial": industry == "J",
                        "asset_growth": (
                            0.006 * exposure
                            + firm_effect
                            + 0.001 * (year - 2010)
                            + rng.normal(0.0, 0.012)
                        ),
                        "roa": 0.03 + firm_effect + rng.normal(0.0, 0.007),
                        "roe": 0.06 + firm_effect + rng.normal(0.0, 0.012),
                        "leverage": (
                            0.35
                            + 0.005 * (city_index % 6)
                            + rng.normal(0.0, 0.018)
                        ),
                        "intangible_ratio": 0.04 + rng.normal(0.0, 0.005),
                        "net_assets_ps": (
                            3.0 + 0.08 * firm_index + rng.normal(0.0, 0.08)
                        ),
                        "revenue_ps": (
                            2.0 + 0.12 * firm_index + 0.03 * (year - 2010)
                        ),
                    }
                )

    pd.DataFrame(panel_rows).to_parquet(panel_path, index=False)
    with sqlite3.connect(mda_path) as connection:
        connection.execute(
            "CREATE TABLE mda_reports "
            "(symbol TEXT, year INTEGER, mda_text TEXT, mda_chars INTEGER)"
        )
        connection.executemany("INSERT INTO mda_reports VALUES (?, ?, ?, ?)", mda_rows)
    with sqlite3.connect(gov_path) as connection:
        connection.execute(
            "CREATE TABLE city_reports (city_name TEXT, year INTEGER, content TEXT)"
        )
        connection.execute(
            "CREATE TABLE province_reports "
            "(province_name TEXT, year INTEGER, content TEXT)"
        )
        connection.executemany(
            "INSERT INTO city_reports VALUES (?, ?, ?)",
            gov_rows,
        )

    return {
        "SHIJIE_MDA_DB": str(mda_path),
        "SHIJIE_GOV_REPORT_DIR": str(gov_dir),
        "SHIJIE_FIRM_PANEL_PARQUET": str(panel_path),
        "SHIJIE_CACHE_DIR": str(root / "cache"),
    }


def _ranking_source_environment(root: Path) -> dict[str, str]:
    environment = _source_environment(root)
    gov_path = (
        Path(environment["SHIJIE_GOV_REPORT_DIR"])
        / "government_reports_cleaned_2002_2025_fixed.db"
    )
    with sqlite3.connect(gov_path) as connection:
        reports = connection.execute(
            "SELECT city_name, year FROM city_reports"
        ).fetchall()
        updates = []
        for city, year in reports:
            city_index = int(str(city)[2:4])
            content = (
                "数字经济" * ((city_index * 3 + year) % 5)
                + "绿色低碳" * ((city_index + year * 2) % 4)
                + "专精特新" * ((city_index * 2 + year * 3) % 3)
                + " 稳增长促就业" * 40
            )
            updates.append((content, city, year))
        connection.executemany(
            "UPDATE city_reports SET content = ? WHERE city_name = ? AND year = ?",
            updates,
        )

    panel_path = Path(environment["SHIJIE_FIRM_PANEL_PARQUET"])
    panel = pd.read_parquet(panel_path)
    firm_index = panel["firm_id"].astype(str).str[-4:].astype(int)
    industry = firm_index.mod(4).map({0: "C", 1: "C", 2: "I", 3: "J"})
    panel["industry"] = industry
    panel["industry_name"] = industry.map(
        {"C": "制造业", "I": "信息技术服务业", "J": "金融业"}
    )
    panel["is_financial"] = industry.eq("J")
    panel.to_parquet(panel_path, index=False)
    return environment


@pytest.fixture(scope="module")
def auto_enum_source_environment(
    tmp_path_factory: pytest.TempPathFactory,
) -> dict[str, str]:
    environment = _source_environment(tmp_path_factory.mktemp("auto_enum_sources"))
    monkeypatch = pytest.MonkeyPatch()
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    yield environment
    monkeypatch.undo()


@pytest.fixture(scope="module")
def enumerated_queue(
    tmp_path_factory: pytest.TempPathFactory,
    auto_enum_source_environment: dict[str, str],
) -> tuple[object, list[dict[str, object]], dict[str, object], Path]:
    del auto_enum_source_environment
    root = tmp_path_factory.mktemp("auto_enum")
    connector, generator = build_auto_enum_environment(seed=42)
    destination, rows, stats = generator.write_queue(
        "baseline",
        queue_dir=root,
    )
    return connector, rows, stats, destination


@pytest.fixture(scope="module")
def ranking_queue(
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[object, list[dict[str, object]], dict[str, object]]:
    from shijie.connectors.linked.connector import LinkedDiscourseConnector

    root = tmp_path_factory.mktemp("auto_enum_ranking_sources")
    environment = _ranking_source_environment(root)
    connector = LinkedDiscourseConnector(
        panel_path=environment["SHIJIE_FIRM_PANEL_PARQUET"],
        mda_db=environment["SHIJIE_MDA_DB"],
        gov_dir=environment["SHIJIE_GOV_REPORT_DIR"],
        cache_dir=root / "cache",
    )
    generator = AutoEnumTaskGenerator(FAMILY_PATH, connector, seed=42)
    rows, stats = generator.enumerate_queue_rows()
    return connector, rows, stats


def test_queue_contract_only_uses_registered_columns(
    enumerated_queue: tuple[object, list[dict[str, object]], dict[str, object], Path],
) -> None:
    _, rows, stats, destination = enumerated_queue
    assert destination.is_file()
    assert rows
    assert stats["raw_combinations"] > len(rows)
    assert stats["template_counts"]["staggered_did"] == 0

    registered = registered_profile_column_names()
    expected_fields = {
        "task_key",
        "source",
        "connector",
        "generator",
        "generator_params",
        "seed",
        "prescreen",
        "rank_score",
        "question_zh",
    }
    for row in rows:
        assert set(row) == expected_fields
        assert row["source"] == "taskgen_auto"
        assert row["connector"] == "auto_enum"
        assert "max_dominant_share" in row["prescreen"]
        params = row["generator_params"]
        assert params["x"] in registered
        assert params["y"] in registered
        assert params["window"] == {"pre_years": 3, "post_years": 1}


def test_top_ten_are_not_a_single_treatment_scan(
    ranking_queue: tuple[object, list[dict[str, object]], dict[str, object]],
) -> None:
    _, rows, stats = ranking_queue
    top_ten = rows[:10]
    treatment_counts = Counter(
        row["generator_params"]["x"] for row in top_ten
    )

    assert len(top_ten) == 10
    assert stats["accepted_before_limit"] == 243
    assert stats["queued"] == 243
    assert len(treatment_counts) >= 3
    assert max(treatment_counts.values()) < 9


def test_same_treatment_domain_ranks_outcomes_differently(
    ranking_queue: tuple[object, list[dict[str, object]], dict[str, object]],
) -> None:
    _, rows, _ = ranking_queue
    params = rows[0]["generator_params"]
    scores = {
        row["rank_score"]
        for row in rows
        if row["generator_params"]["x"] == params["x"]
        and row["generator_params"]["sample_domain"]
        == params["sample_domain"]
    }

    assert len(scores) > 1


def test_count_rescaling_does_not_change_concept_ranking(
    ranking_queue: tuple[object, list[dict[str, object]], dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector, original_rows, _ = ranking_queue
    original_fetch_panel = connector.fetch_panel

    def fetch_scaled_panel(**kwargs: object) -> object:
        result = original_fetch_panel(**kwargs)
        result.df = result.df.copy()
        column = "gov_digital_technology_count"
        if column in result.df:
            result.df[column] = result.df[column] * 1_000
        return result

    monkeypatch.setattr(connector, "fetch_panel", fetch_scaled_panel)
    generator = AutoEnumTaskGenerator(FAMILY_PATH, connector, seed=42)
    scaled_rows, _ = generator.enumerate_queue_rows()
    target_x = {
        "gov_digital_technology_says",
        "gov_digital_technology_count",
        "gov_digital_technology_per_10k",
    }

    def concept_ranking(rows: list[dict[str, object]]) -> list[tuple[str, float]]:
        selected = [
            row
            for row in rows
            if row["generator_params"]["x"] in target_x
            and row["generator_params"]["y"] == "roa"
            and row["generator_params"]["sample_domain"] == "all"
        ]
        assert len(selected) == 3
        return [
            (row["generator_params"]["x"], row["rank_score"])
            for row in sorted(
                selected,
                key=lambda row: (-row["rank_score"], row["task_key"]),
            )
        ]

    assert concept_ranking(scaled_rows) == concept_ranking(original_rows)


def test_novelty_store_removes_actual_head_row_only(
    enumerated_queue: tuple[object, list[dict[str, object]], dict[str, object], Path],
    tmp_path: Path,
) -> None:
    connector, original_rows, _, _ = enumerated_queue
    head = original_rows[0]
    params = head["generator_params"]
    finding = KnownFinding(
        finding_id="test_actual_queue_head",
        x_concept=f"  {params['x'].upper()}  ",
        y_concept=f"  {params['y'].upper()}  ",
        direction="null",
        condition="测试注入",
        condition_dims=[],
        population=f"  {params['sample_domain'].upper()}  ",
        period=(2010, 2023),
        source="TEST",
        strength="test",
        notes="仅用于验证自动枚举的新颖性去重行为",
    )
    findings_path = tmp_path / "known_findings.yaml"
    findings_path.write_text(
        yaml.safe_dump(
            [finding.model_dump(mode="json")],
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    generator = AutoEnumTaskGenerator(
        FAMILY_PATH,
        connector,
        seed=42,
        findings_store=KnownFindingsStore(findings_path),
    )
    _, rerun_rows, stats = generator.write_queue(
        "with_novelty",
        queue_dir=tmp_path,
    )

    assert head["task_key"] not in {row["task_key"] for row in rerun_rows}
    assert stats["rejected"]["novelty"] == 1
    assert len(rerun_rows) == len(original_rows) - 1
    assert rerun_rows == [
        row for row in original_rows if row["task_key"] != head["task_key"]
    ]


def test_queue_is_byte_deterministic(
    enumerated_queue: tuple[object, list[dict[str, object]], dict[str, object], Path],
    tmp_path: Path,
) -> None:
    connector, _, _, _ = enumerated_queue
    generator = AutoEnumTaskGenerator(FAMILY_PATH, connector, seed=42)
    first, _, _ = generator.write_queue("first", queue_dir=tmp_path)
    second, _, _ = generator.write_queue("second", queue_dir=tmp_path)
    assert first.read_bytes() == second.read_bytes()


def test_small_queue_rows_include_fixed_window(
    enumerated_queue: tuple[object, list[dict[str, object]], dict[str, object], Path],
) -> None:
    connector, _, _, _ = enumerated_queue
    generator = AutoEnumTaskGenerator(FAMILY_PATH, connector, seed=42)
    rows, _ = generator.enumerate_queue_rows(limit=5)

    assert len(rows) == 5
    assert all(
        row["generator_params"]["window"] == {"pre_years": 3, "post_years": 1}
        for row in rows
    )


def test_task_keys_match_real_from_params_ids(
    enumerated_queue: tuple[object, list[dict[str, object]], dict[str, object], Path],
    tmp_path: Path,
) -> None:
    _, rows, _, _ = enumerated_queue
    for index, row in enumerate(rows[:3]):
        _, generator = build_auto_enum_environment(seed=row["seed"])
        generator.run_id = f"dryrun_{index}"
        generator.oracle_store = OracleStore(tmp_path / "oracle")
        bundle = generator.from_params(row["generator_params"], track="real")
        assert bundle.public.task_id == row["task_key"]


def test_task_slice_covers_dataset_profile(
    enumerated_queue: tuple[object, list[dict[str, object]], dict[str, object], Path],
    tmp_path: Path,
) -> None:
    connector, rows, _, _ = enumerated_queue
    generator = AutoEnumTaskGenerator(FAMILY_PATH, connector, seed=42)
    generator.run_id = "panel_coverage"
    generator.oracle_store = OracleStore(tmp_path / "oracle")
    params = rows[0]["generator_params"]
    bundle = generator.from_params(params, track="real")
    panel = generator.data_slices[bundle.public.task_id]
    assert not panel.empty
    assert bundle.public.data_scope.year_range == (
        int(panel["year"].min()),
        int(panel["year"].max()),
    )
    assert {params["x"], params["y"], "city_id"} <= set(panel)
    profile_columns = {column.name for column in connector.dataset_profile().columns}
    assert profile_columns <= set(panel.columns)


def test_written_jsonl_matches_returned_rows(
    enumerated_queue: tuple[object, list[dict[str, object]], dict[str, object], Path],
) -> None:
    _, rows, _, destination = enumerated_queue
    written = [
        json.loads(line)
        for line in destination.read_text(encoding="utf-8").splitlines()
    ]
    assert written == rows

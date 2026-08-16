from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from shijie.adjudicate.oracle_store import OracleStore
from shijie.connectors.mock.connector import MockConnector
from shijie.connectors.mock.panelgen import generate_mock_data
from shijie.core.schemas import EffectType
from shijie.taskgen.registry import TaskGenerator
from shijie.taskgen.scenarios import (
    GATE_C_SCENARIOS,
    STRONG_CONFOUNDING,
    WEAK_CONFOUNDING,
    ScenarioSpec,
    axis_coverage,
    inject_scenario,
    load_private_record,
)


ROOT = Path(__file__).parents[1]
FAMILY_PATH = ROOT / "tasks" / "families" / "policy_concept_adoption.yaml"


def _mini_panel() -> pd.DataFrame:
    years = np.arange(2015, 2024)
    cities = [f"C{index:03d}" for index in range(24)]
    rows = []
    for city_index, city_id in enumerate(cities):
        for firm_offset in range(3):
            firm_id = f"F{city_index:03d}{firm_offset}"
            for year in years:
                rows.append(
                    {
                        "firm_id": firm_id,
                        "city_id": city_id,
                        "year": int(year),
                        "size": 10.0 + firm_offset + 0.02 * (year - 2015),
                        "rd_intensity": 0.1 + 0.01 * city_index,
                    }
                )
    return pd.DataFrame(rows)


def test_each_axis_level_has_redundant_coverage() -> None:
    coverage = axis_coverage()

    assert len(GATE_C_SCENARIOS) == 6
    assert all(count >= 2 for levels in coverage.values() for count in levels.values())


def test_scenario_id_is_stable_and_parameter_sensitive() -> None:
    base = ScenarioSpec("event", "weak", "positive", "aligned")

    assert base.scenario_id == ScenarioSpec(
        "event", "weak", "positive", "aligned"
    ).scenario_id
    variants = (
        replace(base, exposure="continuous"),
        replace(base, confounding="strong"),
        replace(base, effect_type="zero"),
        replace(base, timing="staggered"),
        replace(base, effect_size=0.41),
        replace(base, noise_sd=0.36),
    )
    assert all(item.scenario_id != base.scenario_id for item in variants)
    assert len({item.scenario_id for item in GATE_C_SCENARIOS}) == len(
        GATE_C_SCENARIOS
    )


def test_exposure_and_timing_shapes_are_distinct() -> None:
    panel = _mini_panel()
    event = inject_scenario(
        panel,
        ScenarioSpec("event", "weak", "positive", "aligned"),
        seed=11,
    ).panel_with_y
    continuous = inject_scenario(
        panel,
        ScenarioSpec("continuous", "strong", "zero", "staggered"),
        seed=13,
    ).panel_with_y

    assert set(event["treated_post"].unique()) <= {0.0, 1.0}
    assert event["event_year"].dropna().nunique() == 1
    assert continuous["treated_post"].between(0.0, 1.0).all()
    assert continuous["treated_post"].between(0.0, 1.0, inclusive="neither").any()
    assert continuous["event_year"].dropna().nunique() >= 2


@pytest.fixture(scope="module")
def connector(tmp_path_factory: pytest.TempPathFactory) -> MockConnector:
    data_dir = tmp_path_factory.mktemp("scenario_mock")
    generate_mock_data(seed=42, out=data_dir)
    return MockConnector(data_dir)


def test_scenario_parameters_stay_out_of_public_task(
    connector: MockConnector,
    tmp_path: Path,
) -> None:
    family = yaml.safe_load(FAMILY_PATH.read_text(encoding="utf-8"))
    generator = TaskGenerator(family, connector, seed=23)
    generator.run_id = "run_scenarios_test"
    generator.oracle_store = OracleStore(tmp_path / "private_store")

    bundles = generator.sample_scenarios(1)

    assert len(bundles) == len(GATE_C_SCENARIOS)
    for bundle in bundles:
        public_text = json.dumps(
            bundle.public.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
        ).casefold()
        assert "scenario" not in public_text
        assert str(WEAK_CONFOUNDING) not in public_text
        assert str(STRONG_CONFOUNDING) not in public_text
        record = load_private_record(
            generator.oracle_store.root,
            generator.run_id,
            bundle.public.task_id,
        )
        assert record.scenario_id in {
            item.scenario_id for item in GATE_C_SCENARIOS
        }
        assert record.parameters["confounding_strength"] in {
            WEAK_CONFOUNDING,
            STRONG_CONFOUNDING,
        }
        assert bundle.private.truth is not None
        assert bundle.private.truth.effect_type in {
            EffectType.POSITIVE,
            EffectType.ZERO,
        }

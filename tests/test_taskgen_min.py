from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from shijie.adjudicate.oracle_store import OracleStore
from shijie.connectors.mock.connector import MockConnector
from shijie.connectors.mock.panelgen import generate_mock_data
from shijie.core.schemas import EffectType, Track
from shijie.service.private_store import private_store_root
from shijie.taskgen.registry import TaskGenerator, TruthMix


FAMILY_PATH = (
    Path(__file__).parents[1]
    / "tasks"
    / "families"
    / "policy_concept_adoption.yaml"
)


@pytest.fixture(scope="module")
def family() -> dict[str, object]:
    return yaml.safe_load(FAMILY_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def connector(tmp_path_factory: pytest.TempPathFactory) -> MockConnector:
    data_dir = tmp_path_factory.mktemp("taskgen_mock")
    generate_mock_data(seed=42, out=data_dir)
    return MockConnector(data_dir)


def _mix() -> TruthMix:
    return TruthMix(
        positive=0.5,
        zero=0.5,
        heterogeneous=0.0,
        unidentified=0.0,
        traps={},
    )


def test_family_schema_full(family: dict[str, object]) -> None:
    assert family == {
        "family_id": "policy_concept_adoption",
        "title": "政府工作报告提出的概念 X 是否在企业落地",
        "params": {
            "concept": {
                "type": "enum",
                "values": [
                    "ai",
                    "digital_economy",
                    "zhuanjingtexin",
                    "green_transition",
                    "carbon_neutral",
                    "new_quality_productivity",
                ],
            },
            "policy_batch": {
                "type": "enum",
                "values": [
                    "batch_2019",
                    "batch_2020",
                    "batch_2021",
                    "all_batches",
                ],
            },
            "window": {
                "type": "struct",
                "fields": {
                    "pre_years": "int(2..5)",
                    "post_years": "int(1..4)",
                },
            },
            "subgroup": {
                "type": "struct",
                "fields": {
                    "industry_scope": "enum[non_tech, manufacturing, services, all]",
                    "size_tercile": "enum[small, mid, large, all]",
                    "ownership": "enum[soe, private, all]",
                },
            },
            "outcome_layer": {
                "type": "enum",
                "values": ["discourse", "adoption", "discourse_vs_adoption"],
            },
        },
    }


def test_public_no_truth_leak(
    family: dict[str, object], connector: MockConnector, tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    bundles = TaskGenerator(family, connector, seed=17).sample_truth(2, _mix())

    for bundle in bundles:
        serialized = bundle.public.model_dump_json().lower()
        for forbidden in ("track", "truth", "dgp", "beta", "trap"):
            assert forbidden not in serialized


def test_deterministic_task_id(
    family: dict[str, object], connector: MockConnector, tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    first = TaskGenerator(family, connector, seed=23).sample_truth(2, _mix())
    second = TaskGenerator(family, connector, seed=23).sample_truth(2, _mix())

    assert [bundle.public.task_id for bundle in first] == [
        bundle.public.task_id for bundle in second
    ]
    assert [bundle.private.truth.inject_fingerprint for bundle in first] == [
        bundle.private.truth.inject_fingerprint for bundle in second
    ]


def test_issued_at_uses_current_wall_clock(
    family: dict[str, object], connector: MockConnector, tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    started = datetime.now(UTC)
    bundle = TaskGenerator(family, connector, seed=29).sample_truth(1, _mix())[0]
    finished = datetime.now(UTC)

    assert started <= bundle.public.issued_at <= finished


def test_positive_zero_types(
    family: dict[str, object], connector: MockConnector, tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    bundles = TaskGenerator(family, connector, seed=31).sample_truth(2, _mix())

    assert len(bundles) == 2
    assert {bundle.private.truth.effect_type for bundle in bundles} == {
        EffectType.POSITIVE,
        EffectType.ZERO,
    }


def test_private_to_oracle_store(
    family: dict[str, object], connector: MockConnector, tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHIJIE_PRIVATE_STORE_ROOT", str(tmp_path / "private_store"))
    generator = TaskGenerator(family, connector, seed=47)
    bundle = generator.sample_truth(1, TruthMix(positive=1.0, zero=0.0))[0]

    loaded = OracleStore(private_store_root()).load_private(
        generator.run_id,
        bundle.public.task_id,
    )
    assert loaded == bundle.private
    assert loaded.track is Track.TRUTH
    assert json.loads(bundle.public.model_dump_json()).get("track") is None

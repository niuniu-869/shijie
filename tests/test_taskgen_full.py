from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest
import yaml

from shijie.connectors.mock.connector import MockConnector
from shijie.connectors.mock.panelgen import generate_mock_data
from shijie.core.schemas import EffectType, Track, TrapType
from shijie.taskgen.registry import TaskGenerator, TruthMix


ROOT = Path(__file__).parents[1]
FAMILY_PATH = ROOT / "tasks" / "families" / "policy_concept_adoption.yaml"
TRUTH_MIX_PATH = ROOT / "configs" / "truth_mix.yaml"
PUBLIC_FORBIDDEN_TERMS = ("track", "truth", "dgp", "oracle")


@pytest.fixture(scope="module")
def family() -> dict[str, object]:
    return yaml.safe_load(FAMILY_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def connector(tmp_path_factory: pytest.TempPathFactory) -> MockConnector:
    data_dir = tmp_path_factory.mktemp("taskgen_full_mock")
    generate_mock_data(seed=42, out=data_dir)
    return MockConnector(data_dir)


@pytest.fixture
def generator(
    family: dict[str, object],
    connector: MockConnector,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> TaskGenerator:
    monkeypatch.chdir(tmp_path)
    return TaskGenerator(family, connector, seed=3303)


def test_grid_count_over_ten_thousand(
    generator: TaskGenerator,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # 架构 §2.2 公式把 subgroup 写成 4x3x3；YAML 实际为 4x4x3。
    grid_count = sum(1 for _ in generator.iter_params())

    with capsys.disabled():
        print(f"真实参数组合数: {grid_count}")
    assert grid_count >= 10_000


def test_mixed_batch_no_leak(generator: TaskGenerator) -> None:
    real = generator.sample_real(3)
    truth = generator.sample_truth(
        3,
        TruthMix(
            positive=1.0,
            zero=1.0,
            heterogeneous=1.0,
            unidentified=0.0,
            traps={},
        ),
    )

    issued = generator.mix_public(real, truth)
    serialized = json.dumps(
        [task.model_dump(mode="json") for task in issued],
        ensure_ascii=False,
        sort_keys=True,
    ).casefold()

    assert len(issued) == 6
    assert {task.task_id for task in issued} == {
        bundle.public.task_id for bundle in [*real, *truth]
    }
    assert all(bundle.private.track is Track.REAL for bundle in real)
    assert all(bundle.private.truth is None for bundle in real)
    for term in PUBLIC_FORBIDDEN_TERMS:
        assert term not in serialized


def test_truthmix_all_types(generator: TaskGenerator) -> None:
    raw_mix = yaml.safe_load(TRUTH_MIX_PATH.read_text(encoding="utf-8"))
    bundles = generator.sample_truth(20, TruthMix.model_validate(raw_mix))
    recipe_counts = Counter(
        bundle.private.truth.trap_type.value
        if bundle.private.truth.trap_type is not None
        else bundle.private.truth.effect_type.value
        for bundle in bundles
    )

    assert recipe_counts == Counter(
        {
            EffectType.POSITIVE.value: 4,
            EffectType.ZERO.value: 4,
            EffectType.HETEROGENEOUS.value: 3,
            EffectType.UNIDENTIFIED.value: 3,
            TrapType.WRONG_MERGE.value: 1,
            TrapType.FUTURE_LEAKAGE.value: 1,
            TrapType.WRONG_TIMING.value: 1,
            TrapType.POST_TREATMENT_CONTROL.value: 1,
            TrapType.PURE_NOISE.value: 1,
            TrapType.PRIOR_ADVERSARIAL.value: 1,
        }
    )


def test_from_params_onsite(generator: TaskGenerator) -> None:
    params = {
        "concept": "ai",
        "policy_batch": "batch_2020",
        "window": {"pre_years": 3, "post_years": 2},
        "subgroup": {
            "industry_scope": "non_tech",
            "size_tercile": "all",
            "ownership": "private",
        },
        "outcome_layer": "discourse_vs_adoption",
    }

    bundle = generator.from_params(params, track="real")
    serialized = bundle.public.model_dump_json().casefold()

    assert bundle.public.params == params
    assert bundle.private.track is Track.REAL
    assert bundle.private.truth is None
    for term in PUBLIC_FORBIDDEN_TERMS:
        assert term not in serialized

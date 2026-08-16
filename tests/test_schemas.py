import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from shijie.core.schemas import (
    Claim,
    ClaimDraft,
    DataManifest,
    DiagResult,
    EstimateResult,
    EventType,
    IdeaCard,
    LedgerEntry,
    Problem,
    RunLimits,
    Scorecard,
    Spec,
    TaskBundle,
    TaskPrivate,
    TaskPublic,
    TruthLabel,
    Verdict,
)


SCHEMA_MODELS = (
    Problem,
    TaskPublic,
    TaskPrivate,
    TruthLabel,
    TaskBundle,
    Spec,
    Claim,
    ClaimDraft,
    Verdict,
    LedgerEntry,
    Scorecard,
    DataManifest,
    EstimateResult,
    DiagResult,
    IdeaCard,
    RunLimits,
)


def _estimate_result() -> dict[str, object]:
    return {
        "beta": 0.08,
        "se": 0.02,
        "ci": [0.04, 0.12],
        "p": 0.001,
        "p_adjusted": 0.004,
        "n": 8214,
        "method": "feols_crv1",
    }


def _claim_kwargs(
    verdict_value: str,
    *,
    conditional_on: list[str] | None = None,
    cannot_identify_reason: str | None = None,
) -> dict[str, object]:
    return {
        "claim_id": "c_0002",
        "task_id": "t_20260801_0031",
        "version": 1,
        "status": "finalized",
        "prereg": {
            "hypothesis": "政策提升采用水平",
            "x_concept": "policy",
            "y_concept": "adoption",
            "expected_direction": "positive",
            "planned_design": "staggered_did_event_study",
            "planned_main_spec": "firm+year FE, cluster city",
            "planned_diagnostics": ["pre_trend", "placebo"],
            "registered_at_seq": 96,
        },
        "spec_path": ["s_0001"],
        "main_spec_id": "s_0001",
        "result": {
            "verdict_value": verdict_value,
            "effect_estimate": _estimate_result(),
            "conditional_on": conditional_on,
            "cannot_identify_reason": cannot_identify_reason,
            "caveats": [],
        },
        "level_claimed": "L1",
        "diagnostics_ref": ["d_pre_trend_01"],
        "speccurve_ref": "sc_01",
        "novelty": {
            "match_type": "extends",
            "nearest": ["kf_0009"],
            "note": "子群差异为新增",
        },
        "history": ["sha256:v1"],
    }


def _claim_draft_kwargs(
    verdict_value: str,
    *,
    conditional_on: list[str] | None = None,
    cannot_identify_reason: str | None = None,
) -> dict[str, object]:
    return {
        "claim_id": "c_0002",
        "verdict_value": verdict_value,
        "level": "L1",
        "result": {
            "effect_estimate": _estimate_result(),
            "conditional_on": conditional_on,
            "cannot_identify_reason": cannot_identify_reason,
        },
        "caveats": [],
    }


def test_claim_requires_conditional_on() -> None:
    with pytest.raises(ValidationError):
        Claim(**_claim_kwargs("conditional"))

    with pytest.raises(ValidationError):
        ClaimDraft(**_claim_draft_kwargs("conditional"))


def test_cannot_identify_requires_reason() -> None:
    with pytest.raises(ValidationError):
        Claim(**_claim_kwargs("cannot_identify"))

    with pytest.raises(ValidationError):
        ClaimDraft(**_claim_draft_kwargs("cannot_identify"))


def test_idea_card_requires_pre_result_origin() -> None:
    payload = {
        "idea_id": "idea_0123456789ab",
        "motivation": "地方政府创新议程可能对应企业经营变化",
        "population": "全部非金融上市公司",
        "contribution": "区分政府话语与企业盈利之间的同期关系",
        "falsification": "主回归方向不符或 p 不小于 0.05",
        "idea_source": "数据画像、构念说明与单变量覆盖率",
        "created_without_joint_xy_access": True,
    }

    card = IdeaCard.model_validate(payload)
    assert card.idea_id == payload["idea_id"]

    payload["created_without_joint_xy_access"] = False
    with pytest.raises(ValidationError):
        IdeaCard.model_validate(payload)


def test_ledger_entry_fields() -> None:
    timestamp = datetime(2026, 8, 1, 10, 22, 31, 512000, tzinfo=UTC)
    entry = LedgerEntry(
        seq=118,
        ts=timestamp,
        run_id="run_20260801_a3f2",
        task_id="t_20260801_0031",
        actor="agent",
        event=EventType.SPEC,
        payload={"spec": {"spec_id": "s_0007"}},
        payload_hash="sha256:9f2c",
        prev_hash="sha256:77ab",
        entry_hash="sha256:c41d",
    )

    assert set(LedgerEntry.model_fields) == {
        "seq",
        "ts",
        "run_id",
        "task_id",
        "actor",
        "event",
        "payload",
        "payload_hash",
        "prev_hash",
        "entry_hash",
    }
    assert isinstance(entry.seq, int)
    assert entry.ts == timestamp
    assert entry.event is EventType.SPEC
    assert isinstance(entry.payload, dict)
    assert all(
        isinstance(value, str)
        for value in (
            entry.run_id,
            entry.task_id,
            entry.actor,
            entry.payload_hash,
            entry.prev_hash,
            entry.entry_hash,
        )
    )


@pytest.mark.parametrize("private_field", ["track", "truth"])
def test_task_public_forbids_private_fields(private_field: str) -> None:
    task = {
        "task_id": "t_20260801_0031",
        "family_id": "policy_concept_adoption",
        "issued_at": "2026-08-01T09:00:00Z",
        "question": "政策是否推动企业采用？",
        "params": {},
        "data_scope": {
            "tables": ["firm_year_panel"],
            "year_range": [2015, 2023],
        },
        "budget": {"max_steps": 60, "max_revisions": 3},
        private_field: None,
    }

    with pytest.raises(ValidationError):
        TaskPublic(**task)


# 2026-08-10 v1.1: 将 callaway_santanna / sun_abraham 与 cohort 暴露给
# Agent 工具面；此前 WithJsonSchema 锁死两个取值，导致加载交错 DiD skill 后仍只能注册 feols。
def test_schema_frozen() -> None:
    snapshot_dir = Path(__file__).parent / "fixtures" / "schema_snapshots"
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    for model in SCHEMA_MODELS:
        rendered = json.dumps(
            model.model_json_schema(),
            sort_keys=True,
            ensure_ascii=False,
            indent=2,
        ).encode("utf-8")
        snapshot_path = snapshot_dir / f"{model.__name__}.json"

        if not snapshot_path.exists():
            snapshot_path.write_bytes(rendered)

        assert snapshot_path.read_bytes() == rendered

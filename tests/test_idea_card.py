from __future__ import annotations

from shijie.actor.loop import _ActorRuntime
from shijie.actor.model_client import ToolCall
from shijie.core.schemas import EventType
from tests.test_actor_loop import _environment, _task


def _runtime(tmp_path, *, family_id: str) -> _ActorRuntime:
    task = _task(max_steps=20).model_copy(update={"family_id": family_id})
    return _ActorRuntime(
        _environment(tmp_path, task),
        task,
        feedback_on=False,
        skills=[],
        skill_warnings=[],
    )


def _propose_arguments() -> dict:
    return {
        "hypothesis": "政策创新话语提高企业采用水平",
        "x": "treated_post",
        "y": "adopt_score_carbon_neutral",
        "expected_direction": "positive",
        "planned_design": "panel_fe_ols",
        "planned_diagnostics": ["multiple_testing"],
    }


def test_autonomous_discovery_requires_complete_idea_card(tmp_path) -> None:
    runtime = _runtime(tmp_path, family_id="autonomous_discovery_v1")

    outcome = runtime.dispatch(
        ToolCall(name="propose_claim", arguments=_propose_arguments())
    )

    assert outcome.correction is not None
    assert outcome.correction["code"] == "idea_card_required"
    assert runtime.state.prereg is None
    entries = list(runtime.env.ledger.tail(0))
    assert not any(entry.event.value == EventType.REGISTER.value for entry in entries)
    rejected = [
        entry
        for entry in entries
        if entry.payload.get("reason") == "idea_card_required"
    ]
    assert len(rejected) == 1
    assert rejected[0].event.value == EventType.PROPOSE.value
    assert rejected[0].payload["status"] == "rejected"


def test_autonomous_discovery_freezes_idea_card_in_prereg(tmp_path) -> None:
    runtime = _runtime(tmp_path, family_id="autonomous_discovery_v1")
    arguments = {
        **_propose_arguments(),
        "motivation": "政策议程可能与企业经营表现同步变化",
        "population": "全部上市公司",
        "contribution": "提供政府话语与企业行为关系的新证据",
        "falsification": "主系数不显著或方向为负",
        "idea_source": "数据画像、字段定义与单变量覆盖率",
    }

    outcome = runtime.dispatch(ToolCall(name="propose_claim", arguments=arguments))

    assert outcome.correction is None
    prereg = runtime.state.prereg
    assert prereg is not None
    assert prereg.idea is not None
    assert prereg.idea.idea_id.startswith("idea_")
    assert prereg.idea.created_without_joint_xy_access is True
    assert prereg.idea.population == "全部上市公司"
    entries = [
        entry
        for entry in runtime.env.ledger.tail(0)
        if entry.event in {EventType.PROPOSE, EventType.REGISTER}
    ]
    assert len(entries) == 2
    assert (
        entries[0].payload["claim"]["prereg"]["idea"]
        == entries[1].payload["claim"]["prereg"]["idea"]
    )


def test_legacy_task_can_keep_prereg_without_idea_card(tmp_path) -> None:
    runtime = _runtime(tmp_path, family_id="policy_concept_adoption")

    outcome = runtime.dispatch(
        ToolCall(name="propose_claim", arguments=_propose_arguments())
    )

    assert outcome.correction is None
    assert runtime.state.prereg is not None
    assert runtime.state.prereg.idea is None


def test_autonomous_discovery_rejects_reversed_profile_roles(tmp_path) -> None:
    runtime = _runtime(tmp_path, family_id="autonomous_discovery_v1")
    arguments = {
        **_propose_arguments(),
        "x": "adopt_score_carbon_neutral",
        "y": "treated_post",
        "motivation": "检验错误方向是否被制度拦截",
        "population": "全部上市公司",
        "contribution": "验证关系面板角色约束",
        "falsification": "角色不合规即不成立",
        "idea_source": "字段角色",
    }

    outcome = runtime.dispatch(ToolCall(name="propose_claim", arguments=arguments))

    assert outcome.correction is not None
    assert outcome.correction["code"] == "idea_card_invalid_treatment_role"
    assert runtime.state.prereg is None

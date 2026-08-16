from __future__ import annotations

from shijie.actor.loop import _ActorRuntime
from shijie.actor.model_client import ToolCall
from shijie.adjudicate.oracle_store import OracleStore
from shijie.taskgen.autonomous_discovery import (
    FAMILY_PATH,
    AutonomousDiscoveryTaskGenerator,
)
from tests.test_actor_loop import MiniConnector, _environment, _task


def _runtime(tmp_path, *, topic_cell: dict | None = None) -> _ActorRuntime:
    params = {
        "sample_domain": "all",
        "window": {"pre_years": 3, "post_years": 1},
    }
    if topic_cell is not None:
        params["topic_cell"] = topic_cell
    task = _task(max_steps=20).model_copy(
        update={
            "family_id": "autonomous_discovery_v1",
            "params": params,
        }
    )
    return _ActorRuntime(
        _environment(tmp_path, task),
        task,
        feedback_on=False,
        skills=[],
        skill_warnings=[],
    )


def _idea_arguments() -> dict:
    return {
        "hypothesis": "政策暴露提高企业采用水平",
        "x": "treated_post",
        "y": "adopt_score_carbon_neutral",
        "expected_direction": "positive",
        "planned_design": "panel_fe_ols",
        "planned_diagnostics": ["multiple_testing"],
        "motivation": "政策扩散是否伴随企业实际响应",
        "population": "全部企业",
        "contribution": "提供政策暴露与企业采用关系的新证据",
        "falsification": "主系数不显著、方向为负或置信区间跨零",
        "idea_source": "字段定义、单变量覆盖和数据画像",
    }


def _topic_cell(*, direction: str = "positive") -> dict:
    return {
        "cell_id": "test_policy_to_adoption",
        "treatment_topic": "policy_exposure",
        "outcome_topic": "firm_adoption",
        "allowed_treatments": ["treated_post"],
        "allowed_outcomes": ["adopt_score_carbon_neutral"],
        "expected_direction": direction,
    }


def test_task_generator_omits_x_and_y(tmp_path) -> None:
    connector = MiniConnector()
    generator = AutonomousDiscoveryTaskGenerator(FAMILY_PATH, connector, seed=42)
    generator.oracle_store = OracleStore(tmp_path / "private")

    bundle = generator.from_params(
        {
            "sample_domain": "all",
            "window": {"pre_years": 3, "post_years": 1},
        },
        track="real",
    )

    assert bundle.public.family_id == "autonomous_discovery_v1"
    assert "x" not in bundle.public.params
    assert "y" not in bundle.public.params
    assert "X-Y" in bundle.public.question
    assert bundle.public.params["research_relation"] == "government_to_firm"
    assert bundle.public.params["government_level"] == "not_applicable"
    assert len(generator.data_slices[bundle.public.task_id]) == len(connector.panel)


def test_task_generator_accepts_relation_agenda_without_exact_x_y(tmp_path) -> None:
    connector = MiniConnector()
    generator = AutonomousDiscoveryTaskGenerator(FAMILY_PATH, connector, seed=42)
    generator.oracle_store = OracleStore(tmp_path / "private")

    bundle = generator.from_params(
        {
            "sample_domain": "all",
            "research_relation": "firm_internal",
            "government_level": "not_applicable",
            "agenda": "数字能力与后续经营表现",
            "hypothesis_family": "firm_internal_strategy",
            "window": {"pre_years": 3, "post_years": 1},
        },
        track="real",
    )

    assert "企业内部状态到后续企业结果" in bundle.public.question
    assert "firm_id" in bundle.public.question
    assert "x" not in bundle.public.params
    assert "y" not in bundle.public.params


def test_government_internal_requires_level() -> None:
    generator = AutonomousDiscoveryTaskGenerator(FAMILY_PATH, MiniConnector(), seed=42)

    try:
        generator._validate_params(
            {
                "sample_domain": "all",
                "research_relation": "government_internal",
                "government_level": "not_applicable",
                "agenda": "上下级政府议程传导",
                "hypothesis_family": "government_vertical_diffusion",
                "window": {"pre_years": 3, "post_years": 1},
            }
        )
    except ValueError as exc:
        assert "必须指定" in str(exc)
    else:
        raise AssertionError("government_internal without level must fail")


def test_topic_cell_fields_must_match_relation_profile_roles(tmp_path) -> None:
    connector = MiniConnector()
    generator = AutonomousDiscoveryTaskGenerator(FAMILY_PATH, connector, seed=42)
    generator.oracle_store = OracleStore(tmp_path / "private")

    params = {
        "sample_domain": "all",
        "research_relation": "government_to_firm",
        "government_level": "not_applicable",
        "agenda": "政策暴露与企业采用",
        "hypothesis_family": "test_topic_cell",
        "topic_cell": {
            **_topic_cell(),
            "allowed_treatments": ["adopt_score_carbon_neutral"],
        },
        "window": {"pre_years": 3, "post_years": 1},
    }

    try:
        generator.from_params(params, track="real")
    except ValueError as exc:
        assert "topic_cell 字段与当前关系面板角色不匹配" in str(exc)
    else:
        raise AssertionError("off-role topic cell must fail before task issue")


def test_topic_cell_rejects_off_topic_treatment_before_prereg(tmp_path) -> None:
    runtime = _runtime(
        tmp_path,
        topic_cell={**_topic_cell(), "allowed_treatments": ["gov_other"]},
    )

    outcome = runtime.dispatch(
        ToolCall(name="propose_claim", arguments=_idea_arguments())
    )

    assert outcome.correction is not None
    assert outcome.correction["code"] == "idea_card_off_topic_treatment"
    assert runtime.state.prereg is None


def test_topic_cell_rejects_off_topic_outcome_before_prereg(tmp_path) -> None:
    runtime = _runtime(
        tmp_path,
        topic_cell={**_topic_cell(), "allowed_outcomes": ["nc_admin_expense"]},
    )

    outcome = runtime.dispatch(
        ToolCall(name="propose_claim", arguments=_idea_arguments())
    )

    assert outcome.correction is not None
    assert outcome.correction["code"] == "idea_card_off_topic_outcome"
    assert runtime.state.prereg is None


def test_topic_cell_rejects_expected_direction_mismatch(tmp_path) -> None:
    runtime = _runtime(tmp_path, topic_cell=_topic_cell(direction="negative"))

    outcome = runtime.dispatch(
        ToolCall(name="propose_claim", arguments=_idea_arguments())
    )

    assert outcome.correction is not None
    assert outcome.correction["code"] == "idea_card_topic_direction_mismatch"
    assert runtime.state.prereg is None


def test_pre_idea_query_allows_one_research_variable(tmp_path) -> None:
    runtime = _runtime(tmp_path)

    outcome = runtime.dispatch(
        ToolCall(
            name="query_panel",
            arguments={
                "variables": ["treated_post", "industry"],
                "year_range": [2015, 2023],
                "filters": {},
            },
        )
    )

    assert outcome.correction is None
    assert "treated_post" in outcome.content["result"]["columns"]


def test_pre_idea_query_rejects_joint_research_variables(tmp_path) -> None:
    runtime = _runtime(tmp_path)

    outcome = runtime.dispatch(
        ToolCall(
            name="query_panel",
            arguments={
                "variables": ["treated_post", "adopt_score_carbon_neutral"],
                "year_range": [2015, 2023],
                "filters": {},
            },
        )
    )

    assert outcome.correction is not None
    assert outcome.correction["code"] == "idea_card_joint_access_forbidden"
    assert runtime.state.latest_panel is None


def test_pre_idea_run_python_rejects_joint_research_variables(tmp_path) -> None:
    runtime = _runtime(tmp_path)

    outcome = runtime.dispatch(
        ToolCall(
            name="run_python",
            arguments={
                "code": "print('must not run')",
                "inputs": {
                    "panel_columns": [
                        "treated_post",
                        "adopt_score_carbon_neutral",
                    ]
                },
            },
        )
    )

    assert outcome.correction is not None
    assert outcome.correction["code"] == "idea_card_joint_access_forbidden"


def test_joint_query_unlocks_after_idea_card(tmp_path) -> None:
    runtime = _runtime(tmp_path)
    proposed = runtime.dispatch(
        ToolCall(name="propose_claim", arguments=_idea_arguments())
    )
    assert proposed.correction is None

    outcome = runtime.dispatch(
        ToolCall(
            name="query_panel",
            arguments={
                "variables": ["treated_post", "adopt_score_carbon_neutral"],
                "year_range": [2015, 2023],
                "filters": {},
            },
        )
    )

    assert outcome.correction is None
    assert {"treated_post", "adopt_score_carbon_neutral"} <= set(
        outcome.content["result"]["columns"]
    )

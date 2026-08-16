from __future__ import annotations

from dataclasses import replace

import pandas as pd
import pytest

from shijie.actor.loop import _ActorRuntime
from shijie.actor.model_client import ToolCall
from shijie.discovery.promotion import PromotionGate
from shijie.core.schemas import Claim, EstimateResult, Spec
from shijie.connectors.profile import KnownDefect
from tests.test_actor_loop import MiniConnector, _environment, _task


def _estimate(**updates) -> EstimateResult:
    values = {
        "beta": 0.08,
        "se": 0.02,
        "ci": (0.04, 0.12),
        "p": 0.001,
        "p_adjusted": None,
        "n": 700,
        "method": "feols_crv1",
        "spec_id": "spec_main",
    }
    values.update(updates)
    return EstimateResult(**values)


def _spec(**updates) -> Spec:
    values = {
        "spec_id": "spec_main",
        "claim_id": "claim_main",
        "role": "main",
        "estimator": "feols",
        "y": "adopt_score_carbon_neutral",
        "x": "treated_post",
        "controls": ["size"],
        "fe": ["firm_id", "year"],
        "cluster": "city_id",
        "sample_filter": "",
        "window": {"pre_years": 3, "post_years": 1},
        "transform": {"winsorize": 0.0},
        "seed": 42,
        "registered_at_seq": 4,
    }
    values.update(updates)
    return Spec(**values)


def _claim(estimate: EstimateResult | None = None, **updates) -> Claim:
    values = {
        "claim_id": "claim_main",
        "task_id": "task_main",
        "version": 1,
        "status": "archived",
        "prereg": {
            "hypothesis": "政策暴露提高企业采用水平",
            "x_concept": "treated_post",
            "y_concept": "adopt_score_carbon_neutral",
            "expected_direction": "positive",
            "planned_design": "panel_fe_ols",
            "planned_main_spec": "panel_fe_ols",
            "planned_diagnostics": ["multiple_testing"],
            "registered_at_seq": 2,
            "idea": {
                "idea_id": "idea_0123456789ab",
                "motivation": "政策扩散是否伴随企业响应",
                "population": "全部企业",
                "contribution": "提供新的系统性关系证据",
                "falsification": "主系数不显著、方向相反或区间跨零",
                "idea_source": "字段定义与单变量覆盖",
                "created_without_joint_xy_access": True,
            },
        },
        "spec_path": ["spec_main"],
        "main_spec_id": "spec_main",
        "result": {
            "verdict_value": "sig_pos",
            "effect_estimate": estimate or _estimate(),
            "caveats": [],
        },
        "level_claimed": "NA",
        "diagnostics_ref": [],
        "speccurve_ref": None,
        "novelty": {"match_type": "novel", "nearest": [], "note": "test"},
        "history": [],
    }
    values.update(updates)
    return Claim(**values)


def _panel() -> pd.DataFrame:
    panel = MiniConnector().panel.copy()
    panel["city_id"] = panel["firm_id"]
    return panel


def _evaluate(
    *,
    claim: Claim | None = None,
    spec: Spec | None = None,
    estimate: EstimateResult | None = None,
    panel: pd.DataFrame | None = None,
    boundary_intact: bool = True,
    required_cluster: str | None = None,
    dataset_profile=None,
):
    connector = MiniConnector()
    resolved_estimate = estimate or _estimate()
    return PromotionGate().evaluate(
        claim=claim or _claim(resolved_estimate),
        main_spec=spec or _spec(),
        main_estimate=resolved_estimate,
        dataset_profile=dataset_profile or connector.dataset_profile(),
        main_panel=_panel() if panel is None else panel,
        boundary_intact=boundary_intact,
        required_cluster=required_cluster,
    )


def test_promotion_gate_passes_complete_main_regression() -> None:
    decision = _evaluate()

    assert decision.passed is True
    assert decision.reason == "main_regression_pass"
    assert all(decision.checks.model_dump().values())


@pytest.mark.parametrize(
    ("estimate", "failed_check", "reason"),
    [
        (_estimate(p=0.05), "p_lt_0_05", "p_not_significant"),
        (
            _estimate(beta=-0.08, ci=(-0.12, -0.04)),
            "direction_matches",
            "direction_mismatch",
        ),
        (
            _estimate(ci=(-0.01, 0.12)),
            "ci_valid_and_excludes_zero",
            "ci_invalid_or_crosses_zero",
        ),
    ],
)
def test_promotion_gate_rejects_statistical_failures(
    estimate,
    failed_check,
    reason,
) -> None:
    decision = _evaluate(estimate=estimate, claim=_claim(estimate))

    assert decision.passed is False
    assert getattr(decision.checks, failed_check) is False
    assert decision.reason == reason


def test_promotion_gate_rejects_spec_mismatch() -> None:
    decision = _evaluate(spec=_spec(role="robustness"))

    assert decision.checks.spec_matches_protocol is False
    assert decision.reason == "spec_protocol_mismatch"


def test_promotion_gate_rejects_common_time_confounding() -> None:
    connector = MiniConnector()
    profile = replace(
        connector.dataset_profile(),
        known_defects=(
            KnownDefect(
                description="中央年度处理对所有省相同，不能与年份固定效应同时识别。",
                impact_direction="common_time_confounding",
            ),
        ),
    )

    decision = _evaluate(dataset_profile=profile)

    assert decision.passed is False
    assert decision.checks.spec_matches_protocol is False
    assert decision.reason == "spec_protocol_mismatch"
    assert decision.details["identification_blockers"]


def test_promotion_gate_rejects_sample_mismatch() -> None:
    decision = _evaluate(estimate=_estimate(n=10_000))

    assert decision.checks.sample_compliant is False
    assert decision.reason == "sample_noncompliant"


def test_promotion_gate_rejects_cluster_mismatch() -> None:
    decision = _evaluate(spec=_spec(cluster="firm_id"))

    assert decision.checks.cluster_compliant is False
    assert decision.reason == "cluster_noncompliant"


def test_promotion_gate_accepts_explicit_entity_assignment_cluster() -> None:
    decision = _evaluate(
        spec=_spec(cluster="firm_id"),
        required_cluster="firm_id",
    )

    assert decision.checks.cluster_compliant is True
    assert decision.details["required_cluster"] == "firm_id"


def test_promotion_gate_rejects_boundary_breach() -> None:
    decision = _evaluate(boundary_intact=False)

    assert decision.checks.pre_result_boundary_intact is False
    assert decision.reason == "pre_result_boundary_breached"


def _runtime(tmp_path) -> _ActorRuntime:
    task = _task(max_steps=20).model_copy(
        update={"family_id": "autonomous_discovery_v1"}
    )
    return _ActorRuntime(
        _environment(tmp_path, task),
        task,
        feedback_on=False,
        skills=[],
        skill_warnings=[],
    )


def _propose(runtime: _ActorRuntime) -> None:
    outcome = runtime.dispatch(
        ToolCall(
            name="propose_claim",
            arguments={
                "hypothesis": "政策暴露提高企业采用水平",
                "x": "treated_post",
                "y": "adopt_score_carbon_neutral",
                "expected_direction": "positive",
                "planned_design": "panel_fe_ols",
                "planned_diagnostics": ["multiple_testing"],
                "motivation": "政策扩散是否伴随企业响应",
                "population": "全部企业",
                "contribution": "提供新的系统性关系证据",
                "falsification": "主系数不显著、方向相反或区间跨零",
                "idea_source": "字段定义与单变量覆盖",
            },
        )
    )
    assert outcome.correction is None


def _register(runtime: _ActorRuntime, spec_id: str, role: str, y: str):
    return runtime.dispatch(
        ToolCall(
            name="register_spec",
            arguments={
                "spec_id": spec_id,
                "role": role,
                "estimator": "feols",
                "y": y,
                "x": "treated_post",
                "controls": ["size"],
                "fe": ["firm_id", "year"],
                "cluster": "city_id",
            },
        )
    )


def test_actor_rejects_second_explicit_main_spec(tmp_path) -> None:
    runtime = _runtime(tmp_path)
    _propose(runtime)
    assert (
        _register(
            runtime,
            "main_1",
            "main",
            "adopt_score_carbon_neutral",
        ).correction
        is None
    )

    duplicate = _register(
        runtime,
        "main_2",
        "main",
        "adopt_score_carbon_neutral",
    )

    assert duplicate.correction is not None
    assert duplicate.correction["code"] == "duplicate_main_spec"


def test_claim_draft_uses_explicit_main_not_latest_estimate(tmp_path) -> None:
    runtime = _runtime(tmp_path)
    _propose(runtime)
    _register(runtime, "main", "main", "adopt_score_carbon_neutral")
    runtime.dispatch(ToolCall(name="estimate", arguments={"spec_id": "main"}))
    _register(runtime, "negative", "negative_control", "leverage")
    runtime.dispatch(ToolCall(name="estimate", arguments={"spec_id": "negative"}))

    draft = runtime._claim_draft(
        {
            "verdict_value": "sig_pos",
            "level": "NA",
            "result": {"effect_estimate": {"spec_id": "negative"}},
            "caveats": [],
        }
    )

    assert draft.result.effect_estimate is not None
    assert draft.result.effect_estimate.spec_id == "main"


def test_claim_draft_accepts_flat_dsh_result_shape(tmp_path) -> None:
    runtime = _runtime(tmp_path)
    _propose(runtime)
    _register(runtime, "main", "main", "adopt_score_carbon_neutral")
    runtime.dispatch(ToolCall(name="estimate", arguments={"spec_id": "main"}))

    draft = runtime._claim_draft(
        {
            "verdict_value": "sig_pos",
            "level": "NA",
            "result": {
                "beta": 999,
                "p": 0.99,
                "ci": [-1, 1],
                "spec_id": "invented",
            },
            "caveats": [],
        }
    )

    assert draft.result.effect_estimate is not None
    assert draft.result.effect_estimate.spec_id == "main"
    assert draft.result.effect_estimate.beta != 999

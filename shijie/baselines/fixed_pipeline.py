from __future__ import annotations

from collections.abc import Callable

from shijie.baselines.kw_fe import (
    _append_event,
    _claim_id,
    _estimate_registered_spec,
    _fetch_panel,
    _make_claim,
    _make_spec,
    _next_seq,
    _placeholder_preregistration,
    _record_final_claim,
    _verdict_from_estimate,
)
from shijie.core.environment import Environment
from shijie.core.schemas import Claim, DiagResult, EventType, FiveValue, TaskPublic
from shijie.metrics.diagnostics import multiple_testing, negative_control, pre_trend


ARM = "baseline_pipeline"
FIXED_CONTROLS = (
    [],
    ["size", "roa"],
    ["size", "roa", "leverage"],
)
FIXED_DIAGNOSTICS = (
    "pre_trend",
    "negative_control",
    "multiple_testing",
)


def run_fixed_pipeline(env: Environment, task: TaskPublic) -> Claim:
    """按预定规格和诊断顺序执行一次，不根据结果修改路径。"""

    claim_id = _claim_id(task, ARM)
    outcome = "y"
    prereg = _placeholder_preregistration(
        task,
        outcome=outcome,
        design="fixed_three_spec_pipeline",
        diagnostics=list(FIXED_DIAGNOSTICS),
        registered_at_seq=_next_seq(env),
    )
    panel = _fetch_panel(
        env,
        task,
        outcomes=[outcome],
        extra_variables=["rel_year", "nc_admin_expense"],
    )

    specs = []
    estimates = []
    for index, controls in enumerate(FIXED_CONTROLS, start=1):
        spec = _make_spec(
            env,
            task,
            claim_id=claim_id,
            spec_id=f"s_pipeline_{index:02d}_{claim_id[-6:]}",
            outcome=outcome,
            controls=list(controls),
            namespace=f"{ARM}:{index}",
        )
        specs.append(spec)
        estimates.append(_estimate_registered_spec(env, spec, panel, actor=ARM))

    main_spec = specs[-1]
    diagnostics = [
        _run_diagnostic(
            env,
            claim_id,
            "pre_trend",
            lambda: pre_trend(panel, main_spec),
        ),
        _run_diagnostic(
            env,
            claim_id,
            "negative_control",
            lambda: negative_control(panel, main_spec, ["nc_admin_expense"]),
        ),
        _run_diagnostic(
            env,
            claim_id,
            "multiple_testing",
            lambda: multiple_testing([item.p for item in estimates]),
        ),
    ]
    estimate_verdict = _verdict_from_estimate(estimates[-1])
    verdict_value = (
        estimate_verdict
        if all(result.passed for result in diagnostics)
        else FiveValue.NULL
    )
    claim = _make_claim(
        task=task,
        claim_id=claim_id,
        prereg=prereg,
        specs=specs,
        result=estimates[-1],
        verdict_value=verdict_value,
        diagnostics_ref=[f"d_pipeline_{index:02d}" for index in range(1, 4)],
        note="固定三规格与固定三诊断顺序，无路径修订",
    )
    _record_final_claim(env, claim, actor=ARM)
    return claim


def _run_diagnostic(
    env: Environment,
    claim_id: str,
    name: str,
    operation: Callable[[], DiagResult],
) -> DiagResult:
    try:
        result = operation()
    except Exception as exc:
        result = DiagResult(
            check_name=name,
            passed=False,
            statistic=None,
            p_value=None,
            method="fixed_pipeline_error",
            detail={"error_type": type(exc).__name__},
        )
    _append_event(
        env,
        actor=ARM,
        event=EventType.VERIFY,
        payload={
            "claim_id": claim_id,
            "checks": [name],
            "diagnostics": {name: result.model_dump(mode="json")},
        },
    )
    return result


__all__ = ["FIXED_CONTROLS", "FIXED_DIAGNOSTICS", "run_fixed_pipeline"]

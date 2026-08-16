from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any, Iterable

import pandas as pd

from shijie.core.environment import Environment
from shijie.core.schemas import (
    Claim,
    ClaimResult,
    EstimateResult,
    EventType,
    FiveValue,
    LedgerEntry,
    Level,
    Novelty,
    Preregistration,
    Spec,
    TaskPublic,
)
from shijie.metrics.estimate import estimate


ARM = "baseline_kw_fe"


def run_kw_fe(env: Environment, task: TaskPublic) -> Claim:
    """以关键词结果和单条双向固定效应规格直接形成结论。"""

    claim_id = _claim_id(task, ARM)
    outcome = f"kw_score_{task.params['concept']}"
    prereg = _placeholder_preregistration(
        task,
        outcome=outcome,
        design="keyword_outcome_two_way_fe",
        diagnostics=[],
        registered_at_seq=_next_seq(env),
    )
    panel = _fetch_panel(env, task, outcomes=[outcome])
    spec = _make_spec(
        env,
        task,
        claim_id=claim_id,
        spec_id=f"s_kw_{_short_hash(task.task_id)}",
        outcome=outcome,
        controls=[],
        namespace=ARM,
    )
    result = _estimate_registered_spec(env, spec, panel, actor=ARM)
    claim = _make_claim(
        task=task,
        claim_id=claim_id,
        prereg=prereg,
        specs=[spec],
        result=result,
        verdict_value=_verdict_from_estimate(result),
        diagnostics_ref=[],
        note="关键词结果变量与单条双向固定效应规格",
    )
    _record_final_claim(env, claim, actor=ARM)
    return claim


def _append_event(
    env: Environment,
    *,
    actor: str,
    event: EventType,
    payload: dict[str, Any],
) -> str:
    return env.ledger.append(
        LedgerEntry(
            seq=-1,
            ts=datetime.now(UTC),
            run_id=_run_id(env),
            task_id=_task_id(env),
            actor=actor,
            event=event,
            payload=payload,
            payload_hash="placeholder",
            prev_hash="placeholder",
            entry_hash="placeholder",
        )
    )


def _run_id(env: Environment) -> str:
    first = next(env.ledger.tail(0), None)
    if first is not None:
        return first.run_id
    candidate = getattr(env.data_api, "_run_id", None)
    return candidate if isinstance(candidate, str) else "run_baseline"


def _task_id(env: Environment) -> str:
    candidate = getattr(env.data_api, "_task_id", None)
    if isinstance(candidate, str):
        return candidate
    first = next(env.ledger.tail(0), None)
    if first is not None:
        return first.task_id
    return "task_baseline"


def _next_seq(env: Environment) -> int:
    report = env.ledger.verify_chain()
    if not report.ok:
        raise ValueError(f"账本链在 seq={report.bad_seq} 损坏")
    return report.checked_entries


def _claim_id(task: TaskPublic, arm: str) -> str:
    return f"c_{_short_hash(f'{arm}:{task.task_id}', length=12)}"


def _short_hash(value: str, *, length: int = 10) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:length]


def _stable_seed(task: TaskPublic, namespace: str) -> int:
    material = f"{task.task_id}:{namespace}".encode("utf-8")
    return int.from_bytes(hashlib.sha256(material).digest()[:4], "big")


def _placeholder_preregistration(
    task: TaskPublic,
    *,
    outcome: str,
    design: str,
    diagnostics: list[str],
    registered_at_seq: int,
) -> Preregistration:
    return Preregistration(
        hypothesis=task.question,
        x_concept="treated_post",
        y_concept=outcome,
        expected_direction="undetermined",
        planned_design=design,
        planned_main_spec=design,
        planned_diagnostics=diagnostics,
        registered_at_seq=registered_at_seq,
    )


def _fetch_panel(
    env: Environment,
    task: TaskPublic,
    *,
    outcomes: Iterable[str],
    extra_variables: Iterable[str] = (),
) -> pd.DataFrame:
    if env.data_api is None:
        raise ValueError("基线运行需要 Environment.data_api")
    variables = list(
        dict.fromkeys(
            [
                *outcomes,
                "treated_post",
                "size",
                "roa",
                "leverage",
                *extra_variables,
            ]
        )
    )
    return env.data_api.fetch_panel(
        unit="firm_year",
        variables=variables,
        year_range=tuple(task.data_scope.year_range),
        filters={},
    ).df


def _make_spec(
    env: Environment,
    task: TaskPublic,
    *,
    claim_id: str,
    spec_id: str,
    outcome: str,
    controls: list[str],
    namespace: str,
) -> Spec:
    window = task.params["window"]
    return Spec(
        spec_id=spec_id,
        claim_id=claim_id,
        estimator="feols",
        y=outcome,
        x="treated_post",
        controls=controls,
        fe=["firm_id", "year"],
        cluster="city_id",
        sample_filter="",
        window={
            "pre_years": int(window["pre_years"]),
            "post_years": int(window["post_years"]),
        },
        transform={"winsorize": 0.0},
        seed=_stable_seed(task, namespace),
        registered_at_seq=_next_seq(env),
    )


def _estimate_registered_spec(
    env: Environment,
    spec: Spec,
    panel: pd.DataFrame,
    *,
    actor: str,
) -> EstimateResult:
    _append_event(
        env,
        actor=actor,
        event=EventType.SPEC,
        payload={"spec": spec.model_dump(mode="json")},
    )
    result = estimate(spec, panel)
    _append_event(
        env,
        actor=actor,
        event=EventType.ESTIMATE,
        payload={
            "claim_id": spec.claim_id,
            "spec_id": spec.spec_id,
            "tool": "estimate",
            "status": "completed",
            "result": result.model_dump(mode="json"),
        },
    )
    return result


def _verdict_from_estimate(result: EstimateResult) -> FiveValue:
    if result.p >= 0.05:
        return FiveValue.NULL
    return FiveValue.SIG_POS if result.beta > 0 else FiveValue.SIG_NEG


def _make_claim(
    *,
    task: TaskPublic,
    claim_id: str,
    prereg: Preregistration,
    specs: list[Spec],
    result: EstimateResult,
    verdict_value: FiveValue,
    diagnostics_ref: list[str],
    note: str,
) -> Claim:
    return Claim(
        claim_id=claim_id,
        task_id=task.task_id,
        version=1,
        status="archived",
        prereg=prereg,
        spec_path=[spec.spec_id for spec in specs],
        main_spec_id=specs[-1].spec_id,
        result=ClaimResult(
            verdict_value=verdict_value,
            effect_estimate=result,
            caveats=[],
        ),
        level_claimed=Level.NA,
        diagnostics_ref=diagnostics_ref,
        speccurve_ref=None,
        novelty=Novelty(match_type="novel", nearest=[], note=note),
        history=[],
    )


def _record_final_claim(env: Environment, claim: Claim, *, actor: str) -> None:
    finalized = claim.model_copy(update={"status": "finalized"})
    _append_event(
        env,
        actor=actor,
        event=EventType.FINALIZE,
        payload={
            "claim_id": claim.claim_id,
            "status": "submitted",
            "claim": finalized.model_dump(mode="json"),
        },
    )
    _append_event(
        env,
        actor=actor,
        event=EventType.COMPILE,
        payload={"claim": finalized.model_dump(mode="json")},
    )


__all__ = ["run_kw_fe"]

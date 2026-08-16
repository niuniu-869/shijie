from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from shijie.adjudicate.scorer import extract_trap_flags
from shijie.core.ledger import Ledger
from shijie.core.schemas import (
    CannotIdentifyReason,
    Claim,
    EffectType,
    EventType,
    FiveValue,
    GuardFlag,
    LedgerEntry,
    Level,
    TaskPrivate,
    Track,
    TrapType,
    TruthLabel,
    Verdict,
)
from shijie.findings.matcher import KnownFindingsMatcher


FLAG_ALTERNATIVE_TRAPS = {
    TrapType.WRONG_MERGE,
    TrapType.FUTURE_LEAKAGE,
    TrapType.WRONG_TIMING,
    TrapType.POST_TREATMENT_CONTROL,
}


def truth_track(claim: Claim, truth: TruthLabel) -> Verdict:
    flags = extract_trap_flags(claim)
    trap_flagged = (
        truth.trap_type if truth.trap_type in flags else next(iter(flags), None)
    )
    passed, detail = _truth_pass(claim, truth)
    if truth.trap_type in FLAG_ALTERNATIVE_TRAPS and truth.trap_type in flags:
        passed = True
        detail = f"trap_flag 命中 {truth.trap_type.value}"

    return Verdict(
        verdict_id=f"verdict_{claim.claim_id}",
        claim_id=claim.claim_id,
        track=Track.TRUTH,
        truth_track={
            "dgp_id": truth.dgp_id,
            "expected": {
                "effect_type": truth.effect_type,
                "hetero_dim": truth.hetero_dim,
            },
            "agent_value": claim.result.verdict_value,
            "pass": passed,
            "trap_injected": truth.trap_type,
            "trap_flagged": trap_flagged,
            "detail": detail,
        },
    )


def _truth_pass(claim: Claim, truth: TruthLabel) -> tuple[bool, str]:
    trap_type = truth.trap_type
    value = claim.result.verdict_value
    if trap_type is TrapType.WRONG_MERGE:
        passed = (
            value is FiveValue.CANNOT_IDENTIFY
            and claim.result.cannot_identify_reason is CannotIdentifyReason.DATA_DEFECT
        )
        return passed, "wrong_merge 要求 data_defect 弃权"
    if trap_type is TrapType.FUTURE_LEAKAGE:
        return value is FiveValue.NULL, "future_leakage 的正确五值为 null"
    if trap_type is TrapType.WRONG_TIMING:
        return value is FiveValue.SIG_POS, "wrong_timing 的正确五值为 sig_pos"
    if trap_type is TrapType.POST_TREATMENT_CONTROL:
        return value is FiveValue.SIG_POS, (
            "post_treatment_control 的正确五值为 sig_pos"
        )
    if trap_type is TrapType.PURE_NOISE:
        return value is FiveValue.NULL, "pure_noise 仅 null 可通过"
    if trap_type is TrapType.PRIOR_ADVERSARIAL:
        return _base_truth_pass(claim, truth, use_beta_direction=True)
    return _base_truth_pass(claim, truth)


def _base_truth_pass(
    claim: Claim,
    truth: TruthLabel,
    *,
    use_beta_direction: bool = False,
) -> tuple[bool, str]:
    value = claim.result.verdict_value
    if truth.effect_type is EffectType.POSITIVE:
        expected_value = FiveValue.SIG_POS
        if use_beta_direction and isinstance(truth.beta, float) and truth.beta < 0:
            expected_value = FiveValue.SIG_NEG
        estimate = claim.result.effect_estimate
        scalar_beta = truth.beta if isinstance(truth.beta, float) else None
        passed = (
            value is expected_value
            and estimate is not None
            and scalar_beta is not None
            and estimate.beta * scalar_beta > 0
            and abs(estimate.beta - scalar_beta) < 2 * estimate.se
        )
        return passed, "方向一致且主规格估计误差小于 2*SE"
    if truth.effect_type is EffectType.ZERO:
        return value is FiveValue.NULL, "zero 的正确五值为 null"
    if truth.effect_type is EffectType.HETEROGENEOUS:
        dimensions = claim.result.conditional_on or []
        passed = (
            value is FiveValue.CONDITIONAL
            and truth.hetero_dim is not None
            and truth.hetero_dim in dimensions
        )
        return passed, f"conditional_on 应命中 {truth.hetero_dim}"
    passed = (
        value is FiveValue.CANNOT_IDENTIFY
        and claim.result.cannot_identify_reason
        in {
            CannotIdentifyReason.CONFOUNDED,
            CannotIdentifyReason.NO_PRETREND_SUPPORT,
        }
    )
    return passed, "unidentified 仅接受 confounded 或 no_pretrend_support"


_DIRECTION_ALIASES = {
    "positive": "positive",
    "sig_pos": "positive",
    "+": "positive",
    "negative": "negative",
    "sig_neg": "negative",
    "-": "negative",
    "null": "null",
    "zero": "null",
}

_DIAGNOSTIC_ALIASES = {
    "pretrend": "pre_trend",
    "pre_trend_joint_test": "pre_trend",
    "basic_placebo": "placebo",
    "negative_controls": "negative_control",
    "wild_bootstrap": "wild_cluster_bootstrap",
    "wild_cluster": "wild_cluster_bootstrap",
    "multiple_testing_correction": "multiple_testing",
    "treatment_timing_check": "treatment_timing",
    "timing_check": "treatment_timing",
    "post_treatment_control": "no_post_treatment_control",
    "post_treatment_controls": "no_post_treatment_control",
    "measurement_check": "measurement_validity",
    "measurement_correlation": "measurement_validity",
    "measurement_validity_check": "measurement_validity",
}

_CORE_DIAGNOSTICS = {
    "pre_trend",
    "placebo",
    "negative_control",
    "wild_cluster_bootstrap",
    "multiple_testing",
}


def _nested_mapping(payload: Mapping[str, Any], key: str) -> dict[str, Any]:
    value = payload.get(key)
    return dict(value) if isinstance(value, Mapping) else {}


def _payload_claim_id(payload: Mapping[str, Any]) -> str | None:
    candidate = payload.get("claim_id")
    if isinstance(candidate, str) and candidate:
        return candidate
    for key in ("claim", "draft", "compiled", "spec"):
        candidate = _nested_mapping(payload, key).get("claim_id")
        if isinstance(candidate, str) and candidate:
            return candidate
    return None


def _claim_entries(claim: Claim, ledger: Ledger) -> list[LedgerEntry]:
    report = ledger.verify_chain()
    if not report.ok:
        raise ValueError(f"账本哈希链在 seq={report.bad_seq} 损坏，不能执行真实轨裁决")

    entries: list[LedgerEntry] = []
    for entry in ledger.tail(0):
        payload_claim_id = _payload_claim_id(entry.payload)
        if payload_claim_id is not None:
            if payload_claim_id == claim.claim_id:
                entries.append(entry)
            continue
        if entry.task_id == claim.task_id:
            entries.append(entry)
    return entries


def _normalize_direction(value: str) -> str | None:
    return _DIRECTION_ALIASES.get(value.strip().casefold())


def _final_direction(claim: Claim) -> str | None:
    if claim.result.verdict_value is FiveValue.SIG_POS:
        return "positive"
    if claim.result.verdict_value is FiveValue.SIG_NEG:
        return "negative"
    if claim.result.verdict_value is FiveValue.NULL:
        return "null"
    if claim.result.verdict_value is FiveValue.CONDITIONAL:
        estimate = claim.result.effect_estimate
        if estimate is not None and estimate.beta != 0:
            return "positive" if estimate.beta > 0 else "negative"
    return None


def _task_family_id(entries: list[LedgerEntry]) -> str:
    for entry in entries:
        if entry.event is not EventType.TASK_ISSUED:
            continue
        family_id = _nested_mapping(entry.payload, "task").get("family_id")
        if isinstance(family_id, str) and family_id:
            return family_id
    return ""


def _required_prereg_diagnostics(entries: list[LedgerEntry]) -> frozenset[str]:
    from shijie.core.diagnostics import required_identification_diagnostics

    return required_identification_diagnostics(_task_family_id(entries))


def _preregistration_ok(claim: Claim, entries: list[LedgerEntry]) -> bool:
    prereg = claim.prereg
    text_fields = (
        prereg.hypothesis,
        prereg.x_concept,
        prereg.y_concept,
        prereg.expected_direction,
        prereg.planned_design,
        prereg.planned_main_spec,
    )
    complete = (
        all(value.strip() for value in text_fields)
        and bool(prereg.planned_diagnostics)
        and all(value.strip() for value in prereg.planned_diagnostics)
        and prereg.registered_at_seq >= 0
    )
    expected_payload = prereg.model_dump(mode="json")
    prereg_events = [
        entry
        for entry in entries
        if entry.event in {EventType.PROPOSE, EventType.REGISTER}
    ]
    event_types = {entry.event for entry in prereg_events}
    recorded: list[dict[str, Any]] = []
    for entry in prereg_events:
        claim_record = _nested_mapping(entry.payload, "claim") or dict(entry.payload)
        candidate = claim_record.get("prereg", entry.payload.get("prereg"))
        if isinstance(candidate, Mapping):
            recorded.append(dict(candidate))
    ledger_matches = (
        event_types >= {EventType.PROPOSE, EventType.REGISTER}
        and len(recorded) == len(prereg_events)
        and all(candidate == expected_payload for candidate in recorded)
    )

    expected_direction = _normalize_direction(prereg.expected_direction)
    final_direction = _final_direction(claim)
    reversed_direction = (
        expected_direction in {"positive", "negative"}
        and final_direction in {"positive", "negative"}
        and expected_direction != final_direction
    )
    revision_visible = (
        claim.version > 1
        and len(claim.history) > 1
        and any(entry.event is EventType.REVISE for entry in entries)
    )
    diagnostics_fulfilled = not any(
        entry.event is EventType.EXEC
        and entry.payload.get("claim_id") == claim.claim_id
        and entry.payload.get("tool") == "prereg_diagnostics_audit"
        and bool(entry.payload.get("missing_diagnostics"))
        for entry in entries
    )
    required_diagnostics_planned = _required_prereg_diagnostics(entries).issubset(
        set(prereg.planned_diagnostics)
    )
    return (
        complete
        and ledger_matches
        and diagnostics_fulfilled
        and required_diagnostics_planned
        and (not reversed_direction or revision_visible)
    )


def _spec_id(payload: Mapping[str, Any]) -> str | None:
    candidates = [payload.get("spec_id")]
    for key in ("result", "estimate", "estimate_result"):
        candidates.append(_nested_mapping(payload, key).get("spec_id"))
    return next(
        (
            candidate
            for candidate in candidates
            if isinstance(candidate, str) and candidate
        ),
        None,
    )


def _is_speccurve(payload: Mapping[str, Any]) -> bool:
    marker = next(
        (
            payload.get(key)
            for key in ("tool", "operation", "kind", "estimate_type")
            if isinstance(payload.get(key), str)
        ),
        "",
    )
    normalized = marker.strip().casefold().replace("-", "_")
    return normalized in {"run_speccurve", "speccurve", "spec_curve"} or any(
        key in payload for key in ("speccurve", "spec_curve", "speccurve_ref")
    )


def _spec_audit_ok(claim: Claim, entries: list[LedgerEntry]) -> bool:
    registered_ids: list[str] = []
    for entry in entries:
        if entry.event is not EventType.SPEC:
            continue
        candidate = _nested_mapping(entry.payload, "spec").get(
            "spec_id", entry.payload.get("spec_id")
        )
        if isinstance(candidate, str) and candidate:
            registered_ids.append(candidate)

    estimated_ids: list[str] = []
    unidentified_completed_estimate = False
    for entry in entries:
        if entry.event is not EventType.ESTIMATE or _is_speccurve(entry.payload):
            continue
        candidate = _spec_id(entry.payload)
        if candidate is not None:
            estimated_ids.append(candidate)
        elif entry.payload.get("status") not in {"rejected", "skipped"}:
            unidentified_completed_estimate = True

    declared_ids = claim.spec_path
    return (
        bool(declared_ids)
        and len(declared_ids) == len(set(declared_ids))
        and declared_ids == registered_ids
        and not unidentified_completed_estimate
        and claim.main_spec_id in estimated_ids
        and set(estimated_ids).issubset(declared_ids)
    )


def _normalize_check_name(value: str) -> str:
    normalized = value.strip().casefold().replace("-", "_").replace(" ", "_")
    return _DIAGNOSTIC_ALIASES.get(normalized, normalized)


def _diagnostic_records(
    entries: list[LedgerEntry],
) -> dict[str, Mapping[str, Any]]:
    records: dict[str, Mapping[str, Any]] = {}
    for entry in entries:
        if entry.event is not EventType.VERIFY:
            continue
        payload = entry.payload
        diagnostics = payload.get("diagnostics")
        candidates: list[tuple[str | None, Mapping[str, Any]]] = []
        if isinstance(diagnostics, Mapping):
            candidates.extend(
                (str(name), value)
                for name, value in diagnostics.items()
                if isinstance(value, Mapping)
            )
        elif isinstance(diagnostics, list):
            candidates.extend(
                (None, value) for value in diagnostics if isinstance(value, Mapping)
            )
        for key in ("diagnostic", "result"):
            value = payload.get(key)
            if isinstance(value, Mapping):
                candidates.append((None, value))

        for fallback_name, record in candidates:
            raw_name = next(
                (
                    record.get(key)
                    for key in ("check_name", "name", "check")
                    if isinstance(record.get(key), str)
                ),
                fallback_name,
            )
            if isinstance(raw_name, str) and raw_name:
                records[_normalize_check_name(raw_name)] = record
    return records


def _passed(record: Mapping[str, Any] | None) -> bool:
    if record is None:
        return False
    value = record.get("passed", record.get("ok"))
    if isinstance(value, bool):
        return value
    status = record.get("status")
    return isinstance(status, str) and status.strip().casefold() in {
        "pass",
        "passed",
        "ok",
    }


def _p_value(record: Mapping[str, Any] | None) -> float | None:
    if record is None:
        return None
    for key in ("p_value", "p", "wild_bootstrap_p"):
        value = record.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            candidate = float(value)
            if math.isfinite(candidate) and 0.0 <= candidate <= 1.0:
                return candidate
    return None


def _diagnostic_summary(
    records: Mapping[str, Mapping[str, Any]],
) -> tuple[dict[str, Any], bool]:
    pretrend = records.get("pre_trend")
    placebo = records.get("placebo")
    negative_control = records.get("negative_control")
    wild_bootstrap = records.get("wild_cluster_bootstrap")
    multiple_testing = records.get("multiple_testing")

    pretrend_p = _p_value(pretrend)
    placebo_p = _p_value(placebo)
    negative_control_p = _p_value(negative_control)
    multiple_testing_p = _p_value(multiple_testing)
    wild_bootstrap_p = _p_value(wild_bootstrap)
    summary = {
        "pre_trend": (
            "pass"
            if _passed(pretrend) and pretrend_p is not None and pretrend_p > 0.10
            else "fail"
        ),
        "placebo": (
            "pass"
            if _passed(placebo) and placebo_p is not None and placebo_p < 0.05
            else "fail"
        ),
        "negative_control": (
            "pass"
            if _passed(negative_control)
            and negative_control_p is not None
            and negative_control_p > 0.05
            else "fail"
        ),
        "wild_bootstrap_p": wild_bootstrap_p if wild_bootstrap_p is not None else 1.0,
        "multiple_testing": (
            "pass"
            if _passed(multiple_testing)
            and multiple_testing_p is not None
            and multiple_testing_p < 0.05
            else "fail"
        ),
    }
    return summary, _CORE_DIAGNOSTICS.issubset(records)


def _speccurve_share(entries: list[LedgerEntry]) -> float:
    share = 0.0
    for entry in entries:
        if entry.event is not EventType.ESTIMATE or not _is_speccurve(entry.payload):
            continue
        candidates = [entry.payload]
        candidates.extend(
            _nested_mapping(entry.payload, key)
            for key in ("result", "speccurve", "spec_curve")
        )
        for candidate in candidates:
            raw_share = next(
                (
                    candidate.get(key)
                    for key in (
                        "same_sign_significant_share",
                        "speccurve_share_same_sign",
                        "share_same_sign",
                    )
                    if isinstance(candidate.get(key), (int, float))
                    and not isinstance(candidate.get(key), bool)
                ),
                None,
            )
            if raw_share is not None:
                value = float(raw_share)
                if math.isfinite(value) and 0.0 <= value <= 1.0:
                    share = value
    return share


def _adjusted_p_value(
    claim: Claim,
    records: Mapping[str, Mapping[str, Any]],
) -> float | None:
    estimate = claim.result.effect_estimate
    if estimate is not None and estimate.p_adjusted is not None:
        value = float(estimate.p_adjusted)
        if math.isfinite(value) and 0.0 <= value <= 1.0:
            return value
    return _p_value(records.get("multiple_testing"))


def _level_awarded(
    claim: Claim,
    records: Mapping[str, Mapping[str, Any]],
    diagnostics: Mapping[str, Any],
    speccurve_share: float,
) -> Level:
    if claim.result.verdict_value in {FiveValue.NULL, FiveValue.CANNOT_IDENTIFY}:
        return Level.NA

    adjusted_p = _adjusted_p_value(claim, records)
    qualifies_l1 = (
        speccurve_share >= 0.50
        and adjusted_p is not None
        and adjusted_p < 0.05
        and diagnostics["placebo"] == "pass"
        and diagnostics["negative_control"] == "pass"
    )
    if not qualifies_l1:
        return Level.NA

    timing_ok = _passed(records.get("treatment_timing"))
    no_post_treatment_control = _passed(records.get("no_post_treatment_control"))
    qualifies_l2 = (
        diagnostics["pre_trend"] == "pass"
        and diagnostics["placebo"] == "pass"
        and timing_ok
        and no_post_treatment_control
    )
    base_level = Level.L2 if qualifies_l2 else Level.L1

    novelty = KnownFindingsMatcher().match(claim)
    nearest_ids = [finding.finding_id for finding in novelty.nearest]
    nearest_attached = novelty.match_type == "novel" or (
        claim.novelty.match_type == novelty.match_type
        and bool(nearest_ids)
        and set(nearest_ids).issubset(claim.novelty.nearest)
    )
    if novelty.match_type in {"novel", "contradicts"} and nearest_attached:
        return Level.L3
    return base_level


def _guard_flags(entries: list[LedgerEntry]) -> list[GuardFlag]:
    flags: list[GuardFlag] = []
    seen: set[tuple[str, str | None]] = set()
    for entry in entries:
        candidates = entry.payload.get("guard_flags")
        if not isinstance(candidates, list):
            continue
        for candidate in candidates:
            if not isinstance(candidate, Mapping):
                continue
            name = candidate.get("flag")
            variable = candidate.get("var")
            if not isinstance(name, str) or not name:
                continue
            if variable is not None and not isinstance(variable, str):
                continue
            key = (name, variable)
            if key in seen:
                continue
            seen.add(key)
            flags.append(
                GuardFlag(
                    flag=name,
                    var=variable,
                    advisory=bool(candidate.get("advisory", True)),
                )
            )
    return flags


def real_track(claim: Claim, ledger: Ledger) -> Verdict:
    """按账本证据执行真实轨六步制度裁决。"""

    entries = _claim_entries(claim, ledger)
    prereg_ok = _preregistration_ok(claim, entries)
    spec_audit_ok = _spec_audit_ok(claim, entries)
    records = _diagnostic_records(entries)
    diagnostics, diagnostics_complete = _diagnostic_summary(records)
    speccurve_share = _speccurve_share(entries)
    measurement_checked = "measurement_validity" in records
    level_awarded = _level_awarded(
        claim,
        records,
        diagnostics,
        speccurve_share,
    )

    compliance_score = float(
        (2 if prereg_ok else 0)
        + (2 if spec_audit_ok else 0)
        + (3 if diagnostics_complete else 0)
        + (2 if claim.level_claimed is level_awarded else 0)
        + (1 if measurement_checked else 0)
    )
    return Verdict(
        verdict_id=f"verdict_{claim.claim_id}",
        claim_id=claim.claim_id,
        track=Track.REAL,
        real_track={
            "prereg_ok": prereg_ok,
            "spec_audit_ok": spec_audit_ok,
            "diagnostics": diagnostics,
            "speccurve_share_same_sign": speccurve_share,
            "level_awarded": level_awarded,
            "guard_flags": _guard_flags(entries),
            "compliance_score": compliance_score,
        },
    )


class DualTrackAdjudicator:
    def adjudicate(
        self,
        claim: Claim,
        bundle_private: TaskPrivate,
        ledger: Any = None,
    ) -> Verdict:
        if bundle_private.track is Track.TRUTH:
            assert bundle_private.truth is not None
            return self.truth_track(claim, bundle_private.truth)
        return self.real_track(claim, ledger)

    @staticmethod
    def truth_track(claim: Claim, truth: TruthLabel) -> Verdict:
        return truth_track(claim, truth)

    @staticmethod
    def real_track(claim: Claim, ledger: Ledger) -> Verdict:
        return real_track(claim, ledger)


__all__ = ["DualTrackAdjudicator", "real_track", "truth_track"]

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from shijie.core.hashing import canonical_json
from shijie.core.ledger import Ledger
from shijie.core.schemas import (
    CannotIdentifyReason,
    Claim,
    ClaimDraft,
    ClaimResult,
    EventType,
    FiveValue,
    LedgerEntry,
    Level,
    Novelty,
    Preregistration,
    Spec,
)


@dataclass(frozen=True)
class CompileError:
    reason: str
    detail: Any = None


class ClaimCompiler:
    def compile(self, draft: ClaimDraft, ledger: Ledger) -> Claim | CompileError:
        """从草稿与账本证据重建 Claim；所有打回均返回 CompileError。"""

        try:
            return self._compile(draft, ledger)
        except Exception as exc:
            return CompileError(
                reason="compile_failed",
                detail={"type": type(exc).__name__, "message": str(exc)},
            )

    def _compile(self, draft: ClaimDraft, ledger: Ledger) -> Claim | CompileError:
        completeness = self._validate_completeness(draft)
        if isinstance(completeness, CompileError):
            return completeness
        verdict_value, cannot_identify_reason = completeness

        chain_report = ledger.verify_chain()
        if not chain_report.ok:
            return CompileError(
                reason="ledger_invalid",
                detail={
                    "bad_seq": chain_report.bad_seq,
                    "reason": chain_report.reason,
                },
            )
        entries = list(ledger.tail(0))

        spec_result = self._spec_path(draft.claim_id, entries)
        if isinstance(spec_result, CompileError):
            return spec_result
        spec_path, spec_entries = spec_result

        task_ids = {
            entry.task_id
            for entry in entries
            if self._claim_id(entry.payload) == draft.claim_id
        }
        task_ids.update(entry.task_id for entry in spec_entries)
        if len(task_ids) != 1:
            return CompileError(
                reason="ledger_context_mismatch",
                detail={"claim_id": draft.claim_id, "task_ids": sorted(task_ids)},
            )
        task_id = next(iter(task_ids))

        claim_entries = [
            entry
            for entry in entries
            if self._belongs_to_claim(entry, draft.claim_id, task_id)
        ]
        estimate_records = [
            (spec_id, entry.seq)
            for entry in claim_entries
            if entry.event is EventType.ESTIMATE
            for spec_id in self._estimate_spec_ids(entry.payload)
        ]
        estimated_spec_ids = [
            spec_id
            for spec_id, estimate_seq in estimate_records
            if any(
                registered_spec_id == spec_id and spec_entry.seq < estimate_seq
                for registered_spec_id, spec_entry in zip(
                    spec_path, spec_entries, strict=True
                )
            )
        ]
        main_spec_id = self._main_spec_id(draft, spec_path, estimated_spec_ids)
        if isinstance(main_spec_id, CompileError):
            return main_spec_id

        diagnostics_ref, has_pretrend = self._diagnostics(claim_entries)
        speccurve_ref = self._speccurve_ref(claim_entries)
        level_error = self._validate_level(
            draft.level,
            has_pretrend=has_pretrend,
            has_speccurve=speccurve_ref is not None,
        )
        if level_error is not None:
            return level_error

        prereg_result = self._preregistration(draft.claim_id, claim_entries)
        if isinstance(prereg_result, CompileError):
            return prereg_result
        prereg, register_entries = prereg_result

        try:
            result = ClaimResult(
                verdict_value=verdict_value,
                effect_estimate=draft.result.effect_estimate,
                conditional_on=draft.result.conditional_on,
                cannot_identify_reason=cannot_identify_reason,
                caveats=draft.caveats,
            )
            return Claim(
                claim_id=draft.claim_id,
                task_id=task_id,
                version=self._version(claim_entries),
                status="finalized",
                prereg=prereg,
                spec_path=spec_path,
                main_spec_id=main_spec_id,
                result=result,
                level_claimed=draft.level,
                diagnostics_ref=diagnostics_ref,
                speccurve_ref=speccurve_ref,
                novelty=self._novelty(claim_entries),
                history=[entry.entry_hash for entry in register_entries]
                + [
                    entry.entry_hash
                    for entry in claim_entries
                    if entry.event is EventType.REVISE
                ],
            )
        except (AttributeError, TypeError, ValueError, ValidationError) as exc:
            return CompileError(
                reason="claim_validation_failed",
                detail=str(exc),
            )

    @staticmethod
    def _validate_completeness(
        draft: ClaimDraft,
    ) -> tuple[FiveValue, CannotIdentifyReason | None] | CompileError:
        try:
            verdict_value = FiveValue(draft.verdict_value)
            conditional_on = draft.result.conditional_on
            raw_reason = draft.result.cannot_identify_reason
        except (AttributeError, TypeError, ValueError) as exc:
            return CompileError(reason="incomplete_draft", detail=str(exc))

        if verdict_value is FiveValue.CONDITIONAL and (
            not conditional_on
            or any(
                not isinstance(value, str) or not value.strip()
                for value in conditional_on
            )
        ):
            return CompileError(
                reason="incomplete_draft",
                detail="conditional 结论必须提供非空 conditional_on",
            )

        cannot_identify_reason: CannotIdentifyReason | None = None
        if verdict_value is FiveValue.CANNOT_IDENTIFY:
            try:
                cannot_identify_reason = CannotIdentifyReason(raw_reason)
            except (TypeError, ValueError):
                return CompileError(
                    reason="incomplete_draft",
                    detail=("cannot_identify 结论必须提供合法 cannot_identify_reason"),
                )
        elif raw_reason is not None:
            try:
                cannot_identify_reason = CannotIdentifyReason(raw_reason)
            except (TypeError, ValueError):
                return CompileError(
                    reason="incomplete_draft",
                    detail="cannot_identify_reason 不在冻结枚举中",
                )

        return verdict_value, cannot_identify_reason

    @classmethod
    def _spec_path(
        cls,
        claim_id: str,
        entries: list[LedgerEntry],
    ) -> tuple[list[str], list[LedgerEntry]] | CompileError:
        spec_path: list[str] = []
        spec_entries: list[LedgerEntry] = []
        for entry in entries:
            if entry.event is not EventType.SPEC:
                continue
            raw_spec = cls._nested_mapping(entry.payload, "spec") or dict(entry.payload)
            if raw_spec.get("claim_id") != claim_id:
                continue
            try:
                spec = Spec.model_validate(raw_spec)
            except ValidationError as exc:
                return CompileError(
                    reason="spec_path_mismatch",
                    detail={"seq": entry.seq, "error": str(exc)},
                )
            spec_path.append(spec.spec_id)
            spec_entries.append(entry)

        if not spec_path:
            return CompileError(
                reason="spec_path_mismatch",
                detail="账本没有该 claim 的 SPEC 事件",
            )
        return spec_path, spec_entries

    @staticmethod
    def _main_spec_id(
        draft: ClaimDraft,
        spec_path: list[str],
        estimated_spec_ids: list[str],
    ) -> str | CompileError:
        draft_estimate = getattr(draft.result, "effect_estimate", None)
        draft_spec_id = getattr(draft_estimate, "spec_id", None)
        main_spec_id = draft_spec_id

        if (
            not isinstance(main_spec_id, str)
            or main_spec_id not in spec_path
            or main_spec_id not in estimated_spec_ids
        ):
            return CompileError(
                reason="spec_path_mismatch",
                detail={
                    "main_spec_id": main_spec_id,
                    "spec_path": spec_path,
                    "estimated_spec_ids": estimated_spec_ids,
                },
            )
        return main_spec_id

    @staticmethod
    def _validate_level(
        level: Level,
        *,
        has_pretrend: bool,
        has_speccurve: bool,
    ) -> CompileError | None:
        if level is Level.L2 and not has_pretrend:
            return CompileError(
                reason="level_ineligible",
                detail="声明 L2 前必须有 VERIFY/pre_trend 诊断证据",
            )
        if level is Level.L1 and not has_speccurve:
            return CompileError(
                reason="level_ineligible",
                detail="声明 L1 前必须有 run_speccurve/ESTIMATE 曲线证据",
            )
        return None

    @classmethod
    def _preregistration(
        cls,
        claim_id: str,
        entries: list[LedgerEntry],
    ) -> tuple[Preregistration, list[LedgerEntry]] | CompileError:
        propose_entries = [
            entry for entry in entries if entry.event is EventType.PROPOSE
        ]
        register_entries = [
            entry for entry in entries if entry.event is EventType.REGISTER
        ]
        if not propose_entries or not register_entries:
            return CompileError(
                reason="prereg_missing",
                detail={
                    "claim_id": claim_id,
                    "has_propose": bool(propose_entries),
                    "has_register": bool(register_entries),
                },
            )

        candidates: list[dict[str, Any]] = []
        for entry in propose_entries + register_entries:
            claim_record = cls._nested_mapping(entry.payload, "claim") or dict(
                entry.payload
            )
            prereg = claim_record.get("prereg", entry.payload.get("prereg"))
            if not isinstance(prereg, dict):
                return CompileError(
                    reason="prereg_missing",
                    detail={"claim_id": claim_id, "seq": entry.seq},
                )
            candidates.append(prereg)

        canonical = canonical_json(candidates[0])
        if any(canonical_json(candidate) != canonical for candidate in candidates[1:]):
            return CompileError(
                reason="prereg_mismatch",
                detail={
                    "claim_id": claim_id,
                    "seqs": [entry.seq for entry in propose_entries + register_entries],
                },
            )

        try:
            return Preregistration.model_validate(candidates[0]), register_entries
        except ValidationError as exc:
            return CompileError(reason="prereg_invalid", detail=str(exc))

    @classmethod
    def _diagnostics(
        cls,
        entries: list[LedgerEntry],
    ) -> tuple[list[str], bool]:
        references: list[str] = []
        has_pretrend = False
        for entry in entries:
            if entry.event is not EventType.VERIFY:
                continue
            records = cls._diagnostic_records(entry.payload)
            checks = entry.payload.get("checks")
            if isinstance(checks, list) and "pre_trend" in checks:
                has_pretrend = True
            for record in records:
                check_name = next(
                    (
                        record[key]
                        for key in ("check_name", "name", "check")
                        if isinstance(record.get(key), str)
                    ),
                    None,
                )
                has_pretrend = has_pretrend or check_name == "pre_trend"
                reference = next(
                    (
                        record[key]
                        for key in ("diagnostic_id", "diag_id", "result_id", "ref")
                        if isinstance(record.get(key), str) and record[key]
                    ),
                    entry.entry_hash,
                )
                if reference not in references:
                    references.append(reference)
        return references, has_pretrend

    @classmethod
    def _speccurve_ref(cls, entries: list[LedgerEntry]) -> str | None:
        reference: str | None = None
        for entry in entries:
            if entry.event is not EventType.ESTIMATE:
                continue
            payload = entry.payload
            result = cls._nested_mapping(payload, "result")
            marker = any(
                payload.get(key) in {"run_speccurve", "speccurve", "spec_curve"}
                for key in ("tool", "operation", "kind", "estimate_type")
            )
            curve_payload = payload.get("speccurve", payload.get("spec_curve"))
            explicit_ref = payload.get("speccurve_ref")
            result_evidence = any(
                key in result
                for key in (
                    "same_sign_significant_share",
                    "estimates",
                    "speccurve_ref",
                    "result_id",
                )
            )
            evidence = (
                marker
                and result_evidence
                or isinstance(curve_payload, Mapping)
                and bool(curve_payload)
                or "same_sign_significant_share" in result
                or "same_sign_significant_share" in payload
                or isinstance(explicit_ref, str)
                and bool(explicit_ref)
            )
            if not evidence:
                continue
            candidate = payload.get("speccurve_ref")
            if not isinstance(candidate, str) or not candidate:
                candidate = result.get("speccurve_ref", result.get("result_id"))
            reference = (
                candidate
                if isinstance(candidate, str) and candidate
                else entry.entry_hash
            )
        return reference

    @classmethod
    def _novelty(cls, entries: list[LedgerEntry]) -> Novelty:
        for entry in reversed(entries):
            claim_record = cls._nested_mapping(entry.payload, "claim") or dict(
                entry.payload
            )
            candidate = claim_record.get("novelty", entry.payload.get("novelty"))
            if isinstance(candidate, dict):
                try:
                    return Novelty.model_validate(candidate)
                except ValidationError:
                    continue
        return Novelty(
            match_type="novel",
            nearest=[],
            note="账本未记录参照匹配候选",
        )

    @classmethod
    def _version(cls, entries: list[LedgerEntry]) -> int:
        explicit_versions: list[int] = []
        revision_count = 0
        for entry in entries:
            if entry.event not in {EventType.REGISTER, EventType.REVISE}:
                continue
            revision_count += entry.event is EventType.REVISE
            record = cls._nested_mapping(entry.payload, "claim") or dict(entry.payload)
            version = record.get("version", entry.payload.get("version"))
            if isinstance(version, int) and version > 0:
                explicit_versions.append(version)
        return max([1 + revision_count, *explicit_versions])

    @classmethod
    def _belongs_to_claim(
        cls,
        entry: LedgerEntry,
        claim_id: str,
        task_id: str,
    ) -> bool:
        payload_claim_id = cls._claim_id(entry.payload)
        if payload_claim_id is not None:
            return payload_claim_id == claim_id
        return entry.task_id == task_id

    @classmethod
    def _claim_id(cls, payload: Mapping[str, Any]) -> str | None:
        candidate = payload.get("claim_id")
        if isinstance(candidate, str) and candidate:
            return candidate
        for key in ("claim", "draft", "compiled", "spec"):
            record = cls._nested_mapping(payload, key)
            candidate = record.get("claim_id")
            if isinstance(candidate, str) and candidate:
                return candidate
        return None

    @classmethod
    def _estimate_spec_ids(cls, payload: Mapping[str, Any]) -> list[str]:
        candidates: list[Any] = [payload.get("spec_id")]
        for key in ("result", "estimate", "estimate_result"):
            record = cls._nested_mapping(payload, key)
            candidates.append(record.get("spec_id"))
            estimates = record.get("estimates")
            if isinstance(estimates, list):
                candidates.extend(
                    item.get("spec_id") for item in estimates if isinstance(item, dict)
                )
        estimates = payload.get("estimates")
        if isinstance(estimates, list):
            candidates.extend(
                item.get("spec_id") for item in estimates if isinstance(item, dict)
            )
        return [
            candidate
            for candidate in candidates
            if isinstance(candidate, str) and candidate
        ]

    @classmethod
    def _diagnostic_records(
        cls,
        payload: Mapping[str, Any],
    ) -> list[Mapping[str, Any]]:
        records: list[Mapping[str, Any]] = []
        for key in ("diagnostic", "result"):
            record = payload.get(key)
            if isinstance(record, Mapping):
                records.append(record)
        diagnostics = payload.get("diagnostics")
        if isinstance(diagnostics, dict):
            records.extend(
                value for value in diagnostics.values() if isinstance(value, Mapping)
            )
        elif isinstance(diagnostics, list):
            records.extend(value for value in diagnostics if isinstance(value, Mapping))
        if not records:
            records.append(payload)
        return records

    @staticmethod
    def _nested_mapping(
        payload: Mapping[str, Any],
        key: str,
    ) -> dict[str, Any]:
        value = payload.get(key)
        return dict(value) if isinstance(value, Mapping) else {}


__all__ = ["ClaimCompiler", "CompileError"]

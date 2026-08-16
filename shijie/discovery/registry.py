"""并发安全的真实发现 JSONL 事件库。"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from shijie.core.hashing import canonical_json
from shijie.discovery.promotion import PromotionDecision


class RealFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: Literal["finding"] = "finding"
    finding_id: str
    dedupe_key: str
    idea_id: str
    run_id: str
    task_id: str
    claim_id: str
    main_spec_id: str
    x: str
    y: str
    expected_direction: str
    beta: float
    ci: tuple[float, float]
    p: float
    n: int
    population: str
    sample_filter: str
    dataset_id: str
    dataset_profile_sha256: str
    connector_fingerprint: str
    ledger_head: str
    research_relation: str = "government_to_firm"
    government_level: str = "not_applicable"
    agenda: str = "legacy_unspecified"
    sample_domain: str = "legacy_unspecified"
    hypothesis_family: str = "legacy_single_run"
    topic_cell_id: str = "legacy_unspecified"


class EvidenceEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: Literal["evidence"] = "evidence"
    finding_id: str
    run_id: str
    claim_id: str
    main_spec_id: str
    ledger_head: str


class InvalidationEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: Literal["invalidation"] = "invalidation"
    finding_id: str
    run_id: str
    reason: str


class RegistryWriteResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    added: bool
    evidence_added: bool
    finding_id: str | None
    unique_findings: int


_LOCKS_GUARD = threading.Lock()
_LOCKS: dict[Path, threading.Lock] = {}


class RealFindingsRegistry:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.lock_path = self.path.with_suffix(self.path.suffix + ".lock")

    def record(
        self,
        *,
        promotion: PromotionDecision,
        run_id: str,
        task_id: str,
        claim_id: str,
        main_spec_id: str,
        x: str,
        y: str,
        expected_direction: str,
        beta: float,
        ci: tuple[float, float],
        p: float,
        n: int,
        population: str,
        sample_filter: str,
        dataset_id: str,
        dataset_profile_sha256: str,
        connector_fingerprint: str,
        ledger_head: str,
        research_relation: str = "government_to_firm",
        government_level: str = "not_applicable",
        agenda: str = "legacy_unspecified",
        sample_domain: str = "legacy_unspecified",
        hypothesis_family: str = "legacy_single_run",
        topic_cell_id: str = "legacy_unspecified",
    ) -> RegistryWriteResult:
        if not promotion.passed:
            return RegistryWriteResult(
                added=False,
                evidence_added=False,
                finding_id=None,
                unique_findings=len(self.findings()),
            )
        if not promotion.idea_id:
            raise ValueError("晋级发现缺少 idea_id")

        dedupe_material = {
            "x": x,
            "y": y,
            "research_relation": research_relation,
            "government_level": government_level,
            "sample_domain": sample_domain,
        }
        dedupe_key = hashlib.sha256(canonical_json(dedupe_material)).hexdigest()
        finding_id = f"finding_{dedupe_key[:16]}"
        finding = RealFinding(
            finding_id=finding_id,
            dedupe_key=dedupe_key,
            idea_id=promotion.idea_id,
            run_id=run_id,
            task_id=task_id,
            claim_id=claim_id,
            main_spec_id=main_spec_id,
            x=x,
            y=y,
            expected_direction=expected_direction,
            beta=beta,
            ci=ci,
            p=p,
            n=n,
            population=population,
            sample_filter=sample_filter,
            dataset_id=dataset_id,
            dataset_profile_sha256=dataset_profile_sha256,
            connector_fingerprint=connector_fingerprint,
            ledger_head=ledger_head,
            research_relation=research_relation,
            government_level=government_level,
            agenda=agenda,
            sample_domain=sample_domain,
            hypothesis_family=hypothesis_family,
            topic_cell_id=topic_cell_id,
        )
        evidence = EvidenceEvent(
            finding_id=finding_id,
            run_id=run_id,
            claim_id=claim_id,
            main_spec_id=main_spec_id,
            ledger_head=ledger_head,
        )

        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        thread_lock = self._thread_lock()
        with thread_lock, self.lock_path.open("a+b") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            findings, evidence_runs, invalidations = self._read_events()
            active_count = len(findings) - len(invalidations)
            existing = findings.get(finding_id)
            if existing is None:
                existing = self._semantic_match(
                    findings,
                    x=x,
                    y=y,
                    research_relation=research_relation,
                    government_level=government_level,
                    sample_domain=sample_domain,
                )
                if existing is not None:
                    finding_id = existing.finding_id
                    evidence = evidence.model_copy(update={"finding_id": finding_id})
            if existing is not None and finding_id in invalidations:
                return RegistryWriteResult(
                    added=False,
                    evidence_added=False,
                    finding_id=finding_id,
                    unique_findings=active_count,
                )
            if existing is None:
                self._append_event(finding.model_dump(mode="json"))
                return RegistryWriteResult(
                    added=True,
                    evidence_added=True,
                    finding_id=finding_id,
                    unique_findings=active_count + 1,
                )
            if run_id in evidence_runs.get(finding_id, set()):
                return RegistryWriteResult(
                    added=False,
                    evidence_added=False,
                    finding_id=finding_id,
                    unique_findings=active_count,
                )
            self._append_event(evidence.model_dump(mode="json"))
            return RegistryWriteResult(
                added=False,
                evidence_added=True,
                finding_id=finding_id,
                unique_findings=active_count,
            )

    def invalidate(self, *, finding_id: str, run_id: str, reason: str) -> bool:
        """Append an audit-preserving invalidation instead of deleting a finding."""

        if not reason.strip():
            raise ValueError("发现失效原因不得为空")
        thread_lock = self._thread_lock()
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        with thread_lock, self.lock_path.open("a+b") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            findings, _, invalidations = self._read_events()
            if finding_id not in findings:
                raise KeyError(f"未知 finding_id: {finding_id}")
            if finding_id in invalidations:
                return False
            event = InvalidationEvent(
                finding_id=finding_id,
                run_id=run_id,
                reason=reason.strip(),
            )
            self._append_event(event.model_dump(mode="json"))
            return True

    @staticmethod
    def _semantic_match(
        findings: dict[str, RealFinding],
        *,
        x: str,
        y: str,
        research_relation: str,
        government_level: str,
        sample_domain: str,
    ) -> RealFinding | None:
        for finding in findings.values():
            same_domain = finding.sample_domain in {
                sample_domain,
                "legacy_unspecified",
            }
            if (
                finding.x == x
                and finding.y == y
                and finding.research_relation == research_relation
                and finding.government_level == government_level
                and same_domain
            ):
                return finding
        return None

    def findings(self, *, include_invalidated: bool = False) -> list[dict[str, Any]]:
        thread_lock = self._thread_lock()
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        with thread_lock, self.lock_path.open("a+b") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_SH)
            findings, evidence_runs, invalidations = self._read_events()
        result: list[dict[str, Any]] = []
        for finding_id, finding in findings.items():
            invalidation = invalidations.get(finding_id)
            if invalidation is not None and not include_invalidated:
                continue
            payload = finding.model_dump(mode="json")
            payload["evidence_run_ids"] = sorted(evidence_runs[finding_id])
            payload["invalidated"] = invalidation is not None
            payload["invalidation_reason"] = (
                invalidation.reason if invalidation is not None else None
            )
            result.append(payload)
        return result

    def _read_events(
        self,
    ) -> tuple[
        dict[str, RealFinding],
        dict[str, set[str]],
        dict[str, InvalidationEvent],
    ]:
        if not self.path.exists():
            return {}, {}, {}
        raw = self.path.read_bytes()
        if raw and not raw.endswith(b"\n"):
            raise ValueError("真实发现 registry 存在损坏尾行，拒绝读写")
        findings: dict[str, RealFinding] = {}
        evidence_runs: dict[str, set[str]] = {}
        invalidations: dict[str, InvalidationEvent] = {}
        for line_number, raw_line in enumerate(raw.splitlines(), start=1):
            try:
                payload = json.loads(raw_line)
                event = payload.get("event")
                if event == "finding":
                    finding = RealFinding.model_validate(payload)
                    if finding.finding_id in findings:
                        raise ValueError("重复 finding 事件")
                    findings[finding.finding_id] = finding
                    evidence_runs[finding.finding_id] = {finding.run_id}
                elif event == "evidence":
                    evidence = EvidenceEvent.model_validate(payload)
                    if evidence.finding_id not in findings:
                        raise ValueError("evidence 引用了不存在的 finding")
                    evidence_runs[evidence.finding_id].add(evidence.run_id)
                elif event == "invalidation":
                    invalidation = InvalidationEvent.model_validate(payload)
                    if invalidation.finding_id not in findings:
                        raise ValueError("invalidation 引用了不存在的 finding")
                    if invalidation.finding_id in invalidations:
                        raise ValueError("重复 invalidation 事件")
                    invalidations[invalidation.finding_id] = invalidation
                else:
                    raise ValueError(f"未知 event: {event!r}")
            except Exception as exc:
                raise ValueError(
                    f"真实发现 registry 第 {line_number} 行损坏: {exc}"
                ) from exc
        return findings, evidence_runs, invalidations

    def _append_event(self, payload: dict[str, Any]) -> None:
        encoded = canonical_json(payload) + b"\n"
        descriptor = os.open(
            self.path,
            os.O_APPEND | os.O_CREAT | os.O_WRONLY,
            0o644,
        )
        try:
            view = memoryview(encoded)
            while view:
                written = os.write(descriptor, view)
                if written <= 0:
                    raise OSError("真实发现 registry 写入失败")
                view = view[written:]
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def _thread_lock(self) -> threading.Lock:
        key = self.path.resolve()
        with _LOCKS_GUARD:
            return _LOCKS.setdefault(key, threading.Lock())


__all__ = [
    "EvidenceEvent",
    "InvalidationEvent",
    "RealFinding",
    "RealFindingsRegistry",
    "RegistryWriteResult",
]

from __future__ import annotations

import copy
import fcntl
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

from pydantic import ValidationError

from shijie.core.hashing import canonical_json, sha256_hex
from shijie.core.schemas import EventType, LedgerEntry


@dataclass(frozen=True)
class ChainReport:
    ok: bool
    bad_seq: int | None = None
    checked_entries: int = 0
    reason: str | None = None

    @property
    def first_bad_seq(self) -> int | None:
        return self.bad_seq


@dataclass
class WorldState:
    claims: dict[str, dict[str, Any]] = field(default_factory=dict)
    verdicts: dict[str, dict[str, Any]] = field(default_factory=dict)
    scorecards: dict[str, dict[str, Any]] = field(default_factory=dict)
    run_scorecard: dict[str, Any] | None = None
    last_seq: int = -1

    @property
    def scores(self) -> dict[str, dict[str, Any]]:
        return self.scorecards


ReExecuteHook = Callable[
    [dict[str, Any], dict[str, Any], LedgerEntry],
    Any,
]


class Ledger:
    def __init__(self, path: Path, run_meta: dict[str, Any]) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.genesis_hash = sha256_hex(canonical_json(run_meta))

    def append(self, entry: LedgerEntry) -> str:
        flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
        descriptor = os.open(self.path, flags, 0o644)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            report, seq, prev_hash = self._scan_chain()
            if not report.ok:
                raise ValueError(f"账本链在 seq={report.bad_seq} 损坏，拒绝追加")

            payload_hash = sha256_hex(canonical_json(entry.payload))
            entry_hash = self._calculate_entry_hash(
                entry,
                seq=seq,
                payload_hash=payload_hash,
                prev_hash=prev_hash,
            )
            corrected = entry.model_copy(
                update={
                    "seq": seq,
                    "payload_hash": payload_hash,
                    "prev_hash": prev_hash,
                    "entry_hash": entry_hash,
                }
            )
            encoded = (
                canonical_json(corrected.model_dump(mode="json", by_alias=True)) + b"\n"
            )
            self._write_all(descriptor, encoded)
            os.fsync(descriptor)
            return entry_hash
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)

    def verify_chain(self) -> ChainReport:
        report, _, _ = self._scan_chain()
        return report

    def replay(
        self,
        until_seq: int | None = None,
        re_execute: ReExecuteHook | None = None,
    ) -> WorldState:
        report = self.verify_chain()
        if not report.ok:
            raise ValueError(f"账本链在 seq={report.bad_seq} 损坏，无法重放")
        if re_execute is not None and not callable(re_execute):
            raise TypeError("re_execute 必须是可调用对象")

        state = WorldState()
        registered_specs: dict[str, dict[str, Any]] = {}
        for entry in self.tail(0):
            if until_seq is not None and entry.seq > until_seq:
                break
            self._apply_event(state, entry)
            if entry.event is EventType.SPEC:
                spec = entry.payload.get("spec")
                if isinstance(spec, dict) and isinstance(spec.get("spec_id"), str):
                    registered_specs[spec["spec_id"]] = copy.deepcopy(spec)
            if (
                re_execute is not None
                and entry.event is EventType.ESTIMATE
                and entry.payload.get("tool") == "estimate"
                and entry.payload.get("status") == "completed"
            ):
                spec_id = entry.payload.get("spec_id")
                result = entry.payload.get("result")
                if not isinstance(spec_id, str) or spec_id not in registered_specs:
                    raise ValueError(f"ESTIMATE seq={entry.seq} 找不到已注册规格")
                if not isinstance(result, dict):
                    raise ValueError(f"ESTIMATE seq={entry.seq} 缺少结构化结果")
                re_execute(
                    copy.deepcopy(registered_specs[spec_id]),
                    copy.deepcopy(result),
                    entry,
                )
            state.last_seq = entry.seq
        return state

    def tail(self, from_seq: int) -> Iterator[LedgerEntry]:
        if not self.path.exists():
            return

        with self.path.open("rb") as ledger_file:
            for raw_line in ledger_file:
                entry = LedgerEntry.model_validate_json(raw_line)
                if entry.seq >= from_seq:
                    yield entry

    def _scan_chain(self) -> tuple[ChainReport, int, str]:
        expected_seq = 0
        expected_prev_hash = self.genesis_hash
        if not self.path.exists():
            return ChainReport(ok=True), expected_seq, expected_prev_hash

        with self.path.open("rb") as ledger_file:
            for raw_line in ledger_file:
                try:
                    entry = LedgerEntry.model_validate_json(raw_line)
                except (ValidationError, ValueError) as exc:
                    return (
                        ChainReport(
                            ok=False,
                            bad_seq=expected_seq,
                            checked_entries=expected_seq,
                            reason=f"条目不是合法 LedgerEntry: {exc}",
                        ),
                        expected_seq,
                        expected_prev_hash,
                    )

                if entry.seq != expected_seq:
                    return (
                        ChainReport(
                            ok=False,
                            bad_seq=entry.seq,
                            checked_entries=expected_seq,
                            reason=(
                                f"序号不连续: 期望 {expected_seq}, 实际 {entry.seq}"
                            ),
                        ),
                        expected_seq,
                        expected_prev_hash,
                    )

                payload_hash = sha256_hex(canonical_json(entry.payload))
                if entry.payload_hash != payload_hash:
                    return (
                        ChainReport(
                            ok=False,
                            bad_seq=entry.seq,
                            checked_entries=expected_seq,
                            reason="payload_hash 不匹配",
                        ),
                        expected_seq,
                        expected_prev_hash,
                    )

                if entry.prev_hash != expected_prev_hash:
                    return (
                        ChainReport(
                            ok=False,
                            bad_seq=entry.seq,
                            checked_entries=expected_seq,
                            reason="prev_hash 不匹配",
                        ),
                        expected_seq,
                        expected_prev_hash,
                    )

                entry_hash = self._calculate_entry_hash(
                    entry,
                    seq=entry.seq,
                    payload_hash=payload_hash,
                    prev_hash=expected_prev_hash,
                )
                if entry.entry_hash != entry_hash:
                    return (
                        ChainReport(
                            ok=False,
                            bad_seq=entry.seq,
                            checked_entries=expected_seq,
                            reason="entry_hash 不匹配",
                        ),
                        expected_seq,
                        expected_prev_hash,
                    )

                expected_seq += 1
                expected_prev_hash = entry.entry_hash

        return (
            ChainReport(ok=True, checked_entries=expected_seq),
            expected_seq,
            expected_prev_hash,
        )

    @staticmethod
    def _calculate_entry_hash(
        entry: LedgerEntry,
        *,
        seq: int,
        payload_hash: str,
        prev_hash: str,
    ) -> str:
        serialized = entry.model_dump(mode="json", by_alias=True)
        material = {
            "seq": seq,
            "ts": serialized["ts"],
            "run_id": entry.run_id,
            "task_id": entry.task_id,
            "actor": entry.actor,
            "event": serialized["event"],
            "payload_hash": payload_hash,
            "prev_hash": prev_hash,
        }
        return sha256_hex(canonical_json(material))

    @staticmethod
    def _write_all(descriptor: int, data: bytes) -> None:
        remaining = memoryview(data)
        while remaining:
            written = os.write(descriptor, remaining)
            if written == 0:
                raise OSError("账本写入未取得进展")
            remaining = remaining[written:]

    @classmethod
    def _apply_event(cls, state: WorldState, entry: LedgerEntry) -> None:
        payload = copy.deepcopy(entry.payload)
        if entry.event in {EventType.PROPOSE, EventType.REGISTER}:
            claim = cls._nested_record(payload, "claim", "draft")
            claim_id = cls._require_claim_id(claim, payload, entry)
            current = state.claims.setdefault(claim_id, {})
            current.update(claim)
            current["status"] = (
                "draft" if entry.event is EventType.PROPOSE else "registered"
            )
            return

        if entry.event in {EventType.FINALIZE, EventType.COMPILE}:
            claim = cls._nested_record(payload, "claim", "compiled")
            claim_id = cls._require_claim_id(claim, payload, entry)
            current = state.claims.setdefault(claim_id, {"claim_id": claim_id})
            current.update(claim)
            current["status"] = "finalized"
            return

        if entry.event is EventType.VERDICT:
            verdict = cls._nested_record(payload, "verdict")
            claim_id = cls._require_claim_id(verdict, payload, entry)
            state.verdicts[claim_id] = verdict
            return

        if entry.event is EventType.SCORE:
            scorecard = cls._nested_record(
                payload,
                "scorecard",
                "scorecard_row",
                "score",
            )
            claim_id = cls._claim_id(scorecard, payload)
            if claim_id is None:
                state.run_scorecard = scorecard
            else:
                state.scorecards[claim_id] = scorecard
            return

        if entry.event is EventType.ARCHIVE:
            archived = cls._nested_record(payload, "claim", "archive")
            claim_id = cls._require_claim_id(archived, payload, entry)
            current = state.claims.setdefault(claim_id, {"claim_id": claim_id})
            current.update(archived)
            current["status"] = "archived"

    @staticmethod
    def _nested_record(payload: dict[str, Any], *keys: str) -> dict[str, Any]:
        for key in keys:
            value = payload.get(key)
            if isinstance(value, dict):
                return value
        return payload

    @staticmethod
    def _claim_id(record: dict[str, Any], payload: dict[str, Any]) -> str | None:
        for candidate in (record.get("claim_id"), payload.get("claim_id")):
            if isinstance(candidate, str) and candidate:
                return candidate
        return None

    @classmethod
    def _require_claim_id(
        cls,
        record: dict[str, Any],
        payload: dict[str, Any],
        entry: LedgerEntry,
    ) -> str:
        claim_id = cls._claim_id(record, payload)
        if claim_id is None:
            raise ValueError(f"{entry.event.value} 事件缺少 claim_id")
        return claim_id


__all__ = ["ChainReport", "Ledger", "ReExecuteHook", "WorldState"]

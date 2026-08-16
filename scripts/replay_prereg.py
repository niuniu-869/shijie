from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from shijie.adjudicate.adjudicator import (
    _payload_claim_id,
    _preregistration_ok,
)
from shijie.core.schemas import Claim, EventType, LedgerEntry


class ReplayError(RuntimeError):
    """历史账本无法可靠回放预注册判定。"""


def _arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="只读回放历史账本中的 prereg_ok 判定。",
    )
    parser.add_argument(
        "run_dirs",
        nargs="+",
        type=Path,
        metavar="RUN_DIR",
        help="包含 ledger.jsonl 的 runs/<run_dir>",
    )
    return parser.parse_args(argv)


def _load_entries(run_dir: Path) -> list[LedgerEntry]:
    if not run_dir.is_dir():
        raise ReplayError(f"run 路径不存在或不是目录：{run_dir}")
    ledger_path = run_dir / "ledger.jsonl"
    if not ledger_path.is_file():
        raise ReplayError(f"run 缺少 ledger.jsonl：{run_dir}")

    entries: list[LedgerEntry] = []
    for line_number, line in enumerate(
        ledger_path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        try:
            entries.append(LedgerEntry.model_validate(json.loads(line)))
        except (json.JSONDecodeError, ValueError) as exc:
            raise ReplayError(
                f"{ledger_path} 第 {line_number} 行不是合法 LedgerEntry：{exc}"
            ) from exc
    if not entries:
        raise ReplayError(f"账本为空：{ledger_path}")
    return entries


def _claims(entries: list[LedgerEntry]) -> dict[str, Claim]:
    claims: dict[str, Claim] = {}
    for entry in entries:
        if entry.event not in {EventType.COMPILE, EventType.ARCHIVE}:
            continue
        candidate = entry.payload.get("claim")
        if not isinstance(candidate, Mapping):
            continue
        try:
            claim = Claim.model_validate(candidate)
        except ValueError as exc:
            raise ReplayError(
                f"seq={entry.seq} 的 {entry.event.value}.payload.claim 无法解析：{exc}"
            ) from exc
        claims[claim.claim_id] = claim
    return claims


def _claim_entries(
    claim: Claim,
    entries: list[LedgerEntry],
) -> list[LedgerEntry]:
    matched: list[LedgerEntry] = []
    for entry in entries:
        payload_claim_id = _payload_claim_id(entry.payload)
        if payload_claim_id is not None:
            if payload_claim_id == claim.claim_id:
                matched.append(entry)
            continue
        if entry.task_id == claim.task_id:
            matched.append(entry)
    return matched


def _old_prereg_ok(entry: LedgerEntry) -> tuple[str, bool]:
    verdict = entry.payload.get("verdict")
    if not isinstance(verdict, Mapping):
        raise ReplayError(f"seq={entry.seq} 的 VERDICT.payload.verdict 缺失")
    claim_id = verdict.get("claim_id", entry.payload.get("claim_id"))
    real_track = verdict.get("real_track")
    if not isinstance(claim_id, str) or not claim_id:
        raise ReplayError(f"seq={entry.seq} 的 VERDICT 缺少 claim_id")
    if not isinstance(real_track, Mapping):
        raise ReplayError(f"seq={entry.seq} 的 VERDICT 缺少 real_track")
    old_value = real_track.get("prereg_ok")
    if not isinstance(old_value, bool):
        raise ReplayError(f"seq={entry.seq} 的 real_track.prereg_ok 不是布尔值")
    return claim_id, old_value


def _missing_diagnostics(
    entries: list[LedgerEntry],
    claim_id: str,
) -> list[Any]:
    missing: list[Any] = []
    for entry in entries:
        if (
            entry.event is not EventType.EXEC
            or entry.payload.get("claim_id") != claim_id
            or entry.payload.get("tool") != "prereg_diagnostics_audit"
        ):
            continue
        value = entry.payload.get("missing_diagnostics")
        if isinstance(value, list):
            missing.extend(value)
        elif value:
            missing.append(value)
    return missing


def _bool_text(value: bool) -> str:
    return "true" if value else "false"


def _replay_run(run_dir: Path) -> list[tuple[str, str, bool, bool, list[Any]]]:
    entries = _load_entries(run_dir)
    run_ids = {entry.run_id for entry in entries}
    if len(run_ids) != 1:
        raise ReplayError(f"账本包含多个 run_id：{run_dir}")
    run_id = next(iter(run_ids))
    claims = _claims(entries)
    rows: list[tuple[str, str, bool, bool, list[Any]]] = []
    for entry in entries:
        if entry.event is not EventType.VERDICT:
            continue
        claim_id, old_value = _old_prereg_ok(entry)
        claim = claims.get(claim_id)
        if claim is None:
            raise ReplayError(f"VERDICT 对应的完整 claim 不存在：{claim_id}")
        new_value = _preregistration_ok(claim, _claim_entries(claim, entries))
        rows.append(
            (
                run_id,
                claim_id,
                old_value,
                new_value,
                _missing_diagnostics(entries, claim_id),
            )
        )
    if not rows:
        raise ReplayError(f"账本没有 VERDICT 事件：{run_dir}")
    return rows


def main(argv: Sequence[str] | None = None) -> int:
    args = _arguments(argv)
    try:
        rows = [row for run_dir in args.run_dirs for row in _replay_run(run_dir)]
    except (OSError, ReplayError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    for run_id, claim_id, old_value, new_value, missing in rows:
        print(
            f"{run_id} {claim_id} "
            f"old={_bool_text(old_value)} new={_bool_text(new_value)} "
            f"missing={json.dumps(missing, ensure_ascii=False, separators=(',', ':'))}"
        )
    flipped = sum(old_value and not new_value for _, _, old_value, new_value, _ in rows)
    unchanged = sum(old_value == new_value for _, _, old_value, new_value, _ in rows)
    print(
        f"total={len(rows)} flipped_true_to_false={flipped} unchanged={unchanged}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

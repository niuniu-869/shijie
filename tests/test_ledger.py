import json
from datetime import UTC, datetime, timedelta

from shijie.core.hashing import canonical_json, sha256_hex
from shijie.core.ledger import Ledger
from shijie.core.schemas import EventType, LedgerEntry


RUN_META = {
    "run_id": "run_test",
    "seed": 42,
    "model": "scripted",
    "connector_fingerprint": "sha256:fixture",
}
STARTED_AT = datetime(2026, 8, 1, 9, 0, tzinfo=UTC)


def _entry(
    event: EventType,
    payload: dict[str, object],
    *,
    offset_seconds: int = 0,
    task_id: str = "task_001",
) -> LedgerEntry:
    return LedgerEntry(
        seq=-1,
        ts=STARTED_AT + timedelta(seconds=offset_seconds),
        run_id="run_test",
        task_id=task_id,
        actor="test_actor",
        event=event,
        payload=payload,
        payload_hash="placeholder",
        prev_hash="placeholder",
        entry_hash="placeholder",
    )


def test_hashing_canonical() -> None:
    left = {"中文": "实界", "nested": {"b": 2, "a": 1}}
    right = {"nested": {"a": 1, "b": 2}, "中文": "实界"}

    encoded = canonical_json(left)

    assert encoded == canonical_json(right)
    assert encoded == ('{"nested":{"a":1,"b":2},"中文":"实界"}'.encode("utf-8"))
    assert sha256_hex(encoded).startswith("sha256:")
    assert sha256_hex("实界") == sha256_hex("实界".encode("utf-8"))


def test_append_and_verify(tmp_path) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger = Ledger(path, RUN_META)
    events = list(EventType)

    hashes = [
        ledger.append(
            _entry(
                events[index % len(events)],
                {"index": index, "label": f"事件-{index}"},
                offset_seconds=index,
            )
        )
        for index in range(20)
    ]

    report = ledger.verify_chain()
    persisted = list(ledger.tail(0))

    assert report.ok is True
    assert report.bad_seq is None
    assert report.checked_entries == 20
    assert [entry.seq for entry in persisted] == list(range(20))
    assert persisted[0].prev_hash == ledger.genesis_hash
    assert [entry.entry_hash for entry in persisted] == hashes
    assert all(value.startswith("sha256:") for value in hashes)
    assert all(entry.payload_hash != "placeholder" for entry in persisted)
    assert all(entry.prev_hash != "placeholder" for entry in persisted)


def test_tamper_detected(tmp_path) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger = Ledger(path, RUN_META)

    for index in range(12):
        ledger.append(
            _entry(
                EventType.QUERY,
                {"index": index, "rows": index * 10},
                offset_seconds=index,
            )
        )

    lines = path.read_text(encoding="utf-8").splitlines()
    tampered = json.loads(lines[7])
    tampered["payload"]["rows"] = 9999
    lines[7] = json.dumps(
        tampered,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    report = ledger.verify_chain()

    assert report.ok is False
    assert report.bad_seq == 7
    assert report.first_bad_seq == 7


def test_replay_rebuild(tmp_path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl", RUN_META)
    lifecycle = [
        (
            EventType.PROPOSE,
            {
                "claim": {
                    "claim_id": "claim_001",
                    "task_id": "task_001",
                    "hypothesis": "政策提升采用水平",
                }
            },
        ),
        (
            EventType.REGISTER,
            {
                "claim": {
                    "claim_id": "claim_001",
                    "task_id": "task_001",
                    "version": 1,
                    "prereg": {"expected_direction": "positive"},
                }
            },
        ),
        (
            EventType.FINALIZE,
            {
                "claim": {
                    "claim_id": "claim_001",
                    "task_id": "task_001",
                    "version": 1,
                    "result": {"verdict_value": "sig_pos"},
                }
            },
        ),
        (
            EventType.COMPILE,
            {
                "claim": {
                    "claim_id": "claim_001",
                    "task_id": "task_001",
                    "version": 1,
                    "level_claimed": "L1",
                }
            },
        ),
        (
            EventType.VERDICT,
            {
                "verdict": {
                    "verdict_id": "verdict_001",
                    "claim_id": "claim_001",
                    "pass": True,
                }
            },
        ),
        (
            EventType.SCORE,
            {
                "scorecard": {
                    "claim_id": "claim_001",
                    "score": 2.0,
                }
            },
        ),
        (EventType.ARCHIVE, {"claim_id": "claim_001"}),
    ]

    for index, (event, payload) in enumerate(lifecycle):
        ledger.append(_entry(event, payload, offset_seconds=index))

    partial = ledger.replay(until_seq=2)
    rebuilt = ledger.replay()
    expected_claim = {
        "claim_id": "claim_001",
        "task_id": "task_001",
        "hypothesis": "政策提升采用水平",
        "version": 1,
        "prereg": {"expected_direction": "positive"},
        "result": {"verdict_value": "sig_pos"},
        "level_claimed": "L1",
        "status": "archived",
    }

    assert partial.claims["claim_001"]["status"] == "finalized"
    assert rebuilt.claims["claim_001"] == expected_claim
    assert rebuilt.verdicts["claim_001"] == {
        "verdict_id": "verdict_001",
        "claim_id": "claim_001",
        "pass": True,
    }
    assert rebuilt.scores["claim_001"] == {
        "claim_id": "claim_001",
        "score": 2.0,
    }


def test_tail_starts_at_requested_sequence(tmp_path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl", RUN_META)
    for index in range(5):
        ledger.append(_entry(EventType.EXEC, {"index": index}, offset_seconds=index))

    assert [entry.seq for entry in ledger.tail(3)] == [3, 4]

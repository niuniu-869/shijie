#!/usr/bin/env python3
"""Independently verify a dsh-shijie-ledger JSONL chain and RFC 8785 corpus."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

LEDGER_VERSION = 1
HASH_ALGORITHM = "sha256"
MAX_SAFE_INTEGER = (1 << 53) - 1
EVENT_KEYS = {"type", "seq", "time", "data", "surfaceOp", "sourceEventSeqs"}
HEADER_KEYS = (
    "version",
    "id",
    "createdAt",
    "cwd",
    "parentSession",
    "seedLength",
    "origin",
    "delegationDepth",
)
HEX_SHA256 = set("0123456789abcdef")
HERE = Path(__file__).resolve().parent
CANONICAL_DIR = HERE.parent / "canonical"


class CanonicalizationError(ValueError):
    pass


class ChainMismatch(ValueError):
    def __init__(self, seq: int | None, message: str) -> None:
        super().__init__(message)
        self.seq = seq


def _validate_string(value: str) -> None:
    if any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise CanonicalizationError("lone UTF-16 surrogate")


def _quote(value: str) -> str:
    _validate_string(value)
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _float_text(value: float) -> str:
    if not math.isfinite(value):
        raise CanonicalizationError("non-finite number")
    if value == 0:
        return "0"
    negative = value < 0
    rendered = repr(abs(value)).lower()
    if "e" in rendered:
        mantissa, exponent_text = rendered.split("e", 1)
        exponent = int(exponent_text)
    else:
        mantissa = rendered
        exponent = 0
    if "." in mantissa:
        whole, fraction = mantissa.split(".", 1)
        digits = whole + fraction
        decimal_position = len(whole) + exponent
    else:
        digits = mantissa
        decimal_position = len(digits) + exponent
    leading_zeroes = len(digits) - len(digits.lstrip("0"))
    digits = digits.lstrip("0") or "0"
    decimal_position -= leading_zeroes
    digits = digits.rstrip("0") or "0"
    digit_count = len(digits)
    if digit_count <= decimal_position <= 21:
        output = digits + ("0" * (decimal_position - digit_count))
    elif 0 < decimal_position <= 21:
        output = digits[:decimal_position] + "." + digits[decimal_position:]
    elif -6 < decimal_position <= 0:
        output = "0." + ("0" * -decimal_position) + digits
    else:
        exponent = decimal_position - 1
        output = digits[0] + (("." + digits[1:]) if digit_count > 1 else "")
        output += "e" + ("+" if exponent >= 0 else "") + str(exponent)
    return ("-" if negative else "") + output


def canonicalize(value: Any) -> str:
    active: set[int] = set()

    def encode(item: Any) -> str:
        if item is None:
            return "null"
        if item is True:
            return "true"
        if item is False:
            return "false"
        if isinstance(item, int):
            if abs(item) > MAX_SAFE_INTEGER:
                raise CanonicalizationError("integer outside binary64 safe range")
            return str(item)
        if isinstance(item, float):
            return _float_text(item)
        if isinstance(item, str):
            return _quote(item)
        if isinstance(item, Mapping):
            identity = id(item)
            if identity in active:
                raise CanonicalizationError("cycle")
            active.add(identity)
            try:
                entries = []
                for key, child in item.items():
                    if not isinstance(key, str):
                        raise CanonicalizationError("non-string key")
                    _validate_string(key)
                    entries.append((key, child))
                entries.sort(key=lambda entry: entry[0].encode("utf-16-be"))
                return "{" + ",".join(
                    f"{_quote(key)}:{encode(child)}" for key, child in entries
                ) + "}"
            finally:
                active.remove(identity)
        if isinstance(item, Sequence) and not isinstance(
            item, (str, bytes, bytearray, memoryview)
        ):
            identity = id(item)
            if identity in active:
                raise CanonicalizationError("cycle")
            active.add(identity)
            try:
                return "[" + ",".join(encode(child) for child in item) + "]"
            finally:
                active.remove(identity)
        raise CanonicalizationError(f"unsupported type {type(item).__name__}")

    return encode(value)


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant: {value}")


def _loads_ecmascript(text: str) -> Any:
    return json.loads(
        text,
        parse_int=float,
        parse_float=float,
        parse_constant=_reject_constant,
    )


def _parse_canonical_line(raw: bytes, seq: int | None, subject: str) -> dict[str, Any]:
    try:
        text = raw.decode("utf-8", errors="strict")
        value = _loads_ecmascript(text)
    except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as error:
        raise ChainMismatch(seq, f"{subject} is not valid UTF-8 JSON: {error}") from error
    if not isinstance(value, dict):
        raise ChainMismatch(seq, f"{subject} is not a JSON object")
    try:
        encoded = canonicalize(value)
    except CanonicalizationError as error:
        raise ChainMismatch(seq, f"{subject} is outside RFC 8785: {error}") from error
    if encoded != text:
        raise ChainMismatch(seq, f"{subject} is not in canonical physical form")
    return value


def _sha256_canonical(value: Any) -> str:
    return hashlib.sha256(canonicalize(value).encode("utf-8")).hexdigest()


def _as_safe_integer(value: Any, subject: str, seq: int | None) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ChainMismatch(seq, f"{subject} is not an integer")
    if not math.isfinite(float(value)) or not float(value).is_integer():
        raise ChainMismatch(seq, f"{subject} is not an integer")
    integer = int(value)
    if abs(integer) > MAX_SAFE_INTEGER:
        raise ChainMismatch(seq, f"{subject} is outside the safe integer range")
    return integer


def _valid_hash(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(char in HEX_SHA256 for char in value)
    )


def _header_state(record: dict[str, Any]) -> tuple[dict[str, Any], str, str]:
    allowed = {"type", "ledger", *HEADER_KEYS}
    if set(record) - allowed:
        raise ChainMismatch(None, "session header contains an unknown physical field")
    if record.get("type") != "session" or not isinstance(record.get("ledger"), dict):
        raise ChainMismatch(None, "first line is not a ledger session header")
    ledger = record["ledger"]
    if set(ledger) != {"alg", "genesis_hash", "header_hash", "v"}:
        raise ChainMismatch(None, "session header ledger metadata has invalid keys")
    meta = {key: record[key] for key in HEADER_KEYS if key in record}
    required = {"version", "id", "createdAt", "delegationDepth"}
    if not required.issubset(meta):
        raise ChainMismatch(None, "session header is missing required fields")
    if _as_safe_integer(meta["version"], "header version", None) != 0:
        raise ChainMismatch(None, "unsupported session header version")
    if not isinstance(meta["id"], str) or not meta["id"]:
        raise ChainMismatch(None, "session header id is invalid")
    if _as_safe_integer(meta["createdAt"], "header createdAt", None) < 0:
        raise ChainMismatch(None, "session header createdAt is negative")
    if _as_safe_integer(meta["delegationDepth"], "header delegationDepth", None) < 0:
        raise ChainMismatch(None, "session header delegationDepth is negative")
    header_hash = _sha256_canonical(meta)
    genesis_hash = _sha256_canonical(
        {
            "alg": HASH_ALGORITHM,
            "header_hash": header_hash,
            "kind": "genesis",
            "v": LEDGER_VERSION,
        }
    )
    if ledger.get("v") != LEDGER_VERSION or ledger.get("alg") != HASH_ALGORITHM:
        raise ChainMismatch(None, "header algorithm/version mismatch")
    if not _valid_hash(ledger.get("header_hash")) or ledger["header_hash"] != header_hash:
        raise ChainMismatch(None, "header_hash mismatch")
    if not _valid_hash(ledger.get("genesis_hash")) or ledger["genesis_hash"] != genesis_hash:
        raise ChainMismatch(None, "genesis_hash mismatch")
    return meta, header_hash, genesis_hash


def _entry_material(
    header_hash: str,
    genesis_hash: str,
    event: dict[str, Any],
    event_hash: str,
    prev_hash: str,
) -> dict[str, Any]:
    return {
        "alg": HASH_ALGORITHM,
        "event_hash": event_hash,
        "genesis_hash": genesis_hash,
        "header_hash": header_hash,
        "kind": "entry",
        "prev_hash": prev_hash,
        "seq": event["seq"],
        "v": LEDGER_VERSION,
    }


def verify_bytes(data: bytes) -> tuple[str, int]:
    header_end = data.find(b"\n")
    if header_end < 0:
        raise ChainMismatch(None, "log has no complete session header")
    header = _parse_canonical_line(data[:header_end], None, "session header")
    _, header_hash, genesis_hash = _header_state(header)

    expected_seq = 0
    prev_hash = genesis_hash
    cursor = header_end + 1
    while cursor < len(data):
        newline = data.find(b"\n", cursor)
        if newline < 0:
            raise ChainMismatch(expected_seq, "torn final physical row")
        if newline == cursor:
            raise ChainMismatch(expected_seq, "empty physical row")
        record = _parse_canonical_line(
            data[cursor:newline], expected_seq, f"physical row for seq {expected_seq}"
        )
        event = record.get("e")
        hashes = record.get("h")
        if not isinstance(event, dict) or not isinstance(hashes, dict):
            raise ChainMismatch(expected_seq, "physical row lacks e/h objects")
        projection = {key: value for key, value in record.items() if key not in {"e", "h"}}
        if set(projection) - EVENT_KEYS or set(event) - EVENT_KEYS:
            raise ChainMismatch(expected_seq, "event envelope contains an unknown key")
        if not {"type", "seq", "time", "data"}.issubset(event):
            raise ChainMismatch(expected_seq, "event envelope is missing a required key")
        if canonicalize(projection) != canonicalize(event):
            raise ChainMismatch(expected_seq, "physical compatibility projection differs from e")
        if _as_safe_integer(event["seq"], "event seq", expected_seq) != expected_seq:
            raise ChainMismatch(expected_seq, f"event seq is {event['seq']!r}")
        if set(hashes) != {"alg", "entry_hash", "event_hash", "prev_hash", "v"}:
            raise ChainMismatch(expected_seq, "hash object has invalid keys")
        if hashes.get("v") != LEDGER_VERSION or hashes.get("alg") != HASH_ALGORITHM:
            raise ChainMismatch(expected_seq, "hash algorithm/version mismatch")
        for key in ("event_hash", "prev_hash", "entry_hash"):
            if not _valid_hash(hashes.get(key)):
                raise ChainMismatch(expected_seq, f"{key} is malformed")
        event_hash = _sha256_canonical(event)
        if hashes["event_hash"] != event_hash:
            raise ChainMismatch(expected_seq, "event_hash mismatch")
        if hashes["prev_hash"] != prev_hash:
            raise ChainMismatch(expected_seq, "prev_hash mismatch")
        entry_hash = _sha256_canonical(
            _entry_material(header_hash, genesis_hash, event, event_hash, prev_hash)
        )
        if hashes["entry_hash"] != entry_hash:
            raise ChainMismatch(expected_seq, "entry_hash mismatch")
        prev_hash = entry_hash
        expected_seq += 1
        cursor = newline + 1
    return prev_hash, expected_seq


def tamper_event_hash(data: bytes, seq: int) -> bytes:
    if seq < 0:
        raise ValueError("--tamper must be a non-negative event seq")
    lines = data.splitlines(keepends=True)
    line_index = seq + 1
    if line_index >= len(lines):
        raise ValueError(f"no event row with seq {seq}")
    line = bytearray(lines[line_index])
    marker = b'"entry_hash":"'
    position = line.find(marker)
    if position < 0:
        raise ValueError(f"event row {seq} has no entry_hash")
    position += len(marker)
    line[position] = ord("1") if line[position] != ord("1") else ord("0")
    lines[line_index] = bytes(line)
    return b"".join(lines)


def corpus_output(corpus: list[dict[str, Any]]) -> bytes:
    rows = []
    for case in corpus:
        try:
            output = canonicalize(_loads_ecmascript(case["source"]))
            if case.get("reject"):
                raise AssertionError(f"case {case['name']} was expected to reject")
            if output != case.get("expect"):
                raise AssertionError(
                    f"case {case['name']} produced {output!r}, expected {case.get('expect')!r}"
                )
            row = {"canonical": output, "name": case["name"], "status": "ok"}
        except (CanonicalizationError, ValueError, json.JSONDecodeError):
            if not case.get("reject"):
                raise
            row = {"name": case["name"], "status": "rejected"}
        rows.append(canonicalize(row))
    return ("\n".join(rows) + "\n").encode("utf-8")


def verify_corpus(node_output: Path, browser_output: Path) -> int:
    corpus_path = CANONICAL_DIR / "corpus.json"
    corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
    python_bytes = corpus_output(corpus)
    python_path = CANONICAL_DIR / "python-output.jsonl"
    python_path.write_bytes(python_bytes)

    missing = [path for path in (node_output, browser_output) if not path.is_file()]
    if missing:
        print("missing corpus output: " + ", ".join(str(path) for path in missing), file=sys.stderr)
        return 2
    node_bytes = node_output.read_bytes()
    browser_bytes = browser_output.read_bytes()
    if python_bytes != node_bytes or python_bytes != browser_bytes:
        print("RFC 8785 corpus byte mismatch", file=sys.stderr)
        for label, value in (
            ("python", python_bytes),
            ("node", node_bytes),
            ("browser", browser_bytes),
        ):
            print(f"  {label}: {hashlib.sha256(value).hexdigest()} ({len(value)} bytes)", file=sys.stderr)
        return 1
    digest = hashlib.sha256(python_bytes).hexdigest()
    print(f"RFC 8785 corpus passed: {len(corpus)} cases, {len(python_bytes)} bytes, sha256={digest}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("session_log", nargs="?", type=Path)
    parser.add_argument(
        "--tamper",
        type=int,
        default=None,
        metavar="SEQ",
        help="flip one byte in the event row whose logical seq is SEQ and assert detection",
    )
    parser.add_argument("--corpus", action="store_true")
    parser.add_argument(
        "--node-output",
        type=Path,
        default=CANONICAL_DIR / "node-output.jsonl",
    )
    parser.add_argument(
        "--browser-output",
        type=Path,
        default=CANONICAL_DIR / "browser-output.jsonl",
    )
    args = parser.parse_args()

    exit_code = 0
    if args.corpus:
        exit_code = verify_corpus(args.node_output, args.browser_output)
        if exit_code != 0:
            return exit_code

    if args.session_log is None:
        if args.corpus:
            return exit_code
        parser.error("session_log is required unless --corpus is used")
    if not args.session_log.is_file():
        print(f"log does not exist: {args.session_log}", file=sys.stderr)
        return 2

    data = args.session_log.read_bytes()
    if args.tamper is None:
        try:
            chain_head, count = verify_bytes(data)
        except ChainMismatch as error:
            if error.seq is None:
                print(f"header mismatch: {error}", file=sys.stderr)
            else:
                print(f"first mismatch seq: {error.seq} ({error})", file=sys.stderr)
            return 1
        print(f"chain passed: {count} events, head={chain_head}")
        return exit_code

    try:
        verify_bytes(data)
        tampered = tamper_event_hash(data, args.tamper)
        verify_bytes(tampered)
    except ChainMismatch as error:
        if error.seq == args.tamper:
            print(f"tamper detected: first mismatch seq: {error.seq} ({error})")
            return exit_code
        found = "header" if error.seq is None else str(error.seq)
        print(
            f"tamper detection reported {found}, expected {args.tamper}: {error}",
            file=sys.stderr,
        )
        return 1
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2

    print("tampered log unexpectedly passed", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())


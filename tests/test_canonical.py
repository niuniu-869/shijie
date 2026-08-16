from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from shijie.core.canonical import CanonicalizationError, canonicalize

CORPUS_PATH = Path(__file__).resolve().parents[1] / "engine" / "canonical" / "corpus.json"


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant: {value}")


def _parse_like_ecmascript(source: str):
    return json.loads(
        source,
        parse_int=float,
        parse_float=float,
        parse_constant=_reject_constant,
    )


@pytest.mark.parametrize(
    "case",
    json.loads(CORPUS_PATH.read_text(encoding="utf-8")),
    ids=lambda case: case["name"],
)
def test_rfc8785_corpus(case: dict[str, object]) -> None:
    if case.get("reject"):
        with pytest.raises((CanonicalizationError, ValueError)):
            canonicalize(_parse_like_ecmascript(str(case["source"])))
        return

    value = _parse_like_ecmascript(str(case["source"]))
    assert canonicalize(value) == case["expect"]


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_non_finite_numbers_are_rejected(value: float) -> None:
    with pytest.raises(CanonicalizationError):
        canonicalize(value)


def test_python_oversized_integer_is_rejected_without_silent_rounding() -> None:
    with pytest.raises(CanonicalizationError):
        canonicalize(9_007_199_254_740_993)


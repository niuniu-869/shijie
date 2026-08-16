"""Deterministically extract noisy policy-shock candidates from city reports.

Phrase boundaries are deliberately a fixed character window. They are not a
policy-name parser: naming and merging remain the discovery model's job.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from shijie.connectors.documents.city_align import normalize_city
from shijie.connectors.documents.gov_report import GovReportStore


TRIGGER_TERMS = ("综合改革", "先行区", "试点", "示范")
MIN_PHRASE_LENGTH = 2
MAX_PHRASE_LENGTH = 12
GARBAGE_PREFIXES = ("上述", "个", "地", "其", "该", "等")
DEFAULT_GOV_REPORT_DIR = Path(os.environ.get("SHIJIE_REAL_DATA_DIR", "")) / "gov_report"

SENTENCE_PATTERN = re.compile(r"[^。！？!?；;\r\n]+[。！？!?；;]?")
YEAR_PATTERN = re.compile(r"(?<!\d)((?:19|20)\d{2})\s*年(?:度)?")
TRIGGER_PATTERN = re.compile("|".join(re.escape(term) for term in TRIGGER_TERMS))

CANDIDATE_COLUMNS = [
    "candidate_id",
    "raw_phrase",
    "city_normalized",
    "report_year",
    "stated_year",
    "sentence",
    "doc_id",
    "char_offset",
    "phrase_offset",
]


@dataclass(frozen=True, slots=True)
class SourceDocument:
    doc_id: str
    city: str
    report_year: int
    text: str


@dataclass(slots=True)
class ExtractionStats:
    accepted: int = 0
    discarded: int = 0
    discarded_reasons: Counter[str] = field(default_factory=Counter)

    def record_discard(self, reason: str) -> None:
        self.discarded += 1
        self.discarded_reasons[reason] += 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "discarded": self.discarded,
            "discarded_reasons": dict(sorted(self.discarded_reasons.items())),
        }

    def summary(self) -> str:
        reasons = json.dumps(
            dict(sorted(self.discarded_reasons.items())),
            ensure_ascii=False,
            sort_keys=True,
        )
        return (
            f"抽到 {self.accepted} 条、丢掉 {self.discarded} 条、丢弃原因分布={reasons}"
        )


def phrase_rejection_reason(raw_phrase: str) -> str | None:
    """Return the single fixed rejection reason for one raw phrase."""

    if not isinstance(raw_phrase, str):
        raise TypeError("raw_phrase 必须是字符串")
    probe = raw_phrase.lstrip()
    if len(raw_phrase) < MIN_PHRASE_LENGTH:
        return "length_lt_2"
    if len(raw_phrase) > MAX_PHRASE_LENGTH:
        return "length_gt_12"
    if probe.isdigit():
        return "numeric_only"
    if probe.startswith(GARBAGE_PREFIXES):
        return "garbage_prefix"
    return None


def _nearest_stated_year(sentence: str, phrase_offset: int) -> int | None:
    matches = list(YEAR_PATTERN.finditer(sentence))
    if not matches:
        return None
    nearest = min(
        matches,
        key=lambda match: (
            abs(((match.start() + match.end()) // 2) - phrase_offset),
            match.start(),
        ),
    )
    return int(nearest.group(1))


def _candidate_id(
    document: SourceDocument,
    *,
    sentence_offset: int,
    phrase_offset: int,
    raw_phrase: str,
) -> str:
    payload = "\n".join(
        [
            document.doc_id,
            str(sentence_offset),
            str(phrase_offset),
            raw_phrase,
        ]
    )
    return "cand_" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


def extract_candidates_from_documents(
    documents: Iterable[SourceDocument],
) -> tuple[pd.DataFrame, ExtractionStats]:
    """Extract candidates while preserving exact sentence text and offsets."""

    records: list[dict[str, Any]] = []
    stats = ExtractionStats()
    for document in documents:
        if not isinstance(document.text, str):
            raise TypeError(f"文档正文不是字符串: {document.doc_id}")
        city_normalized = normalize_city(document.city)
        if not city_normalized:
            raise ValueError(f"文档城市归一化后为空: {document.doc_id}")

        for sentence_match in SENTENCE_PATTERN.finditer(document.text):
            sentence = sentence_match.group(0)
            sentence_offset = sentence_match.start()
            for trigger_match in TRIGGER_PATTERN.finditer(sentence):
                trigger = trigger_match.group(0)
                prefix_chars = MAX_PHRASE_LENGTH - len(trigger)
                phrase_offset = max(0, trigger_match.start() - prefix_chars)
                raw_phrase = sentence[phrase_offset : trigger_match.end()]
                rejection = phrase_rejection_reason(raw_phrase)
                if rejection is not None:
                    stats.record_discard(rejection)
                    continue

                records.append(
                    {
                        "candidate_id": _candidate_id(
                            document,
                            sentence_offset=sentence_offset,
                            phrase_offset=phrase_offset,
                            raw_phrase=raw_phrase,
                        ),
                        "raw_phrase": raw_phrase,
                        "city_normalized": city_normalized,
                        "report_year": int(document.report_year),
                        "stated_year": _nearest_stated_year(
                            sentence,
                            phrase_offset,
                        ),
                        "sentence": sentence,
                        "doc_id": document.doc_id,
                        "char_offset": sentence_offset,
                        "phrase_offset": phrase_offset,
                    }
                )
                stats.accepted += 1

    frame = pd.DataFrame.from_records(records, columns=CANDIDATE_COLUMNS)
    if not frame.empty:
        frame = frame.sort_values(
            ["doc_id", "char_offset", "phrase_offset", "candidate_id"],
            kind="stable",
        ).reset_index(drop=True)
        frame["stated_year"] = pd.array(frame["stated_year"], dtype="Int64")
    return frame, stats


def _store_documents(
    store: GovReportStore,
    *,
    year_range: tuple[int, int],
    limit: int | None,
) -> Iterable[SourceDocument]:
    for reference in store.iter_documents(
        entity_ids=None,
        year_range=year_range,
        limit=limit,
    ):
        yield SourceDocument(
            doc_id=reference.doc_id,
            city=reference.entity_id,
            report_year=reference.year,
            text=reference.excerpt_loader(),
        )


def extract_candidates(
    store: GovReportStore,
    *,
    year_range: tuple[int, int] = (2002, 2025),
    limit: int | None = None,
) -> tuple[pd.DataFrame, ExtractionStats]:
    return extract_candidates_from_documents(
        _store_documents(store, year_range=year_range, limit=limit)
    )


def _write_frame(frame: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    suffix = path.suffix.lower()
    if suffix == ".parquet":
        frame.to_parquet(path, index=False)
        return
    if suffix == ".csv":
        frame.to_csv(path, index=False)
        return
    if suffix in {".jsonl", ".ndjson"}:
        frame.to_json(path, orient="records", lines=True, force_ascii=False)
        return
    raise ValueError("--out 仅支持 .parquet、.csv、.jsonl 或 .ndjson")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从市级政府工作报告抽取冲击候选池")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_GOV_REPORT_DIR)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--year-start", type=int, default=2002)
    parser.add_argument("--year-end", type=int, default=2025)
    parser.add_argument("--limit-documents", type=int, default=None)
    args = parser.parse_args(argv)
    if args.year_start > args.year_end:
        parser.error("--year-start 不得晚于 --year-end")
    if args.limit_documents is not None and args.limit_documents < 1:
        parser.error("--limit-documents 必须为正整数")

    with GovReportStore(data_dir=args.data_dir) as store:
        frame, stats = extract_candidates(
            store,
            year_range=(args.year_start, args.year_end),
            limit=args.limit_documents,
        )
    _write_frame(frame, args.out)
    print(stats.summary())
    print(f"候选表={args.out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

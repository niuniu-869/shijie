"""Machine-enforced admission gates for discovered policy shocks."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


# User-approved thresholds from docs/design/v1.1-plan.md, section 4.
MIN_DISTINCT_CITIES = 30
MIN_DISTINCT_TREATMENT_YEARS = 3
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}\Z")


@dataclass(frozen=True, slots=True)
class GateFailure:
    code: str
    criterion: str
    observed: int
    required: int
    shortfall: int
    message: str
    affected_items: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["affected_items"] = list(self.affected_items)
        return payload


@dataclass(frozen=True, slots=True)
class GateDecision:
    policy_name: str
    passed: bool
    distinct_cities: int
    official_year_city_count: int
    distinct_official_years: int
    verified_official_records: int
    total_records: int
    failures: tuple[GateFailure, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "policy_name": self.policy_name,
            "passed": self.passed,
            "distinct_cities": self.distinct_cities,
            "official_year_city_count": self.official_year_city_count,
            "distinct_official_years": self.distinct_official_years,
            "verified_official_records": self.verified_official_records,
            "total_records": self.total_records,
            "failures": [failure.as_dict() for failure in self.failures],
        }


def _public_url(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_evidence(acquisition_dir: Path) -> list[dict[str, Any]]:
    ledger = acquisition_dir / "evidence.jsonl"
    if not ledger.is_file():
        return []
    records: list[dict[str, Any]] = []
    for line_number, line in enumerate(
        ledger.read_text(encoding="utf-8").splitlines(), 1
    ):
        if not line.strip():
            continue
        value = json.loads(line)
        if not isinstance(value, dict):
            raise ValueError(f"evidence.jsonl 第 {line_number} 行不是对象")
        records.append(value)
    return records


def _record_label(record: Mapping[str, Any]) -> str:
    return (
        f"city={record.get('city_normalized', '')},"
        f"year={record.get('first_year_official', '')}"
    )


def _snapshot_verified(
    record: Mapping[str, Any],
    *,
    acquisition_dir: Path,
    evidence: Sequence[Mapping[str, Any]],
) -> tuple[bool, str]:
    url = record.get("official_source")
    source_id = record.get("official_source_id")
    expected_sha = record.get("official_source_sha256")
    if not _public_url(url):
        return False, "official_source 不是公开 HTTP/HTTPS URL"
    if not isinstance(source_id, str) or not source_id.strip():
        return False, "official_source_id 缺失"
    if (
        not isinstance(expected_sha, str)
        or SHA256_PATTERN.fullmatch(expected_sha) is None
    ):
        return False, "official_source_sha256 缺失或格式错误"

    matches = [
        item
        for item in evidence
        if item.get("source_id") == source_id
        and item.get("sha256") == expected_sha
        and url in {item.get("url"), item.get("resolved_url")}
    ]
    if not matches:
        return False, "URL 与 sha256 在 evidence.jsonl 中没有对应快照"
    for item in matches:
        relative = item.get("path")
        if not isinstance(relative, str):
            continue
        path = Path(relative)
        if (
            path.is_absolute()
            or ".." in path.parts
            or not path.parts
            or path.parts[0] != "raw"
        ):
            continue
        actual = acquisition_dir / path
        if not actual.is_file() or actual.is_symlink():
            continue
        if _file_sha256(actual) == expected_sha:
            return True, ""
    return False, "raw/ 快照缺失或实际 sha256 不一致"


def evaluate_policy_gate(
    policy_name: str,
    records: Sequence[Mapping[str, Any]],
    acquisition_dir: Path,
) -> GateDecision:
    """Evaluate all fixed gates and return numeric, structured failures."""

    rows = list(records)
    cities = {
        str(row.get("city_normalized"))
        for row in rows
        if isinstance(row.get("city_normalized"), str)
        and str(row.get("city_normalized")).strip()
    }
    years = {
        int(row["first_year_official"])
        for row in rows
        if isinstance(row.get("first_year_official"), int)
        and not isinstance(row.get("first_year_official"), bool)
    }
    official_year_cities = {
        str(row["city_normalized"])
        for row in rows
        if isinstance(row.get("city_normalized"), str)
        and str(row["city_normalized"]).strip()
        and isinstance(row.get("first_year_official"), int)
        and not isinstance(row.get("first_year_official"), bool)
    }
    failures: list[GateFailure] = []

    if len(official_year_cities) < MIN_DISTINCT_CITIES:
        failures.append(
            GateFailure(
                code="coverage_below_threshold",
                criterion="coverage",
                observed=len(official_year_cities),
                required=MIN_DISTINCT_CITIES,
                shortfall=MIN_DISTINCT_CITIES - len(official_year_cities),
                message=(
                    f"有官方年份的城市只有 {len(official_year_cities)} 个，要求 "
                    f"{MIN_DISTINCT_CITIES} 个，还差 "
                    f"{MIN_DISTINCT_CITIES - len(official_year_cities)} 个。"
                ),
            )
        )

    if len(years) < MIN_DISTINCT_TREATMENT_YEARS:
        failures.append(
            GateFailure(
                code="staggering_below_threshold",
                criterion="staggering",
                observed=len(years),
                required=MIN_DISTINCT_TREATMENT_YEARS,
                shortfall=MIN_DISTINCT_TREATMENT_YEARS - len(years),
                message=(
                    f"官方处理年份只跨 {len(years)} 个不同年份，要求 "
                    f"{MIN_DISTINCT_TREATMENT_YEARS} 个，还差 "
                    f"{MIN_DISTINCT_TREATMENT_YEARS - len(years)} 个。"
                ),
            )
        )

    evidence = _load_evidence(acquisition_dir)
    unverified: list[str] = []
    verified = 0
    for row in rows:
        passed, reason = _snapshot_verified(
            row,
            acquisition_dir=acquisition_dir,
            evidence=evidence,
        )
        if passed:
            verified += 1
        else:
            unverified.append(f"{_record_label(row)}: {reason}")
    if unverified:
        failures.append(
            GateFailure(
                code="official_source_unverified",
                criterion="verifiability",
                observed=verified,
                required=len(rows),
                shortfall=len(unverified),
                message=(
                    f"官方来源快照核实通过 {verified}/{len(rows)} 条，"
                    f"缺失或不匹配 {len(unverified)} 条。"
                ),
                affected_items=tuple(unverified),
            )
        )

    return GateDecision(
        policy_name=policy_name,
        passed=not failures,
        distinct_cities=len(cities),
        official_year_city_count=len(official_year_cities),
        distinct_official_years=len(years),
        verified_official_records=verified,
        total_records=len(rows),
        failures=tuple(failures),
    )


def evaluate_policy_map(
    policy_map: Mapping[str, Sequence[Mapping[str, Any]]],
    acquisition_dir: Path,
) -> dict[str, GateDecision]:
    return {
        policy_name: evaluate_policy_gate(
            policy_name,
            records,
            acquisition_dir,
        )
        for policy_name, records in sorted(policy_map.items())
    }

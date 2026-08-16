"""Evidence-preserving acquisition storage for discovered policy shocks."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

import pandas as pd


SHA256_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
SAFE_TABLE_NAME = re.compile(r"[a-z][a-z0-9_]*\Z")


@dataclass(frozen=True, slots=True)
class SourceSnapshot:
    url: str
    content: bytes
    fetched_at: str
    status_code: int | None = None
    truncated: bool | None = None
    resolved_url: str | None = None


@dataclass(frozen=True, slots=True)
class StagedAcquisition:
    acquisition_id: str
    root: Path
    evidence: tuple[dict[str, Any], ...]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _parse_fetched_at(value: str) -> datetime:
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        raise ValueError("fetched_at 必须带时区")
    return parsed


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def stage_raw_sources(
    out_root: Path,
    acquisition_id: str,
    snapshots: Sequence[SourceSnapshot],
) -> StagedAcquisition:
    """Write exact fetched bytes and an evidence ledger before any gate runs."""

    if not acquisition_id or Path(acquisition_id).name != acquisition_id:
        raise ValueError("acquisition_id 必须是单层非空目录名")
    if not snapshots:
        raise ValueError("至少需要一个公开来源快照")

    root = out_root.expanduser().resolve() / acquisition_id
    root.mkdir(parents=True, exist_ok=False)
    raw_root = root / "raw"
    raw_root.mkdir()

    evidence: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for snapshot in snapshots:
        _parse_fetched_at(snapshot.fetched_at)
        digest = _sha256_bytes(snapshot.content)
        dedupe_key = (snapshot.url, digest)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        source_id = f"source_{len(evidence) + 1:03d}"
        relative = Path("raw") / f"{source_id}_{digest[:12]}.txt"
        destination = root / relative
        destination.write_bytes(snapshot.content)
        evidence.append(
            {
                "acquisition_id": acquisition_id,
                "source_id": source_id,
                "url": snapshot.url,
                "resolved_url": snapshot.resolved_url,
                "sha256": digest,
                "fetched_at": snapshot.fetched_at,
                "path": relative.as_posix(),
                "bytes": len(snapshot.content),
                "status_code": snapshot.status_code,
                "truncated": snapshot.truncated,
            }
        )

    ledger_path = root / "evidence.jsonl"
    ledger_path.write_text(
        "".join(
            json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
            for record in evidence
        ),
        encoding="utf-8",
    )
    return StagedAcquisition(
        acquisition_id=acquisition_id,
        root=root,
        evidence=tuple(evidence),
    )


def _schema_for(frame: pd.DataFrame) -> list[dict[str, Any]]:
    return [
        {
            "name": str(column),
            "type": str(frame[column].dtype),
            "unit": None,
            "missing_codes": [],
            "description_zh": f"冲击发现表字段 {column}",
        }
        for column in frame.columns
    ]


def _validate_primary_key(
    frame: pd.DataFrame,
    *,
    table_name: str,
    primary_key: Sequence[str],
) -> None:
    if not primary_key:
        raise ValueError(f"{table_name} 必须声明主键")
    missing = [column for column in primary_key if column not in frame.columns]
    if missing:
        raise ValueError(f"{table_name} 缺少主键列: {missing}")
    if bool(frame[list(primary_key)].isna().any(axis=1).any()):
        raise ValueError(f"{table_name} 主键含空值")
    if bool(frame.duplicated(list(primary_key), keep=False).any()):
        raise ValueError(f"{table_name} 主键重复")


def finalize_acquisition(
    staged: StagedAcquisition,
    *,
    tables: Mapping[str, tuple[pd.DataFrame, Sequence[str]]],
    dry_run: bool,
    publisher: str,
    method: str,
    known_defects: Sequence[Mapping[str, Any]],
) -> Path:
    """Write derived tables plus the exact manifest contract used by vet_dataset."""

    if not tables:
        raise ValueError("至少需要一张派生表")
    derived_root = staged.root / "derived"
    derived_root.mkdir(exist_ok=False)
    tables_root = staged.root / "tables"
    tables_root.mkdir(exist_ok=False)

    derived_tables: list[dict[str, Any]] = []
    for table_name, (frame, primary_key) in tables.items():
        if SAFE_TABLE_NAME.fullmatch(table_name) is None:
            raise ValueError(f"不安全的表名: {table_name}")
        _validate_primary_key(
            frame,
            table_name=table_name,
            primary_key=primary_key,
        )
        relative = Path("derived") / f"{table_name}.csv"
        table_bytes = frame.to_csv(index=False, lineterminator="\n").encode("utf-8")
        (tables_root / f"{table_name}.csv").write_bytes(table_bytes)
        (staged.root / relative).write_bytes(table_bytes)
        derived_tables.append(
            {
                "path": relative.as_posix(),
                "format": "csv",
                "row_count": len(frame),
                "source_claimed_row_count": None,
                "primary_key": list(primary_key),
                "schema": _schema_for(frame),
            }
        )

    fetched_times = [
        _parse_fetched_at(record["fetched_at"]) for record in staged.evidence
    ]
    manifest = {
        "manifest_version": 1,
        "acquisition_id": staged.acquisition_id,
        "dataset_name": "city_policy_shock_discovery",
        "status": "unvetted",
        "dry_run": bool(dry_run),
        "source": {
            "publisher": publisher,
            "urls": sorted({str(record["url"]) for record in staged.evidence}),
            "retrieved_at": max(fetched_times).astimezone(UTC).isoformat(),
            "method": method,
        },
        "raw_files": [
            {
                "path": record["path"],
                "sha256": record["sha256"],
                "bytes": record["bytes"],
            }
            for record in staged.evidence
        ],
        "derived_tables": derived_tables,
        "personal_data": {
            "source_contains_personal_data": False,
            "excluded_columns": [],
            "handling_note": "仅保存公开政策名单网页与城市级政策批次字段。",
        },
        "known_defects": [dict(item) for item in known_defects],
    }
    if not manifest["known_defects"]:
        raise ValueError("known_defects 不得为空")

    _write_json(staged.root / "MANIFEST.json", manifest)
    _write_json(staged.root / "manifest.json", manifest)
    return staged.root

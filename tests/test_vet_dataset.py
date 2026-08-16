from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "engine" / "scripts" / "vet_dataset.py"


def _manifest(acquisition_id: str, raw_bytes: bytes) -> dict[str, Any]:
    return {
        "manifest_version": 1,
        "acquisition_id": acquisition_id,
        "dataset_name": "sample-public-data",
        "status": "unvetted",
        "source": {
            "publisher": "Example Statistics Office",
            "urls": ["https://example.invalid/sample.csv"],
            "retrieved_at": "2026-08-09T12:00:00Z",
            "method": "http_get",
        },
        "raw_files": [
            {
                "path": "raw/source.csv",
                "sha256": f"sha256:{hashlib.sha256(raw_bytes).hexdigest()}",
                "bytes": len(raw_bytes),
            }
        ],
        "derived_tables": [
            {
                "path": "derived/table.csv",
                "format": "csv",
                "row_count": 2,
                "source_claimed_row_count": 2,
                "primary_key": ["entity_id", "year"],
                "schema": [
                    {
                        "name": "entity_id",
                        "type": "string",
                        "unit": None,
                        "missing_codes": [],
                        "description_zh": "实体标识",
                    },
                    {
                        "name": "year",
                        "type": "integer",
                        "unit": "year",
                        "missing_codes": [],
                        "description_zh": "观测年份",
                    },
                    {
                        "name": "value",
                        "type": "number",
                        "unit": "index",
                        "missing_codes": [],
                        "description_zh": "示例指标",
                    },
                ],
            }
        ],
        "known_defects": [
            {
                "code": "none-found-after-checks",
                "description": "未发现已知缺陷；已完成列出的检查。",
                "scope": "全部派生表",
                "impact": "仍需独立评审",
                "checks_performed": ["检查缺失率、重复键、边界值和年份覆盖"],
            }
        ],
        "personal_data": {
            "source_contains_personal_data": False,
            "excluded_columns": [],
            "handling_note": "已根据字段字典和表头检查。",
        },
    }


def _write_dataset(root: Path, *, duplicate_key: bool = False) -> dict[str, Any]:
    raw_bytes = b"entity_id,year,value\nA,2022,1.5\nB,2023,2.5\n"
    root.mkdir()
    (root / "raw").mkdir()
    (root / "derived").mkdir()
    (root / "raw" / "source.csv").write_bytes(raw_bytes)
    if duplicate_key:
        derived = "entity_id,year,value\nA,2022,1.5\nA,2022,2.5\n"
    else:
        derived = "entity_id,year,value\nA,2022,1.5\nB,2023,2.5\n"
    (root / "derived" / "table.csv").write_text(derived, encoding="utf-8")
    manifest = _manifest(root.name, raw_bytes)
    (root / "MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return manifest


def _run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(root)],
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_valid_unvetted_dataset_passes(tmp_path: Path) -> None:
    root = tmp_path / "20260809T120000Z-sample-data-a1b2c3d4"
    _write_dataset(root)

    completed = _run(root)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert completed.stdout.count("结论：通过") == 4
    assert "结论：不通过" not in completed.stdout


def test_missing_known_defects_fails(tmp_path: Path) -> None:
    root = tmp_path / "20260809T120001Z-sample-data-a1b2c3d4"
    manifest = _write_dataset(root)
    manifest.pop("known_defects")
    (root / "MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    completed = _run(root)

    assert completed.returncode != 0
    assert "known_defects 缺失或为空" in completed.stdout
    assert "结论：不通过" in completed.stdout


def test_raw_sha256_mismatch_fails(tmp_path: Path) -> None:
    root = tmp_path / "20260809T120002Z-sample-data-a1b2c3d4"
    manifest = _write_dataset(root)
    manifest["raw_files"][0]["sha256"] = f"sha256:{'0' * 64}"
    (root / "MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    completed = _run(root)

    assert completed.returncode != 0
    assert "sha256 不一致" in completed.stdout
    assert "原始文件 sha256" in completed.stdout


def test_duplicate_primary_key_fails(tmp_path: Path) -> None:
    root = tmp_path / "20260809T120003Z-sample-data-a1b2c3d4"
    _write_dataset(root, duplicate_key=True)

    completed = _run(root)

    assert completed.returncode != 0
    assert "主键重复行数=2" in completed.stdout
    assert "派生表与主键" in completed.stdout

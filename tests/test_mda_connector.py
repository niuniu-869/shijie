"""MD&A 全文连接器的真实库集成测试。"""

from __future__ import annotations

import hashlib
import os
import resource
import sqlite3
import sys
from itertools import islice
from pathlib import Path

import pytest

from shijie.connectors.documents.mda import MdaDocumentStore


def _database_path() -> Path:
    configured = os.environ.get("SHIJIE_MDA_DB")
    if not configured:
        pytest.skip("需要真实 MD&A 数据库（SHIJIE_MDA_DB）")
    path = Path(configured)
    if not path.is_file():
        pytest.skip(f"SHIJIE_MDA_DB 指向的文件不存在: {path}")
    return path


@pytest.fixture(scope="module")
def database_path() -> Path:
    return _database_path()


@pytest.fixture(scope="module")
def store(database_path: Path):
    connector = MdaDocumentStore(database_path)
    yield connector
    connector.close()


def _lookup(database_path: Path, sql: str) -> tuple[str, int]:
    connection = sqlite3.connect(f"file:{database_path}?mode=ro", uri=True)
    try:
        row = connection.execute(sql).fetchone()
    finally:
        connection.close()
    assert row is not None
    return str(row[0]), int(row[1])


def _max_rss_bytes() -> int:
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return int(value)
    return int(value) * 1024


def test_已知正文列与库内摘要一致(store: MdaDocumentStore):
    text = store.document_text("000001", 2020)
    metadata = store.document_meta("000001", 2020)

    assert text
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == metadata["mda_sha256"]


def test_截断标记只适用于2023年及以前的长文(
    store: MdaDocumentStore, database_path: Path
):
    old_symbol, old_year = _lookup(
        database_path,
        """
        SELECT symbol, year
        FROM mda_reports
        WHERE year <= 2023 AND CAST(mda_chars AS INTEGER) >= 33000
        ORDER BY year, symbol
        LIMIT 1
        """,
    )
    new_symbol, new_year = _lookup(
        database_path,
        """
        SELECT symbol, year
        FROM mda_reports
        WHERE year = 2024 AND CAST(mda_chars AS INTEGER) >= 33000
        ORDER BY symbol
        LIMIT 1
        """,
    )

    assert store.document_meta(old_symbol, old_year)["is_truncated"] is True
    assert store.document_meta(new_symbol, new_year)["is_truncated"] is False


def test_迭代引用不预读正文且内存增长受控(store: MdaDocumentStore):
    before = _max_rss_bytes()
    references = list(
        islice(
            store.iter_documents(
                entity_ids=None,
                year_range=(2010, 2025),
            ),
            5,
        )
    )
    after = _max_rss_bytes()

    assert len(references) == 5
    assert all(callable(reference.excerpt_loader) for reference in references)
    assert after - before < 50 * 1024 * 1024


def test_覆盖报告披露两类数据缺陷(store: MdaDocumentStore):
    caveats = store.coverage_report()["caveats"]

    assert any("截断" in caveat for caveat in caveats)
    assert any("2024" in caveat for caveat in caveats)


def test_文档引用的身份与惰性正文一致(store: MdaDocumentStore):
    reference = next(
        store.iter_documents(
            entity_ids={"000001"},
            year_range=(2020, 2020),
            limit=1,
        )
    )

    assert reference.entity_id == "000001"
    assert reference.year == 2020
    assert reference.doc_id == "mda:000001:2020"
    assert reference.excerpt_loader() == store.document_text("000001", 2020)


def test_指纹稳定且不是全文件摘要(store: MdaDocumentStore):
    fingerprint = store.fingerprint()

    assert fingerprint == store.fingerprint()
    assert fingerprint.startswith("sha256:")
    assert len(fingerprint) == len("sha256:") + 64

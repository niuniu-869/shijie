"""政府工作报告连接器的真实库集成测试。"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from shijie.connectors.documents.city_align import build_alignment, normalize_city
from shijie.connectors.documents.gov_report import (
    DOCUMENT_DB_NAME,
    METRICS_DB_RELATIVE_PATH,
    GovReportStore,
)


def _data_dir() -> Path:
    configured = os.environ.get("SHIJIE_GOV_REPORT_DIR")
    if not configured:
        pytest.skip("需要真实政府工作报告库（SHIJIE_GOV_REPORT_DIR）")
    path = Path(configured)
    required = [path / DOCUMENT_DB_NAME, path / METRICS_DB_RELATIVE_PATH]
    missing = [candidate for candidate in required if not candidate.is_file()]
    if missing:
        pytest.skip(f"政府工作报告库文件不存在: {missing[0]}")
    return path


def _panel_path() -> Path:
    configured = os.environ.get("SHIJIE_RESSET_PANEL")
    if configured:
        path = Path(configured)
        if path.is_file():
            return path
        pytest.skip(f"SHIJIE_RESSET_PANEL 指向的文件不存在: {path}")

    configured_dir = os.environ.get("SHIJIE_RESSET_DIR")
    cache_dirs = []
    if configured_dir:
        cache_dirs.append(Path(configured_dir).parent / "cache")
    cache_dirs.append(Path(os.environ.get("SHIJIE_REAL_DATA_DIR", "")) / "cache")
    for cache_dir in cache_dirs:
        candidates = sorted(cache_dir.glob("firm_year_panel_*.parquet"))
        if candidates:
            return candidates[-1]
    pytest.skip("需要真实企业面板 parquet（SHIJIE_RESSET_PANEL）")


@pytest.fixture(scope="module")
def data_dir() -> Path:
    return _data_dir()


@pytest.fixture(scope="module")
def store(data_dir: Path):
    connector = GovReportStore(data_dir)
    yield connector
    connector.close()


def test_normalize_city_覆盖后缀与民族名():
    assert normalize_city("大理白族自治州") == "大理"
    assert normalize_city("和田地区") == "和田"
    assert normalize_city("锡林郭勒盟") == "锡林郭勒"
    assert normalize_city("深圳") == "深圳"


@pytest.mark.parametrize(
    "city",
    ["五指山", "石家庄", "中山", "白山", "土默特右旗", "庄河"],
)
def test_normalize_city_不误伤普通地名(city: str):
    assert normalize_city(city) == city


def test_build_alignment_真实面板命中且显式报告脏值(data_dir: Path):
    document_db = data_dir / DOCUMENT_DB_NAME
    connection = sqlite3.connect(f"{document_db.resolve().as_uri()}?mode=ro", uri=True)
    try:
        gov_cities = {
            str(row[0])
            for row in connection.execute("SELECT DISTINCT city_name FROM city_reports")
        }
        province_cities = {
            str(row[0])
            for row in connection.execute(
                "SELECT DISTINCT province_name FROM province_reports"
            )
        }
    finally:
        connection.close()

    panel = pd.read_parquet(_panel_path(), columns=["city_id"])
    panel_cities = set(panel["city_id"].dropna().astype(str))
    assert len(panel_cities) == 302

    alignment = build_alignment(panel_cities, gov_cities, province_cities)

    assert len(alignment.matched) >= 296
    assert panel["city_id"].isin(alignment.matched).mean() >= 0.98
    assert "纺织业" in alignment.dirty_panel_keys
    assert alignment.matched["北京"]["source_level"] == (
        "province_as_municipality"
    )


def test_北京正文来自直辖市省级报告(store: GovReportStore):
    text = store.document_text("北京", 2020)
    metadata = store.document_meta("北京", 2020)

    assert text
    assert metadata["source_level"] == "province_as_municipality"
    assert metadata["char_count"] == len(text)


def test_指标查询返回裸城市名(store: GovReportStore):
    frame = store.metrics(
        "m_sentiment",
        regions=["深圳"],
        year_range=(2015, 2020),
    )

    assert not frame.empty
    assert set(frame["region"]) == {"深圳"}
    assert frame["year"].between(2015, 2020).all()


def test_指标表名白名单拒绝任意表(store: GovReportStore):
    with pytest.raises(KeyError, match="白名单"):
        store.metrics(
            "sqlite_master",
            regions=["深圳"],
            year_range=(2015, 2020),
        )


def test_文档引用使用面板城市键且正文惰性一致(store: GovReportStore):
    reference = next(
        store.iter_documents(
            entity_ids=["大理白族自治州"],
            year_range=(2020, 2020),
            limit=1,
        )
    )

    assert reference.entity_id == "大理"
    assert reference.doc_id == "gov:大理:2020"
    assert reference.excerpt_loader() == store.document_text("大理", 2020)


def test_m_topic_查询携带时代错置与原文替代路径(store: GovReportStore):
    frame = store.metrics(
        "m_topic",
        regions=["深圳"],
        year_range=(2015, 2016),
    )

    assert any("m_topic 时代错置" in item for item in frame.attrs["caveats"])
    assert frame.attrs["alternative"] == "GovReportStore.keyword_counts"


def test_覆盖报告包含三项强制披露(store: GovReportStore):
    report = store.coverage_report()
    caveats = report["caveats"]

    assert report["by_year"]
    assert all("n_city_reports" in item for item in report["by_year"].values())
    assert any("m_topic" in item for item in caveats)
    assert any("直辖市" in item for item in caveats)
    assert any("纺织业" in item for item in caveats)


def test_指纹稳定且不是全文件摘要(store: GovReportStore):
    fingerprint = store.fingerprint()

    assert fingerprint == store.fingerprint()
    assert fingerprint.startswith("sha256:")
    assert len(fingerprint) == len("sha256:") + 64

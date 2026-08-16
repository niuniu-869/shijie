from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

PROJECT_ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
import export_feed  # noqa: E402

FLAGSHIP = "run_20260722T204521479730Z_s42_f6de7be0"

# 下面三个用例要现读旗舰 run 的落盘账本。runs/ 是运行产物、不入版本控制，
# 干净 clone 上没有它，跳过而不是红；跑过该 run 的工作树照常执行。
requires_flagship_run = pytest.mark.skipif(
    not (export_feed.RUNS_DIR / FLAGSHIP / "ledger.jsonl").is_file(),
    reason=f"旗舰历史 run 未落盘（runs/ 不入库）：{FLAGSHIP}",
)


@pytest.fixture
def temp_outputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(export_feed, "FEED_PATH", tmp_path / "findings_feed.json")
    monkeypatch.setattr(export_feed, "FAMILY_SCHEMA_PATH", tmp_path / "family_schema.json")
    return tmp_path


def _write_titles(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mapping: dict) -> Path:
    titles = tmp_path / "feed_titles.yaml"
    titles.write_text(yaml.safe_dump(mapping, allow_unicode=True), encoding="utf-8")
    monkeypatch.setattr(export_feed, "TITLES_PATH", titles)
    return titles


@requires_flagship_run
def test_export_produces_flagship_real_item(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_titles(tmp_path, monkeypatch, {
        FLAGSHIP: {"question": "AI 真的落地了吗？",
                   "answer": "谈得多，做得少：行动没跟上。", "featured": True},
    })
    feed = export_feed.build_feed()
    assert len(feed["items"]) >= 1
    item = feed["items"][0]
    # 逐字段对齐 spec §4.2 schema。
    assert item["run_id"] == FLAGSHIP
    assert item["verdict"] == "null"  # 旗舰真实裁决
    assert item["n"] == 8330
    assert item["topic"] == "ai"
    assert item["featured"] is True
    assert item["cover"] == f"img/feed/{FLAGSHIP}.png"
    assert item["params"] == {"concept": "ai", "outcome_layer": "discourse_vs_adoption"}
    assert set(item) == {"run_id", "question", "answer", "topic",
                         "verdict", "n", "featured", "cover", "params"}


@requires_flagship_run
def test_wording_mismatch_null_verdict_nonzero(
    temp_outputs: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 造一条 verdict=null 但 answer 写"显著上升"的错配条目。
    _write_titles(tmp_path, monkeypatch, {
        FLAGSHIP: {"question": "AI 落地了吗？",
                   "answer": "AI 显著上升，全面跟上了。", "featured": True},
    })
    with pytest.raises(export_feed.FeedError) as excinfo:
        export_feed.build_feed()
    message = str(excinfo.value)
    assert FLAGSHIP in message          # 指明 run_id
    assert "显著上升" in message         # 指明冲突字段
    # main() 必须非零退出（不抛异常，转成退出码）。
    assert export_feed.main() == 1


def test_registered_but_missing_run_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_titles(tmp_path, monkeypatch, {
        "run_does_not_exist_000000": {"question": "?", "answer": "未见显著变化。"},
    })
    with pytest.raises(export_feed.FeedError) as excinfo:
        export_feed.build_feed()
    assert "run_does_not_exist_000000" in str(excinfo.value)


@requires_flagship_run
def test_null_domain_answer_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for answer in ("未见显著变化。", "谈得多，用得少。", "行动没跟上。"):
        _write_titles(tmp_path, monkeypatch, {
            FLAGSHIP: {"question": "AI?", "answer": answer},
        })
        feed = export_feed.build_feed()
        assert feed["items"][0]["answer"] == answer


def test_family_schema_concepts_match_yaml() -> None:
    schema = export_feed._family_schema()
    family = yaml.safe_load(export_feed.FAMILY_PATH.read_text(encoding="utf-8"))
    # 防漂移：concept / outcome / policy_batch 值域必须与任务族 YAML 一致。
    assert schema["concept"]["values"] == family["params"]["concept"]["values"]
    assert schema["outcome_layer"]["values"] == family["params"]["outcome_layer"]["values"]
    assert schema["policy_batch"]["values"] == family["params"]["policy_batch"]["values"]


def test_family_schema_labels_from_registry() -> None:
    from shijie.taskgen.registry import _CONCEPT_LABELS, _OUTCOME_LABELS
    schema = export_feed._family_schema()
    assert schema["concept"]["labels"] == {
        k: _CONCEPT_LABELS[k] for k in schema["concept"]["values"]
    }
    assert schema["outcome_layer"]["labels"] == {
        k: _OUTCOME_LABELS[k] for k in schema["outcome_layer"]["values"]
    }
    # 高级折叠默认值（spec §2.2）：批次 batch_2020、时窗前3后3。
    assert schema["policy_batch"]["default"] == "batch_2020"
    assert schema["window"]["pre_years"]["default"] == 3
    assert schema["window"]["post_years"]["default"] == 3

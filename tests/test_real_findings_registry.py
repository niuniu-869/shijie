from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from shijie.discovery.promotion import PromotionChecks, PromotionDecision
from shijie.discovery.registry import RealFindingsRegistry


def _promotion(*, passed: bool) -> PromotionDecision:
    return PromotionDecision(
        passed=passed,
        reason="main_regression_pass" if passed else "p_not_significant",
        idea_id="idea_0123456789ab",
        main_spec_id="spec_main",
        checks=PromotionChecks(
            p_lt_0_05=passed,
            direction_matches=True,
            ci_valid_and_excludes_zero=True,
            spec_matches_protocol=True,
            sample_compliant=True,
            cluster_compliant=True,
            pre_result_boundary_intact=True,
        ),
        details={},
    )


def _record(
    registry: RealFindingsRegistry,
    *,
    run_id: str,
    x: str = "gov_exposure",
    y: str = "firm_outcome",
    passed: bool = True,
    population: str = "全部企业",
):
    return registry.record(
        promotion=_promotion(passed=passed),
        run_id=run_id,
        task_id=f"task_{run_id}",
        claim_id=f"claim_{run_id}",
        main_spec_id="spec_main",
        x=x,
        y=y,
        expected_direction="positive",
        beta=0.08,
        ci=(0.04, 0.12),
        p=0.001,
        n=1_000,
        population=population,
        sample_filter="",
        dataset_id="linked@1",
        dataset_profile_sha256="sha256:profile",
        connector_fingerprint="sha256:connector",
        ledger_head=f"sha256:{run_id}",
        research_relation="firm_internal",
        government_level="not_applicable",
        agenda="数字能力与后续经营表现",
        sample_domain="non_financial",
        hypothesis_family="firm_internal_strategy",
        topic_cell_id="lit_firm_internal_strategy",
    )


def test_failed_promotion_does_not_create_registry(tmp_path) -> None:
    path = tmp_path / "real_findings.jsonl"
    result = _record(RealFindingsRegistry(path), run_id="failed", passed=False)

    assert result.added is False
    assert result.unique_findings == 0
    assert not path.exists()


def test_success_adds_one_finding_and_duplicate_only_adds_evidence(tmp_path) -> None:
    registry = RealFindingsRegistry(tmp_path / "real_findings.jsonl")

    first = _record(registry, run_id="run_1")
    duplicate = _record(registry, run_id="run_2")
    findings = registry.findings()

    assert first.added is True
    assert duplicate.added is False
    assert duplicate.evidence_added is True
    assert len(findings) == 1
    assert findings[0]["evidence_run_ids"] == ["run_1", "run_2"]
    assert findings[0]["research_relation"] == "firm_internal"
    assert findings[0]["agenda"] == "数字能力与后续经营表现"
    assert findings[0]["sample_domain"] == "non_financial"
    assert findings[0]["hypothesis_family"] == "firm_internal_strategy"
    assert findings[0]["topic_cell_id"] == "lit_firm_internal_strategy"


def test_free_text_population_does_not_create_duplicate_finding(tmp_path) -> None:
    registry = RealFindingsRegistry(tmp_path / "real_findings.jsonl")

    first = _record(registry, run_id="run_1", population="A 股非金融企业")
    duplicate = _record(
        registry,
        run_id="run_2",
        population="非金融上市公司完整样本",
    )

    assert first.added is True
    assert duplicate.added is False
    assert len(registry.findings()) == 1


def test_invalidation_is_append_only_and_excluded_from_active_findings(tmp_path) -> None:
    path = tmp_path / "real_findings.jsonl"
    registry = RealFindingsRegistry(path)
    recorded = _record(registry, run_id="run_invalid")
    assert recorded.finding_id is not None

    invalidated = registry.invalidate(
        finding_id=recorded.finding_id,
        run_id="run_invalid",
        reason="中央年度处理只有共同时间变异，违反识别协议。",
    )

    assert invalidated is True
    assert registry.findings() == []
    historical = registry.findings(include_invalidated=True)
    assert len(historical) == 1
    assert historical[0]["invalidated"] is True
    assert "共同时间变异" in historical[0]["invalidation_reason"]
    events = [json.loads(line) for line in path.read_text().splitlines()]
    assert [event["event"] for event in events] == ["finding", "invalidation"]
    assert (
        registry.invalidate(
            finding_id=recorded.finding_id,
            run_id="run_invalid",
            reason="重复失效不应追加第二条事件。",
        )
        is False
    )


def test_corrupt_tail_is_rejected_without_append(tmp_path) -> None:
    path = tmp_path / "real_findings.jsonl"
    path.write_bytes(b'{"event":"finding"')
    registry = RealFindingsRegistry(path)

    with pytest.raises(ValueError, match="损坏尾行"):
        _record(registry, run_id="run_corrupt")

    assert path.read_bytes() == b'{"event":"finding"'


def test_concurrent_unique_appends_are_complete_json_lines(tmp_path) -> None:
    path = tmp_path / "real_findings.jsonl"
    registry = RealFindingsRegistry(path)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(
            pool.map(
                lambda index: _record(
                    registry,
                    run_id=f"run_{index}",
                    x=f"x_{index}",
                ),
                range(20),
            )
        )

    assert all(result.added for result in results)
    assert len(registry.findings()) == 20
    raw = path.read_bytes()
    assert raw.endswith(b"\n")
    assert len(raw.splitlines()) == 20
    assert all(json.loads(line)["event"] == "finding" for line in raw.splitlines())

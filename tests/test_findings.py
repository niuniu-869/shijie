from __future__ import annotations

import pytest

from shijie.core.schemas import Claim
from shijie.findings.matcher import KnownFindingsMatcher
from shijie.findings.store import KnownFindingsStore


def _claim(
    x_concept: str,
    y_concept: str,
    direction: str,
    *,
    condition_dims: list[str] | None = None,
) -> Claim:
    dims = condition_dims or []
    return Claim(
        claim_id="claim_findings_001",
        task_id="task_findings_001",
        version=1,
        status="finalized",
        prereg={
            "hypothesis": "测试预注册假说",
            "x_concept": x_concept,
            "y_concept": y_concept,
            "expected_direction": direction,
            "planned_design": "staggered_did",
            "planned_main_spec": "firm+year FE, cluster city",
            "planned_diagnostics": ["pre_trend"],
            "registered_at_seq": 1,
        },
        spec_path=["spec_findings_001"],
        main_spec_id="spec_findings_001",
        result={
            "verdict_value": "conditional" if dims else "sig_pos",
            "effect_estimate": None,
            "conditional_on": dims or None,
            "cannot_identify_reason": None,
            "caveats": [],
        },
        level_claimed="L1",
        diagnostics_ref=[],
        speccurve_ref=None,
        novelty={"match_type": "novel", "nearest": [], "note": ""},
        history=["sha256:test"],
    )


@pytest.fixture
def matcher() -> KnownFindingsMatcher:
    return KnownFindingsMatcher(KnownFindingsStore())


def test_replicates(matcher: KnownFindingsMatcher) -> None:
    report = matcher.match(_claim("ai", "ai_adoption", "positive"))

    assert report.match_type == "replicates"
    assert [finding.finding_id for finding in report.nearest] == ["kf_0001"]


def test_contradicts(matcher: KnownFindingsMatcher) -> None:
    report = matcher.match(_claim("ai", "ai_adoption", "negative"))

    assert report.match_type == "contradicts"
    assert [finding.finding_id for finding in report.nearest] == ["kf_0001"]


def test_extends(matcher: KnownFindingsMatcher) -> None:
    report = matcher.match(
        _claim(
            "ai",
            "ai_adoption",
            "positive",
            condition_dims=["ownership"],
        )
    )

    assert report.match_type == "extends"
    assert [finding.finding_id for finding in report.nearest] == ["kf_0001"]


def test_novel(matcher: KnownFindingsMatcher) -> None:
    report = matcher.match(_claim("ai", "unseen_outcome", "positive"))

    assert report.match_type == "novel"
    assert report.nearest == []


def test_synonym_neighbor(matcher: KnownFindingsMatcher) -> None:
    report = matcher.match(
        _claim("artificial_intelligence", "firm_ai_adoption", "positive")
    )

    assert report.match_type == "replicates"
    assert [finding.finding_id for finding in report.nearest] == ["kf_0001"]


def test_fixture_disclosure(tmp_path) -> None:
    store = KnownFindingsStore()

    assert len(store.findings) == 8
    assert all(store.is_synthetic(finding) for finding in store.findings)
    assert {
        store.disclosure_label(finding) for finding in store.findings
    } == {"合成参照条目"}

    invalid_path = tmp_path / "invalid_findings.yaml"
    invalid_path.write_text(
        """
- finding_id: kf_bad
  x_concept: ai
  y_concept: ai_adoption
  direction: positive
  condition: ""
  condition_dims: []
  population: 合成样本
  period: [2020, 2021]
  source: 合成示例条目，非真实文献
  strength: fixture
  notes: ""
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="SYNTHETIC"):
        KnownFindingsStore(invalid_path)

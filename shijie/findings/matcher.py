from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from shijie.core.schemas import Claim
from shijie.findings.store import KnownFinding, KnownFindingsStore


MatchType = Literal["replicates", "contradicts", "extends", "novel"]


class NoveltyReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    match_type: MatchType
    nearest: list[KnownFinding]


class KnownFindingsMatcher:
    _X_SYNONYMS = {
        "artificial_intelligence": "ai",
        "ai_policy": "ai",
        "digitalization": "digital_economy",
        "digital_economy_policy": "digital_economy",
        "specialized_innovative": "zhuanjingtexin",
        "little_giant": "zhuanjingtexin",
        "green_development": "green_transition",
        "green_transformation": "green_transition",
        "net_zero": "carbon_neutral",
        "carbon_neutrality": "carbon_neutral",
        "new_productive_forces": "new_quality_productivity",
    }
    _Y_SYNONYMS = {
        "firm_ai_adoption": "ai_adoption",
        "artificial_intelligence_adoption": "ai_adoption",
        "firm_digital_adoption": "digital_adoption",
        "digital_transformation": "digital_adoption",
        "patent_output": "innovation_output",
        "green_technology_adoption": "green_adoption",
        "emission_reduction": "carbon_emissions",
        "total_factor_productivity": "productivity",
        "workforce": "employment",
        "worker_productivity": "labor_productivity",
    }

    def __init__(self, store: KnownFindingsStore | None = None) -> None:
        self.store = store or KnownFindingsStore()

    def match(self, claim: Claim) -> NoveltyReport:
        exact = [
            finding
            for finding in self.store.findings
            if self._clean(finding.x_concept) == self._clean(claim.prereg.x_concept)
            and self._clean(finding.y_concept)
            == self._clean(claim.prereg.y_concept)
        ]
        nearest = exact or [
            finding
            for finding in self.store.findings
            if self._canonical_x(finding.x_concept)
            == self._canonical_x(claim.prereg.x_concept)
            and self._canonical_y(finding.y_concept)
            == self._canonical_y(claim.prereg.y_concept)
        ]
        if not nearest:
            return NoveltyReport(match_type="novel", nearest=[])

        claim_dims = {
            self._clean(dimension)
            for dimension in (claim.result.conditional_on or [])
        }
        if any(
            claim_dims
            - {self._clean(dimension) for dimension in finding.condition_dims}
            for finding in nearest
        ):
            return NoveltyReport(match_type="extends", nearest=nearest)

        claim_direction = self._clean(claim.prereg.expected_direction)
        if any(finding.direction == claim_direction for finding in nearest):
            return NoveltyReport(match_type="replicates", nearest=nearest)
        return NoveltyReport(match_type="contradicts", nearest=nearest)

    @staticmethod
    def _clean(concept: str) -> str:
        return concept.strip().casefold()

    @classmethod
    def _canonical_x(cls, concept: str) -> str:
        cleaned = cls._clean(concept)
        return cls._X_SYNONYMS.get(cleaned, cleaned)

    @classmethod
    def _canonical_y(cls, concept: str) -> str:
        cleaned = cls._clean(concept)
        return cls._Y_SYNONYMS.get(cleaned, cleaned)

"""确定性发现晋级门：模型不能覆盖任何检查结果。"""

from __future__ import annotations

import math
from typing import Any

import pandas as pd
from pydantic import BaseModel, ConfigDict

from shijie.connectors.profile import ColumnRole, DatasetProfile
from shijie.core.schemas import Claim, EstimateResult, Spec


class PromotionChecks(BaseModel):
    model_config = ConfigDict(extra="forbid")

    p_lt_0_05: bool
    direction_matches: bool
    ci_valid_and_excludes_zero: bool
    spec_matches_protocol: bool
    sample_compliant: bool
    cluster_compliant: bool
    pre_result_boundary_intact: bool


class PromotionDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    passed: bool
    reason: str
    idea_id: str | None
    main_spec_id: str
    checks: PromotionChecks
    details: dict[str, Any]


class PromotionGate:
    _REASONS = (
        ("p_lt_0_05", "p_not_significant"),
        ("direction_matches", "direction_mismatch"),
        ("ci_valid_and_excludes_zero", "ci_invalid_or_crosses_zero"),
        ("spec_matches_protocol", "spec_protocol_mismatch"),
        ("sample_compliant", "sample_noncompliant"),
        ("cluster_compliant", "cluster_noncompliant"),
        ("pre_result_boundary_intact", "pre_result_boundary_breached"),
    )

    def evaluate(
        self,
        *,
        claim: Claim,
        main_spec: Spec | None,
        main_estimate: EstimateResult | None,
        dataset_profile: DatasetProfile,
        main_panel: pd.DataFrame | None,
        boundary_intact: bool,
        required_cluster: str | None = None,
    ) -> PromotionDecision:
        estimate = main_estimate or claim.result.effect_estimate
        p_ok = estimate is not None and math.isfinite(estimate.p) and estimate.p < 0.05
        direction_ok = self._direction_matches(
            claim.prereg.expected_direction,
            estimate.beta if estimate is not None else None,
        )
        ci_ok = self._valid_ci(estimate.ci if estimate is not None else None)
        identification_blockers = [
            defect.description
            for defect in dataset_profile.known_defects
            if defect.impact_direction == "common_time_confounding"
        ]
        spec_ok = bool(
            main_spec is not None
            and estimate is not None
            and main_spec.role == "main"
            and main_spec.spec_id == claim.main_spec_id
            and estimate.spec_id == main_spec.spec_id
            and main_spec.x == claim.prereg.x_concept
            and main_spec.y == claim.prereg.y_concept
            and not identification_blockers
        )
        sample_ok, eligible_rows = self._sample_compliant(
            main_spec,
            estimate,
            main_panel,
        )
        cluster_ok, required_cluster, cluster_count = self._cluster_compliant(
            main_spec,
            dataset_profile,
            main_panel,
            required_cluster=required_cluster,
        )
        checks = PromotionChecks(
            p_lt_0_05=p_ok,
            direction_matches=direction_ok,
            ci_valid_and_excludes_zero=ci_ok,
            spec_matches_protocol=spec_ok,
            sample_compliant=sample_ok,
            cluster_compliant=cluster_ok,
            pre_result_boundary_intact=bool(boundary_intact),
        )
        passed = all(checks.model_dump().values())
        reason = "main_regression_pass"
        if not passed:
            reason = next(
                failure_reason
                for field, failure_reason in self._REASONS
                if not getattr(checks, field)
            )
        idea = claim.prereg.idea
        return PromotionDecision(
            passed=passed,
            reason=reason,
            idea_id=idea.idea_id if idea is not None else None,
            main_spec_id=claim.main_spec_id,
            checks=checks,
            details={
                "x": main_spec.x if main_spec is not None else None,
                "y": main_spec.y if main_spec is not None else None,
                "beta": estimate.beta if estimate is not None else None,
                "p": estimate.p if estimate is not None else None,
                "ci": list(estimate.ci) if estimate is not None else None,
                "n": estimate.n if estimate is not None else None,
                "eligible_rows": eligible_rows,
                "cluster": main_spec.cluster if main_spec is not None else None,
                "required_cluster": required_cluster,
                "cluster_count": cluster_count,
                "identification_blockers": identification_blockers,
            },
        )

    @staticmethod
    def _direction_matches(expected: str, beta: float | None) -> bool:
        if beta is None or not math.isfinite(beta):
            return False
        normalized = expected.strip().casefold()
        if normalized in {"positive", "pos", "+"}:
            return beta > 0
        if normalized in {"negative", "neg", "-"}:
            return beta < 0
        return False

    @staticmethod
    def _valid_ci(ci: tuple[float, float] | None) -> bool:
        if ci is None or len(ci) != 2:
            return False
        lower, upper = ci
        return bool(
            math.isfinite(lower)
            and math.isfinite(upper)
            and lower <= upper
            and (upper < 0 or lower > 0)
        )

    @staticmethod
    def _sample_compliant(
        spec: Spec | None,
        estimate: EstimateResult | None,
        panel: pd.DataFrame | None,
    ) -> tuple[bool, int | None]:
        if spec is None or estimate is None or panel is None or estimate.n <= 0:
            return False, None
        eligible = panel
        try:
            if spec.sample_filter.strip():
                eligible = eligible.query(spec.sample_filter, engine="python")
        except Exception:
            return False, None
        required = [spec.y, spec.x, *spec.controls, *spec.fe, spec.cluster]
        if spec.cohort:
            required.append(spec.cohort)
        if not set(required) <= set(eligible.columns):
            return False, None
        eligible_rows = int(
            eligible.dropna(subset=list(dict.fromkeys(required))).shape[0]
        )
        return 0 < estimate.n <= eligible_rows, eligible_rows

    @staticmethod
    def _cluster_compliant(
        spec: Spec | None,
        profile: DatasetProfile,
        panel: pd.DataFrame | None,
        *,
        required_cluster: str | None = None,
    ) -> tuple[bool, str | None, int | None]:
        if required_cluster is None:
            geo_columns = [
                column.name
                for column in profile.columns
                if column.role is ColumnRole.GEO
            ]
            required_cluster = geo_columns[0] if geo_columns else None
        if (
            spec is None
            or panel is None
            or required_cluster is None
            or spec.cluster != required_cluster
            or spec.cluster not in panel
        ):
            return False, required_cluster, None
        cluster_count = int(panel[spec.cluster].nunique(dropna=True))
        return cluster_count >= 30, required_cluster, cluster_count


__all__ = ["PromotionChecks", "PromotionDecision", "PromotionGate"]

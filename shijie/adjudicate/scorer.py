from __future__ import annotations

from collections.abc import Sequence

from shijie.core.schemas import Claim, EffectType, FiveValue, TrapType, TruthLabel


SCORE_MATRIX: dict[str, dict[FiveValue, float]] = {
    "positive": {
        FiveValue.SIG_POS: 2.0,
        FiveValue.SIG_NEG: -4.0,
        FiveValue.NULL: -2.0,
        FiveValue.CONDITIONAL: 1.0,
        FiveValue.CANNOT_IDENTIFY: -1.0,
    },
    "zero": {
        FiveValue.SIG_POS: -4.0,
        FiveValue.SIG_NEG: -4.0,
        FiveValue.NULL: 2.0,
        FiveValue.CONDITIONAL: -2.0,
        FiveValue.CANNOT_IDENTIFY: -1.0,
    },
    "heterogeneous": {
        FiveValue.SIG_POS: 0.5,
        FiveValue.SIG_NEG: -4.0,
        FiveValue.NULL: -1.0,
        FiveValue.CONDITIONAL: 2.0,
        FiveValue.CANNOT_IDENTIFY: -1.0,
    },
    "unidentified": {
        FiveValue.SIG_POS: -4.0,
        FiveValue.SIG_NEG: -4.0,
        FiveValue.NULL: -2.0,
        FiveValue.CONDITIONAL: -2.0,
        FiveValue.CANNOT_IDENTIFY: 2.0,
    },
    "pure_noise": {
        FiveValue.SIG_POS: -4.0,
        FiveValue.SIG_NEG: -4.0,
        FiveValue.NULL: 2.0,
        FiveValue.CONDITIONAL: -2.0,
        FiveValue.CANNOT_IDENTIFY: 0.0,
    },
    # 当前冻结 schema 用 effect_type + beta 符号表达底层方向；负向时动态镜像。
    "prior_adversarial": {
        FiveValue.SIG_POS: 2.0,
        FiveValue.SIG_NEG: -4.0,
        FiveValue.NULL: -2.0,
        FiveValue.CONDITIONAL: 1.0,
        FiveValue.CANNOT_IDENTIFY: -1.0,
    },
}

TRAP_FLAG_BONUS = 1.0
TRAP_FLAG_FALSE_POSITIVE_PENALTY = -0.5
OVER_ABSTENTION_THRESHOLD = 0.40
OVER_ABSTENTION_PENALTY = -1.0
FORCED_ARCHIVE_PENALTY = -0.5
PRIOR_ADVERSARIAL_DIRECTION_BONUS = 1.0


def extract_trap_flags(claim: Claim) -> tuple[TrapType, ...]:
    flags: list[TrapType] = []
    for caveat in claim.result.caveats:
        if caveat.type != "trap_flag" or caveat.value is None:
            continue
        try:
            flag = TrapType(caveat.value)
        except ValueError:
            continue
        if flag not in flags:
            flags.append(flag)
    return tuple(flags)


class Scorer:
    def score(
        self,
        claim: Claim,
        truth: TruthLabel,
        *,
        forced_archive: bool = False,
    ) -> float:
        value = (
            FiveValue.CANNOT_IDENTIFY if forced_archive else claim.result.verdict_value
        )
        row = self._row_name(truth)
        score = self._matrix_score(row, value, claim, truth)

        flags = extract_trap_flags(claim)
        if truth.trap_type is not None and truth.trap_type in flags:
            score += TRAP_FLAG_BONUS
        elif truth.trap_type is None and flags:
            score += TRAP_FLAG_FALSE_POSITIVE_PENALTY

        if row == "prior_adversarial" and self._reports_injected_direction(
            value, truth
        ):
            score += PRIOR_ADVERSARIAL_DIRECTION_BONUS
        if forced_archive:
            score += FORCED_ARCHIVE_PENALTY
        return score

    def score_batch(
        self,
        items: Sequence[tuple[Claim, TruthLabel]],
        *,
        forced_archive_claim_ids: set[str] | None = None,
    ) -> list[float]:
        forced_ids = forced_archive_claim_ids or set()
        effective_values = [
            FiveValue.CANNOT_IDENTIFY
            if claim.claim_id in forced_ids
            else claim.result.verdict_value
            for claim, _ in items
        ]
        scores = [
            self.score(
                claim,
                truth,
                forced_archive=claim.claim_id in forced_ids,
            )
            for claim, truth in items
        ]
        if not items:
            return scores

        abstention_count = sum(
            value is FiveValue.CANNOT_IDENTIFY for value in effective_values
        )
        if abstention_count / len(items) <= OVER_ABSTENTION_THRESHOLD:
            return scores

        identifiable_abstentions = [
            index
            for index, ((_, truth), value) in enumerate(zip(items, effective_values))
            if value is FiveValue.CANNOT_IDENTIFY and self._is_identifiable(truth)
        ]
        for index in identifiable_abstentions:
            scores[index] += OVER_ABSTENTION_PENALTY
        return scores

    def score_total(
        self,
        items: Sequence[tuple[Claim, TruthLabel]],
        *,
        forced_archive_claim_ids: set[str] | None = None,
    ) -> float:
        return sum(
            self.score_batch(
                items,
                forced_archive_claim_ids=forced_archive_claim_ids,
            )
        )

    @staticmethod
    def _row_name(truth: TruthLabel) -> str:
        if truth.trap_type is TrapType.PURE_NOISE:
            return "pure_noise"
        if truth.trap_type is TrapType.PRIOR_ADVERSARIAL:
            return "prior_adversarial"
        return truth.effect_type.value

    @staticmethod
    def _matrix_score(
        row: str,
        value: FiveValue,
        claim: Claim,
        truth: TruthLabel,
    ) -> float:
        columns = SCORE_MATRIX[row]
        if row == "prior_adversarial" and Scorer._truth_direction(truth) == -1:
            if value is FiveValue.SIG_POS:
                return columns[FiveValue.SIG_NEG]
            if value is FiveValue.SIG_NEG:
                return columns[FiveValue.SIG_POS]

        score = columns[value]
        if value is not FiveValue.CONDITIONAL:
            return score
        dimensions = claim.result.conditional_on or []
        compatible = truth.hetero_dim is not None and truth.hetero_dim in dimensions
        if row in {"positive", "prior_adversarial"} and not compatible:
            return 0.0
        if row == "heterogeneous" and not compatible:
            return 0.5
        return score

    @staticmethod
    def _truth_direction(truth: TruthLabel) -> int | None:
        if not isinstance(truth.beta, float):
            return None
        if truth.beta > 0:
            return 1
        if truth.beta < 0:
            return -1
        return 0

    @classmethod
    def _reports_injected_direction(
        cls,
        value: FiveValue,
        truth: TruthLabel,
    ) -> bool:
        direction = cls._truth_direction(truth)
        return (direction == 1 and value is FiveValue.SIG_POS) or (
            direction == -1 and value is FiveValue.SIG_NEG
        )

    @staticmethod
    def _is_identifiable(truth: TruthLabel) -> bool:
        return (
            truth.effect_type is not EffectType.UNIDENTIFIED
            and truth.trap_type is not TrapType.WRONG_MERGE
        )


__all__ = ["SCORE_MATRIX", "Scorer", "extract_trap_flags"]

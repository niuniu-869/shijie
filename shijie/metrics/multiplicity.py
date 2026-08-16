from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

from shijie.core.schemas import EstimateResult, Preregistration, Spec


def benjamini_hochberg(p_values: Sequence[float]) -> list[float]:
    """标准 BH 阶梯校正；保持输入顺序，单调化后截断到 [0, 1]。"""

    values = [float(value) for value in p_values]
    if any(not math.isfinite(value) or not 0.0 <= value <= 1.0 for value in values):
        raise ValueError("p 值必须是 [0, 1] 内的有限数")
    if not values:
        return []

    count = len(values)
    ranked = sorted(enumerate(values), key=lambda item: item[1])
    adjusted_by_rank = [0.0] * count
    running_min = 1.0
    for rank_index in range(count - 1, -1, -1):
        _, p_value = ranked[rank_index]
        rank = rank_index + 1
        running_min = min(running_min, p_value * count / rank)
        adjusted_by_rank[rank_index] = min(1.0, max(0.0, running_min))

    adjusted = [0.0] * count
    for rank_index, (original_index, _) in enumerate(ranked):
        adjusted[original_index] = adjusted_by_rank[rank_index]
    return adjusted


def main_hypothesis_family(
    prereg: Preregistration,
    specs: Sequence[Spec] | Mapping[str, Spec],
    estimates: Mapping[str, EstimateResult],
) -> list[Spec]:
    """选出单次 run 内预注册主假说的已完成代表规格。

    仅保留与预注册 ``(x_concept, y_concept)`` 完全一致的已注册规格；同一
    ``(x, y)`` 按 ``registered_at_seq`` 取最早者，再要求该代表规格已有估计。
    因而稳健性重复规格不会扩大家族，换结果变量的负控也不会入族。跨 run
    与跨批次的多重性不在本函数范围内。
    """

    registered = specs.values() if isinstance(specs, Mapping) else specs
    matching = sorted(
        (
            spec
            for spec in registered
            if spec.x == prereg.x_concept and spec.y == prereg.y_concept
        ),
        key=lambda spec: (spec.registered_at_seq, spec.spec_id),
    )

    representatives: dict[tuple[str, str], Spec] = {}
    for spec in matching:
        representatives.setdefault((spec.x, spec.y), spec)
    return [
        spec
        for spec in representatives.values()
        if spec.spec_id in estimates
    ]


__all__ = ("benjamini_hochberg", "main_hypothesis_family")

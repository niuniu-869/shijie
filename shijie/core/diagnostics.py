from __future__ import annotations


_DISCOURSE_FAMILY_ID = "gov_discourse_transmission"
_AUTO_ENUM_FAMILY_ID = "auto_enum_v1"
# finratio 自动出题族同样跑真实语料面板（无合成 nc_ 负控列、无注入事件时点），
# 识别诊断与话语传导族同口径。
_AUTO_ENUM_FINRATIO_FAMILY_ID = "auto_enum_finratio_v1"
_REAL_CORPUS_FAMILY_IDS = frozenset(
    {_DISCOURSE_FAMILY_ID, _AUTO_ENUM_FAMILY_ID, _AUTO_ENUM_FINRATIO_FAMILY_ID}
)

REAL_CORPUS_REQUIRED_DIAGNOSTICS = frozenset(
    {"wild_cluster_bootstrap", "multiple_testing"}
)
OTHER_REQUIRED_DIAGNOSTICS = frozenset({"pre_trend", "negative_control"})


def required_identification_diagnostics(family_id: str) -> frozenset[str]:
    if family_id in _REAL_CORPUS_FAMILY_IDS:
        return REAL_CORPUS_REQUIRED_DIAGNOSTICS
    return OTHER_REQUIRED_DIAGNOSTICS


__all__ = [
    "OTHER_REQUIRED_DIAGNOSTICS",
    "REAL_CORPUS_REQUIRED_DIAGNOSTICS",
    "_REAL_CORPUS_FAMILY_IDS",
    "required_identification_diagnostics",
]

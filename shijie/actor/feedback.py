from __future__ import annotations

import json
from dataclasses import asdict, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Iterable

from pydantic import BaseModel


FEEDBACK_FORBIDDEN_TERMS = (
    "track",
    "truth",
    "dgp",
    "oracle",
    "score",
    "pass",
    "fail",
)
_ALLOWED_FIELDS = ("compile_errors", "diagnostics", "guard_flags")
_SIGNIFICANT_DIAGNOSTICS = ("pre_trend", "negative_control")


class FeedbackIsolationError(ValueError):
    """反馈含越过制度层边界的信息。"""


def build_feedback(
    *,
    compile_errors: list[Any] | tuple[Any, ...] = (),
    diagnostics: dict[str, Any] | None = None,
    guard_flags: list[Any] | tuple[Any, ...] = (),
) -> dict[str, Any]:
    """只用三个白名单字段构造可回传 Actor 的制度层反馈。"""

    payload = {
        "compile_errors": _plain(list(compile_errors)),
        "diagnostics": _plain(diagnostics or {}),
        "guard_flags": _plain(list(guard_flags)),
    }
    assert_feedback_isolated(payload)
    return payload


def build_diagnostics_required_feedback(
    observed_checks: Iterable[str] = (),
) -> dict[str, Any]:
    """构造显著结论缺少识别诊断时的制度层反馈。"""

    observed = sorted(set(observed_checks))
    return build_feedback(
        diagnostics={
            "code": "diagnostics_required",
            "observed_checks": observed,
            "requested_checks": list(_SIGNIFICANT_DIAGNOSTICS),
            "instruction": (
                "在归档 sig_pos 或 sig_neg 前，请先调用 run_diagnostics，至少补充 "
                "pre_trend 与 negative_control 中一项，建议两项都执行；若规格包含"
                "明确处理时点，再执行 placebo。诊断证据不支持显著结论时，请如实"
                "改为 null 或 cannot_identify。"
            ),
        }
    )


def assert_feedback_isolated(payload: dict[str, Any]) -> None:
    if len(payload) != len(_ALLOWED_FIELDS) or set(payload) != set(_ALLOWED_FIELDS):
        raise FeedbackIsolationError(
            f"反馈字段必须严格等于 {_ALLOWED_FIELDS}"
        )
    serialized = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    ).casefold()
    leaked = [term for term in FEEDBACK_FORBIDDEN_TERMS if term in serialized]
    if leaked:
        raise FeedbackIsolationError(
            f"反馈触发信息隔离词检查: {', '.join(leaked)}"
        )


def feedback_message(payload: dict[str, Any]) -> dict[str, str]:
    assert_feedback_isolated(payload)
    content = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return {"role": "user", "content": f"FEEDBACK\n{content}"}


def _plain(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return _plain(value.model_dump(mode="json", by_alias=True))
    if is_dataclass(value) and not isinstance(value, type):
        return _plain(asdict(value))
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    return value


__all__ = [
    "FEEDBACK_FORBIDDEN_TERMS",
    "FeedbackIsolationError",
    "assert_feedback_isolated",
    "build_feedback",
    "build_diagnostics_required_feedback",
    "feedback_message",
]

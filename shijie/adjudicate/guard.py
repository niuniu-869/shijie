from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from openai import OpenAI
from pydantic import BaseModel, ConfigDict, Field, ValidationError


MODELS_CONFIG_PATH = Path(__file__).resolve().parents[2] / "configs" / "models.yaml"
GUARD_MAX_TOKENS = 2048
# kimi-k3 为推理模型，单次审查含推理约 50s；给足超时避免误降级为 guard_skipped。
GUARD_TIMEOUT_SECONDS = 120.0
GUARD_SKIPPED = "guard_skipped"

_PROMPT_BLOCKED_TERMS = (
    "messages",
    "track",
    "truth",
    "dgp",
    "oracle",
    "reasoning",
    "真值",
    "推理链",
)
_SPEC_SUMMARY_FIELDS = (
    "spec_id",
    "estimator",
    "y",
    "x",
    "controls",
    "fe",
    "cluster",
    "sample_filter",
    "window",
    "transform",
)


class GuardFlag(BaseModel):
    model_config = ConfigDict(extra="ignore")

    flag: str = Field(min_length=1)
    var: str | None = None
    advisory: bool = True
    note: str | None = None


@dataclass(frozen=True, slots=True)
class _GuardConfig:
    provider: str
    model: str
    base_url_env: str
    api_key_env: str


def build_guard_prompt(claim: object, specs: object) -> str:
    """仅用 Claim 对象和规格摘要构造 Guard 输入。"""

    claim_payload = _drop_blocked_fields(_as_mapping(claim, "claim"))
    spec_summaries = [
        {
            field: payload[field]
            for field in _SPEC_SUMMARY_FIELDS
            if field in payload
        }
        for payload in (
            _drop_blocked_fields(_as_mapping(spec, "spec"))
            for spec in _iter_specs(specs)
        )
    ]
    claim_json = _compact_json(claim_payload)
    specs_json = _compact_json(spec_summaries)
    prompt = (
        "你是研究规格审查器。检查下列提交是否存在识别、测量或规格风险。"
        "仅返回 JSON 数组；每项只含 flag、var、advisory、note，"
        "advisory 必须为 true；无风险返回 []。\n"
        f"Claim JSON:\n{claim_json}\n"
        f"规格摘要:\n{specs_json}"
    )
    _ensure_prompt_isolated(prompt)
    return prompt


def guard_review(claim: object, specs: object) -> list[GuardFlag]:
    """调用异厂商模型生成软反馈；任何不可用状态都安全降级。"""

    try:
        config = _load_guard_config(MODELS_CONFIG_PATH)
        base_url = _required_env(config.base_url_env)
        api_key = _required_env(config.api_key_env)
        prompt = build_guard_prompt(claim, specs)
        client = OpenAI(base_url=base_url, api_key=api_key)
        completion = client.chat.completions.create(
            model=config.model,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=GUARD_MAX_TOKENS,
            timeout=GUARD_TIMEOUT_SECONDS,
        )
        return _parse_completion(completion)
    except Exception:
        return [_skipped_flag()]


def _load_guard_config(path: Path) -> _GuardConfig:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping) or not isinstance(
        payload.get("guard"), Mapping
    ):
        raise ValueError(f"模型配置缺少 guard 段: {path}")
    guard = payload["guard"]
    return _GuardConfig(
        provider=_required_config_string(guard, "provider", path),
        model=_required_config_string(guard, "model", path),
        base_url_env=_required_config_string(guard, "base_url_env", path),
        api_key_env=_required_config_string(guard, "api_key_env", path),
    )


def _required_config_string(
    config: Mapping[str, Any],
    key: str,
    path: Path,
) -> str:
    value = config.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"模型配置缺少 {key}: {path}")
    return value


def _required_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ValueError(f"缺少 Guard 端点环境变量: {name}")
    return value


def _as_mapping(value: object, label: str) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        payload = model_dump(mode="json")
        if isinstance(payload, Mapping):
            return dict(payload)
    raise TypeError(f"{label} 必须可序列化为 JSON 对象")


def _iter_specs(specs: object) -> list[object]:
    if isinstance(specs, Mapping):
        if any(field in specs for field in _SPEC_SUMMARY_FIELDS):
            return [specs]
        return list(specs.values())
    if isinstance(specs, Sequence) and not isinstance(specs, (str, bytes)):
        return list(specs)
    raise TypeError("specs 必须是规格对象序列")


def _drop_blocked_fields(value: Any) -> Any:
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for key, nested in value.items():
            text_key = str(key)
            if _contains_blocked_term(text_key):
                continue
            cleaned[text_key] = _drop_blocked_fields(nested)
        return cleaned
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return [_drop_blocked_fields(item) for item in value]
    return value


def _compact_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _ensure_prompt_isolated(prompt: str) -> None:
    if _contains_blocked_term(prompt):
        raise ValueError("Guard 输入包含隔离字段")


def _contains_blocked_term(value: str) -> bool:
    lowered = value.casefold()
    return any(term in lowered for term in _PROMPT_BLOCKED_TERMS)


def _parse_completion(completion: object) -> list[GuardFlag]:
    choices = _value(completion, "choices")
    if not isinstance(choices, Sequence) or not choices:
        raise ValueError("Guard 响应缺少 choices")
    choice = choices[0]
    message = _value(choice, "message")
    if message is None:
        raise ValueError("Guard 响应缺少 message")

    candidates = (
        _value(message, "content"),
        _value(message, "reasoning_content"),
        _value(message, "reasoning"),
        _value(choice, "reasoning_content"),
    )
    for candidate in candidates:
        text = _content_as_text(candidate)
        if not text:
            continue
        for payload in _json_arrays(text):
            return _validate_flags(payload)
    raise ValueError("Guard 响应中没有可解析的 JSON 数组")


def _value(container: object, key: str) -> Any:
    if isinstance(container, Mapping):
        return container.get(key)
    return getattr(container, key, None)


def _content_as_text(content: Any) -> str | None:
    if content is None:
        return None
    if isinstance(content, str):
        return content
    if isinstance(content, Sequence) and not isinstance(content, (str, bytes)):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
                continue
            if isinstance(block, Mapping):
                text = block.get("text", block.get("content"))
                if isinstance(text, str):
                    parts.append(text)
        if parts:
            return "\n".join(parts)
    return json.dumps(content, ensure_ascii=False, default=str)


def _json_arrays(text: str):
    decoder = json.JSONDecoder()
    stripped = text.strip()
    try:
        payload = json.loads(stripped)
    except (TypeError, json.JSONDecodeError):
        payload = None
    if isinstance(payload, list):
        yield payload
        return
    if isinstance(payload, Mapping) and isinstance(payload.get("flags"), list):
        yield payload["flags"]
        return

    for index, character in enumerate(text):
        if character != "[":
            continue
        try:
            candidate, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, list):
            yield candidate


def _validate_flags(payload: list[Any]) -> list[GuardFlag]:
    if not payload:
        return []
    flags: list[GuardFlag] = []
    for item in payload:
        if not isinstance(item, Mapping):
            continue
        try:
            flags.append(GuardFlag.model_validate(item))
        except ValidationError:
            continue
    if not flags:
        raise ValueError("Guard flags 全部不符合结构")
    return flags


def _skipped_flag() -> GuardFlag:
    return GuardFlag(
        flag=GUARD_SKIPPED,
        note="模型调用或响应解析失败",
    )


__all__ = ["GuardFlag", "build_guard_prompt", "guard_review"]

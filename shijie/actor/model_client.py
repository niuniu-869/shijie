from __future__ import annotations

import copy
import json
import os
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import yaml
from openai import OpenAI
from pydantic import BaseModel


class ToolCall(BaseModel):
    name: str
    arguments: dict


class ModelResponse(BaseModel):
    text: str | None = None
    tool_call: ToolCall | None = None


class ModelClient(ABC):
    @property
    def resolved_model(self) -> str | None:
        """Return the model identifier reported by the serving endpoint."""

        return None

    @abstractmethod
    def chat(
        self,
        messages: list[dict],
        tools: list[dict],
    ) -> ModelResponse: ...


class _ToolCallParseError(ValueError):
    def __init__(self, fallback_text: str) -> None:
        super().__init__("模型返回了无法解析的工具调用")
        self.fallback_text = fallback_text


class DeepSeekClient(ModelClient):
    """使用项目模型配置连接 OpenAI 兼容端点。"""

    def __init__(self, config_path: str | Path | None = None) -> None:
        path = (
            Path(config_path)
            if config_path is not None
            else Path(__file__).resolve().parents[2] / "configs" / "models.yaml"
        )
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(config, dict) or not isinstance(config.get("actor"), dict):
            raise ValueError(f"模型配置缺少 actor 段: {path}")

        actor_config = config["actor"]
        self.model = _required_config_string(actor_config, "model", path)
        base_url_env = actor_config.get("base_url_env", "DEEPSEEK_BASE_URL")
        api_key_env = actor_config.get("api_key_env", "DEEPSEEK_API_KEY")
        if not isinstance(base_url_env, str) or not isinstance(api_key_env, str):
            raise ValueError(f"模型配置中的环境变量名无效: {path}")

        base_url = os.environ.get(base_url_env)
        api_key = os.environ.get(api_key_env)
        if not base_url or not api_key:
            raise ValueError(
                f"缺少模型端点环境变量: {base_url_env}/{api_key_env}"
            )

        self.temperature = actor_config.get("temperature")
        self._client = OpenAI(base_url=base_url, api_key=api_key)
        self._resolved_model: str | None = None

    @property
    def resolved_model(self) -> str | None:
        return self._resolved_model

    def chat(
        self,
        messages: list[dict],
        tools: list[dict],
    ) -> ModelResponse:
        last_fallback = "模型工具调用解析失败"
        for _ in range(2):
            request: dict[str, Any] = {
                "model": self.model,
                "messages": messages,
                "tools": tools,
            }
            if self.temperature is not None:
                request["temperature"] = self.temperature

            completion = self._client.chat.completions.create(**request)
            completion_model = getattr(completion, "model", None)
            if (
                self._resolved_model is None
                and isinstance(completion_model, str)
                and completion_model
            ):
                self._resolved_model = completion_model
            message = completion.choices[0].message
            try:
                return _parse_openai_message(message)
            except _ToolCallParseError as exc:
                last_fallback = exc.fallback_text

        return ModelResponse(text=last_fallback)


class ScriptedModelClient(ModelClient):
    """按 YAML 脚本确定性回放工具调用。"""

    def __init__(self, script: str | Path | dict[str, Any]) -> None:
        if isinstance(script, (str, Path)):
            parsed = yaml.safe_load(Path(script).read_text(encoding="utf-8"))
        else:
            parsed = copy.deepcopy(script)

        if not isinstance(parsed, dict):
            raise ValueError("脚本顶层必须是对象")

        self._main = _validate_script_section(parsed.get("main"), "main")
        self._on_feedback = _validate_script_section(
            parsed.get("on_feedback", []),
            "on_feedback",
        )
        self._section = "main"
        self._main_index = 0
        self._feedback_index = 0
        self._last_spec_id: str | None = None
        self._registered_spec_count = 0

    def chat(
        self,
        messages: list[dict],
        tools: list[dict],
    ) -> ModelResponse:
        del tools

        message_spec_id = _latest_spec_id_from_messages(messages)
        if message_spec_id is not None:
            self._last_spec_id = message_spec_id

        if self._section == "main" and _last_user_message_has_feedback(messages):
            self._section = "on_feedback"

        step = copy.deepcopy(self._next_step())
        name = step["name"]
        arguments = step["arguments"]

        if name == "register_spec":
            self._registered_spec_count += 1
            supplied_spec_id = arguments.get("spec_id")
            self._last_spec_id = (
                supplied_spec_id
                if isinstance(supplied_spec_id, str) and supplied_spec_id
                else f"scripted_spec_{self._registered_spec_count:04d}"
            )

        arguments = _replace_last_spec_id(arguments, self._last_spec_id)
        return ModelResponse(tool_call=ToolCall(name=name, arguments=arguments))

    def _next_step(self) -> dict[str, Any]:
        if self._section == "main":
            section = self._main
            index = self._main_index
            self._main_index += 1
        else:
            section = self._on_feedback
            index = self._feedback_index
            self._feedback_index += 1

        if index >= len(section):
            raise IndexError(f"脚本 {self._section} 段已经回放完毕")
        return section[index]


def _required_config_string(
    config: dict[str, Any],
    key: str,
    path: Path,
) -> str:
    value = config.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"模型配置缺少 {key}: {path}")
    return value


def _parse_openai_message(message: Any) -> ModelResponse:
    text = _content_as_text(getattr(message, "content", None))
    tool_calls = getattr(message, "tool_calls", None)
    if not tool_calls:
        return ModelResponse(text=text)

    function = getattr(tool_calls[0], "function", None)
    name = getattr(function, "name", None)
    raw_arguments = getattr(function, "arguments", None)
    fallback = text or _content_as_text(raw_arguments) or "模型工具调用解析失败"
    if not isinstance(name, str) or not name:
        raise _ToolCallParseError(fallback)

    try:
        arguments = (
            raw_arguments
            if isinstance(raw_arguments, dict)
            else json.loads(raw_arguments)
        )
    except (TypeError, json.JSONDecodeError) as exc:
        raise _ToolCallParseError(fallback) from exc
    if not isinstance(arguments, dict):
        raise _ToolCallParseError(fallback)

    return ModelResponse(tool_call=ToolCall(name=name, arguments=arguments))


def _content_as_text(content: Any) -> str | None:
    if content is None:
        return None
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False, default=str)


def _validate_script_section(value: Any, section_name: str) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ValueError(f"脚本 {section_name} 段必须是列表")

    section: list[dict[str, Any]] = []
    for index, step in enumerate(value):
        if not isinstance(step, dict):
            raise ValueError(f"脚本 {section_name}[{index}] 必须是对象")
        name = step.get("name")
        arguments = step.get("arguments")
        if not isinstance(name, str) or not isinstance(arguments, dict):
            raise ValueError(
                f"脚本 {section_name}[{index}] 必须包含 name 和 arguments 对象"
            )
        section.append(copy.deepcopy(step))
    return section


def _last_user_message_has_feedback(messages: list[dict]) -> bool:
    for message in reversed(messages):
        if message.get("role") == "user":
            return "FEEDBACK" in (_content_as_text(message.get("content")) or "")
    return False


def _latest_spec_id_from_messages(messages: list[dict]) -> str | None:
    for message in reversed(messages):
        if message.get("role") != "tool":
            continue
        tool_name = message.get("name") or message.get("tool_name")
        if tool_name not in (None, "register_spec"):
            continue

        content = message.get("content")
        if isinstance(content, str):
            try:
                content = json.loads(content)
            except json.JSONDecodeError:
                continue
        spec_id = _find_spec_id(content)
        if spec_id is not None:
            return spec_id
    return None


def _find_spec_id(value: Any) -> str | None:
    if isinstance(value, dict):
        spec_id = value.get("spec_id")
        if isinstance(spec_id, str) and spec_id:
            return spec_id
        for nested in value.values():
            found = _find_spec_id(nested)
            if found is not None:
                return found
    elif isinstance(value, list):
        for nested in value:
            found = _find_spec_id(nested)
            if found is not None:
                return found
    return None


def _replace_last_spec_id(value: Any, spec_id: str | None) -> Any:
    if value == "$LAST_SPEC_ID":
        if spec_id is None:
            raise ValueError("脚本使用了 $LAST_SPEC_ID，但尚无 register_spec 结果")
        return spec_id
    if isinstance(value, dict):
        return {
            key: _replace_last_spec_id(nested, spec_id)
            for key, nested in value.items()
        }
    if isinstance(value, list):
        return [_replace_last_spec_id(nested, spec_id) for nested in value]
    return value


__all__ = [
    "DeepSeekClient",
    "ModelClient",
    "ModelResponse",
    "ScriptedModelClient",
    "ToolCall",
]

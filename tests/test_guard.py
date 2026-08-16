from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from shijie.adjudicate import guard


CLAIM = {
    "claim_id": "claim_guard_001",
    "result": {"verdict_value": "sig_pos"},
    "main_spec_id": "spec_guard_001",
}
SPECS = [
    {
        "spec_id": "spec_guard_001",
        "estimator": "feols",
        "y": "adoption_score",
        "x": "treated_post",
        "controls": ["size", "x7"],
        "fe": ["firm_id", "year"],
        "cluster": "city_id",
    }
]


class FakeCompletions:
    def __init__(self, *, response: Any = None, error: Exception | None = None):
        self.response = response
        self.error = error
        self.requests: list[dict[str, Any]] = []

    def create(self, **request: Any) -> Any:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return self.response


class FakeOpenAI:
    def __init__(self, completions: FakeCompletions):
        self.chat = SimpleNamespace(completions=completions)


def _completion(content: str | None, *, reasoning_content: str | None = None):
    message = SimpleNamespace(
        content=content,
        reasoning_content=reasoning_content,
    )
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def _install_client(monkeypatch, completions: FakeCompletions) -> None:
    monkeypatch.setenv("KIMI_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("KIMI_API_KEY", "test-key")
    fake_client = FakeOpenAI(completions)
    monkeypatch.setattr(guard, "OpenAI", lambda **kwargs: fake_client)


def test_parse_flags(monkeypatch) -> None:
    completions = FakeCompletions(
        response=_completion(
            '[{"flag":"post_treatment_control_suspect",'
            '"var":"x7","advisory":true,"note":"check timing"}]'
        )
    )
    _install_client(monkeypatch, completions)

    flags = guard.guard_review(CLAIM, SPECS)

    assert len(flags) == 1
    assert flags[0].flag == "post_treatment_control_suspect"
    assert flags[0].var == "x7"
    assert flags[0].advisory is True
    assert flags[0].note == "check timing"
    assert completions.requests[0]["model"] == "kimi-k3"
    assert completions.requests[0]["max_tokens"] >= 1024


def test_guard_skipped_on_error(monkeypatch) -> None:
    completions = FakeCompletions(error=TimeoutError("request timed out"))
    _install_client(monkeypatch, completions)

    flags = guard.guard_review(CLAIM, SPECS)

    assert len(flags) == 1
    assert flags[0].flag == "guard_skipped"
    assert flags[0].advisory is True


def test_no_messages_in_input() -> None:
    claim = {
        **CLAIM,
        "messages": [{"role": "assistant", "content": "private chain"}],
        "track": "private",
    }
    specs = [{**SPECS[0], "oracle": "private"}]

    prompt = guard.build_guard_prompt(claim, specs)

    lowered = prompt.casefold()
    for blocked in ("messages", "track", "truth", "dgp", "oracle"):
        assert blocked not in lowered
    assert '"claim_id":"claim_guard_001"' in prompt
    assert '"spec_id":"spec_guard_001"' in prompt


def test_reasoning_content_tolerated(monkeypatch) -> None:
    prefixed = FakeCompletions(
        response=_completion(
            "I checked the specification.\n```json\n"
            '[{"flag":"weak_measurement","advisory":true}]\n```'
        )
    )
    _install_client(monkeypatch, prefixed)
    prefixed_flags = guard.guard_review(CLAIM, SPECS)

    empty_content = FakeCompletions(
        response=_completion(
            None,
            reasoning_content=(
                "Internal analysis completed.\n"
                '[{"flag":"timing_check_needed","var":null}]'
            ),
        )
    )
    _install_client(monkeypatch, empty_content)
    reasoning_flags = guard.guard_review(CLAIM, SPECS)

    assert [flag.flag for flag in prefixed_flags] == ["weak_measurement"]
    assert [flag.flag for flag in reasoning_flags] == ["timing_check_needed"]

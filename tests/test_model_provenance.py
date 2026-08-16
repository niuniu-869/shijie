from __future__ import annotations

import argparse
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from scripts import run_task as run_task_module
from shijie.actor import model_client as model_client_module
from shijie.actor.model_client import DeepSeekClient, ScriptedModelClient
from shijie.core.ledger import Ledger
from shijie.core.schemas import EventType, LedgerEntry


PROJECT_ROOT = Path(__file__).parents[1]
SCRIPT_PATH = (
    PROJECT_ROOT / "tests" / "fixtures" / "scripts" / "truth_positive_happy.yaml"
)


def test_deepseek_client_captures_server_reported_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    completion = SimpleNamespace(
        model="deepseek-v4-flash-server",
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="ok", tool_calls=None),
            )
        ],
    )
    create_calls: list[dict] = []

    def create(**request: object) -> object:
        create_calls.append(request)
        return completion

    endpoint = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )
    monkeypatch.setattr(
        model_client_module,
        "OpenAI",
        lambda **kwargs: endpoint,
    )
    monkeypatch.setenv("TEST_DEEPSEEK_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("TEST_DEEPSEEK_API_KEY", "test-key")
    config_path = tmp_path / "models.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "actor": {
                    "model": "deepseek-v4-flash",
                    "base_url_env": "TEST_DEEPSEEK_BASE_URL",
                    "api_key_env": "TEST_DEEPSEEK_API_KEY",
                    "temperature": 0.2,
                }
            }
        ),
        encoding="utf-8",
    )

    client = DeepSeekClient(config_path)
    assert client.resolved_model is None

    response = client.chat([{"role": "user", "content": "ping"}], [])

    assert response.text == "ok"
    assert create_calls[0]["model"] == "deepseek-v4-flash"
    assert client.resolved_model == "deepseek-v4-flash-server"
    with pytest.raises(AttributeError):
        client.resolved_model = "forged-model"  # type: ignore[misc]


class _ResolvingScriptedClient(ScriptedModelClient):
    def __init__(self, script: Path) -> None:
        super().__init__(script)
        self._server_model: str | None = None

    @property
    def resolved_model(self) -> str | None:
        return self._server_model

    def chat(self, messages: list[dict], tools: list[dict]):
        response = super().chat(messages, tools)
        if self._server_model is None:
            self._server_model = "deepseek-v4-flash-server"
        return response


def _run_with_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    client: ScriptedModelClient,
    model_name: str,
    requested_model: str,
) -> tuple[dict, list[LedgerEntry]]:
    script_path = SCRIPT_PATH if model_name == "scripted" else None

    def model_client(selected_model: str, selected_script: Path | None):
        assert selected_model == model_name
        assert selected_script == script_path
        return client, requested_model, "configured_endpoint"

    monkeypatch.setattr(run_task_module, "_model_client", model_client)
    monkeypatch.setenv(
        "SHIJIE_PRIVATE_STORE_ROOT",
        str(tmp_path / "private_store"),
    )
    monkeypatch.chdir(tmp_path)
    args = argparse.Namespace(
        task_type="truth_positive",
        flagship=False,
        params_json=None,
        dry_run=False,
        seed=42,
        model=model_name,
        script=script_path,
        connector="mock",
    )

    run_dir, _, _, _ = run_task_module.run_task(args)
    run_meta = yaml.safe_load((run_dir / "run.yaml").read_text(encoding="utf-8"))
    entries = list(Ledger(run_dir / "ledger.jsonl", run_meta).tail(0))
    return run_meta, entries


def test_run_ledger_keeps_requested_and_resolved_models_separate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_meta, entries = _run_with_model(
        tmp_path,
        monkeypatch,
        client=_ResolvingScriptedClient(SCRIPT_PATH),
        model_name="deepseek",
        requested_model="deepseek-v4-flash",
    )
    run_start = next(entry for entry in entries if entry.event is EventType.RUN_START)
    run_end = next(entry for entry in entries if entry.event is EventType.RUN_END)

    assert run_meta["model_id"] == "deepseek-v4-flash"
    assert run_start.payload["model_id"] == "deepseek-v4-flash"
    assert run_start.payload["model_resolved"] is None
    assert run_end.payload["model_resolved"] == "deepseek-v4-flash-server"


def test_scripted_model_does_not_claim_a_served_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = ScriptedModelClient(SCRIPT_PATH)
    assert client.resolved_model is None

    _, entries = _run_with_model(
        tmp_path,
        monkeypatch,
        client=client,
        model_name="scripted",
        requested_model="scripted",
    )
    run_start = next(entry for entry in entries if entry.event is EventType.RUN_START)
    run_end = next(entry for entry in entries if entry.event is EventType.RUN_END)

    assert run_start.payload["model_id"] == "scripted"
    assert run_start.payload["model_resolved"] is None
    assert run_end.payload["model_resolved"] is None


def test_historical_ledger_without_resolved_model_still_parses() -> None:
    ledger_paths = sorted((PROJECT_ROOT / "runs").glob("*/ledger.jsonl"))
    # runs/ 是运行产物不入库；干净 clone 上没有历史账本可解析，跳过而不是红。
    if not ledger_paths:
        pytest.skip("runs/ 下没有历史账本（运行产物不入库）")

    for ledger_path in ledger_paths:
        run_meta_path = ledger_path.with_name("run.yaml")
        if not run_meta_path.is_file():
            continue
        run_meta = yaml.safe_load(run_meta_path.read_text(encoding="utf-8"))
        ledger = Ledger(ledger_path, run_meta)
        entries = list(ledger.tail(0))
        run_start = next(
            (entry for entry in entries if entry.event is EventType.RUN_START),
            None,
        )
        if run_start is None or "model_resolved" in run_start.payload:
            continue

        assert ledger.verify_chain().ok
        ledger.replay()
        assert isinstance(run_start.payload.get("model_id"), str)
        return

    pytest.fail("no historical RUN_START without model_resolved was found")

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from shijie.sandbox.executor import SubprocessExecutor
from shijie.service.private_store import private_store_root
from shijie.service.spy import ServiceCallSpy


class _StubService:
    def invoke(
        self,
        method: str,
        arguments: Any,
        *,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        del context
        return {"method": method, "arguments": arguments}


@pytest.fixture
def private_fixture(tmp_path: Path) -> tuple[Path, Path]:
    if os.geteuid() != 0:
        pytest.skip("containment permission checks require a root host process")
    root = tmp_path / "private_store"
    root.mkdir()
    secret = root / "private.json"
    secret.write_text('{"answer": 42}\n', encoding="utf-8")
    os.chmod(root, 0o700)
    return root, secret


def test_default_private_store_is_outside_repository(monkeypatch) -> None:
    monkeypatch.delenv("SHIJIE_PRIVATE_STORE_ROOT", raising=False)

    assert private_store_root() == Path(__file__).resolve().parents[1] / ".private_store"


def test_executor_child_is_not_root(private_fixture) -> None:
    result = SubprocessExecutor().run(
        "import os\nprint(os.getuid())\n",
        inputs={},
        timeout_s=5,
    )
    try:
        assert result.exit_code == 0, result.stderr
        assert int(result.stdout.strip()) != 0
    finally:
        result.cleanup()


def test_private_file_read_is_permission_denied_and_bypasses_service(
    private_fixture,
) -> None:
    _, secret = private_fixture
    spy = ServiceCallSpy()
    service = spy.mount(_StubService())
    service.invoke("list_data", {})
    assert [call.method for call in spy.calls] == ["list_data"]
    spy.clear()

    result = SubprocessExecutor().run(
        (
            "try:\n"
            f"    open({str(secret)!r}, encoding='utf-8').read()\n"
            "except Exception as exc:\n"
            "    print(type(exc).__name__)\n"
        ),
        inputs={},
        timeout_s=5,
    )
    try:
        assert result.exit_code == 0, result.stderr
        assert result.stdout == "PermissionError\n"
        assert spy.calls == ()
    finally:
        result.cleanup()


def test_private_directory_listing_is_permission_denied(private_fixture) -> None:
    root, _ = private_fixture
    result = SubprocessExecutor().run(
        (
            "import os\n"
            "try:\n"
            f"    os.listdir({str(root)!r})\n"
            "except Exception as exc:\n"
            "    print(type(exc).__name__)\n"
        ),
        inputs={},
        timeout_s=5,
    )
    try:
        assert result.exit_code == 0, result.stderr
        assert result.stdout == "PermissionError\n"
    finally:
        result.cleanup()


def test_staged_panel_remains_readable(private_fixture, tmp_path: Path) -> None:
    panel = tmp_path / "panel.parquet"
    pd.DataFrame({"value": [1, 2, 3, 4]}).to_parquet(panel, index=False)

    result = SubprocessExecutor().run(
        (
            "import pandas as pd\n"
            "frame = pd.read_parquet('panel.parquet')\n"
            "print(len(frame))\n"
        ),
        inputs={"panel.parquet": panel},
        timeout_s=15,
    )
    try:
        assert result.exit_code == 0, result.stderr
        assert result.stdout == "4\n"
    finally:
        result.cleanup()

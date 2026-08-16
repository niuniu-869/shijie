from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def _module():
    path = (
        Path(__file__).resolve().parents[1]
        / "engine"
        / "scripts"
        / "run_dsh_research.py"
    )
    spec = importlib.util.spec_from_file_location("run_dsh_research_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


runner = _module()


def test_session_root_can_move_off_repository(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("SHIJIE_DSH_SESSION_ROOT", str(tmp_path))

    session_root = runner.session_root_for(2001, pid=12345)

    assert session_root == tmp_path / "research-2001-12345"


def test_session_root_defaults_to_repository(monkeypatch) -> None:
    monkeypatch.delenv("SHIJIE_DSH_SESSION_ROOT", raising=False)

    session_root = runner.session_root_for(2001, pid=12345)

    assert session_root == runner.REPO_ROOT / ".dsh-sessions" / "research-2001-12345"

"""沙箱临时目录清扫：判据是创建者进程是否存活，不是时间阈值。"""

from __future__ import annotations

import os
from pathlib import Path

from shijie.sandbox.workspace import new_workspace, sweep_stale


def test_new_workspace_name_carries_owner_pid() -> None:
    with new_workspace("shijie-exec-") as name:
        assert Path(name).name.startswith(f"shijie-exec-{os.getpid()}-")


def test_sweep_removes_dead_owner_and_keeps_live_owner(tmp_path: Path) -> None:
    live = tmp_path / f"shijie-exec-{os.getpid()}-live"
    dead = tmp_path / "shijie-exec-2147480000-dead"
    legacy = tmp_path / "shijie-panel-abcdefgh"
    unrelated = tmp_path / "shijie-tools-manual-sessions"
    for directory in (live, dead, legacy, unrelated):
        directory.mkdir()
        (directory / "panel.parquet").write_bytes(b"x")

    removed = sweep_stale(tmp_path)

    assert set(removed) == {dead, legacy}
    assert live.is_dir()
    assert unrelated.is_dir()
    assert not dead.exists()
    assert not legacy.exists()

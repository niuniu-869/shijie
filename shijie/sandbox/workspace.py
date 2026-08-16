"""沙箱临时工作目录的创建与清扫。

为什么需要清扫：run_python 的输入面板落在 /tmp 的临时目录里，正常路径由
TemporaryDirectory 的 finally 收尾；但进程被 SIGKILL（批次 timeout、崩溃）时
收尾不会执行，目录连同 37 列全量面板一起留在盘上。后续运行的 bash 一句
`find / -name panel.parquet` 就能读到，预注册锁只挡得住本次运行自己构造的
联合面板，挡不住别人留下的——2026-08-14 实测 /tmp 下有 14 份这样的残留。

清扫判据用「创建者进程是否还活着」，不用时间阈值：长跑运行的目录可以比任何
阈值都旧，按时间扫会误删正在用的目录。进程号写进目录名，不需要额外的标记文件。
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

WORKSPACE_PREFIXES = ("shijie-exec-", "shijie-panel-")


def new_workspace(prefix: str) -> tempfile.TemporaryDirectory[str]:
    """建一个带创建者进程号的临时目录，供 sweep_stale 判断存活。"""

    if prefix not in WORKSPACE_PREFIXES:
        raise ValueError(f"未登记的沙箱工作目录前缀：{prefix}")
    return tempfile.TemporaryDirectory(prefix=f"{prefix}{os.getpid()}-")


def _owner_pid(name: str, prefix: str) -> int | None:
    rest = name[len(prefix) :]
    head = rest.split("-", 1)[0]
    return int(head) if head.isdigit() else None


def _is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def sweep_stale(root: Path | None = None) -> list[Path]:
    """删掉创建者已退出的沙箱工作目录，返回被删的路径。

    没有进程号的旧格式目录一律视为残留：它们只可能来自本次改动之前的运行。
    """

    base = root if root is not None else Path(tempfile.gettempdir())
    removed: list[Path] = []
    for entry in sorted(base.glob("shijie-*")):
        if not entry.is_dir():
            continue
        prefix = next((p for p in WORKSPACE_PREFIXES if entry.name.startswith(p)), None)
        if prefix is None:
            continue
        pid = _owner_pid(entry.name, prefix)
        if pid is not None and _is_alive(pid):
            continue
        shutil.rmtree(entry, ignore_errors=True)
        if not entry.exists():
            removed.append(entry)
    return removed

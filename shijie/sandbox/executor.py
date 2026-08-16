from __future__ import annotations

import os
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

from shijie.sandbox.workspace import new_workspace


_TIMEOUT_EXIT_CODE = 124
_TIMEOUT_MARKER = "[TIMEOUT]"
_MEMORY_EXIT_CODE = 125
_MEMORY_MARKER = "[MEMORY_LIMIT]"
_MEMORY_LIMIT_ENV = "SHIJIE_EXEC_MEMORY_LIMIT_BYTES"
# RLIMIT_AS 限的是虚拟地址空间，不是真实占用。2026-08-14 实测：单线程下
# `import pandas` 322MB → `read_parquet` 1497MB → `import statsmodels` 1672MB，
# 而这一路的真实 RSS 只有 220MB——大头是 numpy/arrow 的地址空间预留。
# 原来的 2 GiB 上限被 import 本身吃掉，正式估计跑不起来：dsh 那条冒烟运行
# 连开 22 个 run_python 在排查 [MEMORY_LIMIT]，一个诊断都没做成。
# 3.5 GiB 给标准工作流留约 1.8 GiB 净空间（39,572×300 的稠密矩阵才 88MB），
# 同时仍能拦住此前 4.84GB 那种失控单元格。
_DEFAULT_MEMORY_LIMIT_BYTES = 7 * 1024**3 // 2
_SCRIPT_NAME = "cell.py"


def _resolve_memory_limit_bytes() -> int:
    raw = os.environ.get(_MEMORY_LIMIT_ENV, _DEFAULT_MEMORY_LIMIT_BYTES)
    try:
        limit_bytes = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{_MEMORY_LIMIT_ENV} 必须为正整数") from exc
    if limit_bytes <= 0:
        raise ValueError(f"{_MEMORY_LIMIT_ENV} 必须为正整数")
    return limit_bytes


def _apply_memory_limit(limit_bytes: int | None = None) -> int:
    """设置子进程地址空间上限；默认 2 GiB，可由环境变量覆盖。"""

    resolved = _resolve_memory_limit_bytes() if limit_bytes is None else limit_bytes
    if resolved <= 0:
        raise ValueError("内存上限必须为正整数")
    resource.setrlimit(resource.RLIMIT_AS, (resolved, resolved))
    return resolved


def _guarded_source(code: str, *, memory_limit_bytes: int) -> str:
    message = (
        f"{_MEMORY_MARKER} execution exceeded "
        f"{memory_limit_bytes} byte address-space limit\n"
    )
    return (
        "import sys as __shijie_sys\n"
        f"__shijie_source = {code!r}\n"
        "try:\n"
        "    exec(compile(__shijie_source, 'cell.py', 'exec'), "
        "{'__name__': '__main__', '__file__': 'cell.py'})\n"
        "except MemoryError:\n"
        f"    __shijie_sys.stderr.write({message!r})\n"
        f"    raise SystemExit({_MEMORY_EXIT_CODE}) from None\n"
    )


@dataclass(slots=True)
class ExecResult:
    stdout: str
    stderr: str
    artifacts: dict[str, Path]
    exit_code: int
    _workspace: tempfile.TemporaryDirectory[str] | None = field(
        default=None,
        init=False,
        repr=False,
        compare=False,
    )

    @property
    def timed_out(self) -> bool:
        return self.exit_code == _TIMEOUT_EXIT_CODE and _TIMEOUT_MARKER in self.stderr

    @property
    def memory_limited(self) -> bool:
        return self.exit_code == _MEMORY_EXIT_CODE and _MEMORY_MARKER in self.stderr

    def cleanup(self) -> None:
        """提前清理保存产物的临时工作目录。"""

        self.artifacts.clear()
        if self._workspace is not None:
            self._workspace.cleanup()
            self._workspace = None


class Executor(ABC):
    @abstractmethod
    def run(
        self,
        code: str,
        *,
        inputs: dict[str, Path],
        timeout_s: int,
    ) -> ExecResult:
        """执行代码并返回标准输出、错误输出、产物和退出码。"""


class SubprocessExecutor(Executor):
    """以独立进程、临时 cwd、洗净环境和非 root 身份隔离探索代码。

    私有数据目录以 ``0700 root:root`` 存放时，降权后的子进程会在内核
    权限层被拒绝访问。子进程默认受 2 GiB ``RLIMIT_AS`` 限制，可用
    ``SHIJIE_EXEC_MEMORY_LIMIT_BYTES`` 覆盖；本层仍不隔离网络或限制 CPU。
    """

    def __init__(
        self,
        *,
        drop_privileges: bool = True,
        run_as_uid: int | None = None,
        run_as_gid: int | None = None,
    ) -> None:
        self.drop_privileges = drop_privileges
        self.run_as_uid = run_as_uid
        self.run_as_gid = run_as_gid

    def run(
        self,
        code: str,
        *,
        inputs: dict[str, Path],
        timeout_s: int,
    ) -> ExecResult:
        if timeout_s <= 0:
            raise ValueError("timeout_s 必须大于 0")
        memory_limit_bytes = _resolve_memory_limit_bytes()

        workspace = new_workspace("shijie-exec-")
        workdir = Path(workspace.name)
        staged_inputs: set[str] = set()
        try:
            staged_inputs = self._stage_inputs(workdir, inputs)
            script_path = workdir / _SCRIPT_NAME
            script_path.write_text(
                _guarded_source(code, memory_limit_bytes=memory_limit_bytes),
                encoding="utf-8",
            )
            environment = self._clean_environment(workdir)
            identity = self._drop_identity()
            privilege_options: dict[str, object] = {}
            if identity is not None:
                uid, gid = identity
                self._prepare_workspace(workdir, uid=uid, gid=gid)
                privilege_options = {
                    "user": uid,
                    "group": gid,
                    "extra_groups": [],
                }
            process = subprocess.Popen(
                [sys.executable, "-I", _SCRIPT_NAME],
                cwd=workdir,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                start_new_session=True,
                preexec_fn=partial(_apply_memory_limit, memory_limit_bytes),
                **privilege_options,
            )

            timed_out = False
            try:
                stdout, stderr = process.communicate(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
                self._kill_process_group(process)
                stdout, stderr = process.communicate()

            exit_code = process.returncode
            if timed_out:
                exit_code = _TIMEOUT_EXIT_CODE
                if stderr and not stderr.endswith("\n"):
                    stderr += "\n"
                stderr += f"{_TIMEOUT_MARKER} execution exceeded {timeout_s}s\n"

            artifacts = self._collect_artifacts(workdir, staged_inputs)
            result = ExecResult(
                stdout=stdout,
                stderr=stderr,
                artifacts=artifacts,
                exit_code=exit_code,
            )
            result._workspace = workspace
            return result
        except BaseException:
            workspace.cleanup()
            raise

    @staticmethod
    def _clean_environment(workdir: Path) -> dict[str, str]:
        temp_dir = workdir / ".tmp"
        temp_dir.mkdir()
        return {
            "HOME": str(workdir),
            "LANG": "C.UTF-8",
            "PATH": os.defpath,
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUNBUFFERED": "1",
            "TMPDIR": str(temp_dir),
            # BLAS 按核数开线程，每线程预留自己的地址空间：实测多线程比单线程
            # 多占 456MB 虚拟空间，而本机只有 4 核、要跑并发批次，多线程既顶
            # RLIMIT_AS 又让并发运行互抢 CPU。估计量本身是 O(n) 的，不需要它。
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
            "NUMEXPR_NUM_THREADS": "1",
        }

    def _drop_identity(self) -> tuple[int, int] | None:
        if not self.drop_privileges or os.geteuid() != 0:
            return None
        uid = self._resolve_id(self.run_as_uid, "SHIJIE_EXEC_UID", 65534)
        gid = self._resolve_id(self.run_as_gid, "SHIJIE_EXEC_GID", 65534)
        if uid == 0 or gid == 0:
            raise ValueError("run_python 降权目标的 uid/gid 必须为非零整数")
        return uid, gid

    @staticmethod
    def _resolve_id(explicit: int | None, env_name: str, fallback: int) -> int:
        raw: object = explicit if explicit is not None else os.environ.get(env_name, fallback)
        if isinstance(raw, bool):
            raise ValueError(f"{env_name} 必须为非负整数")
        try:
            value = int(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{env_name} 必须为非负整数") from exc
        if value < 0:
            raise ValueError(f"{env_name} 必须为非负整数")
        return value

    @staticmethod
    def _prepare_workspace(workdir: Path, *, uid: int, gid: int) -> None:
        paths = [workdir, *workdir.rglob("*")]
        for path in paths:
            os.chown(path, uid, gid, follow_symlinks=False)
            if path.is_dir():
                os.chmod(path, 0o700)
            elif path.is_file():
                os.chmod(path, 0o600)

    @classmethod
    def _stage_inputs(
        cls,
        workdir: Path,
        inputs: dict[str, Path],
    ) -> set[str]:
        staged: set[str] = set()
        for name, source_value in inputs.items():
            relative = cls._safe_relative_path(name)
            relative_name = relative.as_posix()
            if relative_name == _SCRIPT_NAME:
                raise ValueError(f"输入文件名 {_SCRIPT_NAME} 为保留名称")

            source = Path(source_value)
            if not source.is_file():
                raise FileNotFoundError(f"输入文件不存在: {source}")
            destination = workdir / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            staged.add(relative_name)
        return staged

    @staticmethod
    def _safe_relative_path(name: str) -> Path:
        path = Path(name)
        if not name or path.is_absolute() or ".." in path.parts or path == Path("."):
            raise ValueError(f"输入目标必须是工作目录内的相对路径: {name}")
        return path

    @staticmethod
    def _kill_process_group(process: subprocess.Popen[str]) -> None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            return
        except OSError:
            process.kill()

    @staticmethod
    def _collect_artifacts(
        workdir: Path,
        staged_inputs: set[str],
    ) -> dict[str, Path]:
        excluded = {_SCRIPT_NAME, *staged_inputs}
        artifacts: dict[str, Path] = {}
        for candidate in sorted(workdir.rglob("*")):
            if candidate.is_symlink() or not candidate.is_file():
                continue
            relative = candidate.relative_to(workdir).as_posix()
            if relative in excluded:
                continue
            artifacts[relative] = candidate
        return artifacts


__all__ = ["ExecResult", "Executor", "SubprocessExecutor"]

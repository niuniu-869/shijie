from __future__ import annotations

import os
from pathlib import Path

import pytest

from shijie.service.private_store import PRIVATE_STORE_ROOT_ENV


@pytest.fixture(autouse=True, scope="session")
def _private_store_in_tmp(tmp_path_factory: pytest.TempPathFactory):
    """把测试期的私有记录关进临时目录。

    `private_store_root()` 的默认值是部署用的外部目录。测试会真的建任务、
    真的写私有记录，若不改这个默认值，跑一次 `pytest` 就会往部署目录里塞
    几十个 `run_taskgen_*`（实测跑一次全量污染了 3 个）。子进程通过环境变量
    继承这个覆盖，所以 `subprocess` 起的 CLI 也一并被关进临时目录。

    个别用例要自己指定根时直接 `monkeypatch.setenv`，会覆盖这里的值。
    """

    if os.environ.get(PRIVATE_STORE_ROOT_ENV):
        yield
        return

    root: Path = tmp_path_factory.mktemp("private_store")
    os.environ[PRIVATE_STORE_ROOT_ENV] = str(root)
    try:
        yield
    finally:
        os.environ.pop(PRIVATE_STORE_ROOT_ENV, None)

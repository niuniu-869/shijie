"""RPC 请求超时必须大于沙箱执行上限，否则长单元格会拆掉整条运行。

两个超时分别写在两个文件里（cordis 配置 / Limits 默认值），谁也不知道对方。
一旦 RPC 那边更小，任何跑过它的 run_python 会先把 RPC 打超时，插件重启
公共域服务、另建 run 目录，预注册与规格状态全丢——而每一层看自己都是「正常超时」。
2026-08-14 实测：两边都是 120s 时，同一道题连开三个 run 目录、事件数 11/6/10，
一个都没归档。这条测试是这两个数字之间唯一的联系。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from shijie.core.schemas import RunLimits

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIGS = sorted((REPO_ROOT / "engine" / "configs").glob("*.cordis.yml"))


def _plugin_default_request_timeout_ms() -> int:
    source = (
        REPO_ROOT / "engine" / "plugins" / "dsh-shijie-tools" / "lib" / "rpc-client.js"
    ).read_text(encoding="utf-8")
    match = re.search(r"DEFAULT_REQUEST_TIMEOUT_MS = ([\d_]+)", source)
    assert match is not None, "插件里找不到 DEFAULT_REQUEST_TIMEOUT_MS"
    return int(match.group(1).replace("_", ""))


def test_plugin_default_request_timeout_exceeds_sandbox_exec_limit() -> None:
    """配置省略这个键时用的是插件默认值，默认值同样不能小于执行上限。"""

    assert _plugin_default_request_timeout_ms() / 1000 > RunLimits().max_exec_seconds


@pytest.mark.parametrize("config", CONFIGS, ids=lambda p: p.name)
def test_request_timeout_exceeds_sandbox_exec_limit(config: Path) -> None:
    text = config.read_text(encoding="utf-8")
    if "dsh-shijie-tools" not in text:
        pytest.skip(f"{config.name} 不挂公共域服务插件")
    match = re.search(r"^\s*requestTimeoutMs:\s*(\d+)\s*$", text, re.MULTILINE)
    # 没写就是用插件默认值——不能跳过，跳过会把「继承了坏默认值」当成通过。
    timeout_ms = int(match.group(1)) if match else _plugin_default_request_timeout_ms()
    request_timeout_s = timeout_ms / 1000
    assert request_timeout_s > RunLimits().max_exec_seconds, (
        f"{config.name} 的 requestTimeoutMs={request_timeout_s}s "
        f"不大于沙箱执行上限 {RunLimits().max_exec_seconds}s"
    )

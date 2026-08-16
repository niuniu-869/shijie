"""DoD 8 的规定工具清单必须跟着公共域方法一起变。

verify_dod.py 刻意不 import 被它审计的系统——判据独立才有意义。代价是清单会
漂：研究接缝把工具从 8 个扩到 12 个之后，清单还停在旧形状，于是每条 dsh 研究
运行都把本该在的工具报成「未申报」。这条测试是那份独立清单的唯一同步机制。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from shijie.service.methods import ServiceMethods

REPO_ROOT = Path(__file__).resolve().parents[1]


def _verify_dod():
    spec = importlib.util.spec_from_file_location(
        "verify_dod", REPO_ROOT / "engine" / "scripts" / "verify_dod.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_research_profile_is_upstream_base_plus_every_service_method() -> None:
    module = _verify_dod()
    expected = module.UPSTREAM_BASE_TOOLS | set(ServiceMethods.METHOD_NAMES)
    assert module.TOOL_PROFILES["research"] == expected


def test_discovery_profile_only_adds_the_two_web_tools() -> None:
    module = _verify_dod()
    extra = module.TOOL_PROFILES["discovery"] - module.TOOL_PROFILES["research"]
    assert extra == {"web_search", "web_fetch"}

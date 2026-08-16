from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from shijie.connectors.base import DataConnector
from shijie.core.ledger import Ledger
from shijie.core.schemas import Problem, RunLimits, TaskPublic


@dataclass(slots=True)
class Environment:
    """Actor 可见的一次运行环境；不承载任何私有裁决信息。"""

    problem: Problem
    ledger: Ledger
    findings_view: Any
    limits: RunLimits
    task_queue: list[TaskPublic] = field(default_factory=list)
    connector: DataConnector | None = None
    data_api: Any | None = None
    promotion: Any | None = None

    def __post_init__(self) -> None:
        if self.connector is None and self.data_api is None:
            raise ValueError("Environment 必须提供 connector 或 data_api")


__all__ = ["Environment"]

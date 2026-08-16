from __future__ import annotations

import copy
import threading
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class ServiceCall:
    method: str
    arguments: Any


class ServiceInvoker(Protocol):
    def invoke(
        self,
        method: str,
        arguments: Any,
        *,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]: ...


class ServiceCallSpy:
    """Test-only recorder mounted around a service method dispatcher."""

    def __init__(self) -> None:
        self._calls: list[ServiceCall] = []
        self._lock = threading.Lock()

    @property
    def calls(self) -> tuple[ServiceCall, ...]:
        with self._lock:
            return tuple(self._calls)

    def clear(self) -> None:
        with self._lock:
            self._calls.clear()

    def mount(self, target: ServiceInvoker) -> ServiceInvoker:
        return _SpiedServiceInvoker(target, self)

    def _record(self, method: str, arguments: Any) -> None:
        with self._lock:
            self._calls.append(
                ServiceCall(method=method, arguments=copy.deepcopy(arguments))
            )


class _SpiedServiceInvoker:
    def __init__(self, target: ServiceInvoker, spy: ServiceCallSpy) -> None:
        self._target = target
        self._spy = spy

    def invoke(
        self,
        method: str,
        arguments: Any,
        *,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._spy._record(method, arguments)
        return self._target.invoke(method, arguments, context=context)


__all__ = ["ServiceCall", "ServiceCallSpy", "ServiceInvoker"]

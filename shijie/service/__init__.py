"""Public-domain stdio service for SHIJIE research tools."""

from shijie.service.methods import ServiceMethods
from shijie.service.rpc import RpcServer

__all__ = ["RpcServer", "ServiceMethods"]

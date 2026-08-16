"""FINRATIO 行业需求暴露连接器。"""

from shijie.connectors.finratio.connector import FinRatioConnector, TABLE_NAMES
from shijie.connectors.finratio.panel import (
    MIN_INDUSTRY_YEAR_FIRMS,
    FinRatioBuildReport,
    build_finratio_panel,
)

__all__ = [
    "MIN_INDUSTRY_YEAR_FIRMS",
    "FinRatioBuildReport",
    "FinRatioConnector",
    "TABLE_NAMES",
    "build_finratio_panel",
]

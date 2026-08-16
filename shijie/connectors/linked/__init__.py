"""三库合流的派生面板：企业财务 × 年报 MD&A 话语 × 政府工作报告话语。

不是一个 `DataConnector`——那个接口按「一个数据源一个连接器」设计。
这里是合流产物，由公共域服务当一张额外的表暴露。
"""

from shijie.connectors.linked.panel import (
    CONCEPT_WORDS,
    GOV_LEAD_YEARS,
    LinkedPanelBuilder,
    LinkReport,
    build_from_paths,
    count_concepts,
    reduce_documents,
)

__all__ = [
    "CONCEPT_WORDS",
    "GOV_LEAD_YEARS",
    "LinkReport",
    "LinkedPanelBuilder",
    "build_from_paths",
    "count_concepts",
    "reduce_documents",
]

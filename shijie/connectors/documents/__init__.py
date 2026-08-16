"""只读文档数据连接器。"""

from shijie.connectors.documents.mda import (
    MDA_DB_ENV,
    SOURCE_REGIME_ALT,
    SOURCE_REGIME_CSMAR,
    TRUNCATION_CHAR_THRESHOLD,
    MdaDocumentStore,
    resolve_mda_db,
)

__all__ = [
    "MDA_DB_ENV",
    "SOURCE_REGIME_ALT",
    "SOURCE_REGIME_CSMAR",
    "TRUNCATION_CHAR_THRESHOLD",
    "MdaDocumentStore",
    "resolve_mda_db",
]

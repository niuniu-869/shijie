"""RESSET 真实上市公司数据连接器。

数据为自购，没有外部授权红线。不随本仓库分发是本项目自己的选择——体积，
以及不公开原始数据；使用者需自备副本，并通过 `SHIJIE_RESSET_DIR` 环境变量
或显式参数指向数据目录。

（2026-08-09 用户拍板更正此前「受供应商授权限制」的错误表述，
见 docs/design/backend-dsh-v1.md 第 2 节第 4、5 条。）
"""

from shijie.connectors.resset.connector import (
    DATA_DIR_ENV,
    TABLE_NAMES,
    ResSetConnector,
    resolve_data_dir,
)

__all__ = ["DATA_DIR_ENV", "ResSetConnector", "TABLE_NAMES", "resolve_data_dir"]

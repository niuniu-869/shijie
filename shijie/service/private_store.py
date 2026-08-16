from __future__ import annotations

import os
from pathlib import Path


PRIVATE_STORE_ROOT_ENV = "SHIJIE_PRIVATE_STORE_ROOT"
DEFAULT_PRIVATE_STORE_ROOT = str(Path(__file__).resolve().parents[2] / ".private_store")


def private_store_root() -> Path:
    return Path(
        os.environ.get(PRIVATE_STORE_ROOT_ENV, DEFAULT_PRIVATE_STORE_ROOT)
    ).resolve()


__all__ = [
    "DEFAULT_PRIVATE_STORE_ROOT",
    "PRIVATE_STORE_ROOT_ENV",
    "private_store_root",
]

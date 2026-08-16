#!/usr/bin/env python3
"""Generate the dsh tool parameter schemas from the Python service contract."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
OUTPUT_PATH = (
    REPO_ROOT
    / "engine"
    / "plugins"
    / "dsh-shijie-tools"
    / "lib"
    / "tool-schemas.json"
)

sys.path.insert(0, str(REPO_ROOT))

from shijie.service.tool_schemas import rendered_tool_schemas  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--check",
        action="store_true",
        help="只检查已生成文件是否与 Python 契约一致",
    )
    args = parser.parse_args()

    expected = rendered_tool_schemas()
    if args.check:
        actual = (
            OUTPUT_PATH.read_text(encoding="utf-8")
            if OUTPUT_PATH.is_file()
            else None
        )
        if actual != expected:
            print(
                "tool-schemas.json 与 Python 服务契约不一致；"
                "请运行 engine/scripts/gen_tool_schemas.py",
                file=sys.stderr,
            )
            return 1
        return 0

    OUTPUT_PATH.write_text(expected, encoding="utf-8")
    print(OUTPUT_PATH.relative_to(REPO_ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

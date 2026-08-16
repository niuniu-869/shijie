from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
import sys
import tempfile
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from shijie.actor.data_api import DataAPI
from shijie.actor.tools import TOOL_SCHEMAS
from shijie.connectors.mock.connector import MockConnector
from shijie.core.ledger import Ledger
from shijie.taskgen.registry import TaskGenerator


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data" / "mock_v1"
FAMILY_PATH = PROJECT_ROOT / "tasks" / "families" / "policy_concept_adoption.yaml"
OUTPUT_PATH = PROJECT_ROOT / "shijie" / "demo" / "static" / "data" / "explore.json"
TABLE_ORDER = (
    "firm_year_panel",
    "policy_events",
    "firm_city_history",
    "city_year",
)
SOURCE_PATHS = (
    PROJECT_ROOT / "shijie" / "actor" / "tools.py",
    PROJECT_ROOT / "shijie" / "actor" / "data_api.py",
    PROJECT_ROOT / "shijie" / "connectors" / "mock" / "connector.py",
    PROJECT_ROOT / "shijie" / "taskgen" / "registry.py",
    FAMILY_PATH,
    *(DATA_DIR / f"{table}.parquet" for table in TABLE_ORDER),
)

JsonObject = dict[str, Any]


class ExportError(RuntimeError):
    """探索环境数据无法从本地真实来源可靠导出。"""


def _arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="从本地工具、任务族与 mock_v1 面板导出探索环境页数据。",
        epilog=(
            "全程只读取本地文件，不访问网络。默认导出时间取输入文件的最新修改时间，"
            "相同输入重复运行可得到稳定结果。"
        ),
    )
    parser.add_argument(
        "--now",
        type=_parse_now,
        metavar="ISO-8601",
        help=(
            "显式注入 generated_at，例如 2026-07-23T00:00:00Z；"
            "未提供时使用输入文件的最新修改时间。"
        ),
    )
    return parser.parse_args(argv)


def _parse_now(raw: str) -> str:
    normalized = raw.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("--now 必须是有效的 ISO-8601 时间") from exc
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError("--now 必须包含时区，例如末尾的 Z")
    return _format_timestamp(parsed.astimezone(UTC))


def _format_timestamp(value: datetime) -> str:
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _generated_at() -> str:
    missing = [path for path in SOURCE_PATHS if not path.is_file()]
    if missing:
        joined = "、".join(str(path.relative_to(PROJECT_ROOT)) for path in missing)
        raise ExportError(f"缺少输入文件：{joined}")
    newest = max(path.stat().st_mtime for path in SOURCE_PATHS)
    return _format_timestamp(datetime.fromtimestamp(newest, tz=UTC))


def _load_family() -> JsonObject:
    try:
        payload = yaml.safe_load(FAMILY_PATH.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ExportError(f"无法读取任务族：{FAMILY_PATH}：{exc}") from exc
    if not isinstance(payload, dict):
        raise ExportError(f"任务族 YAML 顶层必须是对象：{FAMILY_PATH}")
    return payload


def _inline_dimension(name: str, definition: str) -> JsonObject:
    integer_match = re.fullmatch(r"int\((-?\d+)\.\.(-?\d+)\)", definition)
    if integer_match is not None:
        start, end = (int(value) for value in integer_match.groups())
        if start > end:
            raise ExportError(f"参数维度 {name} 的整数区间倒置：{definition}")
        return {
            "name": name,
            "type": "integer_range",
            "values": list(range(start, end + 1)),
        }

    enum_match = re.fullmatch(r"enum\[(.*)\]", definition)
    if enum_match is not None:
        values = [value.strip() for value in enum_match.group(1).split(",")]
        if not values or any(not value for value in values):
            raise ExportError(f"参数维度 {name} 的 enum 定义无效：{definition}")
        return {"name": name, "type": "enum", "values": values}

    raise ExportError(f"无法解析参数维度 {name}：{definition}")


def _flatten_dimensions(
    definition: Mapping[str, Any],
    *,
    prefix: str = "",
) -> list[JsonObject]:
    dimension_type = definition.get("type")
    if dimension_type == "enum":
        values = definition.get("values")
        if not isinstance(values, list) or not values:
            raise ExportError(f"参数维度 {prefix} 缺少非空 values")
        return [{"name": prefix, "type": "enum", "values": copy.deepcopy(values)}]

    if dimension_type != "struct":
        raise ExportError(f"参数维度 {prefix} 的类型无效：{dimension_type!r}")
    fields = definition.get("fields")
    if not isinstance(fields, dict) or not fields:
        raise ExportError(f"结构参数 {prefix} 缺少 fields")

    dimensions: list[JsonObject] = []
    for field_name, field_definition in fields.items():
        name = f"{prefix}.{field_name}" if prefix else str(field_name)
        if isinstance(field_definition, str):
            dimensions.append(_inline_dimension(name, field_definition))
        elif isinstance(field_definition, dict):
            dimensions.extend(_flatten_dimensions(field_definition, prefix=name))
        else:
            raise ExportError(f"参数维度 {name} 的定义必须是字符串或对象")
    return dimensions


def _task_space(connector: MockConnector) -> JsonObject:
    family = _load_family()
    params = family.get("params")
    if not isinstance(params, dict) or not params:
        raise ExportError("任务族缺少 params")

    dimensions: list[JsonObject] = []
    for name, definition in params.items():
        if not isinstance(definition, dict):
            raise ExportError(f"参数 {name} 的定义必须是对象")
        dimensions.extend(_flatten_dimensions(definition, prefix=str(name)))

    generator = TaskGenerator(FAMILY_PATH, connector, seed=0)
    total_combinations = sum(1 for _ in generator.iter_params())
    dimension_product = math.prod(len(dimension["values"]) for dimension in dimensions)
    if dimension_product != total_combinations:
        raise ExportError(
            "任务维度基数乘积与 TaskGenerator.iter_params() 枚举数不一致："
            f"{dimension_product} != {total_combinations}"
        )

    family_id = family.get("family_id")
    if not isinstance(family_id, str) or not family_id:
        raise ExportError("任务族缺少 family_id")
    return {
        "family_id": family_id,
        "dimensions": dimensions,
        "total_combinations": total_combinations,
    }


def _table_schemas(connector: MockConnector) -> dict[str, list[JsonObject]]:
    # 通过 DataAPI 的公开入口取字段字典，确保描述覆盖规则与运行时一致。
    with tempfile.TemporaryDirectory(prefix="shijie-explore-") as temporary_dir:
        ledger = Ledger(
            Path(temporary_dir) / "schema-ledger.jsonl",
            {"purpose": "export_explore_data"},
        )
        data_api = DataAPI(
            connector,
            ledger,
            run_id="run_export_explore_data",
            task_id="task_export_explore_data",
            actor="exporter",
            clock=lambda: datetime(1970, 1, 1, tzinfo=UTC),
        )
        available = set(data_api.list_tables())
        missing = [table for table in TABLE_ORDER if table not in available]
        if missing:
            raise ExportError(f"DataAPI 缺少数据表：{'、'.join(missing)}")

        schemas: dict[str, list[JsonObject]] = {}
        for table in TABLE_ORDER:
            schema = data_api.table_schema(table)
            columns: list[JsonObject] = []
            for column in schema.columns:
                name = column.get("name")
                dtype = column.get("dtype")
                if not isinstance(name, str) or not isinstance(dtype, str):
                    raise ExportError(f"表 {table} 存在无效字段定义：{column!r}")
                description = column.get("description_zh")
                # MockConnector 会以字段名兜底；这不算真实含义，导出为 null。
                if not isinstance(description, str) or not description or description == name:
                    description = None
                columns.append(
                    {
                        "name": name,
                        "dtype": dtype,
                        "description": description,
                    }
                )
            schemas[table] = columns
        return schemas


def _load_table(table: str) -> pd.DataFrame:
    path = DATA_DIR / f"{table}.parquet"
    try:
        return pd.read_parquet(path)
    except (OSError, ValueError, ImportError) as exc:
        raise ExportError(f"无法读取数据表 {path}：{exc}") from exc


def _tables_and_panel(
    schemas: Mapping[str, list[JsonObject]],
) -> tuple[list[JsonObject], JsonObject]:
    tables: list[JsonObject] = []
    panel_frame: pd.DataFrame | None = None
    for table in TABLE_ORDER:
        frame = _load_table(table)
        columns = schemas[table]
        schema_names = [column["name"] for column in columns]
        if schema_names != list(frame.columns):
            raise ExportError(f"表 {table} 的 DataAPI 字段顺序与 parquet 不一致")
        tables.append(
            {
                "name": table,
                "rows": len(frame),
                "fields": columns,
            }
        )
        if table == "firm_year_panel":
            panel_frame = frame

    if panel_frame is None:
        raise ExportError("缺少 firm_year_panel")
    required = {"firm_id", "city_id", "year"}
    if not required <= set(panel_frame.columns):
        raise ExportError(f"firm_year_panel 缺少统计字段：{sorted(required - set(panel_frame.columns))}")
    if panel_frame.empty:
        year_range: list[int] | None = None
    else:
        year_range = [int(panel_frame["year"].min()), int(panel_frame["year"].max())]
    panel = {
        "rows": len(panel_frame),
        "columns": len(panel_frame.columns),
        "firms": int(panel_frame["firm_id"].nunique(dropna=True)),
        "cities": int(panel_frame["city_id"].nunique(dropna=True)),
        "year_range": year_range,
    }
    return tables, panel


def _tools() -> list[JsonObject]:
    tools: list[JsonObject] = []
    for index, schema in enumerate(TOOL_SCHEMAS):
        function = schema.get("function")
        if not isinstance(function, dict):
            raise ExportError(f"TOOL_SCHEMAS[{index}] 缺少 function")
        name = function.get("name")
        description = function.get("description")
        parameters = function.get("parameters")
        if not isinstance(name, str) or not isinstance(description, str):
            raise ExportError(f"TOOL_SCHEMAS[{index}] 的名称或描述无效")
        if not isinstance(parameters, dict):
            raise ExportError(f"工具 {name} 的 parameters 必须是对象")
        tools.append(
            {
                "name": name,
                "description": description,
                "parameters": copy.deepcopy(parameters),
            }
        )
    return tools


def _write_json(path: Path, payload: JsonObject) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f"{path.stem}-",
            suffix=".json",
            delete=False,
        ) as temporary:
            json.dump(
                payload,
                temporary,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            temporary.write("\n")
            temporary_path = Path(temporary.name)
        os.replace(temporary_path, path)
    except (OSError, TypeError, ValueError) as exc:
        raise ExportError(f"无法写出 {path}：{exc}") from exc
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def export(now: str | None = None) -> JsonObject:
    connector = MockConnector(DATA_DIR)
    schemas = _table_schemas(connector)
    tables, panel = _tables_and_panel(schemas)
    payload = {
        "generated_by": "scripts/export_explore_data.py",
        "generated_at": now or _generated_at(),
        "tables": tables,
        "tools": _tools(),
        "task_space": _task_space(connector),
        "panel": panel,
    }
    _write_json(OUTPUT_PATH, payload)
    return payload


def main(argv: Sequence[str] | None = None) -> int:
    args = _arguments(argv)
    try:
        payload = export(now=args.now)
    except Exception as exc:  # 保证任何导出失败都打印原因并以非零状态退出。
        print(f"导出失败：{exc}", file=sys.stderr)
        return 1

    print(f"已写出：{OUTPUT_PATH.relative_to(PROJECT_ROOT)}")
    print(
        f"表 {len(payload['tables'])} 张，工具 {len(payload['tools'])} 个，"
        f"任务组合 {payload['task_space']['total_combinations']} 个"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

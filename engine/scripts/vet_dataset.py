#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import urlparse

import pandas as pd


SUPPORTED_TABLE_FORMATS = {"csv", "parquet", "jsonl", "json", "feather"}
SHA256_PATTERN = re.compile(r"(?:sha256:)?([0-9a-f]{64})\Z")


@dataclass(frozen=True)
class CheckResult:
    criterion: str
    observed: str
    passed: bool


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_iso_datetime(value: Any) -> bool:
    if not _is_nonempty_string(value):
        return False
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return False
    return parsed.tzinfo is not None


def _is_public_url(value: Any) -> bool:
    if not _is_nonempty_string(value):
        return False
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _relative_path(value: Any, prefix: str) -> Path | None:
    if not _is_nonempty_string(value):
        return None
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        return None
    if path.parts[0] != prefix:
        return None
    return path


def _sha256_hex(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    match = SHA256_PATTERN.fullmatch(value)
    return match.group(1) if match else None


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_schema(schema: Any, table_index: int) -> list[str]:
    errors: list[str] = []
    if not isinstance(schema, list) or not schema:
        return [f"derived_tables[{table_index}].schema 必须是非空数组"]

    names: list[str] = []
    for column_index, column in enumerate(schema):
        location = f"derived_tables[{table_index}].schema[{column_index}]"
        if not isinstance(column, dict):
            errors.append(f"{location} 必须是对象")
            continue
        if not _is_nonempty_string(column.get("name")):
            errors.append(f"{location}.name 必须是非空字符串")
        else:
            names.append(column["name"])
        if not _is_nonempty_string(column.get("type")):
            errors.append(f"{location}.type 必须是非空字符串")
        if column.get("unit") is not None and not _is_nonempty_string(column.get("unit")):
            errors.append(f"{location}.unit 必须是字符串或 null")
        if not isinstance(column.get("missing_codes"), list):
            errors.append(f"{location}.missing_codes 必须是数组")
        if not _is_nonempty_string(column.get("description_zh")):
            errors.append(f"{location}.description_zh 必须是非空字符串")

    if len(names) != len(set(names)):
        errors.append(f"derived_tables[{table_index}].schema 列名不得重复")
    return errors


def _validate_manifest_shape(manifest: Any, root: Path) -> list[str]:
    if not isinstance(manifest, dict):
        return ["MANIFEST 顶层必须是对象"]

    errors: list[str] = []
    if manifest.get("manifest_version") != 1:
        errors.append("manifest_version 必须是整数 1")
    if not _is_nonempty_string(manifest.get("acquisition_id")):
        errors.append("acquisition_id 必须是非空字符串")
    elif manifest["acquisition_id"] != root.name:
        errors.append("acquisition_id 必须与目录名一致")
    if not _is_nonempty_string(manifest.get("dataset_name")):
        errors.append("dataset_name 必须是非空字符串")
    if manifest.get("status") != "unvetted":
        errors.append("status 必须是 unvetted")

    source = manifest.get("source")
    if not isinstance(source, dict):
        errors.append("source 必须是对象")
    else:
        if not _is_nonempty_string(source.get("publisher")):
            errors.append("source.publisher 必须是非空字符串")
        urls = source.get("urls")
        if not isinstance(urls, list) or not urls or not all(_is_public_url(url) for url in urls):
            errors.append("source.urls 必须是非空的公开 HTTP/HTTPS URL 数组")
        if not _is_iso_datetime(source.get("retrieved_at")):
            errors.append("source.retrieved_at 必须是带时区的 ISO 8601 时间")
        if not _is_nonempty_string(source.get("method")):
            errors.append("source.method 必须是非空字符串")

    raw_files = manifest.get("raw_files")
    if not isinstance(raw_files, list) or not raw_files:
        errors.append("raw_files 必须是非空数组")
    else:
        raw_paths: list[str] = []
        for index, item in enumerate(raw_files):
            location = f"raw_files[{index}]"
            if not isinstance(item, dict):
                errors.append(f"{location} 必须是对象")
                continue
            if _relative_path(item.get("path"), "raw") is None:
                errors.append(f"{location}.path 必须是 raw/ 下的安全相对路径")
            else:
                raw_paths.append(item["path"])
            if _sha256_hex(item.get("sha256")) is None:
                errors.append(f"{location}.sha256 格式不正确")
            size = item.get("bytes")
            if not _is_int(size) or size < 0:
                errors.append(f"{location}.bytes 必须是非负整数")
        if len(raw_paths) != len(set(raw_paths)):
            errors.append("raw_files.path 不得重复")

    derived_tables = manifest.get("derived_tables")
    if not isinstance(derived_tables, list) or not derived_tables:
        errors.append("derived_tables 必须是非空数组")
    else:
        table_paths: list[str] = []
        for index, table in enumerate(derived_tables):
            location = f"derived_tables[{index}]"
            if not isinstance(table, dict):
                errors.append(f"{location} 必须是对象")
                continue
            if _relative_path(table.get("path"), "derived") is None:
                errors.append(f"{location}.path 必须是 derived/ 下的安全相对路径")
            else:
                table_paths.append(table["path"])
            if table.get("format") not in SUPPORTED_TABLE_FORMATS:
                errors.append(f"{location}.format 不受支持")
            row_count = table.get("row_count")
            if not _is_int(row_count) or row_count < 0:
                errors.append(f"{location}.row_count 必须是非负整数")
            claimed = table.get("source_claimed_row_count")
            if claimed is not None and (not _is_int(claimed) or claimed < 0):
                errors.append(f"{location}.source_claimed_row_count 必须是非负整数或 null")
            key = table.get("primary_key")
            if (
                not isinstance(key, list)
                or not key
                or not all(_is_nonempty_string(column) for column in key)
                or len(key) != len(set(key))
            ):
                errors.append(f"{location}.primary_key 必须是无重复的非空字符串数组")
            errors.extend(_validate_schema(table.get("schema"), index))
        if len(table_paths) != len(set(table_paths)):
            errors.append("derived_tables.path 不得重复")

    personal_data = manifest.get("personal_data")
    if not isinstance(personal_data, dict):
        errors.append("personal_data 必须是对象")
    else:
        contains = personal_data.get("source_contains_personal_data")
        excluded = personal_data.get("excluded_columns")
        if not isinstance(contains, bool):
            errors.append("personal_data.source_contains_personal_data 必须是布尔值")
        if not isinstance(excluded, list) or not all(_is_nonempty_string(column) for column in excluded):
            errors.append("personal_data.excluded_columns 必须是字符串数组")
        elif contains is True and not excluded:
            errors.append("来源含个人信息时 excluded_columns 不得为空")
        if not _is_nonempty_string(personal_data.get("handling_note")):
            errors.append("personal_data.handling_note 必须是非空字符串")

    return errors


def _load_manifest(root: Path) -> tuple[dict[str, Any] | None, list[str]]:
    manifest_path = root / "MANIFEST.json"
    if not root.is_dir():
        return None, [f"目录不存在: {root}"]
    if not manifest_path.is_file():
        return None, ["缺少 MANIFEST.json"]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return None, [f"MANIFEST.json 无法读取: {exc}"]
    errors = _validate_manifest_shape(manifest, root)
    if not isinstance(manifest, dict):
        return None, errors
    return manifest, errors


def _check_raw_files(root: Path, manifest: dict[str, Any] | None) -> CheckResult:
    if manifest is None or not isinstance(manifest.get("raw_files"), list):
        return CheckResult("原始文件 sha256", "MANIFEST 中没有可用的 raw_files", False)

    declared: dict[str, dict[str, Any]] = {
        item.get("path"): item
        for item in manifest["raw_files"]
        if isinstance(item, dict) and isinstance(item.get("path"), str)
    }
    raw_root = root / "raw"
    if not raw_root.is_dir():
        return CheckResult("原始文件 sha256", "缺少 raw/ 目录", False)

    actual_paths = {
        path.relative_to(root).as_posix()
        for path in raw_root.rglob("*")
        if path.is_file() and not path.is_symlink()
    }
    symlinks = [path.relative_to(root).as_posix() for path in raw_root.rglob("*") if path.is_symlink()]
    problems: list[str] = []
    if symlinks:
        problems.append(f"不允许符号链接: {symlinks}")
    undeclared = sorted(actual_paths - set(declared))
    missing = sorted(set(declared) - actual_paths)
    if undeclared:
        problems.append(f"未登记文件: {undeclared}")
    if missing:
        problems.append(f"登记但不存在: {missing}")

    checked = 0
    for relative in sorted(actual_paths & set(declared)):
        expected = _sha256_hex(declared[relative].get("sha256"))
        expected_bytes = declared[relative].get("bytes")
        path = root / relative
        try:
            actual = _file_sha256(path)
            actual_bytes = path.stat().st_size
        except OSError as exc:
            problems.append(f"{relative} 无法读取: {type(exc).__name__}: {exc}")
            continue
        checked += 1
        if expected != actual:
            problems.append(f"{relative} sha256 不一致: manifest={expected} actual={actual}")
        if expected_bytes != actual_bytes:
            problems.append(
                f"{relative} 字节数不一致: manifest={expected_bytes} actual={actual_bytes}"
            )

    observed = f"登记 {len(declared)} 个，实有 {len(actual_paths)} 个，核对 {checked} 个"
    if problems:
        observed += "；" + "；".join(problems)
    return CheckResult("原始文件 sha256", observed, not problems and checked > 0)


def _read_table(path: Path, table_format: str) -> pd.DataFrame:
    if table_format == "csv":
        return pd.read_csv(path)
    if table_format == "parquet":
        return pd.read_parquet(path)
    if table_format == "jsonl":
        return pd.read_json(path, lines=True)
    if table_format == "json":
        return pd.read_json(path)
    if table_format == "feather":
        return pd.read_feather(path)
    raise ValueError(f"不支持的表格式: {table_format}")


def _check_derived_tables(root: Path, manifest: dict[str, Any] | None) -> CheckResult:
    if manifest is None or not isinstance(manifest.get("derived_tables"), list):
        return CheckResult("派生表与主键", "MANIFEST 中没有可用的 derived_tables", False)

    derived_root = root / "derived"
    if not derived_root.is_dir():
        return CheckResult("派生表与主键", "缺少 derived/ 目录", False)

    tables = [item for item in manifest["derived_tables"] if isinstance(item, dict)]
    declared = {item.get("path") for item in tables if isinstance(item.get("path"), str)}
    actual_paths = {
        path.relative_to(root).as_posix()
        for path in derived_root.rglob("*")
        if path.is_file() and not path.is_symlink()
    }
    symlinks = [
        path.relative_to(root).as_posix() for path in derived_root.rglob("*") if path.is_symlink()
    ]
    problems: list[str] = []
    if symlinks:
        problems.append(f"不允许符号链接: {symlinks}")
    undeclared = sorted(actual_paths - declared)
    missing = sorted(declared - actual_paths)
    if undeclared:
        problems.append(f"未登记表: {undeclared}")
    if missing:
        problems.append(f"登记但不存在: {missing}")

    checked = 0
    summaries: list[str] = []
    for index, table in enumerate(tables):
        relative = table.get("path")
        table_format = table.get("format")
        if not isinstance(relative, str) or relative not in actual_paths:
            continue
        try:
            frame = _read_table(root / relative, table_format)
        except Exception as exc:  # noqa: BLE001 - CLI 必须把解析失败转为逐项结论
            problems.append(f"{relative} 无法读取: {type(exc).__name__}: {exc}")
            continue

        checked += 1
        row_count = len(frame)
        expected_rows = table.get("row_count")
        keys = table.get("primary_key")
        schema = table.get("schema")
        summaries.append(f"{relative}={row_count} 行")
        if row_count != expected_rows:
            problems.append(f"{relative} 行数不一致: manifest={expected_rows} actual={row_count}")
        if not isinstance(keys, list) or not keys:
            problems.append(f"{relative} 主键未声明")
            continue
        absent_keys = [column for column in keys if column not in frame.columns]
        if absent_keys:
            problems.append(f"{relative} 缺少主键列: {absent_keys}")
        else:
            null_keys = int(frame[keys].isna().any(axis=1).sum())
            duplicate_keys = int(frame.duplicated(keys, keep=False).sum())
            if null_keys:
                problems.append(f"{relative} 主键空值行数={null_keys}")
            if duplicate_keys:
                problems.append(f"{relative} 主键重复行数={duplicate_keys}")
        schema_columns = [
            column.get("name") for column in schema if isinstance(column, dict)
        ] if isinstance(schema, list) else []
        if set(frame.columns) != set(schema_columns):
            problems.append(
                f"{relative} 实际列与 schema 集合不一致: manifest={schema_columns} actual={list(frame.columns)}"
            )

    observed = f"登记 {len(tables)} 张，实有 {len(actual_paths)} 张，读取 {checked} 张"
    if summaries:
        observed += "；" + "，".join(summaries)
    if problems:
        observed += "；" + "；".join(problems)
    return CheckResult("派生表与主键", observed, not problems and checked > 0)


def _check_known_defects(manifest: dict[str, Any] | None) -> CheckResult:
    if manifest is None:
        return CheckResult("known_defects 明确声明", "MANIFEST 不可用", False)
    defects = manifest.get("known_defects")
    if not isinstance(defects, list) or not defects:
        return CheckResult("known_defects 明确声明", "known_defects 缺失或为空", False)

    problems: list[str] = []
    required_strings = ("code", "description", "scope", "impact")
    for index, defect in enumerate(defects):
        location = f"known_defects[{index}]"
        if not isinstance(defect, dict):
            problems.append(f"{location} 必须是对象")
            continue
        for field in required_strings:
            if not _is_nonempty_string(defect.get(field)):
                problems.append(f"{location}.{field} 必须是非空字符串")
        checks = defect.get("checks_performed")
        if not isinstance(checks, list) or not checks or not all(_is_nonempty_string(item) for item in checks):
            problems.append(f"{location}.checks_performed 必须是非空字符串数组")

    observed = f"记录 {len(defects)} 项"
    if problems:
        observed += "；" + "；".join(problems)
    return CheckResult("known_defects 明确声明", observed, not problems)


def vet_dataset(root: Path) -> list[CheckResult]:
    manifest, manifest_errors = _load_manifest(root)
    manifest_result = CheckResult(
        "MANIFEST 必填字段与类型",
        "字段与类型符合契约" if not manifest_errors else "；".join(manifest_errors),
        not manifest_errors,
    )
    return [
        manifest_result,
        _check_raw_files(root, manifest),
        _check_derived_tables(root, manifest),
        _check_known_defects(manifest),
    ]


def _print_results(results: Sequence[CheckResult]) -> None:
    for result in results:
        conclusion = "通过" if result.passed else "不通过"
        print(f"判据：{result.criterion}")
        print(f"实测：{result.observed}")
        print(f"结论：{conclusion}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="检查未审核数据是否通过机器可判的晋级前置条件")
    parser.add_argument("unvetted_dir", type=Path, help="含 MANIFEST.json、raw/、derived/ 的目录")
    arguments = parser.parse_args(argv)

    results = vet_dataset(arguments.unvetted_dir.expanduser().resolve())
    _print_results(results)
    return 0 if all(result.passed for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""静态验收 SKILL.md：方法说明不得携带连接器列名，能力引用必须真实。"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import get_args

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from shijie.actor.tools import TOOL_SCHEMAS  # noqa: E402
from shijie.connectors.profile import (  # noqa: E402
    ColumnRole,
    Measurement,
    Variation,
    registered_profile_column_names,
)
from shijie.core.schemas import Spec  # noqa: E402


ROOT = Path(
    os.environ.get("SHIJIE_SKILLS_DIR")
    or Path(__file__).resolve().parents[1] / "skills"
)
FAMILIES = {"design", "endogeneity", "process", "data"}
SECTIONS = ["## 适用条件", "## 否决条件", "## 规格模板", "## 必做诊断清单"]
TOOLS = {item["function"]["name"] for item in TOOL_SCHEMAS}
ESTIMATORS = set(get_args(Spec.model_fields["estimator"].annotation))
DIAGNOSTICS = set(
    next(
        item
        for item in TOOL_SCHEMAS
        if item["function"]["name"] == "propose_claim"
    )["function"]["parameters"]["properties"]["planned_diagnostics"]["items"][
        "enum"
    ]
)
ROLES = {item.value for item in ColumnRole}
MEASUREMENTS = {item.value for item in Measurement}
VARIATIONS = {item.value for item in Variation}
PROFILE_COLUMNS = registered_profile_column_names()
DATASET_FACTS = {"56,399", "35,433", "34,692", "34,486", "2010", "2022", "33,000"}
FORBIDDEN = [
    "".join(("tr", "ack")),
    "".join(("tr", "uth")),
    "".join(("d", "gp")),
    "".join(("ora", "cle")),
]

IDENTIFIER_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]*)(?![A-Za-z0-9_])")
BACKTICK_RE = re.compile(r"`([A-Za-z_][A-Za-z0-9_\.]*)`")
ROLE_RE = re.compile(r"\b(role|measurement|variation)\s*=\s*([a-z_]+)")
ESTIMATOR_RE = re.compile(r"^\s*estimator\s*:\s*([^\s#]+)", re.MULTILINE)
PLANNED_BLOCK_RE = re.compile(
    r"planned_diagnostics\s*:\s*(?:\[([^\]]*)\]|\n((?:\s+-\s+[a-z_]+\s*\n?)+))",
    re.MULTILINE,
)
SKILL_CALL_RE = re.compile(r"skill\(['\"]([a-z0-9-]+)['\"]\)")

KNOWN_IDENTIFIERS = (
    TOOLS
    | ESTIMATORS
    | DIAGNOSTICS
    | ROLES
    | MEASUREMENTS
    | VARIATIONS
    | {
        "SKILL",
        "planned_diagnostics",
        "estimator",
        "controls",
        "fe",
        "cluster",
        "sample_filter",
        "window",
        "pre_years",
        "post_years",
        "transform",
        "winsorize",
        "seed",
        "role",
        "measurement",
        "variation",
        "outcome",
        "treatment",
        "control_candidate",
        "excluded",
        "entity",
        "time",
        "geo",
        "sector",
        "binary",
        "count",
        "ratio",
        "intensity",
        "text_length",
        "categorical",
        "continuous",
        "discrete",
        "staggered_event",
        "none",
        "caveats",
        "spec_id",
        "beta",
        "se",
        "ci",
        "p",
        "n",
        "method",
        "passed",
        "p_value",
        "p_adjusted",
        "planned_design",
        "data_insufficient",
        "null",
        "conditional",
        "cannot_identify",
        "sig_pos",
        "sig_neg",
        "NA",
        "L1",
        "L2",
        "L3",
        "MANIFEST",
        "REGISTRY",
        "VETTING",
        "sha256",
        "json",
        "yaml",
        "csv",
        "parquet",
        "raw",
        "derived",
        "unvetted",
        "vetted",
        "known_defects",
        "checks_performed",
        "row_count",
        "primary_key",
        "match_rate",
        "minimum_match_rate",
        "run_id",
        "doc_type",
        "entity_ids",
        "year_range",
        "variables",
        "filters",
        "unit",
        "inputs",
        "panel",
        "feols",
        "pyfixest",
        "CRV1",
        "BH",
        "Sobel",
        "Bootstrap",
        "DiD",
        "TWFE",
    }
)


def parse_frontmatter(text: str) -> tuple[dict[str, object] | None, str]:
    if not text.startswith("---\n"):
        return None, text
    end = text.find("\n---\n", 4)
    if end < 0:
        return None, text
    header = yaml.safe_load(text[4:end])
    return (header if isinstance(header, dict) else None), text[end + 5 :]


def check(path: Path) -> list[str]:
    problems: list[str] = []
    text = path.read_text(encoding="utf-8")
    meta, body = parse_frontmatter(text)
    rel = path.relative_to(ROOT)

    if meta is None:
        return [f"{rel}: frontmatter 缺失或未闭合"]
    if set(meta) != {"name", "description", "metadata"}:
        problems.append(f"{rel}: frontmatter 顶层键必须恰为 name/description/metadata")
    name = meta.get("name")
    if name != path.parent.name or not re.fullmatch(r"[a-z0-9-]+", str(name)):
        problems.append(f"{rel}: name 与目录名不一致或含非法字符")
    description = str(meta.get("description", "")).strip()
    if not description or len(description) > 60:
        problems.append(f"{rel}: description 必须为 1–60 字")
    metadata = meta.get("metadata")
    if not isinstance(metadata, dict) or set(metadata) != {"family", "order"}:
        problems.append(f"{rel}: metadata 只能含 family/order")
    else:
        if metadata.get("family") not in FAMILIES:
            problems.append(f"{rel}: metadata.family 非法")
        order = metadata.get("order")
        if isinstance(order, bool) or not isinstance(order, int):
            problems.append(f"{rel}: metadata.order 必须是整数")

    positions = []
    for section in SECTIONS:
        count = body.count(section)
        if count != 1:
            problems.append(f"{rel}: 小节 {section} 必须恰好出现一次，实际 {count}")
        else:
            positions.append(body.index(section))
    if positions and positions != sorted(positions):
        problems.append(f"{rel}: 四个必需小节顺序错误")
    lines = body.strip().splitlines()
    if not 80 <= len(lines) <= 150:
        problems.append(f"{rel}: 正文 {len(lines)} 行，必须在 80–150 行")

    lower = text.casefold()
    for word in FORBIDDEN:
        if word in lower:
            problems.append(f"{rel}: 出现禁词 {word}")
    for fact in DATASET_FACTS:
        if fact in text:
            problems.append(f"{rel}: 出现应由 profile 提供的数据集事实 {fact}")

    for line_number, line in enumerate(text.splitlines(), start=1):
        found = sorted(set(IDENTIFIER_RE.findall(line)) & PROFILE_COLUMNS)
        for column in found:
            problems.append(f"{rel}:{line_number}: 出现连接器具体列名 {column}")

    for kind, value in ROLE_RE.findall(body):
        allowed = {
            "role": ROLES,
            "measurement": MEASUREMENTS,
            "variation": VARIATIONS,
        }[kind]
        if value not in allowed:
            problems.append(f"{rel}: {kind}={value} 不在封闭枚举中")

    for estimator in ESTIMATOR_RE.findall(body):
        if estimator not in ESTIMATORS:
            problems.append(f"{rel}: estimator={estimator} 不受支持")

    for match in PLANNED_BLOCK_RE.finditer(body):
        raw = match.group(1) or match.group(2) or ""
        values = re.findall(r"[a-z_]+", raw)
        unknown = sorted(set(values) - DIAGNOSTICS)
        if unknown:
            problems.append(f"{rel}: planned_diagnostics 含未知值 {unknown}")

    catalog_names = {
        candidate.parent.name
        for candidate in ROOT.glob("*/SKILL.md")
        if not candidate.parent.name.startswith("_")
    }
    for called in SKILL_CALL_RE.findall(body):
        if called not in catalog_names:
            problems.append(f"{rel}: 引用了不存在的 skill {called}")

    unknown_identifiers = set()
    for token in BACKTICK_RE.findall(body):
        for part in token.split("."):
            if "_" in part and part not in KNOWN_IDENTIFIERS:
                unknown_identifiers.add(part)
    if unknown_identifiers:
        problems.append(
            f"{rel}: 反引号里出现未知工具/诊断/契约标识 {sorted(unknown_identifiers)}"
        )
    return problems


def main() -> int:
    targets = [
        path
        for path in sorted(ROOT.glob("*/SKILL.md"))
        if not path.parent.name.startswith("_")
    ]
    if not targets:
        print("engine/skills/ 下没有可检查的 SKILL.md")
        return 1
    all_problems: list[str] = []
    for path in targets:
        all_problems.extend(check(path))
    print(f"检查 {len(targets)} 份 SKILL.md（已排除 _calibration）")
    for problem in all_problems:
        print("  [FAIL]", problem)
    if not all_problems:
        print("  全部通过")
    return 1 if all_problems else 0


if __name__ == "__main__":
    sys.exit(main())

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


MAX_SKILL_BODY_CHARS = 40_000
_FAMILIES = {"design", "endogeneity", "process", "data"}
_FRONTMATTER = re.compile(
    r"\A---[ \t]*\n(?P<header>.*?)\n---[ \t]*(?:\n|\Z)",
    re.DOTALL,
)


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    family: str
    order: int
    path: Path
    body: str
    body_sha256: str


def default_skills_root() -> Path:
    """返回运行时 skill 目录，允许用环境变量覆盖。"""

    override = os.environ.get("SHIJIE_SKILLS_DIR")
    if override:
        return Path(override).expanduser()
    return Path(__file__).resolve().parents[2] / "engine" / "skills"


def load_catalog(root: Path) -> tuple[list[Skill], list[str]]:
    """加载合法 skill；坏文件只产生警告，不阻断其余目录。"""

    root = Path(root)
    if not root.is_dir():
        return [], []

    skills: list[Skill] = []
    warnings: list[str] = []
    paths = sorted(root.glob("*/SKILL.md"), key=lambda path: path.parent.name)
    for path in paths:
        if path.parent.name.startswith("_"):
            continue
        try:
            skills.append(_load_skill(path))
        except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
            reason = " ".join(str(exc).split())
            warnings.append(f"{path}: {reason}")

    skills.sort(key=lambda skill: (skill.order, skill.name))
    return skills, warnings


def render_catalog(skills: list[Skill]) -> str:
    """渲染只含目录元数据的系统提示词片段。"""

    if not skills:
        return "当前没有可用的方法说明书。"

    lines = ["<available_skills>"]
    for skill in skills:
        description = " ".join(skill.description.split())
        lines.append(
            f"- {skill.name} （{skill.family}）：{description}"
        )
    lines.append("</available_skills>")
    return "\n".join(lines)


def _load_skill(path: Path) -> Skill:
    text = path.read_text(encoding="utf-8")
    match = _FRONTMATTER.match(text)
    if match is None:
        raise ValueError("缺少合法的 YAML frontmatter")

    header = yaml.safe_load(match.group("header"))
    if not isinstance(header, dict):
        raise ValueError("frontmatter 顶层必须是对象")

    name = _required_string(header, "name")
    if name != path.parent.name:
        raise ValueError(
            f"name 与目录名不一致: name={name!r} directory={path.parent.name!r}"
        )
    description = _required_string(header, "description")

    metadata = header.get("metadata")
    if not isinstance(metadata, dict):
        raise ValueError("metadata 必须是对象")
    family = _required_string(metadata, "family")
    if family not in _FAMILIES:
        raise ValueError(f"metadata.family 不合法: {family!r}")
    order = metadata.get("order")
    if isinstance(order, bool) or not isinstance(order, int):
        raise ValueError("metadata.order 必须是整数")

    body = text[match.end() :].lstrip("\n")
    if not body.strip():
        raise ValueError("正文不能为空")
    body_sha256 = f"sha256:{hashlib.sha256(body.encode('utf-8')).hexdigest()}"
    return Skill(
        name=name,
        description=description,
        family=family,
        order=order,
        path=path,
        body=body,
        body_sha256=body_sha256,
    )


def _required_string(mapping: dict[str, Any], key: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} 必须是非空字符串")
    return value.strip()


__all__ = [
    "MAX_SKILL_BODY_CHARS",
    "Skill",
    "default_skills_root",
    "load_catalog",
    "render_catalog",
]

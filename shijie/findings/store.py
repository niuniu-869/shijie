from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError


Direction = Literal["positive", "negative", "null", "mixed"]
SYNTHETIC_DISCLOSURE_LABEL = "合成参照条目"
SYNTHETIC_SOURCE_PREFIX = "SYNTHETIC-"


class KnownFinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    finding_id: str
    x_concept: str
    y_concept: str
    direction: Direction
    condition: str
    condition_dims: list[str]
    population: str
    period: tuple[int, int]
    source: str
    strength: str
    notes: str


class KnownFindingsStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = (
            Path(path)
            if path is not None
            else Path(__file__).resolve().parent / "data" / "known_findings.yaml"
        )
        self._findings = self._load(self.path)

    @property
    def findings(self) -> tuple[KnownFinding, ...]:
        return self._findings

    @staticmethod
    def is_synthetic(finding: KnownFinding) -> bool:
        return finding.strength == "fixture"

    def disclosure_label(
        self,
        finding: KnownFinding | None = None,
    ) -> str | None:
        if finding is None or self.is_synthetic(finding):
            return SYNTHETIC_DISCLOSURE_LABEL
        return None

    @staticmethod
    def _load(path: Path) -> tuple[KnownFinding, ...]:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise ValueError("known findings YAML 顶层必须是列表")

        try:
            findings = tuple(KnownFinding.model_validate(item) for item in raw)
        except ValidationError as exc:
            raise ValueError(f"known findings 条目校验失败: {exc}") from exc

        for finding in findings:
            if (
                finding.strength == "fixture"
                and not finding.source.startswith(SYNTHETIC_SOURCE_PREFIX)
            ):
                raise ValueError(
                    f"fixture 条目 {finding.finding_id} 的 source 必须以 "
                    f"{SYNTHETIC_SOURCE_PREFIX} 开头"
                )
        return findings

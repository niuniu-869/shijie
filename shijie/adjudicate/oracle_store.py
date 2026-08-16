from __future__ import annotations

from pathlib import Path

import yaml

from shijie.core.schemas import TaskPrivate


class OracleStore:
    """在 RunRecord 目录外保存仅裁决器可见的任务私有信息。"""

    def __init__(self, root: str | Path = "oracle_store") -> None:
        self.root = Path(root)

    def save_private(
        self,
        run_id: str,
        task_id: str,
        private: TaskPrivate,
    ) -> Path:
        if private.task_id != task_id:
            raise ValueError("task_id 与 TaskPrivate.task_id 不一致")
        path = self._private_path(run_id, task_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = private.model_dump(mode="json")
        path.write_text(
            yaml.safe_dump(payload, allow_unicode=True, sort_keys=True),
            encoding="utf-8",
        )
        return path

    def load_private(self, run_id: str, task_id: str) -> TaskPrivate:
        path = self._private_path(run_id, task_id)
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        return TaskPrivate.model_validate(payload)

    def _private_path(self, run_id: str, task_id: str) -> Path:
        self._validate_component("run_id", run_id)
        self._validate_component("task_id", task_id)
        return self.root / run_id / "task_private" / f"{task_id}.yaml"

    @staticmethod
    def _validate_component(name: str, value: str) -> None:
        if not value or value in {".", ".."} or Path(value).name != value:
            raise ValueError(f"{name} 必须是单个非空路径段")


__all__ = ["OracleStore"]

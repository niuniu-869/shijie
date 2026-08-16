from __future__ import annotations

import asyncio
import base64
import copy
import json
import random as random_module
import threading
import time
import uuid
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any

import yaml
from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, StreamingResponse
from matplotlib.figure import Figure
from pydantic import BaseModel, ConfigDict, model_validator

from shijie.connectors.mock.connector import MockConnector
from shijie.core.ledger import Ledger
from shijie.core.schemas import EventType, LedgerEntry, TaskPublic
from shijie.taskgen.registry import TaskGenerator


PROJECT_ROOT = Path(__file__).resolve().parents[2]
FAMILY_PATH = PROJECT_ROOT / "tasks" / "families" / "policy_concept_adoption.yaml"
DATA_DIR = PROJECT_ROOT / "data" / "mock_v1"
FIXTURE_DIR = PROJECT_ROOT / "tests" / "fixtures" / "frontend"
STATIC_DIR = Path(__file__).resolve().parent / "static"
RUNS_DIR = PROJECT_ROOT / "runs"

POLL_INTERVAL_SECONDS = 0.02
SCRIPT_EVENT_INTERVAL_SECONDS = 0.02
REPLAY_BASE_INTERVAL_SECONDS = 0.64
MIN_REPLAY_INTERVAL_SECONDS = 0.01
RESULT_WAIT_SECONDS = 5.0

_RUN_ERRORS: dict[str, str] = {}
_RUN_ERRORS_LOCK = threading.Lock()


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    params: dict[str, Any] | None = None
    random: bool = False

    @model_validator(mode="after")
    def select_one_input(self) -> RunRequest:
        if (self.params is None and not self.random) or (
            self.params is not None and self.random
        ):
            raise ValueError("provide params or set random=true")
        return self


class _DiscardPrivateStore:
    def save_private(self, run_id: str, task_id: str, private: Any) -> None:
        return None


app = FastAPI(title="SHIJIE Demo", version="0.1.0")


def _load_mapping(path: Path) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"expected an object in {path}")
    return payload


def _valid_run_id(run_id: str) -> bool:
    return bool(run_id) and Path(run_id).name == run_id and run_id not in {".", ".."}


def _resolve_ledger(run_id: str) -> tuple[Path, bool]:
    if not _valid_run_id(run_id):
        raise HTTPException(status_code=404, detail="run not found")

    run_dir = RUNS_DIR / run_id
    run_ledger = run_dir / "ledger.jsonl"
    if run_ledger.is_file() or (run_dir / "run.yaml").is_file():
        return run_ledger, False

    fixture_ledger = FIXTURE_DIR / f"{run_id}.jsonl"
    if fixture_ledger.is_file():
        return fixture_ledger, True
    raise HTTPException(status_code=404, detail="run not found")


def _ledger_for(path: Path) -> Ledger:
    run_meta_path = path.parent / "run.yaml"
    run_meta = _load_mapping(run_meta_path) if run_meta_path.is_file() else {}
    return Ledger(path, run_meta)


def _entries(path: Path, from_seq: int = 0) -> list[LedgerEntry]:
    return list(_ledger_for(path).tail(from_seq))


def _defaulted_params(params: dict[str, Any]) -> dict[str, Any]:
    normalized = copy.deepcopy(params)
    normalized.setdefault("outcome_layer", "discourse_vs_adoption")
    return normalized


def _new_run_id(seed: int) -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    return f"run_demo_{timestamp}_s{seed}_{uuid.uuid4().hex[:8]}"


def _generate_task(payload: RunRequest, *, run_id: str, seed: int) -> TaskPublic:
    generator = TaskGenerator(FAMILY_PATH, MockConnector(DATA_DIR), seed=seed)
    generator.run_id = run_id
    generator.oracle_store = _DiscardPrivateStore()

    if payload.random:
        params = random_module.SystemRandom().choice(tuple(generator.iter_params()))
    else:
        assert payload.params is not None
        params = _defaulted_params(payload.params)
    return generator.from_params(params, track="real").public


def _replace_ids(
    value: Any,
    *,
    old_run_id: str,
    old_task_id: str,
    run_id: str,
    task_id: str,
) -> Any:
    if isinstance(value, dict):
        return {
            key: _replace_ids(
                item,
                old_run_id=old_run_id,
                old_task_id=old_task_id,
                run_id=run_id,
                task_id=task_id,
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            _replace_ids(
                item,
                old_run_id=old_run_id,
                old_task_id=old_task_id,
                run_id=run_id,
                task_id=task_id,
            )
            for item in value
        ]
    if value == old_run_id:
        return run_id
    if value == old_task_id:
        return task_id
    return value


def _run_scripted(run_dir: Path, run_meta: dict[str, Any], task: TaskPublic) -> None:
    run_id = str(run_meta["run_id"])
    try:
        source = _entries(FIXTURE_DIR / "run_demo.jsonl")
        old_run_id = source[0].run_id
        old_task_id = source[0].task_id
        ledger = Ledger(run_dir / "ledger.jsonl", run_meta)

        for index, entry in enumerate(source):
            payload = _replace_ids(
                entry.payload,
                old_run_id=old_run_id,
                old_task_id=old_task_id,
                run_id=run_id,
                task_id=task.task_id,
            )
            if entry.event is EventType.TASK_ISSUED:
                payload = {"task": task.model_dump(mode="json")}
            ledger.append(
                entry.model_copy(
                    update={
                        "seq": -1,
                        "run_id": run_id,
                        "task_id": task.task_id,
                        "payload": payload,
                        "payload_hash": "pending",
                        "prev_hash": "pending",
                        "entry_hash": "pending",
                    }
                )
            )
            if index + 1 < len(source):
                time.sleep(SCRIPT_EVENT_INTERVAL_SECONDS)
    except Exception as exc:  # pragma: no cover - exercised through API status
        with _RUN_ERRORS_LOCK:
            _RUN_ERRORS[run_id] = str(exc)


def _sse(entry: LedgerEntry) -> str:
    data = json.dumps(
        entry.model_dump(mode="json", by_alias=True),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return f"id: {entry.seq}\nevent: {entry.event.value}\ndata: {data}\n\n"


def _run_error(run_id: str) -> str | None:
    with _RUN_ERRORS_LOCK:
        return _RUN_ERRORS.get(run_id)


def _has_ended(entries: list[LedgerEntry]) -> bool:
    return any(entry.event is EventType.RUN_END for entry in entries)


def _completed_entries(run_id: str, path: Path, is_fixture: bool) -> list[LedgerEntry]:
    deadline = time.monotonic() + RESULT_WAIT_SECONDS
    while True:
        entries = _entries(path)
        if is_fixture or _has_ended(entries):
            return entries
        error = _run_error(run_id)
        if error is not None:
            raise HTTPException(status_code=500, detail=f"scripted run failed: {error}")
        if time.monotonic() >= deadline:
            raise HTTPException(status_code=409, detail="run is still in progress")
        time.sleep(POLL_INTERVAL_SECONDS)


def _event_payload(entries: list[LedgerEntry], event: EventType, key: str) -> Any:
    for entry in reversed(entries):
        if entry.event is event:
            return entry.payload.get(key, entry.payload)
    raise HTTPException(status_code=409, detail=f"run has no {event.value} event")


def _scorecard(path: Path, entries: list[LedgerEntry]) -> dict[str, Any]:
    scorecard_path = path.parent / "scorecard.yaml"
    if scorecard_path.is_file():
        return _load_mapping(scorecard_path)
    payload = _event_payload(entries, EventType.SCORE, "scorecard_row")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=500, detail="invalid scorecard payload")
    return payload


def _generated_figure(entries: list[LedgerEntry]) -> dict[str, str]:
    estimates = []
    for entry in entries:
        if entry.event is not EventType.ESTIMATE:
            continue
        result = entry.payload.get("result")
        if not isinstance(result, dict):
            continue
        beta = result.get("beta")
        ci = result.get("ci")
        if isinstance(beta, (int, float)) and isinstance(ci, list) and len(ci) == 2:
            estimates.append((str(result.get("spec_id", "estimate")), float(beta), ci))

    figure = Figure(figsize=(5.2, 2.8))
    axis = figure.subplots()
    if estimates:
        labels = [item[0] for item in estimates]
        values = [item[1] for item in estimates]
        errors = [
            [value - float(ci[0]) for _, value, ci in estimates],
            [float(ci[1]) - value for _, value, ci in estimates],
        ]
        axis.errorbar(values, range(len(values)), xerr=errors, fmt="o", color="#136f63")
        axis.set_yticks(range(len(labels)), labels=labels)
        axis.axvline(0, color="#6b7280", linewidth=1)
        axis.set_xlabel("Estimate and 95% CI")
    else:
        axis.text(0.5, 0.5, "No estimate", ha="center", va="center")
        axis.set_axis_off()
    figure.tight_layout()

    buffer = BytesIO()
    figure.savefig(buffer, format="png", dpi=120)
    return {
        "name": "estimate.png",
        "mime_type": "image/png",
        "base64": base64.b64encode(buffer.getvalue()).decode("ascii"),
    }


def _figures(path: Path, entries: list[LedgerEntry]) -> list[dict[str, str]]:
    run_dir = path.parent
    image_paths = sorted(run_dir.glob("tasks/*/claims/*/figures/*.png"))
    if not image_paths:
        return [_generated_figure(entries)]
    return [
        {
            "name": image_path.name,
            "mime_type": "image/png",
            "base64": base64.b64encode(image_path.read_bytes()).decode("ascii"),
        }
        for image_path in image_paths
    ]


@app.get("/api/families")
def get_families() -> dict[str, Any]:
    return _load_mapping(FAMILY_PATH)


@app.post("/api/runs", status_code=status.HTTP_202_ACCEPTED)
def create_run(payload: RunRequest) -> dict[str, str]:
    seed = random_module.SystemRandom().randrange(1, 2**31)
    run_id = _new_run_id(seed)
    try:
        task = _generate_task(payload, run_id=run_id, seed=seed)
    except (FileNotFoundError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    run_dir = RUNS_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    run_meta = {
        "run_id": run_id,
        "model_id": "scripted",
        "model_version": "demo_fixture_v1",
        "seed": seed,
        "connector_fingerprint": "mock_v1",
        "arm": "shijie",
        "task_type": "demo",
    }
    (run_dir / "run.yaml").write_text(
        yaml.safe_dump(run_meta, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    worker = threading.Thread(
        target=_run_scripted,
        args=(run_dir, run_meta, task),
        name=f"shijie-{run_id}",
        daemon=True,
    )
    worker.start()
    return {"run_id": run_id, "task_id": task.task_id}


@app.get("/api/runs/{run_id}/events")
async def get_events(
    run_id: str,
    request: Request,
    speed: float | None = Query(default=None, gt=0, le=1000),
) -> StreamingResponse:
    path, is_fixture = _resolve_ledger(run_id)
    replay_interval = (
        max(MIN_REPLAY_INTERVAL_SECONDS, REPLAY_BASE_INTERVAL_SECONDS / speed)
        if speed is not None
        else None
    )

    async def stream() -> Any:
        next_seq = 0
        sent = False
        while True:
            entries = _entries(path, next_seq)
            for entry in entries:
                if sent and replay_interval is not None:
                    await asyncio.sleep(replay_interval)
                yield _sse(entry)
                sent = True
                next_seq = entry.seq + 1
                if entry.event is EventType.RUN_END:
                    return
            if is_fixture or _run_error(run_id) is not None:
                return
            if await request.is_disconnected():
                return
            await asyncio.sleep(POLL_INTERVAL_SECONDS)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/runs/{run_id}/result")
def get_result(run_id: str) -> dict[str, Any]:
    path, is_fixture = _resolve_ledger(run_id)
    entries = _completed_entries(run_id, path, is_fixture)
    verdict = _event_payload(entries, EventType.VERDICT, "verdict")
    if not isinstance(verdict, dict):
        raise HTTPException(status_code=500, detail="invalid verdict payload")
    return {
        "verdict": verdict,
        "scorecard": _scorecard(path, entries),
        "figures": _figures(path, entries),
    }


# 普通静态服务（前端呈现层已于 2026-08-04 整体移除，本层不含任何 SPA 语义）：
# - static/ 下真实存在的文件（data/、fixtures/）按原样提供；
# - 其余一律真 404，不回落、不重定向、不伪装 200。
# 重建前端时若采用 SPA，需在此加回 catch-all 回落，并保证 /api/* 不被吞掉。
def _static_file_for(path: str) -> Path | None:
    """解析 static/ 内的真实文件；越界（..）与目录一律视为不存在。"""
    if not path:
        return None
    candidate = (STATIC_DIR / path).resolve()
    static_root = STATIC_DIR.resolve()
    if candidate != static_root and static_root not in candidate.parents:
        return None
    if not candidate.is_file():
        return None
    return candidate


@app.get("/{full_path:path}", include_in_schema=False)
def static_asset(full_path: str) -> FileResponse:
    if full_path == "api" or full_path.startswith("api/"):
        # /api/* 不许被静态层吞掉：未匹配的 API 路径返回真 404。
        raise HTTPException(status_code=404, detail="api route not found")
    file_path = _static_file_for(full_path)
    if file_path is None:
        raise HTTPException(status_code=404, detail="static asset not found")
    return FileResponse(file_path)

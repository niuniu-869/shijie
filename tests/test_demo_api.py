from __future__ import annotations

import base64
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shijie.demo import server


ROOT = Path(__file__).parents[1]
FIXTURE_DIR = ROOT / "tests" / "fixtures" / "frontend"
MODEL_ENV_VARS = (
    "DEEPSEEK_API_KEY",
    "DEEPSEEK_BASE_URL",
    "KIMI_API_KEY",
    "OPENAI_API_KEY",
)


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(server, "RUNS_DIR", tmp_path / "runs")
    with TestClient(server.app) as test_client:
        yield test_client


def _fixture_entries(name: str) -> list[dict[str, object]]:
    return [
        json.loads(line)
        for line in (FIXTURE_DIR / f"{name}.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line
    ]


def _sse_entries(body: str) -> list[dict[str, object]]:
    entries = []
    for block in body.strip().split("\n\n"):
        data_line = next(
            line for line in block.splitlines() if line.startswith("data: ")
        )
        entries.append(json.loads(data_line.removeprefix("data: ")))
    return entries


def _wait_for_run(run_id: str) -> list[dict[str, object]]:
    ledger_path = server.RUNS_DIR / run_id / "ledger.jsonl"
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if ledger_path.is_file():
            try:
                entries = [
                    json.loads(line)
                    for line in ledger_path.read_text(encoding="utf-8").splitlines()
                    if line
                ]
            except json.JSONDecodeError:
                entries = []
            if entries and entries[-1]["event"] == "RUN_END":
                return entries
        time.sleep(0.02)
    pytest.fail(f"scripted run did not finish: {run_id}")


def test_families_contract(client: TestClient) -> None:
    response = client.get("/api/families")
    expected = json.loads((FIXTURE_DIR / "families.json").read_text(encoding="utf-8"))

    assert response.status_code == 200
    assert response.json() == expected


def test_static_data_is_served(client: TestClient) -> None:
    """Python 导出的数据契约随 static/data 发布，供未来前端与集成测试 fetch。"""
    for path in (
        "/data/pilot_zones.json",
        "/data/site.json",
        "/data/benchmark.json",
        "/data/findings.json",
        "/data/explore.json",
        "/data/china_provinces.json",
    ):
        response = client.get(path)
        assert response.status_code == 200, path
        assert isinstance(response.json(), dict), path

    # 带扩展名的静态缺失返回真 404，不伪装 200。
    assert client.get("/data/definitely-missing.json").status_code == 404


def test_no_page_layer_only_api_and_static(client: TestClient) -> None:
    """前端呈现层已移除：静态层不回落、不重定向，/api 也不被静态层吞掉。"""
    # 页面路由一律真 404——不许伪装 200，否则文档账面会失真。
    for path in ("/", "/run", "/ledger", "/findings", "/report/some-run-id"):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 404, path

    # 未匹配的 API 路径返回真 404，而不是被静态层当成资源名解析。
    assert client.get("/api/definitely-missing").status_code == 404
    assert client.get("/api/definitely-missing").json()["detail"] == "api route not found"


def test_create_run_and_stream_ledger_in_order(client: TestClient) -> None:
    params = json.loads(
        (FIXTURE_DIR / "families.json").read_text(encoding="utf-8")
    )["params"]
    request_params = {
        "concept": params["concept"]["values"][0],
        "policy_batch": params["policy_batch"]["values"][0],
        "window": {"pre_years": 2, "post_years": 1},
        "subgroup": {
            "industry_scope": "all",
            "size_tercile": "all",
            "ownership": "all",
        },
        "outcome_layer": params["outcome_layer"]["values"][0],
    }

    created = client.post("/api/runs", json={"params": request_params})

    assert created.status_code == 202
    assert set(created.json()) == {"run_id", "task_id"}
    run_id = created.json()["run_id"]
    persisted = _wait_for_run(run_id)
    issued = next(entry for entry in persisted if entry["event"] == "TASK_ISSUED")
    assert issued["payload"]["task"]["params"] == request_params

    response = client.get(f"/api/runs/{run_id}/events")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert _sse_entries(response.text) == persisted


def test_create_run_rejects_invalid_params(client: TestClient) -> None:
    """非法 params（缺字段 / 未知 concept）必须 4xx，不能 500 或静默生成任务。"""
    bad_params = (
        {"concept": "不存在"},
        {
            "concept": "不存在",
            "policy_batch": "batch_2020",
            "window": {"pre_years": 3, "post_years": 3},
            "subgroup": {
                "industry_scope": "all",
                "size_tercile": "all",
                "ownership": "all",
            },
            "outcome_layer": "discourse_vs_adoption",
        },
    )
    for bad in bad_params:
        response = client.post("/api/runs", json={"params": bad})
        assert response.status_code == 422, bad


def test_create_random_run(client: TestClient) -> None:
    response = client.post("/api/runs", json={"random": True})

    assert response.status_code == 202
    payload = response.json()
    assert payload["run_id"].startswith("run_demo_")
    assert payload["task_id"].startswith("t_")
    _wait_for_run(payload["run_id"])


def test_replay_sse_matches_jsonl_and_keeps_nonzero_spacing(
    client: TestClient,
) -> None:
    expected = _fixture_entries("run_demo")

    started = time.monotonic()
    response = client.get("/api/runs/run_demo/events?speed=1000")
    elapsed = time.monotonic() - started

    assert response.status_code == 200
    assert _sse_entries(response.text) == expected
    minimum_total = server.MIN_REPLAY_INTERVAL_SECONDS * (len(expected) - 1)
    assert elapsed >= minimum_total * 0.7


def test_result_contract_includes_base64_png(client: TestClient) -> None:
    response = client.get("/api/runs/run_demo/result")

    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {"verdict", "scorecard", "figures"}
    assert isinstance(payload["verdict"], dict)
    assert isinstance(payload["scorecard"], dict)
    assert payload["figures"]
    figure = payload["figures"][0]
    assert figure["mime_type"] == "image/png"
    assert base64.b64decode(figure["base64"]).startswith(b"\x89PNG\r\n\x1a\n")


def test_replay_works_without_model_keys(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in MODEL_ENV_VARS:
        monkeypatch.delenv(name, raising=False)

    events = client.get("/api/runs/run_trap/events?speed=1000")
    result = client.get("/api/runs/run_trap/result")

    assert events.status_code == 200
    assert _sse_entries(events.text) == _fixture_entries("run_trap")
    assert result.status_code == 200
    assert result.json()["verdict"]

from __future__ import annotations

import json
import os
import selectors
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, TextIO

import pytest

from shijie.connectors.base import DocumentRef, TableSchema
from shijie.service.methods import InstitutionDeniedError, ServiceMethods
from shijie.service.rpc import RpcServer


REPO_ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_OUTPUT_TERMS = ("track", "truth", "dgp", "oracle")


class _BoundaryPanelConnector:
    name = "boundary_panel"
    version = "1"

    def __init__(self, coverage: dict[str, Any] | None = None) -> None:
        self._coverage = coverage or {"caveats": ["safe"]}

    def list_tables(self) -> list[str]:
        return ["firm_year_panel"]

    def table_schema(self, table: str) -> TableSchema:
        return TableSchema(table=table, columns=[])

    def fingerprint(self) -> str:
        return "sha256:boundary"

    def capabilities(self) -> set[str]:
        return set()

    def coverage_report(self) -> dict[str, Any]:
        return self._coverage


class _BoundaryDocumentConnector:
    name = "boundary_documents"
    version = "1"

    def __init__(self, body: str) -> None:
        self.body = body

    def iter_documents(
        self,
        *,
        entity_ids: list[str],
        year_range: tuple[int, int],
        limit: int,
    ):
        del entity_ids, year_range, limit
        yield DocumentRef(
            entity_id="doc-1",
            year=2020,
            doc_id="document-1",
            excerpt_loader=lambda: self.body,
        )

    def document_meta(self, entity_id: str, year: int) -> dict[str, str]:
        del entity_id, year
        return {"source_regime": "source-a"}


def _readline(stream: TextIO, *, timeout: float = 120.0) -> str:
    selector = selectors.DefaultSelector()
    selector.register(stream, selectors.EVENT_READ)
    try:
        if not selector.select(timeout):
            raise TimeoutError("timed out waiting for service output")
        line = stream.readline()
    finally:
        selector.close()
    if not line:
        raise RuntimeError("service closed the stream")
    return line


class RpcClient:
    def __init__(self, process: subprocess.Popen[str]) -> None:
        self.process = process
        assert process.stdin is not None
        assert process.stdout is not None
        self.stdin = process.stdin
        self.stdout = process.stdout

    @staticmethod
    def message(
        method: str,
        arguments: dict[str, Any],
        *,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        request_id = request_id or f"rq_test_{uuid.uuid4().hex}"
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": {
                "request_id": request_id,
                "arguments": arguments,
            },
        }

    def send(self, message: dict[str, Any]) -> None:
        self.stdin.write(
            json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n"
        )
        self.stdin.flush()

    def receive(self, *, timeout: float = 120.0) -> dict[str, Any]:
        return json.loads(_readline(self.stdout, timeout=timeout))

    def request(
        self,
        method: str,
        arguments: dict[str, Any],
        *,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        message = self.message(method, arguments, request_id=request_id)
        self.send(message)
        return self.receive()


def _required_data_env() -> dict[str, str]:
    required = {
        "SHIJIE_RESSET_DIR": "directory",
        "SHIJIE_MDA_DB": "file",
        "SHIJIE_GOV_REPORT_DIR": "directory",
    }
    values: dict[str, str] = {}
    for name, kind in required.items():
        configured = os.environ.get(name)
        if not configured:
            pytest.skip(f"需要真实数据环境变量 {name}")
        path = Path(configured)
        exists = path.is_dir() if kind == "directory" else path.is_file()
        if not exists:
            pytest.skip(f"{name} 指向的路径不存在: {path}")
        values[name] = configured
    return values


@pytest.fixture(scope="module")
def rpc_client(tmp_path_factory: pytest.TempPathFactory):
    environment = os.environ.copy()
    environment.update(_required_data_env())
    state_dir = tmp_path_factory.mktemp("service-rpc")
    command = [
        str(REPO_ROOT / ".venv" / "bin" / "python"),
        "-m",
        "shijie.service",
        "--workdir",
        str(REPO_ROOT),
        "--state-db",
        str(state_dir / "rpc_state.sqlite3"),
    ]
    process = subprocess.Popen(
        command,
        cwd=REPO_ROOT,
        env=environment,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    assert process.stderr is not None

    startup_lines: list[str] = []
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if process.poll() is not None:
            startup_lines.extend(process.stderr.readlines())
            pytest.fail(
                "service exited during startup:\n" + "".join(startup_lines)
            )
        line = _readline(process.stderr, timeout=deadline - time.monotonic())
        startup_lines.append(line)
        if line.startswith("ready "):
            break
    else:
        process.terminate()
        pytest.fail("service did not become ready")

    client = RpcClient(process)
    yield client

    assert process.stdin is not None
    process.stdin.close()
    process.wait(timeout=30)
    remaining_stderr = process.stderr.read()
    assert process.returncode == 0, "".join(startup_lines) + remaining_stderr


def _business_result(response: dict[str, Any]) -> dict[str, Any]:
    assert "error" not in response, response
    return response["result"]["result"]


def test_structured_field_name_is_rejected_with_rpc_details(tmp_path: Path) -> None:
    isolated_field = "audit_" + "truth" + "_flag"
    methods = ServiceMethods(
        panel_connector=_BoundaryPanelConnector(
            coverage={isolated_field: True, "caveats": ["safe"]}
        )
    )
    with pytest.raises(InstitutionDeniedError) as caught:
        methods.invoke("list_data", {})

    assert caught.value.reason == "PUBLIC_OUTPUT_REJECTED"
    assert caught.value.details == {
        "field": f"result.connectors[0].coverage.{isolated_field}",
        "term": "truth",
        "location": "field_name",
    }

    server = RpcServer(methods, state_db=tmp_path / "boundary.sqlite3")
    response = server._handle_request(
        {
            "jsonrpc": "2.0",
            "id": "rq_boundary_field",
            "method": "list_data",
            "params": {
                "request_id": "rq_boundary_field",
                "arguments": {},
            },
        }
    )
    details = response["error"]["data"]["details"]
    assert details["reason"] == "PUBLIC_OUTPUT_REJECTED"
    assert details["field"] == f"result.connectors[0].coverage.{isolated_field}"
    assert details["term"] == "truth"


def test_internal_scoring_note_is_not_published_as_data_coverage() -> None:
    internal_note = "无真值，不可参与 " + "truth_track" + " 计分"
    data_caveat = "样本年份不连续"
    methods = ServiceMethods(
        panel_connector=_BoundaryPanelConnector(
            coverage={"caveats": [internal_note, data_caveat]}
        )
    )

    result = methods.invoke("list_data", {})

    assert result["connectors"][0]["coverage"]["caveats"] == [data_caveat]


def test_document_body_is_returned_verbatim_when_it_contains_isolated_term() -> None:
    body = "正文原样保留：" + "truth" + " 不属于结构化元数据。"
    methods = ServiceMethods(
        panel_connector=_BoundaryPanelConnector(),
        document_connectors={
            "annual_report": _BoundaryDocumentConnector(body),
        },
    )

    result = methods.invoke(
        "read_documents",
        {
            "doc_type": "annual_report",
            "entity_ids": ["doc-1"],
            "year_range": [2020, 2020],
            "limit": 1,
            "max_chars": len(body),
        },
    )

    assert result["documents"][0]["excerpt"] == body
    assert result["documents"][0]["excerpt_chars"] == len(body)


def test_list_data_includes_nonempty_connector_caveats(rpc_client: RpcClient):
    response = rpc_client.request("list_data", {})
    result = _business_result(response)

    assert result["tables"]
    assert result["schemas"]
    assert result["connectors"]
    for connector in result["connectors"]:
        assert connector["coverage"]["caveats"]


def test_query_panel_replays_identical_result_hash(rpc_client: RpcClient):
    request_id = f"rq_test_{uuid.uuid4().hex}"
    arguments = {
        "unit": "firm_year",
        "variables": ["roa", "leverage"],
        "year_range": [2019, 2020],
        "filters": {},
    }
    first = rpc_client.request("query_panel", arguments, request_id=request_id)
    second = rpc_client.request("query_panel", arguments, request_id=request_id)

    assert first["result"]["replayed"] is False
    assert second["result"]["replayed"] is True
    assert first["result"]["result_hash"] == second["result"]["result_hash"]
    assert (
        first["result"]["result"]["result_hash"]
        == second["result"]["result"]["result_hash"]
    )


def test_slow_request_does_not_block_later_fast_responses(rpc_client: RpcClient):
    slow = rpc_client.message(
        "read_documents",
        {
            "doc_type": "gov_report",
            "entity_ids": ["北京", "上海", "深圳", "杭州"],
            "year_range": [2002, 2025],
            "limit": 90,
            "max_chars": 8000,
        },
    )
    fast_messages = [
        rpc_client.message(
            "query_panel",
            {
                "unit": "not_a_unit",
                "variables": ["roa"],
                "year_range": [2019, 2020],
                "filters": {},
            },
        ),
        rpc_client.message(
            "read_documents",
            {
                "doc_type": "annual_report",
                "entity_ids": ["000001"],
                "year_range": [2020, 2020],
                "max_chars": 8001,
            },
        ),
        rpc_client.message("list_data", {"unexpected": True}),
    ]
    rpc_client.send(slow)
    for message in fast_messages:
        rpc_client.send(message)

    responses = [rpc_client.receive(timeout=180) for _ in range(4)]
    fast_ids = {message["id"] for message in fast_messages}

    assert responses[0]["id"] in fast_ids
    assert {response["id"] for response in responses} == {
        slow["id"],
        *fast_ids,
    }
    slow_response = next(response for response in responses if response["id"] == slow["id"])
    assert "error" not in slow_response


def test_invalid_unit_returns_invalid_params_without_crashing(rpc_client: RpcClient):
    response = rpc_client.request(
        "query_panel",
        {
            "unit": "county_year",
            "variables": ["roa"],
            "year_range": [2019, 2020],
            "filters": {},
        },
    )

    assert response["error"]["code"] == -32602
    assert response["error"]["data"]["app_code"] == "INVALID_PARAMS"
    assert rpc_client.process.poll() is None


def test_query_panel_returns_only_compact_aggregate_summary(rpc_client: RpcClient):
    response = rpc_client.request(
        "query_panel",
        {
            "unit": "firm_year",
            "variables": ["roa", "roe", "leverage", "asset_growth"],
            "year_range": [2008, 2023],
            "filters": {},
        },
    )
    result = _business_result(response)
    encoded = json.dumps(response, ensure_ascii=False).encode("utf-8")

    assert result["n_rows"] > 0
    assert result["statistics"]
    assert result["result_hash"].startswith("sha256:")
    assert "preview" not in result
    assert "data" not in result
    assert len(encoded) < 64 * 1024


def test_all_three_method_results_exclude_isolation_terms(rpc_client: RpcClient):
    responses = [
        rpc_client.request("list_data", {}),
        rpc_client.request(
            "query_panel",
            {
                "unit": "firm_year",
                "variables": ["roa"],
                "year_range": [2020, 2020],
                "filters": {},
            },
        ),
        rpc_client.request(
            "read_documents",
            {
                "doc_type": "annual_report",
                "entity_ids": ["000001"],
                "year_range": [2020, 2020],
                "limit": 1,
                "max_chars": 2000,
            },
        ),
    ]
    serialized = json.dumps(
        [_business_result(response) for response in responses],
        ensure_ascii=False,
    ).casefold()

    for term in FORBIDDEN_OUTPUT_TERMS:
        assert term not in serialized

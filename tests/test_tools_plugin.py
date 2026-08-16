from __future__ import annotations

import hashlib
import json
import os
import re
import selectors
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, TextIO

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_ROOT = REPO_ROOT / "engine" / "plugins" / "dsh-shijie-tools"
PLUGIN_INDEX = PLUGIN_ROOT / "lib" / "index.js"
RPC_CLIENT = PLUGIN_ROOT / "lib" / "rpc-client.js"
TOOL_SCHEMAS = PLUGIN_ROOT / "lib" / "tool-schemas.json"
CONFIG_PATH = REPO_ROOT / "engine" / "configs" / "shijie.cordis.yml"
DSH_ROOT = Path(os.environ.get("DSH_ROOT", str(REPO_ROOT.parent / "dsh")))
SDK_SRC = DSH_ROOT / "python" / "sdk" / "src"
RUNTIME_BIN = (
    DSH_ROOT / "packages" / "examples" / "jsonrpc-demo" / "lib" / "bin.js"
)
EXPECTED_RESEARCH_TOOLS = {
    "list_data",
    "query_panel",
    "read_documents",
    "run_python",
    "register_spec",
    "estimate",
    "run_speccurve",
    "run_diagnostics",
    "search_known_findings",
    "propose_claim",
    "finalize_claim",
    "skill",
}
EXPECTED_BUILTIN_TOOLS = {"bash", "read", "write", "edit"}
FORBIDDEN_TERMS = ("track", "truth", "dgp", "oracle")


def _load_env(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def _readline(stream: TextIO, *, timeout: float = 120.0) -> str:
    selector = selectors.DefaultSelector()
    selector.register(stream, selectors.EVENT_READ)
    try:
        if not selector.select(timeout):
            raise TimeoutError("timed out waiting for process output")
        line = stream.readline()
    finally:
        selector.close()
    if not line:
        raise RuntimeError("process closed the stream")
    return line


def _derived_request_id(session_id: str, seq: int) -> str:
    material = f"rpc-public-v1\0{session_id}\0{seq}".encode()
    return "rq_" + hashlib.sha256(material).hexdigest()


def _require_service_data() -> None:
    data_dir = os.environ.get("SHIJIE_RESSET_DIR")
    if not data_dir or not Path(data_dir).is_dir():
        pytest.skip("需要真实数据环境变量 SHIJIE_RESSET_DIR")
    # 公共域服务启动时还要现读企业面板缓存；缺它服务会 code=2 退出，
    # 只查 RESSET_DIR 的守卫拦不住，测试会以「插件启动失败」的形式红。
    panel = os.environ.get("SHIJIE_FIRM_PANEL_PARQUET")
    if not panel or not Path(panel).is_file():
        pytest.skip("需要真实数据环境变量 SHIJIE_FIRM_PANEL_PARQUET")


def _require_dsh_runtime() -> None:
    app_boot = DSH_ROOT / "packages" / "boot" / "app-boot" / "lib" / "index.js"
    if not app_boot.is_file():
        pytest.skip("正式版 dsh 快照尚未构建 app-boot/lib/index.js")


def _require_dsh_tools_package() -> None:
    # 插件从 '@deepseek-ai/dsh-tools' 取 JSON Schema 校验器。该包由
    # engine/scripts/link-dsh.mjs 从 dsh 检出软链进 engine/node_modules，
    # dsh 不是公开发行包——干净 clone 上 node import 会直接失败，跳过而不是红。
    pkg = REPO_ROOT / "engine" / "node_modules" / "@deepseek-ai" / "dsh-tools"
    if not pkg.exists():
        pytest.skip("需要 dsh 运行时（engine/node_modules/@deepseek-ai/dsh-tools 未链接）")


def _service_process(tmp_path: Path) -> subprocess.Popen[str]:
    _require_service_data()
    process = subprocess.Popen(
        [
            str(REPO_ROOT / ".venv" / "bin" / "python"),
            "-m",
            "shijie.service",
            "--workdir",
            str(REPO_ROOT),
            "--state-db",
            str(tmp_path / "rpc-state.sqlite3"),
        ],
        cwd=REPO_ROOT,
        env=os.environ.copy(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    assert process.stderr is not None
    deadline = time.monotonic() + 120
    startup_lines: list[str] = []
    while time.monotonic() < deadline:
        if process.poll() is not None:
            startup_lines.extend(process.stderr.readlines())
            pytest.fail(
                "公共域服务启动失败：\n" + "".join(startup_lines)
            )
        line = _readline(process.stderr, timeout=deadline - time.monotonic())
        startup_lines.append(line)
        if line.startswith("ready "):
            return process
    process.terminate()
    pytest.fail("公共域服务未在 120 秒内就绪")


def _rpc_request(
    process: subprocess.Popen[str],
    method: str,
    params: dict[str, Any],
) -> dict[str, Any]:
    assert process.stdin is not None
    assert process.stdout is not None
    process.stdin.write(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": params["request_id"],
                "method": method,
                "params": params,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n"
    )
    process.stdin.flush()
    return json.loads(_readline(process.stdout, timeout=180))


def test_tool_sources_do_not_contain_forbidden_terms() -> None:
    source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted((PLUGIN_ROOT / "lib").glob("*.js"))
    ).casefold()

    for term in FORBIDDEN_TERMS:
        assert term not in source


def test_generated_tool_schemas_match_python_service_contract() -> None:
    from shijie.service.tool_schemas import rendered_tool_schemas

    assert TOOL_SCHEMAS.read_text(encoding="utf-8") == rendered_tool_schemas()

    generated = json.loads(rendered_tool_schemas())
    assert set(generated["parameters"]) == EXPECTED_RESEARCH_TOOLS
    assert set(generated["outputs"]) == EXPECTED_RESEARCH_TOOLS
    query_schema = generated["parameters"]["query_panel"]
    assert query_schema["required"] == [
        "unit",
        "variables",
        "year_range",
        "filters",
    ]
    assert query_schema["properties"]["unit"]["enum"] == [
        "firm_year",
        "city_year",
    ]


def test_render_keeps_reported_caveats_visible() -> None:
    _require_dsh_tools_package()
    script = f"""
const mod = await import({json.dumps(PLUGIN_INDEX.as_uri())})
const blocks = mod.renderToolResult({{}}, {{
  coverage: {{ caveats: ['样本年份不连续', '部分字段缺失'] }}
}})
process.stdout.write(JSON.stringify(blocks))
"""
    completed = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    rendered = json.loads(completed.stdout)[0]["text"]

    assert "caveats" in rendered
    assert "样本年份不连续" in rendered
    assert "部分字段缺失" in rendered


def test_tool_schemas_exclude_decision_fields() -> None:
    _require_dsh_tools_package()
    script = f"""
const mod = await import({json.dumps(PLUGIN_INDEX.as_uri())})
process.stdout.write(JSON.stringify(mod.TOOL_SPECS.map(spec => ({{
  parameters: spec.parameters,
  output: spec.outputSchema
}}))))
"""
    completed = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    schemas = completed.stdout.casefold()

    assert '"verdict"' not in schemas
    assert '"score"' not in schemas


def test_request_id_derivation_matches_rpc_contract() -> None:
    session_id = "session-replay-example"
    seq = 17
    script = f"""
const mod = await import({json.dumps(RPC_CLIENT.as_uri())})
process.stdout.write(mod.deriveRequestId({json.dumps(session_id)}, {seq}))
"""
    completed = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )

    assert completed.stdout == _derived_request_id(session_id, seq)


def test_same_session_seq_replays_identical_service_result(
    tmp_path: Path,
) -> None:
    process = _service_process(tmp_path)
    session_id = "session-tools-plugin-replay"
    seq = 17
    request_id = _derived_request_id(session_id, seq)
    params = {
        "request_id": request_id,
        "session_id": session_id,
        "seq": seq,
        "durable_seq": seq - 1,
        "arguments": {},
    }
    try:
        first = _rpc_request(process, "list_data", params)
        second = _rpc_request(process, "list_data", params)
    finally:
        assert process.stdin is not None
        process.stdin.close()
        process.wait(timeout=30)

    assert "error" not in first, first
    assert "error" not in second, second
    assert first["result"]["replayed"] is False
    assert second["result"]["replayed"] is True
    assert first["result"]["result_hash"] == second["result"]["result_hash"]
    assert first["result"]["result"] == second["result"]["result"]


def test_production_dsh_query_panel_logs_query_and_chains(tmp_path: Path) -> None:
    _require_service_data()
    _require_dsh_runtime()
    session_id = "session-tools-plugin-direct"
    script = f"""
import {{ boot }} from '@deepseek-ai/dsh-app-boot'
import {{ SessionId }} from '@deepseek-ai/dsh-session'
const ctx = await boot('tools-plugin-test', {json.dumps(str(CONFIG_PATH))})
const names = ctx.tools.schemas().map(item => item.name)
const session = ctx.sessions.create(SessionId({json.dumps(session_id)}), {{
  meta: {{ cwd: {json.dumps(str(REPO_ROOT))} }}
}})
const agent = {{ id: session.id, session }}
const result = await ctx.tools.execute({{
  callId: 'call-tools-plugin-direct',
  name: 'query_panel',
  arguments: {{
    unit: 'firm_year',
    variables: ['roa'],
    year_range: [2020, 2020],
    filters: {{}},
  }},
  agent,
  signal: new AbortController().signal
}})
const summary = {{
  names,
  isError: result.isError,
  content: result.content,
  eventTypes: session.events.map(event => event.type),
  hasRows: result.content.some(
    block => block.type === 'text' && block.text.includes('"n_rows"')
  ),
}}
process.stderr.write(`PLUGIN_RESULT ${{JSON.stringify(summary)}}\n`)
await ctx.fiber.dispose()
"""
    environment = os.environ.copy()
    environment.update(
        {
            "DSH_CWD": str(REPO_ROOT),
            "DSH_SESSION_ROOT": str(tmp_path / "sessions"),
            "SHIJIE_SERVICE_WORKDIR": str(REPO_ROOT),
            "SHIJIE_RPC_STATE_DB": str(tmp_path / "rpc-state.sqlite3"),
        }
    )
    completed = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=REPO_ROOT / "engine",
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    result_line = next(
        line
        for line in completed.stderr.splitlines()
        if line.startswith("PLUGIN_RESULT ")
    )
    summary = json.loads(result_line.removeprefix("PLUGIN_RESULT "))

    tool_names = set(summary["names"])
    assert EXPECTED_RESEARCH_TOOLS <= tool_names
    assert EXPECTED_BUILTIN_TOOLS <= tool_names
    assert summary["isError"] is False, summary["content"]
    assert "shijie/query" in summary["eventTypes"]
    assert summary["hasRows"] is True
    logs = sorted((tmp_path / "sessions").rglob("*.jsonl"))
    assert len(logs) == 1
    verified = subprocess.run(
        [
            str(REPO_ROOT / ".venv" / "bin" / "python"),
            str(REPO_ROOT / "engine" / "scripts" / "verify_chain.py"),
            str(logs[0]),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert verified.returncode == 0, verified.stderr
    assert "chain passed" in verified.stdout


def test_plugin_skill_reaches_run_ledger_with_body_hash(
    tmp_path: Path,
) -> None:
    _require_service_data()
    service_workdir = tmp_path / "service-workdir"
    service_workdir.mkdir()
    session_id = "session-tools-plugin-skill"
    skill_name = "design-panel-fe-ols"
    script = f"""
const plugin = await import({json.dumps(PLUGIN_INDEX.as_uri())})
const definitions = new Map()
const hooks = {{}}
const cleanups = []
let systemSection
const ctx = {{
  effect(install) {{
    const cleanup = install()
    if (typeof cleanup === 'function') cleanups.push(cleanup)
  }},
  // 真实 cordis 的事件总线。插件靠 `tools/pre-execute` 把 bash 这类上游工具的
  // 调用旁观进研究账本；桩里少了它，插件会在启动时 TypeError——这正是我们要的，
  // 说明「留痕」不是可选装饰，缺了宿主能力就该吵。
  on(event, handler) {{ (hooks[event] ??= []).push(handler); return () => {{}} }},
  sessions: {{ flush: async () => true }},
  systemPrompt: {{ section: section => {{ systemSection = section }} }},
  tools: {{
    get: name => definitions.get(name),
    register(definition) {{
      if (definitions.has(definition.name)) throw new Error(`duplicate ${{definition.name}}`)
      definitions.set(definition.name, definition)
      return () => definitions.delete(definition.name)
    }},
  }},
}}
try {{
  await plugin.apply(ctx, {{
    python: {json.dumps(str(REPO_ROOT / '.venv' / 'bin' / 'python'))},
    workdir: {json.dumps(str(service_workdir))},
    skillsDir: {json.dumps(str(REPO_ROOT / 'engine' / 'skills'))},
    stateDb: {json.dumps(str(tmp_path / 'rpc-state.sqlite3'))},
  }})
  const session = {{
    id: {json.dumps(session_id)},
    seq: 0,
    events: [],
    append(type, data) {{
      const event = {{ seq: this.seq, type, data }}
      this.seq += 1
      this.events.push(event)
      return event
    }},
  }}
  const result = await definitions.get('skill').execute(
    {{ name: {json.dumps(skill_name)} }},
    {{ agent: {{ id: session.id, session }} }},
  )
  const summary = {{
    names: [...definitions.keys()],
    ok: result.ok,
    bodyChars: result.result.length,
    eventTypes: session.events.map(event => event.type),
    catalog: systemSection.text(),
    hooks: Object.keys(hooks),
  }}
  process.stderr.write(`SKILL_RESULT ${{JSON.stringify(summary)}}\n`)
}} finally {{
  for (const cleanup of cleanups.reverse()) await cleanup()
}}
"""
    environment = os.environ.copy()
    environment.pop("SHIJIE_TASK_TYPE", None)
    python_path = environment.get("PYTHONPATH")
    environment.update(
        {
            "DSH_CWD": str(REPO_ROOT),
            "DSH_SESSION_ROOT": str(tmp_path / "sessions"),
            "MPLCONFIGDIR": str(tmp_path / "matplotlib"),
            "SHIJIE_CACHE_DIR": str(tmp_path / "cache"),
            "SHIJIE_CONNECTOR": "auto_enum",
            "SHIJIE_PRIVATE_STORE_ROOT": str(tmp_path / "private"),
            "SHIJIE_RPC_STATE_DB": str(tmp_path / "rpc-state.sqlite3"),
            "SHIJIE_SEED": "42",
            "SHIJIE_SERVICE_WORKDIR": str(service_workdir),
            "SHIJIE_TASK_PARAMS_JSON": json.dumps(
                {
                    "x": "gov_digital_technology_count",
                    "y": "asset_growth",
                    "sample_domain": "all",
                    "design_template": "panel_fe_ols",
                    "window": {"pre_years": 3, "post_years": 1},
                },
                ensure_ascii=False,
            ),
            "PYTHONPATH": os.pathsep.join(
                part for part in (str(REPO_ROOT), python_path) if part
            ),
        }
    )
    completed = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=REPO_ROOT / "engine",
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    result_line = next(
        line
        for line in completed.stderr.splitlines()
        if line.startswith("SKILL_RESULT ")
    )
    summary = json.loads(result_line.removeprefix("SKILL_RESULT "))
    tool_names = set(summary["names"])
    assert tool_names == EXPECTED_RESEARCH_TOOLS
    assert summary["ok"] is True
    assert summary["bodyChars"] > 0
    assert "shijie/skill" in summary["eventTypes"]
    assert "<available_skills>" in summary["catalog"]
    assert skill_name in summary["catalog"]
    # 插件必须挂上 tools/pre-execute：bash 这类上游工具的调用要经它旁观进研究账本。
    # 没有这条断言，桩里补个 ctx.on 就能让钩子悄悄消失而测试照样绿。
    assert "tools/pre-execute" in summary["hooks"]

    ledgers = sorted((service_workdir / "runs").glob("run_*/ledger.jsonl"))
    assert len(ledgers) == 1
    entries = [
        json.loads(line)
        for line in ledgers[0].read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    skill_events = [entry for entry in entries if entry["event"] == "SKILL"]
    assert len(skill_events) == 1

    skill_path = REPO_ROOT / "engine" / "skills" / skill_name / "SKILL.md"
    skill_text = skill_path.read_text(encoding="utf-8")
    frontmatter = re.match(
        r"\A---[ \t]*\n.*?\n---[ \t]*(?:\n|\Z)",
        skill_text,
        re.DOTALL,
    )
    assert frontmatter is not None
    skill_body = skill_text[frontmatter.end() :].lstrip("\n")
    expected_sha256 = "sha256:" + hashlib.sha256(
        skill_body.encode("utf-8")
    ).hexdigest()
    assert skill_events[0]["payload"]["skill"] == skill_name
    assert skill_events[0]["payload"]["chars"] == len(skill_body)
    assert skill_events[0]["payload"]["sha256"] == expected_sha256


def test_scripted_dsh_session_renders_skills_and_calls_query_panel(
    tmp_path: Path,
) -> None:
    _require_service_data()
    _require_dsh_runtime()
    script = f"""
import {{ boot }} from '@deepseek-ai/dsh-app-boot'
import {{ CallId, createUserMessage, LlmAdapter }} from '@deepseek-ai/dsh-llm'
import {{ SessionId }} from '@deepseek-ai/dsh-session'

class FixtureAdapter extends LlmAdapter {{
  constructor() {{
    super()
    this.requests = 0
  }}

  resolveModel(provider, model) {{
    return Promise.resolve({{ provider, id: model, name: model }})
  }}

  async * stream() {{
    this.requests += 1
    if (this.requests === 1) {{
      const id = CallId('call-scripted-query-panel')
      const args = JSON.stringify({{
        unit: 'firm_year',
        variables: ['roa'],
        year_range: [2020, 2020],
        filters: {{}},
      }})
      yield {{ type: 'block-start', index: 0, blockType: 'tool-call' }}
      yield {{ type: 'tool-call-delta', index: 0, id, name: 'query_panel', argumentsDelta: args }}
      yield {{
        type: 'block-end',
        index: 0,
        block: {{ type: 'tool-call', id, name: 'query_panel', arguments: args }},
      }}
      yield {{ type: 'usage', usage: {{ inputTokens: 10, outputTokens: 5 }} }}
      yield {{ type: 'finish', reason: {{ kind: 'tool-calls' }} }}
      return
    }}
    yield {{ type: 'block-start', index: 0, blockType: 'text' }}
    yield {{ type: 'text-delta', index: 0, text: 'fixture complete' }}
    yield {{
      type: 'block-end',
      index: 0,
      block: {{ type: 'text', text: 'fixture complete' }},
    }}
    yield {{ type: 'usage', usage: {{ inputTokens: 10, outputTokens: 2 }} }}
    yield {{ type: 'finish', reason: {{ kind: 'stop' }} }}
  }}
}}

let ctx
let handle
try {{
  ctx = await boot('tools-plugin-scripted-test', {json.dumps(str(CONFIG_PATH))})
  const adapter = new FixtureAdapter()
  ctx.llm.registerAdapter(['scripted'], adapter)
  handle = await ctx.agents.create({{
    sessionId: SessionId('session-tools-plugin-scripted'),
    meta: {{ cwd: {json.dumps(str(REPO_ROOT))} }},
    agentOptions: {{ provider: 'scripted', model: 'fixture-model' }},
  }})
  handle.agent.followup(createUserMessage({{
    content: [{{ type: 'text', text: '查询一次面板后结束。' }}],
    source: {{ kind: 'user' }},
  }}))
  await handle.agent.whenIdle()

  const headers = handle.agent.session.events.filter(
    event => event.type === 'request/header'
  )
  const header = headers[0]?.data?.header ?? {{}}
  const summary = {{
    tools: (header.tools ?? []).map(tool => tool.name),
    hasAvailableSkills: JSON.stringify(header.system ?? '').includes('<available_skills>'),
    hasExpectedSkill: JSON.stringify(header.system ?? '').includes('design-panel-fe-ols'),
    headerKeys: Object.keys(header),
    headerSystem: header.system ?? null,
    queryEvents: handle.agent.session.events.filter(
      event => event.type === 'shijie/query' && event.data?.method === 'query_panel'
    ).length,
    mockRequests: adapter.requests,
  }}
  process.stderr.write(`SCRIPTED_RESULT ${{JSON.stringify(summary)}}\n`)
}} finally {{
  if (handle !== undefined) await handle.dispose()
  if (ctx !== undefined) await ctx.fiber.dispose()
}}
"""
    environment = os.environ.copy()
    environment.update(
        {
            "DSH_CWD": str(REPO_ROOT),
            "DSH_SESSION_ROOT": str(tmp_path / "sessions"),
            "SHIJIE_SERVICE_WORKDIR": str(REPO_ROOT),
            "SHIJIE_RPC_STATE_DB": str(tmp_path / "rpc-state.sqlite3"),
        }
    )
    completed = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=REPO_ROOT / "engine",
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    result_line = next(
        line
        for line in completed.stderr.splitlines()
        if line.startswith("SCRIPTED_RESULT ")
    )
    summary = json.loads(result_line.removeprefix("SCRIPTED_RESULT "))

    tool_names = set(summary["tools"])
    assert EXPECTED_RESEARCH_TOOLS <= tool_names
    assert EXPECTED_BUILTIN_TOOLS <= tool_names
    assert summary["hasAvailableSkills"] is True, {
        "keys": summary["headerKeys"],
        "system": summary["headerSystem"],
    }
    assert summary["hasExpectedSkill"] is True, summary["headerSystem"]
    assert summary["queryEvents"] == 1
    assert summary["mockRequests"] >= 2
    system_prompt = summary["headerSystem"].casefold()
    for term in FORBIDDEN_TERMS:
        assert term not in system_prompt

    logs = sorted((tmp_path / "sessions").rglob("*.jsonl"))
    assert len(logs) == 1
    verified = subprocess.run(
        [
            str(REPO_ROOT / ".venv" / "bin" / "python"),
            str(REPO_ROOT / "engine" / "scripts" / "verify_chain.py"),
            str(logs[0]),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert verified.returncode == 0, verified.stderr


def test_wrong_python_path_rejects_plugin_startup(tmp_path: Path) -> None:
    _require_dsh_runtime()
    environment = os.environ.copy()
    environment.update(
        {
            "DSH_CORDIS_CONFIG": str(CONFIG_PATH),
            "DSH_CWD": str(REPO_ROOT),
            "DSH_SESSION_ROOT": str(tmp_path / "sessions"),
            "SHIJIE_PYTHON": "/nonexistent",
            "SHIJIE_RPC_STATE_DB": str(tmp_path / "rpc-state.sqlite3"),
        }
    )
    completed = subprocess.run(
        ["node", str(RUNTIME_BIN)],
        cwd=REPO_ROOT,
        env=environment,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )

    assert completed.returncode != 0
    assert "公共域服务" in completed.stderr
    assert "/nonexistent" in completed.stderr


def test_live_session_exposes_tools_and_logs_query(tmp_path: Path) -> None:
    if os.environ.get("SHIJIE_RUN_LIVE_DSH_TESTS") != "1":
        pytest.skip("真实 dsh 会话只由编排者显式运行")
    _load_env(REPO_ROOT / ".env")
    if not os.environ.get("DEEPSEEK_API_KEY"):
        pytest.skip("需要 DEEPSEEK_API_KEY")
    _require_dsh_runtime()

    sys.path.insert(0, str(SDK_SRC))
    from deepseek_harness import DeepSeekHarness

    session_root = tmp_path / "sessions"
    with DeepSeekHarness(
        model="deepseek-v4-flash",
        cordis=str(CONFIG_PATH),
        session_root=str(session_root),
        cwd=str(REPO_ROOT),
        env={"SHIJIE_RPC_STATE_DB": str(tmp_path / "rpc-state.sqlite3")},
        launch_args_override=("node", str(RUNTIME_BIN)),
        request_timeout_seconds=300.0,
    ) as harness:
        result = harness.run(
            "必须先调用一次 list_data。拿到结果后只用一句话概括可用表，"
            "不要调用其他工具。"
        )

    headers = [
        event
        for event in result.events
        if event.get("type") == "request/header"
    ]
    assert headers
    tool_names = {
        tool["name"]
        for tool in headers[0]["data"]["header"]["tools"]
    }
    assert EXPECTED_RESEARCH_TOOLS <= tool_names
    assert EXPECTED_BUILTIN_TOOLS <= tool_names

    query_events = [
        event
        for event in result.events
        if event.get("type") == "shijie/query"
    ]
    assert query_events

    later_headers = [
        event
        for event in headers
        if event["seq"] > query_events[0]["seq"]
    ]
    assert later_headers
    for event in later_headers:
        encoded = json.dumps(event, ensure_ascii=False)
        assert "shijie/query" not in encoded

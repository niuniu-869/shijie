from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from shijie.actor.data_api import DataAPI
from shijie.actor.loop import run_actor
from shijie.actor.model_client import (
    ModelClient,
    ModelResponse,
    ToolCall,
)
from shijie.actor.skills import (
    MAX_SKILL_BODY_CHARS,
    default_skills_root,
    load_catalog,
    render_catalog,
)
from shijie.actor.tools import TOOL_SCHEMAS
from shijie.connectors.mock.connector import MockConnector
from shijie.core.environment import Environment
from shijie.core.ledger import Ledger
from shijie.core.schemas import (
    EventType,
    Problem,
    RunLimits,
    TaskPublic,
)
from shijie.findings.matcher import KnownFindingsMatcher


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data" / "mock_v1"


class RecordingClient(ModelClient):
    def __init__(self, calls: list[dict[str, Any]]) -> None:
        self.calls = calls
        self.index = 0
        self.message_snapshots: list[list[dict[str, Any]]] = []

    def chat(
        self,
        messages: list[dict],
        tools: list[dict],
    ) -> ModelResponse:
        del tools
        self.message_snapshots.append(copy.deepcopy(messages))
        call = self.calls[self.index]
        self.index += 1
        return ModelResponse(
            tool_call=ToolCall(
                name=call["name"],
                arguments=call["arguments"],
            )
        )


def _write_skill(
    root: Path,
    name: str,
    *,
    description: str = "A useful method.",
    family: str = "design",
    order: int = 10,
    body: str = "# Method\n",
) -> Path:
    path = root / name / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text(
        "\n".join(
            [
                "---",
                f"name: {name}",
                f"description: {description}",
                "metadata:",
                f"  family: {family}",
                f"  order: {order}",
                "---",
                "",
            ]
        )
        + body,
        encoding="utf-8",
    )
    return path


def _task(max_steps: int) -> TaskPublic:
    return TaskPublic(
        task_id="task_skill_test",
        family_id="policy_concept_adoption",
        issued_at=datetime(2026, 8, 9, tzinfo=UTC),
        question="测试方法说明书加载。",
        params={"window": {"pre_years": 2, "post_years": 2}},
        data_scope={
            "tables": ["firm_year_panel"],
            "year_range": [2015, 2023],
        },
        budget={"max_steps": max_steps, "max_revisions": 0},
    )


def _environment(tmp_path: Path, task: TaskPublic) -> Environment:
    connector = MockConnector(DATA_DIR)
    ledger = Ledger(
        tmp_path / "ledger.jsonl",
        {"run_id": "run_skill_test", "model": "scripted", "seed": 9},
    )
    data_api = DataAPI(
        connector,
        ledger,
        run_id="run_skill_test",
        task_id=task.task_id,
        actor="actor",
    )
    return Environment(
        problem=Problem(
            problem_id="problem_skill_test",
            title="方法加载",
            program="验证运行时方法目录",
            task_families=[task.family_id],
            motivation="测试",
            references=[],
        ),
        connector=connector,
        data_api=data_api,
        ledger=ledger,
        findings_view=KnownFindingsMatcher(),
        limits=RunLimits(
            max_steps_per_task=max_steps_or_one(task),
            max_revisions=0,
            max_exec_seconds=5,
            max_specs=2,
        ),
        task_queue=[task],
    )


def max_steps_or_one(task: TaskPublic) -> int:
    return max(1, task.budget.max_steps)


def _tool_content(snapshot: list[dict[str, Any]], name: str) -> dict[str, Any]:
    matches = [
        message
        for message in snapshot
        if message.get("role") == "tool" and message.get("name") == name
    ]
    return json.loads(matches[-1]["content"])


def test_load_catalog_sorts_and_renders_metadata_only(tmp_path: Path) -> None:
    root = tmp_path / "skills"
    _write_skill(root, "method-z", order=20, body="# Hidden Z\n")
    _write_skill(root, "method-b", order=10, body="# Hidden B\n")
    _write_skill(root, "method-a", order=10, body="# Hidden A\n")
    ignored = root / "_calibration" / "SKILL.md"
    ignored.parent.mkdir(parents=True)
    ignored.write_text("not frontmatter", encoding="utf-8")

    skills, warnings = load_catalog(root)

    assert warnings == []
    assert [skill.name for skill in skills] == [
        "method-a",
        "method-b",
        "method-z",
    ]
    assert skills[0].body == "# Hidden A\n"
    expected_hash = hashlib.sha256(skills[0].body.encode("utf-8")).hexdigest()
    assert skills[0].body_sha256 == f"sha256:{expected_hash}"

    rendered = render_catalog(skills)
    assert rendered.startswith("<available_skills>\n")
    assert "method-a （design）：A useful method." in rendered
    assert "Hidden A" not in rendered
    assert rendered.endswith("</available_skills>")


def test_load_catalog_skips_bad_files_and_name_mismatch(
    tmp_path: Path,
) -> None:
    root = tmp_path / "skills"
    _write_skill(root, "valid")
    _write_skill(root, "wrong-dir")
    wrong = root / "wrong-dir" / "SKILL.md"
    wrong.write_text(
        wrong.read_text(encoding="utf-8").replace(
            "name: wrong-dir",
            "name: different-name",
        ),
        encoding="utf-8",
    )
    broken = root / "broken" / "SKILL.md"
    broken.parent.mkdir(parents=True)
    broken.write_text("---\nname: [\n---\nbody", encoding="utf-8")

    skills, warnings = load_catalog(root)

    assert [skill.name for skill in skills] == ["valid"]
    assert len(warnings) == 2
    assert any("name 与目录名不一致" in warning for warning in warnings)
    assert any("broken/SKILL.md" in warning for warning in warnings)


def test_default_root_override_and_missing_catalog(
    tmp_path: Path,
    monkeypatch,
) -> None:
    missing = tmp_path / "missing"
    monkeypatch.setenv("SHIJIE_SKILLS_DIR", str(missing))

    assert default_skills_root() == missing
    assert load_catalog(default_skills_root()) == ([], [])
    assert render_catalog([]) == "当前没有可用的方法说明书。"


def test_skill_tool_records_hash_before_forced_propose(
    tmp_path: Path,
    monkeypatch,
) -> None:
    root = tmp_path / "skills"
    body = "# Specification\nUse the registered template.\n"
    _write_skill(
        root,
        "design-test",
        description="Runtime design method.",
        body=body,
    )
    monkeypatch.setenv("SHIJIE_SKILLS_DIR", str(root))
    task = _task(max_steps=1)
    env = _environment(tmp_path, task)
    model = RecordingClient(
        [{"name": "skill", "arguments": {"name": "design-test"}}]
    )

    claim = run_actor(env, task, model)

    entries = list(env.ledger.tail(0))
    profile_entry = next(
        entry
        for entry in entries
        if entry.event is EventType.EXEC
        and entry.payload.get("tool") == "dataset_profile"
    )
    skill_entry = next(entry for entry in entries if entry.event is EventType.SKILL)
    propose_entry = next(
        entry for entry in entries if entry.event is EventType.PROPOSE
    )
    expected_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
    assert claim.status == "archived"
    assert skill_entry.seq < propose_entry.seq
    assert skill_entry.payload == {
        "skill": "design-test",
        "sha256": f"sha256:{expected_hash}",
        "chars": len(body),
        "returned_chars": len(body),
        "truncated": False,
    }
    assert env.ledger.verify_chain().ok

    system_prompt = model.message_snapshots[0][0]["content"]
    assert "<available_skills>" in system_prompt
    assert "<dataset_profile" in system_prompt
    assert "Runtime design method." in system_prompt
    assert "Use the registered template." not in system_prompt
    assert TOOL_SCHEMAS[0]["function"]["name"] == "skill"

    match = re.search(
        r'<dataset_profile sha256="([^"]+)">\n(.*?)\n</dataset_profile>',
        system_prompt,
        re.DOTALL,
    )
    assert match is not None
    serialized = json.dumps(
        json.loads(match.group(2)),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    prompt_hash = f"sha256:{hashlib.sha256(serialized).hexdigest()}"
    assert match.group(1) == prompt_hash
    assert profile_entry.payload["sha256"] == prompt_hash


def test_unknown_skill_returns_available_names(
    tmp_path: Path,
    monkeypatch,
) -> None:
    root = tmp_path / "skills"
    _write_skill(root, "design-test")
    monkeypatch.setenv("SHIJIE_SKILLS_DIR", str(root))
    task = _task(max_steps=2)
    env = _environment(tmp_path, task)
    model = RecordingClient(
        [
            {"name": "skill", "arguments": {"name": "missing"}},
            {"name": "list_data", "arguments": {}},
        ]
    )

    run_actor(env, task, model)

    # 结果形状必须满足工具面声明的 outputSchema：required ["ok"]，error 是对象。
    # 早先这里返回 {"error": "<字符串>"} 且没有 ok，dsh 侧直接判契约违例，
    # 模型收到的是「服务结果不符合 skill 契约」而不是可执行的纠正。
    content = _tool_content(model.message_snapshots[1], "skill")
    assert content == {
        "ok": False,
        "correction": {
            "code": "unknown_skill",
            "instruction": "说明书名称不存在，请从 available 列表中重选。",
            "available": ["design-test"],
        },
    }
    assert not any(
        entry.event is EventType.SKILL for entry in env.ledger.tail(0)
    )


def test_skill_load_limit_is_six(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "skills"
    _write_skill(root, "design-test")
    monkeypatch.setenv("SHIJIE_SKILLS_DIR", str(root))
    task = _task(max_steps=8)
    env = _environment(tmp_path, task)
    calls = [
        {"name": "skill", "arguments": {"name": "design-test"}}
        for _ in range(7)
    ]
    calls.append({"name": "list_data", "arguments": {}})
    model = RecordingClient(calls)

    run_actor(env, task, model)

    content = _tool_content(model.message_snapshots[7], "skill")
    assert content["ok"] is False
    assert content["correction"]["code"] == "skill_limit_reached"
    assert content["correction"]["instruction"] == "已达上限，用你已加载的方法开工。"
    assert len(content["correction"]["loaded"]) == 6
    assert sum(
        entry.event is EventType.SKILL for entry in env.ledger.tail(0)
    ) == 6


def test_skill_body_is_truncated_in_tool_result(
    tmp_path: Path,
    monkeypatch,
) -> None:
    root = tmp_path / "skills"
    body = "x" * (MAX_SKILL_BODY_CHARS + 1)
    _write_skill(root, "design-long", body=body)
    monkeypatch.setenv("SHIJIE_SKILLS_DIR", str(root))
    task = _task(max_steps=2)
    env = _environment(tmp_path, task)
    model = RecordingClient(
        [
            {"name": "skill", "arguments": {"name": "design-long"}},
            {"name": "list_data", "arguments": {}},
        ]
    )

    run_actor(env, task, model)

    content = _tool_content(model.message_snapshots[1], "skill")
    returned = content["result"]
    assert returned.startswith("x" * MAX_SKILL_BODY_CHARS)
    assert "已截断" in returned
    skill_entry = next(
        entry for entry in env.ledger.tail(0) if entry.event is EventType.SKILL
    )
    assert skill_entry.payload["chars"] == len(body)
    assert skill_entry.payload["returned_chars"] == MAX_SKILL_BODY_CHARS
    assert skill_entry.payload["truncated"] is True


def test_bad_skill_warning_is_ledgered_and_empty_catalog_runs(
    tmp_path: Path,
    monkeypatch,
) -> None:
    root = tmp_path / "skills"
    broken = root / "broken" / "SKILL.md"
    broken.parent.mkdir(parents=True)
    broken.write_text("not frontmatter", encoding="utf-8")
    monkeypatch.setenv("SHIJIE_SKILLS_DIR", str(root))
    task = _task(max_steps=1)
    env = _environment(tmp_path, task)
    model = RecordingClient([{"name": "list_data", "arguments": {}}])

    claim = run_actor(env, task, model)

    warning = next(
        entry
        for entry in env.ledger.tail(0)
        if entry.event is EventType.EXEC
        and entry.payload.get("tool") == "load_skills"
    )
    assert claim.status == "archived"
    assert warning.payload["status"] == "warning"
    assert "broken/SKILL.md" in warning.payload["warnings"][0]
    assert "当前没有可用的方法说明书。" in model.message_snapshots[0][0][
        "content"
    ]
    assert env.ledger.verify_chain().ok


def test_actor_prompt_v7_has_no_stale_columns() -> None:
    prompt = (
        PROJECT_ROOT / "shijie" / "actor" / "prompts" / "actor_system.md"
    ).read_text(encoding="utf-8")

    assert "Actor 系统提示词 v7" in prompt
    assert "方法不写在本文件里，写在 skill 里。" in prompt
    for stale in (
        "treated_post",
        "is_soe",
        "non_tech",
        "size_tercile",
    ):
        assert stale not in prompt

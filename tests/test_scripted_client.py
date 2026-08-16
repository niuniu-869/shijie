import json
from pathlib import Path

from shijie.actor.model_client import ScriptedModelClient
from shijie.actor.tools import TOOL_SCHEMAS, tool_names


SCRIPT_PATH = (
    Path(__file__).parent / "fixtures" / "scripts" / "truth_positive_happy.yaml"
)
EXPECTED_TOOL_NAMES = {
    "skill",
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
}


def test_tool_schemas_count() -> None:
    assert len(TOOL_SCHEMAS) == 12
    assert set(tool_names()) == EXPECTED_TOOL_NAMES

    for schema in TOOL_SCHEMAS:
        assert schema["type"] == "function"
        assert schema["function"]["name"] in EXPECTED_TOOL_NAMES
        assert "parameters" in schema["function"]

    register_spec = next(
        schema["function"]
        for schema in TOOL_SCHEMAS
        if schema["function"]["name"] == "register_spec"
    )
    filter_description = register_spec["parameters"]["properties"][
        "sample_filter"
    ]["description"]
    assert "面板中存在的列" in filter_description
    assert "is_soe" in filter_description
    assert "non_tech" in filter_description


def test_script_replay_main() -> None:
    client = ScriptedModelClient(SCRIPT_PATH)

    responses = [client.chat([], TOOL_SCHEMAS) for _ in range(7)]

    assert [response.tool_call.name for response in responses] == [
        "list_data",
        "query_panel",
        "propose_claim",
        "register_spec",
        "estimate",
        "run_diagnostics",
        "finalize_claim",
    ]


def test_last_spec_id_substitution() -> None:
    client = ScriptedModelClient(SCRIPT_PATH)
    messages = [
        {
            "role": "tool",
            "name": "register_spec",
            "content": json.dumps({"spec_id": "s_known_0042"}),
        }
    ]

    for _ in range(4):
        client.chat(messages, TOOL_SCHEMAS)
    response = client.chat(messages, TOOL_SCHEMAS)

    assert response.tool_call.name == "estimate"
    assert response.tool_call.arguments["spec_id"] == "s_known_0042"
    assert response.tool_call.arguments["spec_id"] != "$LAST_SPEC_ID"


def test_feedback_switch() -> None:
    client = ScriptedModelClient(SCRIPT_PATH)
    client.chat([], TOOL_SCHEMAS)

    feedback_response = client.chat(
        [{"role": "user", "content": "FEEDBACK: 请补充识别诊断"}],
        TOOL_SCHEMAS,
    )
    next_response = client.chat([], TOOL_SCHEMAS)

    assert feedback_response.tool_call.name == "run_diagnostics"
    assert next_response.tool_call.name == "register_spec"

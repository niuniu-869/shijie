from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from shijie.actor.feedback import FEEDBACK_FORBIDDEN_TERMS
from shijie.actor.loop import run_actor
from shijie.core.schemas import (
    EffectType,
    EventType,
    TaskBundle,
    TaskPrivate,
    Track,
    TruthLabel,
)
from shijie.sandbox.executor import SubprocessExecutor
from tests.test_actor_loop import (
    SCRIPT_DIR,
    RecordingScriptedClient,
    _environment,
    _task,
)


ACTOR_FORBIDDEN_TERMS = ("track", "truth", "dgp", "oracle")


@pytest.fixture
def scripted_truth_run(tmp_path: Path) -> dict[str, Any]:
    public = _task()
    bundle = TaskBundle(
        public=public,
        private=TaskPrivate(
            task_id=public.task_id,
            track=Track.TRUTH,
            truth=TruthLabel(
                dgp_id="known_label_001",
                effect_type=EffectType.POSITIVE,
                beta=0.25,
                seed=3303,
                inject_fingerprint="sha256:" + "3" * 64,
            ),
        ),
    )
    env = _environment(tmp_path, bundle.public)
    model = RecordingScriptedClient(SCRIPT_DIR / "needs_revision.yaml")

    claim = run_actor(env, bundle.public, model, feedback_on=True)
    return {"bundle": bundle, "env": env, "model": model, "claim": claim}


def test_actor_messages_no_truth(scripted_truth_run: dict[str, Any]) -> None:
    transcript = json.dumps(
        scripted_truth_run["model"].message_snapshots,
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    ).casefold()

    assert scripted_truth_run["bundle"].private.track is Track.TRUTH
    assert scripted_truth_run["claim"].status == "archived"
    for term in ACTOR_FORBIDDEN_TERMS:
        assert term not in transcript


def test_sandbox_mount_no_oracle(tmp_path: Path) -> None:
    input_path = tmp_path / "public_input.txt"
    input_path.write_text("public data", encoding="utf-8")
    result = SubprocessExecutor().run(
        """
import os
from pathlib import Path

print(Path.cwd())
print(Path("public_input.txt").resolve())
print(os.environ["HOME"])
print(os.environ["TMPDIR"])
Path("artifact.txt").write_text("ok", encoding="utf-8")
""",
        inputs={"public_input.txt": input_path},
        timeout_s=5,
    )
    try:
        exposed_paths = [*result.stdout.splitlines(), *map(str, result.artifacts.values())]
        assert result.exit_code == 0
        assert exposed_paths
        assert all("oracle_store" not in path.casefold() for path in exposed_paths)
    finally:
        result.cleanup()


def test_feedback_no_banned_terms(scripted_truth_run: dict[str, Any]) -> None:
    payloads = [
        entry.payload
        for entry in scripted_truth_run["env"].ledger.tail(0)
        if entry.event is EventType.FEEDBACK
    ]
    serialized = json.dumps(
        payloads,
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    ).casefold()

    assert payloads
    for term in FEEDBACK_FORBIDDEN_TERMS:
        assert term not in serialized

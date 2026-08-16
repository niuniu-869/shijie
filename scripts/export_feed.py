from __future__ import annotations

"""从 runs/ 与 configs/feed_titles.yaml 导出发现瀑布流数据与任务族参数面。

规则（事实源 docs/disclosure.md「发现流口径」节；原 docs/frontend/requirements.md 已随前端删除）：
- 只收 real-track 且含 ARCHIVE 事件的 run；truth-track 校准 run 不进 feed。
- feed_titles.yaml 未登记的 run 不导出；登记但 run 缺失报错。
- 逐条核对 answer 措辞域 / verdict / n / 系数方向与 run 真实值一致，不一致非零退出。

family_schema.json 的中文标签从 shijie.taskgen.registry import，值域从任务族 YAML 读，
禁止手抄硬编码，防止与真实任务生成器漂移。
"""

import json
import math
import sys
from pathlib import Path
from typing import Any

import yaml

from shijie.taskgen.registry import (  # 中文标签唯一事实源，禁止手抄
    _CONCEPT_LABELS,
    _INDUSTRY_LABELS,
    _OUTCOME_LABELS,
    _OWNERSHIP_LABELS,
    _SIZE_LABELS,
    _integer_values,
    _parse_enum,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RUNS_DIR = PROJECT_ROOT / "runs"
TITLES_PATH = PROJECT_ROOT / "configs" / "feed_titles.yaml"
FAMILY_PATH = PROJECT_ROOT / "tasks" / "families" / "policy_concept_adoption.yaml"
STATIC_DATA = PROJECT_ROOT / "shijie" / "demo" / "static" / "data"
FEED_PATH = STATIC_DATA / "findings_feed.json"
FAMILY_SCHEMA_PATH = STATIC_DATA / "family_schema.json"

# 措辞红线（docs/disclosure.md「发现流口径」节）：每种真实裁决禁止出现的越界措辞。
# 校验基于真实 verdict：answer 命中禁止子串即非零退出，无法用改文案规避。
_FORBIDDEN_BY_VERDICT: dict[str, tuple[str, ...]] = {
    "null": (
        "显著上升", "显著提升", "显著推动", "明显推动", "显著增长",
        "大幅上升", "成功推动", "已经落地", "跟上了",
        "不升反降", "显著下降", "明显下降",
    ),
    "cannot_identify": (
        "显著上升", "显著提升", "显著下降", "不升反降",
        "跟上了", "已经落地", "谈得多", "行动没跟上",
    ),
    "sig_pos": (
        "未见显著变化", "没有变化", "答不了", "无法回答",
        "不升反降", "显著下降", "行动没跟上",
    ),
    "sig_neg": (
        "未见显著变化", "答不了", "无法回答",
        "显著上升", "显著提升", "跟上了",
    ),
    "conditional": (),
}

JsonObject = dict[str, Any]


class FeedError(RuntimeError):
    """feed 无法由 run 账本可靠导出，或文案与真实裁决冲突。"""


def _mapping(value: Any, location: str) -> JsonObject:
    if not isinstance(value, dict):
        raise FeedError(f"{location} 必须是对象")
    return value


def _load_ledger(run_id: str) -> list[JsonObject]:
    path = RUNS_DIR / run_id / "ledger.jsonl"
    if not path.is_file():
        raise FeedError(f"登记的 run 缺失账本：{run_id}（{path} 不存在）")
    entries: list[JsonObject] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            entries.append(_mapping(json.loads(line), f"{run_id} 账本第 {line_number} 行"))
        except json.JSONDecodeError as exc:
            raise FeedError(f"{run_id} 账本第 {line_number} 行不是有效 JSON：{exc}") from exc
    if not entries:
        raise FeedError(f"{run_id} 账本为空")
    return entries


def _events(entries: list[JsonObject], event: str) -> list[JsonObject]:
    return [entry for entry in entries if entry.get("event") == event]


def _only(items: list[Any], location: str) -> Any:
    if len(items) != 1:
        raise FeedError(f"{location} 应恰有一项，实际 {len(items)} 项")
    return items[0]


def _run_facts(run_id: str) -> JsonObject:
    """从 run 账本抽取 feed 需要的真实事实：real-track、含 ARCHIVE、verdict、n、beta。"""
    entries = _load_ledger(run_id)
    if not _events(entries, "ARCHIVE"):
        raise FeedError(f"{run_id} 无 ARCHIVE 事件，未归档不进 feed")

    verdict_entry = _only(_events(entries, "VERDICT"), f"{run_id} VERDICT")
    verdict = _mapping(
        _mapping(verdict_entry.get("payload"), "VERDICT.payload").get("verdict"),
        "VERDICT.payload.verdict",
    )
    if verdict.get("track") != "real":
        raise FeedError(f"{run_id} 是 {verdict.get('track')}-track，truth-track 不进 feed")

    claim = _mapping(
        _mapping(
            _only(_events(entries, "COMPILE"), f"{run_id} COMPILE").get("payload"),
            "COMPILE.payload",
        ).get("claim"),
        "COMPILE.payload.claim",
    )
    result = _mapping(claim.get("result"), "COMPILE.claim.result")
    verdict_value = result.get("verdict_value")
    if not isinstance(verdict_value, str):
        raise FeedError(f"{run_id} 的 verdict_value 缺失")
    if verdict_value not in _FORBIDDEN_BY_VERDICT:
        raise FeedError(f"{run_id} 出现未知 verdict_value：{verdict_value}")

    params = _mapping(claim.get("params_public") or _task_params(entries), "任务参数")
    concept = params.get("concept")
    outcome_layer = params.get("outcome_layer")
    if not isinstance(concept, str) or concept not in _CONCEPT_LABELS:
        raise FeedError(f"{run_id} 的 concept 无效：{concept!r}")

    n, beta = _main_estimate(entries, claim)
    return {
        "run_id": run_id,
        "verdict": verdict_value,
        "n": n,
        "beta": beta,
        "concept": concept,
        "outcome_layer": outcome_layer,
    }


def _task_params(entries: list[JsonObject]) -> JsonObject:
    issued = _only(_events(entries, "TASK_ISSUED"), "TASK_ISSUED")
    payload = _mapping(issued.get("payload"), "TASK_ISSUED.payload")
    task = _mapping(payload.get("task"), "TASK_ISSUED.payload.task")
    return _mapping(task.get("params"), "task.params")


def _main_estimate(entries: list[JsonObject], claim: JsonObject) -> tuple[int | None, float | None]:
    spec_id = claim.get("main_spec_id")
    if not isinstance(spec_id, str) or not spec_id:
        return None, None  # 弃权/无主规格：n 与方向留空
    matched: list[JsonObject] = []
    for entry in _events(entries, "ESTIMATE"):
        result = _mapping(entry.get("payload"), "ESTIMATE.payload").get("result")
        if (
            isinstance(result, dict)
            and result.get("spec_id") == spec_id
            and all(field in result for field in ("beta", "se", "p", "n"))
        ):
            matched.append(result)
    if not matched:
        return None, None
    recorded = matched[-1]  # 取最后一次（进入结论的）主估计
    n = recorded.get("n")
    beta = recorded.get("beta")
    if isinstance(n, bool) or not isinstance(n, int):
        raise FeedError(f"主估计 n 无效：{n!r}")
    if isinstance(beta, bool) or not isinstance(beta, (int, float)) or not math.isfinite(beta):
        raise FeedError(f"主估计 beta 无效：{beta!r}")
    return n, float(beta)


def _check_wording(run_id: str, verdict: str, answer: str, beta: float | None) -> None:
    """不可规避校验：answer 越出真实裁决允许措辞域即非零退出。"""
    if not answer.strip():
        raise FeedError(f"{run_id} 的 answer 为空")
    for banned in _FORBIDDEN_BY_VERDICT[verdict]:
        if banned in answer:
            raise FeedError(
                f"{run_id} 文案与真实裁决冲突：verdict={verdict} 的 answer "
                f"不得出现「{banned}」（answer={answer!r}）"
            )
    # 系数方向一致性：正/负效应的 beta 符号必须与措辞一致。
    if verdict == "sig_pos" and beta is not None and beta <= 0:
        raise FeedError(f"{run_id} verdict=sig_pos 但主估计 beta={beta} 非正，方向不一致")
    if verdict == "sig_neg" and beta is not None and beta >= 0:
        raise FeedError(f"{run_id} verdict=sig_neg 但主估计 beta={beta} 非负，方向不一致")


def _build_item(run_id: str, entry: JsonObject, facts: JsonObject) -> JsonObject:
    if not isinstance(entry, dict):
        raise FeedError(f"{run_id} 的 titles 条目必须是对象")
    question = entry.get("question")
    answer = entry.get("answer")
    if not isinstance(question, str) or not question.strip():
        raise FeedError(f"{run_id} 的 question 缺失")
    if not isinstance(answer, str):
        raise FeedError(f"{run_id} 的 answer 缺失")
    _check_wording(run_id, facts["verdict"], answer, facts["beta"])
    featured = bool(entry.get("featured", False))
    return {
        "run_id": run_id,
        "question": question,
        "answer": answer,
        "topic": facts["concept"],
        "verdict": facts["verdict"],
        "n": facts["n"],
        "featured": featured,
        "cover": f"img/feed/{run_id}.png",
        "params": {
            "concept": facts["concept"],
            "outcome_layer": facts["outcome_layer"],
        },
    }


def _batch_label(value: str) -> str:
    if value == "all_batches":
        return "全部政策批次"
    return value.replace("batch_", "") + " 年批次"


def _enum_field(values: list[str], labels: dict[str, str], default: str | None = None) -> JsonObject:
    missing = [value for value in values if value not in labels]
    if missing:
        raise FeedError(f"registry 标签缺失：{missing}")
    field: JsonObject = {"values": list(values), "labels": {v: labels[v] for v in values}}
    if default is not None:
        if default not in values:
            raise FeedError(f"默认值 {default} 不在取值域内")
        field["default"] = default
    return field


def _family_schema() -> JsonObject:
    family = yaml.safe_load(FAMILY_PATH.read_text(encoding="utf-8"))
    params = family["params"]
    subgroup = params["subgroup"]["fields"]
    window = params["window"]["fields"]
    pre = _integer_values(window["pre_years"])
    post = _integer_values(window["post_years"])
    batches = params["policy_batch"]["values"]
    return {
        "family_id": family["family_id"],
        "title": family["title"],
        "concept": _enum_field(params["concept"]["values"], _CONCEPT_LABELS),
        "outcome_layer": _enum_field(params["outcome_layer"]["values"], _OUTCOME_LABELS),
        "policy_batch": {
            "values": list(batches),
            "default": "batch_2020",
            "labels": {value: _batch_label(value) for value in batches},
        },
        "window": {
            "pre_years": {"min": min(pre), "max": max(pre), "default": 3},
            "post_years": {"min": min(post), "max": max(post), "default": 3},
        },
        "subgroup": {
            "industry_scope": _enum_field(
                _parse_enum(subgroup["industry_scope"]), _INDUSTRY_LABELS, "all"
            ),
            "size_tercile": _enum_field(
                _parse_enum(subgroup["size_tercile"]), _SIZE_LABELS, "all"
            ),
            "ownership": _enum_field(
                _parse_enum(subgroup["ownership"]), _OWNERSHIP_LABELS, "all"
            ),
        },
    }


def _load_titles() -> dict[str, JsonObject]:
    if not TITLES_PATH.is_file():
        raise FeedError(f"缺少标题源：{TITLES_PATH}")
    payload = yaml.safe_load(TITLES_PATH.read_text(encoding="utf-8")) or {}
    if not isinstance(payload, dict):
        raise FeedError("feed_titles.yaml 顶层必须是 run_id -> 条目 的映射")
    return payload


def build_feed() -> JsonObject:
    titles = _load_titles()
    items: list[JsonObject] = []
    for run_id, entry in titles.items():
        facts = _run_facts(run_id)
        items.append(_build_item(run_id, entry, facts))
    # featured 优先、其余按 run_id 稳定排序，保证导出确定性。
    items.sort(key=lambda item: (not item["featured"], item["run_id"]))
    return {"generated_by": "scripts/export_feed.py", "items": items}


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def export() -> tuple[JsonObject, JsonObject]:
    feed = build_feed()
    schema = _family_schema()
    _write_json(FEED_PATH, feed)
    _write_json(FAMILY_SCHEMA_PATH, schema)
    return feed, schema


def main() -> int:
    try:
        feed, schema = export()
    except Exception as exc:  # 所有导出失败都给出原因并非零退出
        print(f"导出失败：{exc}", file=sys.stderr)
        return 1
    verdicts: dict[str, int] = {}
    for item in feed["items"]:
        verdicts[item["verdict"]] = verdicts.get(item["verdict"], 0) + 1
    print(f"feed 条目：{len(feed['items'])}")
    print("verdict 分布：" + json.dumps(verdicts, ensure_ascii=False))
    print(f"family_schema concept 值：{schema['concept']['values']}")
    for path in (FEED_PATH, FAMILY_SCHEMA_PATH):
        print(f"已写出：{path.relative_to(PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

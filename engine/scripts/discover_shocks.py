#!/usr/bin/env python3
"""Run the dsh shock-discovery workflow or its fixed offline dry run."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

import pandas as pd


REPO_ROOT = Path(__file__).resolve().parents[2]
DSH_ROOT = Path(os.environ.get("DSH_ROOT", str(REPO_ROOT.parent / "dsh")))
SDK_SRC = DSH_ROOT / "python" / "sdk" / "src"
RUNTIME_BIN = DSH_ROOT / "packages" / "examples" / "jsonrpc-demo" / "lib" / "bin.js"
DEFAULT_CONFIG = REPO_ROOT / "engine" / "configs" / "discovery.cordis.yml"
EXPECTED_DISCOVERY_TOOLS = {
    "bash",
    "read",
    "write",
    "edit",
    "list_data",
    "query_panel",
    "read_documents",
    "skill",
    "web_search",
    "web_fetch",
}
MODEL_INPUT_FORBIDDEN = ("track", "truth", "dgp", "oracle")
MODEL_ROWS_PER_PHRASE = 12
MAX_MODEL_CANDIDATES = 600

sys.path.insert(0, str(REPO_ROOT))

from shijie.discovery.acquire import (  # noqa: E402
    SourceSnapshot,
    StagedAcquisition,
    finalize_acquisition,
    stage_raw_sources,
)
from shijie.discovery.candidates import CANDIDATE_COLUMNS  # noqa: E402
from shijie.discovery.gates import GateDecision, evaluate_policy_map  # noqa: E402


OUTPUT_COLUMNS = [
    "policy_name",
    "city_normalized",
    "raw_phrase",
    "first_year_text",
    "stated_year",
    "first_year_official",
    "year_mismatch",
    "batch",
    "coverage_city_count",
    "official_year_city_count",
    "sentence",
    "doc_id",
    "char_offset",
    "official_source",
    "official_source_id",
    "official_source_sha256",
    "passes_all_gates",
    "gate_failures_json",
]
GATE_COLUMNS = [
    "policy_name",
    "passed",
    "distinct_cities",
    "official_year_city_count",
    "distinct_official_years",
    "verified_official_records",
    "total_records",
    "failures_json",
]


def _canonical_sha256(value: Mapping[str, Any]) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _iso_time(value: Any) -> str:
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value / 1000, tz=UTC).isoformat()
    return datetime.now(UTC).isoformat()


def _parse_arguments(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
    raise ValueError(f"工具 arguments 不是对象: {value!r}")


def _tool_calls(events: Sequence[Mapping[str, Any]], name: str) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    for event in events:
        if event.get("type") != "tool/call":
            continue
        data = event.get("data")
        if not isinstance(data, dict) or data.get("name") != name:
            continue
        call_id = data.get("callId")
        if not isinstance(call_id, str) or not call_id:
            raise ValueError(f"{name} tool/call 缺少 callId")
        calls.append(
            {
                "call_id": call_id,
                "seq": event.get("seq"),
                "arguments": _parse_arguments(data.get("arguments")),
            }
        )
    return calls


def _result_call_id(data: Mapping[str, Any]) -> str | None:
    message = data.get("message")
    if not isinstance(message, dict):
        return None
    source = message.get("source")
    if not isinstance(source, dict):
        return None
    call_id = source.get("callId")
    return call_id if isinstance(call_id, str) else None


def _tool_result(
    events: Sequence[Mapping[str, Any]],
    call_id: str,
) -> Mapping[str, Any]:
    for event in events:
        if event.get("type") != "tool/result":
            continue
        data = event.get("data")
        if isinstance(data, dict) and _result_call_id(data) == call_id:
            return event
    raise ValueError(f"找不到 callId={call_id} 的 tool/result")


def _text_leaves(value: Any) -> list[str]:
    if isinstance(value, dict):
        if value.get("type") == "text" and isinstance(value.get("text"), str):
            return [value["text"]]
        leaves: list[str] = []
        for child in value.values():
            leaves.extend(_text_leaves(child))
        return leaves
    if isinstance(value, list):
        leaves = []
        for child in value:
            leaves.extend(_text_leaves(child))
        return leaves
    return []


def _web_fetch_snapshots(events: Sequence[Mapping[str, Any]]) -> list[SourceSnapshot]:
    snapshots: list[SourceSnapshot] = []
    for call in _tool_calls(events, "web_fetch"):
        requested_url = call["arguments"].get("url")
        if not isinstance(requested_url, str):
            raise ValueError("web_fetch arguments 缺少 url")
        event = _tool_result(events, call["call_id"])
        data = event.get("data")
        if not isinstance(data, dict):
            raise ValueError("web_fetch tool/result data 不是对象")
        leaves = _text_leaves(data.get("message"))
        if len(leaves) != 1:
            raise ValueError(
                f"web_fetch callId={call['call_id']} 文本块数量为 {len(leaves)}，要求 1"
            )
        meta = data.get("meta")
        resolved_url = meta.get("url") if isinstance(meta, dict) else None
        status_code = meta.get("statusCode") if isinstance(meta, dict) else None
        truncated = meta.get("truncated") if isinstance(meta, dict) else None
        snapshots.append(
            SourceSnapshot(
                url=requested_url,
                resolved_url=resolved_url if isinstance(resolved_url, str) else None,
                content=leaves[0].encode("utf-8"),
                fetched_at=_iso_time(event.get("time")),
                status_code=status_code if isinstance(status_code, int) else None,
                truncated=truncated if isinstance(truncated, bool) else None,
            )
        )
    return snapshots


def _web_search_evidence(events: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for call in _tool_calls(events, "web_search"):
        event = _tool_result(events, call["call_id"])
        data = event.get("data")
        meta = data.get("meta") if isinstance(data, dict) else None
        sources = meta.get("sources") if isinstance(meta, dict) else None
        if not isinstance(sources, list) or not all(
            isinstance(source, dict) and isinstance(source.get("url"), str)
            for source in sources
        ):
            raise ValueError("web_search tool/result 缺少结构化 meta.sources")
        for source in sources:
            records.append(
                {
                    "call_id": call["call_id"],
                    "query": call["arguments"].get("query"),
                    "url": source["url"],
                    "sha256": _canonical_sha256(source),
                    "fetched_at": _iso_time(event.get("time")),
                    "result": source,
                }
            )
    return records


def _validate_runtime_headers(events: Sequence[Mapping[str, Any]]) -> None:
    headers = [event for event in events if event.get("type") == "request/header"]
    if not headers:
        raise ValueError("会话没有 request/header")
    for event in headers:
        data = event.get("data")
        header = data.get("header") if isinstance(data, dict) else None
        if not isinstance(header, dict):
            raise ValueError("request/header 缺少 data.header")
        tools = header.get("tools")
        names = (
            [
                tool.get("name")
                for tool in tools
                if isinstance(tool, dict) and isinstance(tool.get("name"), str)
            ]
            if isinstance(tools, list)
            else []
        )
        if set(names) != EXPECTED_DISCOVERY_TOOLS or len(names) != len(
            EXPECTED_DISCOVERY_TOOLS
        ):
            raise ValueError(
                f"seq={event.get('seq', '?')} 工具面不是规定的 10 个: {names}"
            )
        if "<available_skills>" not in str(header.get("system", "")):
            raise ValueError(
                f"seq={event.get('seq', '?')} system 缺少 <available_skills>"
            )


def _session_log(session_root: Path, session_id: str) -> Path:
    matches = [
        path
        for path in session_root.rglob("session.jsonl")
        if session_id in str(path.parent)
    ]
    if len(matches) != 1:
        raise ValueError(
            f"session_id={session_id} 对应的 session.jsonl 数量为 {len(matches)}"
        )
    return matches[0]


def _load_candidates(path: Path) -> pd.DataFrame:
    suffix = path.suffix.lower()
    if suffix == ".parquet":
        frame = pd.read_parquet(path)
    elif suffix == ".csv":
        frame = pd.read_csv(path)
    elif suffix in {".jsonl", ".ndjson"}:
        frame = pd.read_json(path, lines=True)
    elif suffix == ".json":
        frame = pd.read_json(path)
    else:
        raise ValueError("候选表仅支持 .parquet、.csv、.jsonl、.ndjson 或 .json")

    required = set(CANDIDATE_COLUMNS) - {"candidate_id", "phrase_offset"}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"候选表缺少字段: {missing}")
    if "phrase_offset" not in frame.columns:
        frame["phrase_offset"] = 0
    if "candidate_id" not in frame.columns:
        frame["candidate_id"] = [
            "cand_"
            + hashlib.sha256(
                "\n".join(
                    [
                        str(row.doc_id),
                        str(row.char_offset),
                        str(row.phrase_offset),
                        str(row.raw_phrase),
                    ]
                ).encode("utf-8")
            ).hexdigest()[:20]
            for row in frame.itertuples(index=False)
        ]
    if frame["candidate_id"].isna().any() or frame["candidate_id"].duplicated().any():
        raise ValueError("candidate_id 必须非空且唯一")
    return frame[CANDIDATE_COLUMNS].copy()


def _select_model_candidates(frame: pd.DataFrame, max_policies: int) -> pd.DataFrame:
    ranking = (
        frame.groupby("raw_phrase", dropna=False)
        .agg(
            distinct_cities=("city_normalized", "nunique"),
            mentions=("candidate_id", "size"),
        )
        .reset_index()
        .sort_values(
            ["distinct_cities", "mentions", "raw_phrase"],
            ascending=[False, False, True],
            kind="stable",
        )
    )
    selected_parts: list[pd.DataFrame] = []
    for raw_phrase in ranking.head(max_policies * 4)["raw_phrase"]:
        rows = frame.loc[frame["raw_phrase"] == raw_phrase].sort_values(
            ["report_year", "city_normalized", "candidate_id"],
            kind="stable",
        )
        selected_parts.append(
            rows.drop_duplicates("city_normalized").head(MODEL_ROWS_PER_PHRASE)
        )
    if not selected_parts:
        return frame.head(0).copy()
    return pd.concat(selected_parts, ignore_index=True).head(MAX_MODEL_CANDIDATES)


def _assert_model_input_clean(text: str) -> None:
    lowered = text.lower()
    hits = [word for word in MODEL_INPUT_FORBIDDEN if word in lowered]
    if hits:
        raise ValueError(f"候选材料含禁止进入模型输入的词: {hits}")


def _model_prompt(candidates: pd.DataFrame, max_policies: int) -> str:
    model_columns = [
        "raw_phrase",
        "city_normalized",
        "report_year",
        "stated_year",
        "sentence",
        "doc_id",
        "char_offset",
    ]
    payload = json.loads(
        candidates[model_columns].to_json(orient="records", force_ascii=False)
    )
    candidate_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    prompt = f"""你负责从政府工作报告候选中命名并核实可用于城市分批处理的政策。

最多返回 {max_policies} 个政策。必须先用 web_search 找主管部门或政府公开的批次名单，
再对每个采用的 official_source 调用 web_fetch。不要凭报告中的年份推断官方年份。
候选记录只是识别样本；程序会在你返回后用完整候选表确定性展开全部城市。
不要返回 candidate_id 或 assignments，不要逐条复述候选城市。你的核心任务是把边界切错、
简称不同但属于同一政策的 raw_phrase 归并到同一个 raw_phrases 数组。

raw_phrases 必须逐字取自下列候选。first_year_official_by_city 与 batch_by_city
只记录官方批次名单明确点名的城市，键使用 city_normalized。只有官方文件明确说明该政策
整体采用统一起始年时，才填写 default_first_year_official；否则填 null。找不到公开的
官方批次名单或无法从名单核实官方年份，就不要返回该政策，宁可少返回。

最终响应只能是 JSON 对象，不要代码围栏，不要解释：
{{"policies":[{{"policy_name":"政策全名","raw_phrases":["候选短语甲","候选短语乙"],"official_source":"https://...","first_year_official_by_city":{{"临沂":2009}},"default_first_year_official":null,"batch_by_city":{{"临沂":"第一批"}}}}]}}

候选记录：
{candidate_json}
"""
    _assert_model_input_clean(prompt)
    return prompt


def _parse_json_response(response: str) -> dict[str, Any]:
    stripped = response.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", stripped, re.DOTALL)
    if fenced is not None:
        stripped = fenced.group(1)
    elif not stripped.startswith("{"):
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("模型最终响应没有 JSON 对象")
        stripped = stripped[start : end + 1]
    payload = json.loads(stripped)
    if not isinstance(payload, dict):
        raise ValueError("模型最终 JSON 顶层必须是对象")
    return payload


def _snapshot_evidence_index(
    staged: StagedAcquisition,
) -> dict[str, Mapping[str, Any]]:
    index: dict[str, Mapping[str, Any]] = {}
    for record in staged.evidence:
        for url in (record.get("url"), record.get("resolved_url")):
            if isinstance(url, str) and url:
                index[url] = record
    return index


def _optional_int(value: Any, *, field: str) -> int | None:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field} 必须是整数或 null")
    parsed = int(value)
    if parsed < 1900 or parsed > 2100:
        raise ValueError(f"{field} 超出合理年份范围: {parsed}")
    return parsed


def _string_key_mapping(value: Any, *, field: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{field} 必须是对象")
    parsed: dict[str, Any] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError(f"{field} 的键必须是非空城市名")
        parsed[key.strip()] = item
    return parsed


def _rows_from_payload(
    payload: Mapping[str, Any],
    candidates: pd.DataFrame,
    staged: StagedAcquisition,
    *,
    max_policies: int,
) -> pd.DataFrame:
    policies = payload.get("policies")
    if not isinstance(policies, list):
        raise ValueError("模型 JSON 缺少 policies 数组")
    if len(policies) > max_policies:
        raise ValueError(f"模型返回 {len(policies)} 个政策，超过 --max-policies")

    available_phrases = {
        str(value) for value in candidates["raw_phrase"].dropna().tolist()
    }
    snapshot_evidence = _snapshot_evidence_index(staged)
    expanded_rows: list[dict[str, Any]] = []
    seen_policy_names: set[str] = set()
    claimed_phrases: set[str] = set()
    for policy in policies:
        if not isinstance(policy, dict):
            raise ValueError("policies 元素必须是对象")
        policy_name = policy.get("policy_name")
        if not isinstance(policy_name, str) or not policy_name.strip():
            raise ValueError("policy_name 必须是非空字符串")
        normalized_policy_name = policy_name.strip()
        if normalized_policy_name in seen_policy_names:
            raise ValueError(f"policy_name 重复: {normalized_policy_name}")
        seen_policy_names.add(normalized_policy_name)

        raw_phrases = policy.get("raw_phrases")
        if not isinstance(raw_phrases, list) or not raw_phrases:
            raise ValueError(f"{normalized_policy_name} 缺少非空 raw_phrases 数组")
        if not all(isinstance(value, str) and value.strip() for value in raw_phrases):
            raise ValueError(f"{normalized_policy_name} 的 raw_phrases 必须全是非空字符串")
        normalized_phrases = list(raw_phrases)
        if len(set(normalized_phrases)) != len(normalized_phrases):
            raise ValueError(f"{normalized_policy_name} 的 raw_phrases 有重复")
        unknown_phrases = sorted(set(normalized_phrases) - available_phrases)
        if unknown_phrases:
            raise ValueError(
                f"{normalized_policy_name} 引用了候选表中不存在的 raw_phrases: "
                f"{unknown_phrases}"
            )
        overlaps = sorted(set(normalized_phrases) & claimed_phrases)
        if overlaps:
            raise ValueError(f"raw_phrases 被多个政策重复归并: {overlaps}")
        claimed_phrases.update(normalized_phrases)

        official_source = policy.get("official_source")
        official_source = (
            official_source.strip() if isinstance(official_source, str) else ""
        )
        evidence = snapshot_evidence.get(official_source, {})
        official_year_by_city = {
            city: _optional_int(value, field=f"first_year_official_by_city[{city}]")
            for city, value in _string_key_mapping(
                policy.get("first_year_official_by_city"),
                field="first_year_official_by_city",
            ).items()
        }
        default_official_year = _optional_int(
            policy.get("default_first_year_official"),
            field="default_first_year_official",
        )
        batch_by_city_raw = _string_key_mapping(
            policy.get("batch_by_city"),
            field="batch_by_city",
        )
        batch_by_city: dict[str, str] = {}
        for city, value in batch_by_city_raw.items():
            if value is not None and not isinstance(value, str):
                raise ValueError(f"batch_by_city[{city}] 必须是字符串或 null")
            batch_by_city[city] = value.strip() if isinstance(value, str) else ""

        matched = candidates.loc[
            candidates["raw_phrase"].astype(str).isin(normalized_phrases)
        ]
        for source in matched.to_dict(orient="records"):
            city = str(source["city_normalized"])
            official_year = (
                official_year_by_city[city]
                if city in official_year_by_city
                else default_official_year
            )
            expanded_rows.append(
                {
                    "policy_name": normalized_policy_name,
                    "city_normalized": city,
                    "raw_phrase": str(source["raw_phrase"]),
                    "report_year": int(source["report_year"]),
                    "stated_year": _optional_int(
                        source["stated_year"],
                        field="stated_year",
                    ),
                    "first_year_official": official_year,
                    "batch": batch_by_city.get(city, ""),
                    "sentence": str(source["sentence"]),
                    "doc_id": str(source["doc_id"]),
                    "char_offset": int(source["char_offset"]),
                    "official_source": official_source,
                    "official_source_id": str(evidence.get("source_id") or ""),
                    "official_source_sha256": str(evidence.get("sha256") or ""),
                }
            )

    if not expanded_rows:
        return pd.DataFrame(columns=OUTPUT_COLUMNS[:-2])

    collapsed: list[dict[str, Any]] = []
    expanded_frame = pd.DataFrame.from_records(expanded_rows)
    for (policy_name, city), group in expanded_frame.groupby(
        ["policy_name", "city_normalized"],
        sort=True,
    ):
        ordered = group.sort_values(
            ["report_year", "doc_id", "char_offset"],
            kind="stable",
        )
        first = ordered.iloc[0]
        for field in (
            "first_year_official",
            "batch",
            "official_source",
            "official_source_id",
            "official_source_sha256",
        ):
            values = {
                value
                for value in ordered[field].tolist()
                if value is not None and not pd.isna(value) and value != ""
            }
            if len(values) > 1:
                raise ValueError(f"{policy_name}/{city} 的 {field} 相互冲突: {values}")
        official_year = _optional_int(
            next(
                (
                    value
                    for value in ordered["first_year_official"].tolist()
                    if value is not None and not pd.isna(value)
                ),
                None,
            ),
            field="first_year_official",
        )
        first_year_text = int(ordered["report_year"].min())
        collapsed.append(
            {
                "policy_name": policy_name,
                "city_normalized": city,
                "raw_phrase": str(first["raw_phrase"]),
                "first_year_text": first_year_text,
                "stated_year": _optional_int(first["stated_year"], field="stated_year"),
                "first_year_official": official_year,
                "year_mismatch": (
                    official_year is not None and first_year_text != official_year
                ),
                "batch": next(
                    (value for value in ordered["batch"].tolist() if value),
                    "",
                ),
                "sentence": str(first["sentence"]),
                "doc_id": str(first["doc_id"]),
                "char_offset": int(first["char_offset"]),
                "official_source": next(
                    (value for value in ordered["official_source"].tolist() if value),
                    "",
                ),
                "official_source_id": next(
                    (
                        value
                        for value in ordered["official_source_id"].tolist()
                        if value
                    ),
                    "",
                ),
                "official_source_sha256": next(
                    (
                        value
                        for value in ordered["official_source_sha256"].tolist()
                        if value
                    ),
                    "",
                ),
            }
        )

    frame = pd.DataFrame.from_records(collapsed)
    coverage = frame.groupby("policy_name")["city_normalized"].nunique()
    frame["coverage_city_count"] = frame["policy_name"].map(coverage).astype(int)
    official_year_cities = (
        frame.loc[frame["first_year_official"].notna()]
        .groupby("policy_name")["city_normalized"]
        .nunique()
    )
    frame["official_year_city_count"] = (
        frame["policy_name"].map(official_year_cities).fillna(0).astype(int)
    )
    frame["stated_year"] = pd.array(frame["stated_year"], dtype="Int64")
    frame["first_year_official"] = pd.array(
        frame["first_year_official"],
        dtype="Int64",
    )
    return frame


def _policy_map(frame: pd.DataFrame) -> dict[str, list[dict[str, Any]]]:
    mapping: dict[str, list[dict[str, Any]]] = {}
    for policy_name, group in frame.groupby("policy_name", sort=True):
        rows: list[dict[str, Any]] = []
        for record in group.to_dict(orient="records"):
            year = record.get("first_year_official")
            if year is not None and not pd.isna(year):
                record["first_year_official"] = int(year)
            else:
                record["first_year_official"] = None
            rows.append(record)
        mapping[str(policy_name)] = rows
    return mapping


def _attach_gate_results(
    frame: pd.DataFrame,
    staged: StagedAcquisition,
) -> tuple[pd.DataFrame, dict[str, GateDecision]]:
    decisions = evaluate_policy_map(_policy_map(frame), staged.root)
    passed = {name: decision.passed for name, decision in decisions.items()}
    failures = {
        name: json.dumps(
            [failure.as_dict() for failure in decision.failures],
            ensure_ascii=False,
            sort_keys=True,
        )
        for name, decision in decisions.items()
    }
    result = frame.copy()
    result["passes_all_gates"] = result["policy_name"].map(passed).fillna(False)
    result["gate_failures_json"] = result["policy_name"].map(failures).fillna("[]")
    return result[OUTPUT_COLUMNS], decisions


def _gate_frame(decisions: Mapping[str, GateDecision]) -> pd.DataFrame:
    rows = [
        {
            "policy_name": name,
            "passed": decision.passed,
            "distinct_cities": decision.distinct_cities,
            "official_year_city_count": decision.official_year_city_count,
            "distinct_official_years": decision.distinct_official_years,
            "verified_official_records": decision.verified_official_records,
            "total_records": decision.total_records,
            "failures_json": json.dumps(
                [failure.as_dict() for failure in decision.failures],
                ensure_ascii=False,
                sort_keys=True,
            ),
        }
        for name, decision in sorted(decisions.items())
    ]
    return pd.DataFrame.from_records(rows, columns=GATE_COLUMNS)


def _tables(
    rows: pd.DataFrame,
    decisions: Mapping[str, GateDecision],
) -> dict[str, tuple[pd.DataFrame, Sequence[str]]]:
    differences = rows.loc[rows["year_mismatch"].fillna(False).astype(bool)].copy()
    return {
        "discovered_shocks": (rows, ["policy_name", "city_normalized"]),
        "year_differences": (
            differences,
            ["policy_name", "city_normalized"],
        ),
        "gate_results": (_gate_frame(decisions), ["policy_name"]),
    }


def _new_acquisition_id(kind: str) -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    suffix = hashlib.sha256(f"{kind}:{timestamp}".encode("utf-8")).hexdigest()[:8]
    return f"shock_discovery_{timestamp}_{suffix}"


def _dry_fixture() -> tuple[pd.DataFrame, dict[str, Any], list[SourceSnapshot]]:
    fetched_at = "2026-08-10T00:00:00+00:00"
    official_source = "https://example.gov.cn/policy/all-batches"
    snapshots = [
        SourceSnapshot(
            url=official_source,
            content=b"fixed offline fixture: all official batches\n",
            fetched_at=fetched_at,
            status_code=200,
            truncated=False,
        )
    ]

    candidates: list[dict[str, Any]] = []
    official_year_by_city: dict[str, int] = {}
    batch_by_city: dict[str, str] = {}
    official_years = (2012, 2013, 2014)
    for index in range(30):
        official_year = official_years[index // 10]
        report_year = 2015 if index == 0 else official_year
        candidate_id = f"cand_dry_{index + 1:02d}"
        city = f"测试城{index + 1:02d}"
        candidates.append(
            {
                "candidate_id": candidate_id,
                "raw_phrase": "固定干跑试点",
                "city_normalized": city,
                "report_year": report_year,
                "stated_year": official_year,
                "sentence": f"本市于{official_year}年度获批固定干跑试点。",
                "doc_id": f"gov:{city}:{report_year}",
                "char_offset": 0,
                "phrase_offset": 10,
            }
        )
        official_year_by_city[city] = official_year
        batch_by_city[city] = f"第{index // 10 + 1}批"
    return (
        pd.DataFrame.from_records(candidates, columns=CANDIDATE_COLUMNS),
        {
            "policies": [
                {
                    "policy_name": "固定干跑试点",
                    "raw_phrases": ["固定干跑试点"],
                    "official_source": official_source,
                    "first_year_official_by_city": official_year_by_city,
                    "default_first_year_official": None,
                    "batch_by_city": batch_by_city,
                }
            ]
        },
        snapshots,
    )


def _known_defects(dry_run: bool) -> list[dict[str, Any]]:
    if dry_run:
        return [
            {
                "code": "dry_run_fixture",
                "description": "全部网页与政策行均为固定离线夹具，不是现实政策证据。",
                "scope": "整个 acquisition",
                "impact": "只能验证落库、双年份和门槛链路，不能用于研究。",
                "checks_performed": [
                    "manifest dry_run=true",
                    "固定 30 城市与 3 个批次年",
                ],
            }
        ]
    return [
        {
            "code": "candidate_phrase_window",
            "description": "候选短语来自固定字符窗，边界可能切错，政策名由模型归并。",
            "scope": "raw_phrase",
            "impact": "候选池可含噪声，晋级前仍需独立复核命名。",
            "checks_performed": [
                "固定垃圾前缀过滤",
                "保留原句与字符偏移",
                "按 raw_phrases 回完整候选表确定性展开城市",
            ],
        },
        {
            "code": "decoded_web_snapshot",
            "description": "raw/ 保存 web_fetch 返回给会话的原样 UTF-8 文本。",
            "scope": "raw/source_*.txt",
            "impact": "可复现会话所见内容，但不是 HTTP 传输层原始字节。",
            "checks_performed": ["写入后 sha256 登记", "门槛判定前逐文件复算"],
        },
    ]


def _finish(
    *,
    candidates: pd.DataFrame,
    payload: Mapping[str, Any],
    snapshots: Sequence[SourceSnapshot],
    out_root: Path,
    max_policies: int,
    dry_run: bool,
    publisher: str,
    method: str,
) -> tuple[Path, pd.DataFrame, dict[str, GateDecision]]:
    staged = stage_raw_sources(
        out_root,
        _new_acquisition_id("dry" if dry_run else "live"),
        snapshots,
    )
    rows = _rows_from_payload(
        payload,
        candidates,
        staged,
        max_policies=max_policies,
    )
    rows, decisions = _attach_gate_results(rows, staged)
    root = finalize_acquisition(
        staged,
        tables=_tables(rows, decisions),
        dry_run=dry_run,
        publisher=publisher,
        method=method,
        known_defects=_known_defects(dry_run),
    )
    return root, rows, decisions


def _run_dry(args: argparse.Namespace) -> int:
    candidates, payload, snapshots = _dry_fixture()
    root, rows, decisions = _finish(
        candidates=candidates,
        payload=payload,
        snapshots=snapshots,
        out_root=args.out_root,
        max_policies=args.max_policies,
        dry_run=True,
        publisher="固定离线夹具",
        method="dry-run fixture; no network",
    )
    print("dry_run=true")
    _print_summary(root, rows, decisions)
    return 0


def _run_live(args: argparse.Namespace) -> int:
    if args.candidates is None:
        raise ValueError("真实运行必须提供 --candidates")
    if not os.environ.get("DEEPSEEK_API_KEY"):
        raise ValueError("真实运行要求启动环境显式提供 DEEPSEEK_API_KEY")
    config = args.config.expanduser().resolve()
    if not config.is_file():
        raise FileNotFoundError(f"dsh 配置不存在: {config}")
    candidates = _load_candidates(args.candidates.expanduser().resolve())
    selected = _select_model_candidates(candidates, args.max_policies)
    if selected.empty:
        raise ValueError("候选表为空")
    prompt = _model_prompt(selected, args.max_policies)

    sys.path.insert(0, str(SDK_SRC))
    from deepseek_harness import DeepSeekHarness

    with tempfile.TemporaryDirectory(prefix="shijie-shock-discovery-") as temp_dir:
        session_root = Path(temp_dir) / "sessions"
        with DeepSeekHarness(
            model=args.model,
            cordis=str(config),
            session_root=str(session_root),
            cwd=str(REPO_ROOT),
            launch_args_override=("node", str(RUNTIME_BIN)),
            request_timeout_seconds=900.0,
        ) as harness:
            result = harness.run(prompt)

        _validate_runtime_headers(result.events)
        snapshots = _web_fetch_snapshots(result.events)
        if not snapshots:
            raise ValueError("模型没有调用 web_fetch，无法形成官方来源快照")
        payload = _parse_json_response(result.final_response)
        root, rows, decisions = _finish(
            candidates=candidates,
            payload=payload,
            snapshots=snapshots,
            out_root=args.out_root,
            max_policies=args.max_policies,
            dry_run=False,
            publisher="公开政策批次名单发布机构",
            method="dsh web_search + web_fetch",
        )

        search_records = _web_search_evidence(result.events)
        (root / "search-evidence.jsonl").write_text(
            "".join(
                json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
                for record in search_records
            ),
            encoding="utf-8",
        )
        shutil.copyfile(
            _session_log(session_root, result.session_id),
            root / "session.jsonl",
        )

    print("dry_run=false")
    _print_summary(root, rows, decisions)
    return 0


def _print_summary(
    root: Path,
    rows: pd.DataFrame,
    decisions: Mapping[str, GateDecision],
) -> None:
    print(f"acquisition_dir={root}")
    print(f"发现政策={len(decisions)}，城市政策行={len(rows)}")
    mismatch_count = int(rows["year_mismatch"].sum()) if not rows.empty else 0
    comparable_count = (
        int(rows["first_year_official"].notna().sum()) if not rows.empty else 0
    )
    mismatch_rate = mismatch_count / comparable_count if comparable_count else 0.0
    print(
        f"双源年份不一致={mismatch_count}/{comparable_count} 条，"
        f"不一致率={mismatch_rate:.1%}"
    )
    for policy_name, decision in sorted(decisions.items()):
        conclusion = "通过" if decision.passed else "不通过"
        print(
            f"政策={policy_name} 门槛={conclusion} 城市={decision.distinct_cities} "
            f"有官方年份城市={decision.official_year_city_count} "
            f"官方年份={decision.distinct_official_years} "
            f"来源核实={decision.verified_official_records}/{decision.total_records}"
        )
        for failure in decision.failures:
            print(f"不通过理由={failure.message}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="在 dsh 上运行政策冲击发现工作流")
    parser.add_argument("--candidates", type=Path, default=None)
    parser.add_argument("--out-root", type=Path, required=True)
    parser.add_argument("--max-policies", type=int, required=True)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--model", default="deepseek-v4-flash")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.max_policies < 1:
        parser.error("--max-policies 必须为正整数")
    try:
        return _run_dry(args) if args.dry_run else _run_live(args)
    except Exception as exc:  # noqa: BLE001 - CLI boundary reports evidence failures.
        print(f"错误：冲击发现失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

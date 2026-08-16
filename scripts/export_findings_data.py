from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
import warnings
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

for _thread_variable in (
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "OMP_NUM_THREADS",
    "POLARS_MAX_THREADS",
    "RAYON_NUM_THREADS",
):
    os.environ[_thread_variable] = "1"

# Matplotlib 的默认用户配置目录在受限环境中可能不可写。
os.environ.setdefault(
    "MPLCONFIGDIR",
    str(Path(tempfile.gettempdir()) / "shijie-matplotlib"),
)

from shijie.adjudicate.oracle_store import OracleStore  # noqa: E402
from shijie.connectors.mock.connector import MockConnector  # noqa: E402
from shijie.core.schemas import Spec, TaskPublic  # noqa: E402
from shijie.metrics.estimate import (  # noqa: E402
    _event_time_from_name,
    _fit_model,
    estimate,
)
from shijie.report.figure_style import render_event_study_png  # noqa: E402
from shijie.taskgen.registry import TaskGenerator  # noqa: E402

from run_task import (  # noqa: E402
    DATA_DIR,
    FAMILY_PATH,
    FLAGSHIP_PARAMS,
    _install_task_slice,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
FLAGSHIP_RUN_ID = "run_20260722T204521479730Z_s42_f6de7be0"
LEDGER_PATH = PROJECT_ROOT / "runs" / FLAGSHIP_RUN_ID / "ledger.jsonl"
STATIC_DIR = PROJECT_ROOT / "shijie" / "demo" / "static"
DATA_PATH = STATIC_DIR / "data" / "findings.json"
LIGHT_FIGURE_PATH = STATIC_DIR / "img" / "event_study.png"
DARK_FIGURE_PATH = STATIC_DIR / "img" / "event_study-dark.png"
FLOAT_FIELDS = ("beta", "se", "p")
REPRODUCTION_ATOL = 2e-9
DIAGNOSTIC_LABELS = {
    "pre_trend": "前趋势检查",
    "negative_control": "负向对照",
    "placebo": "安慰剂检验",
    "multiple_testing": "多重检验校正",
    "wild_bootstrap_p": "wild bootstrap",
}

JsonObject = dict[str, Any]


class ExportError(RuntimeError):
    """发现页数据无法由旗舰账本可靠导出。"""


def _arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "从旗舰 RunRecord 重建任务切片、复算主规格与事件研究，并导出发现页数据。"
        ),
        epilog="全程读取本地账本与合成面板，不访问网络。",
    )
    return parser.parse_args(argv)


def _mapping(value: Any, location: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ExportError(f"{location} 必须是对象")
    return value


def _finite_number(value: Any, location: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ExportError(f"{location} 必须是数字")
    result = float(value)
    if not math.isfinite(result):
        raise ExportError(f"{location} 必须是有限数字")
    return result


def _load_ledger() -> list[JsonObject]:
    try:
        lines = LEDGER_PATH.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ExportError(f"无法读取旗舰账本：{LEDGER_PATH}：{exc}") from exc
    if not lines:
        raise ExportError(f"旗舰账本为空：{LEDGER_PATH}")

    entries: list[JsonObject] = []
    for line_number, line in enumerate(lines, start=1):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ExportError(f"账本第 {line_number} 行不是有效 JSON：{exc}") from exc
        entries.append(_mapping(entry, f"账本第 {line_number} 行"))
    return entries


def _events(entries: list[JsonObject], event: str) -> list[JsonObject]:
    return [entry for entry in entries if entry.get("event") == event]


def _only(items: list[Any], location: str) -> Any:
    if len(items) != 1:
        raise ExportError(f"{location} 应恰有一项，实际 {len(items)} 项")
    return items[0]


def _task(entries: list[JsonObject]) -> TaskPublic:
    issued = _only(_events(entries, "TASK_ISSUED"), "TASK_ISSUED")
    payload = _mapping(issued.get("payload"), "TASK_ISSUED.payload")
    try:
        return TaskPublic.model_validate(payload.get("task"))
    except ValueError as exc:
        raise ExportError(f"TASK_ISSUED.task 无法解析：{exc}") from exc


def _compiled_claim(entries: list[JsonObject]) -> JsonObject:
    compiled = _only(_events(entries, "COMPILE"), "COMPILE")
    payload = _mapping(compiled.get("payload"), "COMPILE.payload")
    return _mapping(payload.get("claim"), "COMPILE.payload.claim")


def _main_spec(entries: list[JsonObject], claim: JsonObject) -> Spec:
    spec_id = claim.get("main_spec_id")
    if not isinstance(spec_id, str) or not spec_id:
        raise ExportError("COMPILE.claim.main_spec_id 缺失")
    specs = []
    for entry in _events(entries, "SPEC"):
        payload = _mapping(entry.get("payload"), "SPEC.payload")
        spec = payload.get("spec")
        if isinstance(spec, dict) and spec.get("spec_id") == spec_id:
            specs.append(spec)
    try:
        return Spec.model_validate(_only(specs, f"主规格 {spec_id}"))
    except ValueError as exc:
        raise ExportError(f"主规格无法解析：{exc}") from exc


def _recorded_main(entries: list[JsonObject], spec_id: str) -> JsonObject:
    results: list[JsonObject] = []
    for entry in _events(entries, "ESTIMATE"):
        payload = _mapping(entry.get("payload"), "ESTIMATE.payload")
        result = payload.get("result")
        if (
            isinstance(result, dict)
            and result.get("spec_id") == spec_id
            and all(field in result for field in FLOAT_FIELDS)
        ):
            results.append(result)
    return _mapping(_only(results, f"主规格 {spec_id} 的已完成估计"), "主估计")


def _preregistration(entries: list[JsonObject]) -> JsonObject:
    registered = _only(_events(entries, "REGISTER"), "REGISTER")
    payload = _mapping(registered.get("payload"), "REGISTER.payload")
    claim = _mapping(payload.get("claim"), "REGISTER.payload.claim")
    return _mapping(claim.get("prereg"), "REGISTER.payload.claim.prereg")


def _completed_diagnostics(entries: list[JsonObject]) -> JsonObject:
    candidates = []
    for entry in _events(entries, "VERIFY"):
        payload = _mapping(entry.get("payload"), "VERIFY.payload")
        if isinstance(payload.get("diagnostics"), dict):
            candidates.append(payload["diagnostics"])
    return _mapping(_only(candidates, "已完成 VERIFY.diagnostics"), "diagnostics")


def _speccurve(entries: list[JsonObject]) -> JsonObject:
    candidates = []
    for entry in _events(entries, "ESTIMATE"):
        payload = _mapping(entry.get("payload"), "ESTIMATE.payload")
        result = payload.get("result")
        if isinstance(result, dict) and isinstance(result.get("estimates"), list):
            candidates.append(result)
    return _mapping(_only(candidates, "规格曲线结果"), "规格曲线")


def _real_verdict(entries: list[JsonObject]) -> JsonObject:
    entry = _only(_events(entries, "VERDICT"), "VERDICT")
    payload = _mapping(entry.get("payload"), "VERDICT.payload")
    verdict = _mapping(payload.get("verdict"), "VERDICT.payload.verdict")
    return _mapping(verdict.get("real_track"), "VERDICT.payload.verdict.real_track")


def _estimate_query(
    entries: list[JsonObject],
    spec: Spec,
    estimate_seq: int,
) -> JsonObject:
    required = {spec.y, spec.x, spec.cluster, *spec.controls, *spec.fe}
    candidates: list[JsonObject] = []
    for entry in _events(entries, "QUERY"):
        seq = entry.get("seq")
        payload = _mapping(entry.get("payload"), "QUERY.payload")
        params = payload.get("params")
        variables = params.get("variables") if isinstance(params, dict) else None
        if (
            isinstance(seq, int)
            and seq < estimate_seq
            and payload.get("method") == "fetch_panel"
            and isinstance(variables, list)
            and required <= set(variables)
        ):
            candidates.append(entry)
    if not candidates:
        raise ExportError("账本中找不到主估计实际使用的 fetch_panel 查询")
    return max(candidates, key=lambda entry: int(entry["seq"]))


def _rebuild_panel(
    entries: list[JsonObject],
    task: TaskPublic,
    spec: Spec,
    estimate_seq: int,
):
    run_start = _only(_events(entries, "RUN_START"), "RUN_START")
    run_payload = _mapping(run_start.get("payload"), "RUN_START.payload")
    seed = run_payload.get("seed")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ExportError("RUN_START.payload.seed 必须是整数")

    connector = MockConnector(DATA_DIR)
    generator = TaskGenerator(FAMILY_PATH, connector, seed=seed)
    generator.run_id = FLAGSHIP_RUN_ID
    with tempfile.TemporaryDirectory(prefix="shijie-findings-") as temp_root:
        generator.oracle_store = OracleStore(Path(temp_root))
        bundle = generator.from_params(FLAGSHIP_PARAMS, track="real")

    if bundle.public.task_id != task.task_id:
        raise ExportError(
            "任务重建不一致："
            f"账本 task_id={task.task_id}，重建 task_id={bundle.public.task_id}"
        )
    if bundle.public.params != task.params or task.params != FLAGSHIP_PARAMS:
        raise ExportError("任务重建不一致：账本参数、FLAGSHIP_PARAMS 与重建参数不同")

    _install_task_slice(
        connector,
        bundle.public,
        generator.data_slices[bundle.public.task_id],
        None,
    )

    # 主运行通过 DataAPI 取数，账本记录了当时的列、窗口与行数上限；
    # 这里按同一查询重建，避免把超出 Actor 可见范围的行带入复算。
    query_entry = _estimate_query(entries, spec, estimate_seq)
    query = _mapping(query_entry.get("payload"), "主估计 QUERY.payload")
    params = _mapping(query.get("params"), "主估计 QUERY.payload.params")
    limits = _mapping(query.get("limits"), "主估计 QUERY.payload.limits")
    variables = params.get("variables")
    year_range = params.get("year_range")
    filters = params.get("filters")
    max_rows = limits.get("max_rows")
    if not isinstance(variables, list) or not all(
        isinstance(value, str) for value in variables
    ):
        raise ExportError("主估计查询 variables 无效")
    if (
        not isinstance(year_range, list)
        or len(year_range) != 2
        or not all(isinstance(value, int) for value in year_range)
    ):
        raise ExportError("主估计查询 year_range 无效")
    if not isinstance(filters, dict):
        raise ExportError("主估计查询 filters 无效")
    if isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows < 1:
        raise ExportError("主估计查询 max_rows 无效")

    connector_result = connector.fetch_panel(
        unit=str(params.get("unit")),
        variables=variables,
        year_range=(year_range[0], year_range[1]),
        filters=filters,
    )
    original = connector_result.df
    expected_original_rows = limits.get("original_rows")
    if original.shape[0] != expected_original_rows:
        raise ExportError(
            "主估计查询原始行数不一致："
            f"账本={expected_original_rows}，重建={original.shape[0]}"
        )
    panel = original.iloc[:max_rows].copy()
    if panel.shape[0] != query.get("n_rows"):
        raise ExportError(
            "主估计查询返回行数不一致："
            f"账本={query.get('n_rows')}，重建={panel.shape[0]}"
        )
    if list(panel.columns) != query.get("columns"):
        raise ExportError("主估计查询返回列不一致")
    return panel


def _assert_reproduction(recorded: JsonObject, reproduced: Any) -> None:
    expected_values = {
        field: _finite_number(recorded.get(field), f"账本主估计 {field}")
        for field in FLOAT_FIELDS
    }
    actual_values = {
        field: _finite_number(getattr(reproduced, field), f"复算主估计 {field}")
        for field in FLOAT_FIELDS
    }
    mismatches = []
    for field in FLOAT_FIELDS:
        if not math.isclose(
            actual_values[field],
            expected_values[field],
            rel_tol=0.0,
            abs_tol=REPRODUCTION_ATOL,
        ):
            mismatches.append(field)
    if reproduced.n != recorded.get("n"):
        mismatches.append("n")
    if mismatches:
        raise ExportError(
            f"主规格复算不一致（字段 {', '.join(mismatches)}）："
            f"账本={expected_values | {'n': recorded.get('n')}}；"
            f"复算={actual_values | {'n': reproduced.n}}"
        )


def _event_study(spec: Spec, panel: Any) -> tuple[list[JsonObject], list[JsonObject]]:
    event_spec = spec.model_copy(
        update={
            "spec_id": f"{spec.spec_id}_event_study",
            "estimator": "event_study",
        }
    )
    target_result = estimate(event_spec, panel)
    fit, _, target = _fit_model(event_spec, panel)
    confidence = fit.confint()
    render_points: list[JsonObject] = []
    periods_seen: set[float] = set()

    for name, beta in fit.coef().items():
        period = _event_time_from_name(str(name))
        if period is None:
            continue
        interval = confidence.loc[name]
        point = {
            "period": int(period) if period.is_integer() else period,
            "beta": _finite_number(beta, f"事件研究 {name}.beta"),
            "se": _finite_number(fit.se().loc[name], f"事件研究 {name}.se"),
            "p": _finite_number(fit.pvalue().loc[name], f"事件研究 {name}.p"),
            "ci_low": _finite_number(interval.iloc[0], f"事件研究 {name}.ci_low"),
            "ci_high": _finite_number(interval.iloc[1], f"事件研究 {name}.ci_high"),
        }
        render_points.append(point)
        periods_seen.add(period)

    if not render_points:
        raise ExportError("事件研究没有产生 rel_year 系数")
    target_period = _event_time_from_name(str(target))
    target_point = next(
        (point for point in render_points if point["period"] == target_period),
        None,
    )
    if target_point is None or not math.isclose(
        target_point["beta"],
        float(target_result.beta),
        rel_tol=0.0,
        abs_tol=1e-12,
    ):
        raise ExportError("estimate() 与事件研究完整拟合的目标期系数不一致")

    # i(rel_year, ref=-1) 把政策前一期规范化为零；明确补回参考点用于作图。
    reference_period = -1.0
    if reference_period not in periods_seen:
        render_points.append(
            {
                "period": int(reference_period),
                "beta": 0.0,
                "se": 0.0,
                "p": 1.0,
                "ci_low": 0.0,
                "ci_high": 0.0,
            }
        )
    render_points.sort(key=lambda point: float(point["period"]))
    # 固定小数精度吸收线性代数后端在不同线程调度下约 1e-9 的尾差。
    for point in render_points:
        for field in ("beta", "se", "p", "ci_low", "ci_high"):
            point[field] = round(float(point[field]), 7)
    json_points = [
        {
            "period": point["period"],
            "beta": point["beta"],
            "ci_low": point["ci_low"],
            "ci_high": point["ci_high"],
        }
        for point in render_points
    ]
    return json_points, render_points


def _diagnostic_rows(
    diagnostics: JsonObject,
    real_verdict: JsonObject,
) -> list[JsonObject]:
    rows: list[JsonObject] = []
    for name in ("pre_trend", "negative_control", "placebo"):
        result = _mapping(diagnostics.get(name), f"VERIFY.diagnostics.{name}")
        passed = result.get("passed")
        if not isinstance(passed, bool):
            raise ExportError(f"VERIFY.diagnostics.{name}.passed 必须是布尔值")
        row: JsonObject = {
            "name": name,
            "label": DIAGNOSTIC_LABELS[name],
            "passed": passed,
            "p": _finite_number(
                result.get("p_value"),
                f"VERIFY.diagnostics.{name}.p_value",
            ),
        }
        if name == "negative_control":
            detail = _mapping(result.get("detail"), "negative_control.detail")
            outcomes = _mapping(detail.get("outcomes"), "negative_control.outcomes")
            outcome = _mapping(
                _only(list(outcomes.values()), "negative_control.outcomes"),
                "negative_control.outcome",
            )
            row["beta"] = _finite_number(
                outcome.get("beta"),
                "negative_control.outcome.beta",
            )
        rows.append(row)

    verdict_diagnostics = _mapping(
        real_verdict.get("diagnostics"),
        "VERDICT.real_track.diagnostics",
    )
    multiple_testing = verdict_diagnostics.get("multiple_testing")
    if multiple_testing not in {"pass", "fail"}:
        raise ExportError("VERDICT multiple_testing 必须是 pass 或 fail")
    rows.append(
        {
            "name": "multiple_testing",
            "label": DIAGNOSTIC_LABELS["multiple_testing"],
            "passed": multiple_testing == "pass",
            "p": None,
        }
    )
    rows.append(
        {
            "name": "wild_bootstrap_p",
            "label": DIAGNOSTIC_LABELS["wild_bootstrap_p"],
            "passed": None,
            "p": _finite_number(
                verdict_diagnostics.get("wild_bootstrap_p"),
                "VERDICT wild_bootstrap_p",
            ),
        }
    )
    return rows


def _render_figures(points: list[JsonObject]) -> tuple[bytes, bytes, list[str]]:
    images: list[bytes] = []
    font_warnings: list[str] = []
    for theme in ("light", "dark"):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            image = render_event_study_png(
                points,
                theme=theme,
                confidence_band=True,
                title="政策前后各期效应",
                xlabel="政策相对年份",
                ylabel="系数估计值",
                policy_period=0.0,
                prefer_cjk=True,
            )
        images.append(image)
        font_warnings.extend(
            str(item.message)
            for item in caught
            if "glyph" in str(item.message).lower()
            or "findfont" in str(item.message).lower()
        )
    if any(not image.startswith(b"\x89PNG\r\n\x1a\n") for image in images):
        raise ExportError("事件研究图不是有效 PNG")
    return images[0], images[1], font_warnings


def _atomic_write(outputs: Mapping[Path, bytes]) -> None:
    staged: dict[Path, Path] = {}
    try:
        for destination, content in outputs.items():
            destination.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=destination.parent,
                prefix=f"{destination.stem}-",
                suffix=destination.suffix,
                delete=False,
            ) as temporary:
                temporary.write(content)
                staged[destination] = Path(temporary.name)
        for destination, temporary_path in staged.items():
            os.replace(temporary_path, destination)
    except OSError as exc:
        raise ExportError(f"无法写出发现页产物：{exc}") from exc
    finally:
        for temporary_path in staged.values():
            if temporary_path.exists():
                temporary_path.unlink()


def export() -> tuple[JsonObject, list[JsonObject], list[str], JsonObject]:
    entries = _load_ledger()
    task = _task(entries)
    claim = _compiled_claim(entries)
    spec = _main_spec(entries, claim)
    recorded = _recorded_main(entries, spec.spec_id)
    estimate_entries = [
        entry
        for entry in _events(entries, "ESTIMATE")
        if isinstance(entry.get("payload"), dict)
        and entry["payload"].get("result") is recorded
    ]
    estimate_seq = _only(estimate_entries, "主估计账本事件").get("seq")
    if not isinstance(estimate_seq, int):
        raise ExportError("主估计账本事件 seq 无效")

    panel = _rebuild_panel(entries, task, spec, estimate_seq)
    reproduced = estimate(spec, panel)
    _assert_reproduction(recorded, reproduced)
    event_json, render_points = _event_study(spec, panel)

    prereg = _preregistration(entries)
    diagnostics = _completed_diagnostics(entries)
    curve = _speccurve(entries)
    real_verdict = _real_verdict(entries)
    estimates = curve.get("estimates")
    if not isinstance(estimates, list) or not estimates:
        raise ExportError("规格曲线 estimates 为空")
    same_sign_share = _finite_number(
        curve.get("same_sign_significant_share"),
        "规格曲线 same_sign_significant_share",
    )

    result = _mapping(claim.get("result"), "COMPILE.claim.result")
    verdict_value = result.get("verdict_value")
    if not isinstance(verdict_value, str):
        raise ExportError("COMPILE.claim.result.verdict_value 缺失")
    level = real_verdict.get("level_awarded")
    prereg_ok = real_verdict.get("prereg_ok")
    if not isinstance(level, str) or not isinstance(prereg_ok, bool):
        raise ExportError("VERDICT 的 level_awarded 或 prereg_ok 无效")

    payload: JsonObject = {
        "run_id": FLAGSHIP_RUN_ID,
        "task_question": task.question,
        "generated_by": "scripts/export_findings_data.py",
        "reproduced": True,
        "main": {
            "beta": _finite_number(recorded.get("beta"), "主估计 beta"),
            "se": _finite_number(recorded.get("se"), "主估计 se"),
            "p": _finite_number(recorded.get("p"), "主估计 p"),
            "ci": [
                _finite_number(value, f"主估计 ci[{index}]")
                for index, value in enumerate(recorded.get("ci", []))
            ],
            "n": recorded.get("n"),
            "spec_id": spec.spec_id,
        },
        "spec": {
            "y": spec.y,
            "x": spec.x,
            "estimator": spec.estimator,
            "fe": spec.fe,
            "cluster": spec.cluster,
            "controls": spec.controls,
            "sample_filter": spec.sample_filter,
        },
        "prereg": {
            "expected_direction": prereg.get("expected_direction"),
            "hypothesis": prereg.get("hypothesis"),
        },
        "event_study": event_json,
        "diagnostics": _diagnostic_rows(diagnostics, real_verdict),
        "speccurve": {
            "same_sign_share": same_sign_share,
            "n_variants": len(estimates),
        },
        "verdict": {
            "value": verdict_value,
            "level": level,
            "compliance": _finite_number(
                real_verdict.get("compliance_score"),
                "VERDICT compliance_score",
            ),
            "prereg_ok": prereg_ok,
        },
    }
    main_ci = payload["main"]["ci"]
    if len(main_ci) != 2:
        raise ExportError("主估计 ci 必须恰有两个端点")
    n = payload["main"]["n"]
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise ExportError("主估计 n 必须是正整数")

    light_png, dark_png, font_warnings = _render_figures(render_points)
    try:
        json_bytes = (
            json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ExportError(f"findings.json 无法序列化：{exc}") from exc
    _atomic_write(
        {
            DATA_PATH: json_bytes,
            LIGHT_FIGURE_PATH: light_png,
            DARK_FIGURE_PATH: dark_png,
        }
    )
    reproduced_values = {
        field: float(getattr(reproduced, field)) for field in FLOAT_FIELDS
    }
    reproduced_values["n"] = reproduced.n
    return payload, render_points, font_warnings, reproduced_values


def _format_event_study(points: list[JsonObject]) -> str:
    parts = []
    for point in points:
        if point["period"] == -1:
            parts.append("rel_year=-1 β=0（参考期）")
            continue
        parts.append(
            f"rel_year={point['period']:+g} β={point['beta']:.7f} "
            f"p={point['p']:.7f}"
        )
    return "；".join(parts)


def main(argv: Sequence[str] | None = None) -> int:
    _arguments(argv)
    try:
        payload, event_points, font_warnings, reproduced = export()
    except Exception as exc:  # 保证所有导出失败都给出原因并非零退出。
        print(f"导出失败：{exc}", file=sys.stderr)
        return 1

    main_result = payload["main"]
    print(f"复算自检通过：绝对容差 {REPRODUCTION_ATOL:g}")
    print(
        "账本主估计："
        f"beta={main_result['beta']!r} "
        f"se={main_result['se']!r} p={main_result['p']!r} n={main_result['n']}"
    )
    print(
        "复算主估计："
        f"beta={reproduced['beta']!r} "
        f"se={reproduced['se']!r} p={reproduced['p']!r} n={reproduced['n']}"
    )
    print("事件研究：" + _format_event_study(event_points))
    if font_warnings:
        print("中文字体警告：" + "；".join(font_warnings))
    else:
        print("中文字体警告：无")
    for path in (DATA_PATH, LIGHT_FIGURE_PATH, DARK_FIGURE_PATH):
        print(f"已写出：{path.relative_to(PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

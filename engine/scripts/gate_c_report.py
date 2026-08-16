from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from statistics import mean, stdev
from typing import Any, Iterable


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


ARMS = (
    "shijie",
    "baseline_kw_fe",
    "baseline_oneshot_llm",
    "baseline_pipeline",
)


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    higher_is_better: bool
    percentage: bool


METRICS = (
    Metric("hit", "命中率", True, True),
    Metric("false_positive", "虚报率", False, True),
    Metric("abstained", "弃权率", False, True),
    Metric("direction_correct", "方向正确率", True, True),
    Metric("absolute_bias", "平均绝对偏误", False, False),
)


@dataclass(frozen=True)
class Observation:
    scenario_id: str
    task_id: str
    arm: str
    error: bool
    exception_type: str | None
    exception_message: str | None
    hit: bool
    false_positive: bool | None
    abstained: bool
    direction_correct: bool | None
    absolute_bias: float | None

    def value(self, key: str) -> float | None:
        value = getattr(self, key)
        if value is None:
            return None
        return float(value)


@dataclass(frozen=True)
class Cell:
    scenario_id: str
    arm: str
    n_attempted: int
    n_ok: int
    n_error: int
    failure_rate: float | None
    values: dict[str, float | None]


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="汇总 Gate C 跨设定对照")
    parser.add_argument(
        "--runs-root",
        type=Path,
        action="append",
        default=[],
        help="递归查找 gate_c_rows.jsonl 的目录，可重复传入",
    )
    parser.add_argument(
        "--input",
        type=Path,
        action="append",
        default=[],
        help="直接指定 JSON 或 JSONL 输入，可重复传入",
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not args.runs_root and not args.input:
        parser.error("至少提供一个 --runs-root 或 --input")
    return args


def discover_inputs(
    roots: Iterable[Path],
    explicit: Iterable[Path],
) -> list[Path]:
    paths = {path.resolve() for path in explicit}
    for root in roots:
        if not root.exists():
            raise FileNotFoundError(f"输入目录不存在: {root}")
        paths.update(path.resolve() for path in root.rglob("gate_c_rows.jsonl"))
        paths.update(path.resolve() for path in root.rglob("gate_c_rows.json"))
        paths.update(path.resolve() for path in root.rglob("gate_c_row.json"))
    if not paths:
        raise FileNotFoundError("没有找到 Gate C 评测行")
    return sorted(paths)


def load_observations(paths: Iterable[Path]) -> list[Observation]:
    observations: list[Observation] = []
    for path in paths:
        rows = _read_rows(path)
        observations.extend(_observation(row) for row in rows)
    if not observations:
        raise ValueError("输入中没有可用评测行")
    return observations


def _read_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"输入文件不存在: {path}")
    if path.suffix == ".jsonl":
        rows = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    else:
        payload = json.loads(path.read_text(encoding="utf-8"))
        rows = payload if isinstance(payload, list) else [payload]
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"输入必须由 JSON 对象组成: {path}")
    return rows


def _observation(row: dict[str, Any]) -> Observation:
    for field in ("scenario_id", "task_id", "arm"):
        if not isinstance(row.get(field), str) or not row[field]:
            raise ValueError(f"评测行缺少 {field}")
    arm = str(row["arm"])
    if arm not in ARMS:
        raise ValueError(f"未知评测臂: {arm}")

    target = _float_or_none(row.get("target_beta"))
    estimate = _float_or_none(row.get("estimated_beta"))
    verdict = row.get("verdict_value")
    error_flag = _bool_or_none(row.get("error"))
    error = row.get("status") == "error" if error_flag is None else error_flag
    exception_type = _string_or_none(row.get("exception_type"))
    exception_message = _string_or_none(row.get("exception_message"))
    hit = _bool_or_none(row.get("hit"))
    false_positive = _bool_or_none(row.get("false_positive"))
    abstained = _bool_or_none(row.get("abstained"))
    direction = _bool_or_none(row.get("direction_correct"))
    absolute_bias = _float_or_none(row.get("absolute_bias"))

    if error and abstained is True:
        raise ValueError("失败运行不能同时标为弃权")
    if error:
        hit = False if hit is None else hit
        abstained = False if abstained is None else abstained
    if abstained is None:
        abstained = verdict == "cannot_identify"
    if hit is None:
        if target is None or not isinstance(verdict, str):
            raise ValueError("评测行无法计算命中结果")
        expected = "sig_pos" if target > 0 else "sig_neg" if target < 0 else "null"
        hit = verdict == expected
    if false_positive is None and target == 0 and isinstance(verdict, str):
        false_positive = verdict in {"sig_pos", "sig_neg"}
    if direction is None and target not in {None, 0.0} and estimate is not None:
        direction = math.copysign(1.0, estimate) == math.copysign(1.0, target)
    if absolute_bias is None and target is not None and estimate is not None:
        absolute_bias = abs(estimate - target)

    return Observation(
        scenario_id=str(row["scenario_id"]),
        task_id=str(row["task_id"]),
        arm=arm,
        error=error,
        exception_type=exception_type,
        exception_message=exception_message,
        hit=hit,
        false_positive=false_positive,
        abstained=abstained,
        direction_correct=direction,
        absolute_bias=absolute_bias,
    )


def build_cells(observations: Iterable[Observation]) -> list[Cell]:
    rows = list(observations)
    scenario_ids = sorted({row.scenario_id for row in rows})
    cells: list[Cell] = []
    for scenario_id in scenario_ids:
        for arm in ARMS:
            selected = [
                row
                for row in rows
                if row.scenario_id == scenario_id and row.arm == arm
            ]
            n_error = sum(row.error for row in selected)
            n_ok = len(selected) - n_error
            values = (
                {
                    metric.key: _mean_available(
                        row.value(metric.key) for row in selected
                    )
                    for metric in METRICS
                }
                if n_ok > 0
                else {metric.key: None for metric in METRICS}
            )
            cells.append(
                Cell(
                    scenario_id=scenario_id,
                    arm=arm,
                    n_attempted=len(selected),
                    n_ok=n_ok,
                    n_error=n_error,
                    failure_rate=_rate_or_none(n_error, len(selected)),
                    values=values,
                )
            )
    return cells


def render_report(observations: Iterable[Observation]) -> str:
    rows = list(observations)
    cells = build_cells(rows)
    active_arms = {row.arm for row in rows if not row.error}
    lines = ["# Gate C 跨设定报告", ""]
    for arm in ARMS:
        if arm not in active_arms:
            lines.extend(
                [
                    (
                        f"> **警告：{arm} 本次没有任何成功运行，"
                        f"四臂对照实际只有 {len(active_arms)} 臂。**"
                    ),
                    "",
                ]
            )
    lines.extend(
        [
            "## 场景 × 四臂",
            "",
            (
                "| 场景 | 评测臂 | n_attempted | n_ok | 失败率 | 命中率 | "
                "虚报率 | 弃权率 | 方向正确率 | 平均绝对偏误 |"
            ),
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for cell in cells:
        lines.append(
            "| "
            + " | ".join(
                [
                    cell.scenario_id,
                    cell.arm,
                    str(cell.n_attempted),
                    str(cell.n_ok),
                    _format_rate(cell.failure_rate),
                    *[
                        _format_value(cell.values[metric.key], metric)
                        for metric in METRICS
                    ],
                ]
            )
            + " |"
        )

    lines.extend(["", "## 1. 跨设定平均", ""])
    for baseline in ARMS[1:]:
        parts = []
        for metric in METRICS:
            primary, comparison, differences = _paired_scenario_values(
                cells,
                baseline,
                metric,
            )
            if not differences:
                parts.append(f"{metric.label}：无可比格子")
                continue
            delta = mean(differences)
            interval = _difference_interval(differences, metric)
            parts.append(
                f"{metric.label} {_format_delta(delta, metric)} "
                f"({_format_value(primary, metric)} 对 "
                f"{_format_value(comparison, metric)}；{interval})"
            )
        lines.append(f"- 对 {baseline}：" + "；".join(parts) + "。")

    lines.extend(["", "## 2. shijie 不如 baseline 的场景", ""])
    weaker = _weaker_scenarios(cells)
    if weaker:
        lines.extend(f"- {item}" for item in weaker)
    elif _comparison_count(cells) == 0:
        lines.append("- 无法形成清单：没有场景同时包含 shijie 与 baseline 结果。")
    else:
        lines.append(
            "- 一个都没有。警告：可比较结果没有拉开差异，这很可疑，"
            "应先检查输入、指标计算与场景区分度。"
        )

    lines.extend(["", "## 3. 样本量与统计不确定性", ""])
    lines.append("- 失败率以 n_attempted 为分母；失败不计为弃权。")
    attempted = [cell for cell in cells if cell.n_attempted > 0]
    populated = [cell for cell in cells if cell.n_ok > 0]
    counts = [cell.n_ok for cell in populated]
    if counts:
        minimum = min(counts)
        maximum = max(counts)
        margin = 1.96 * math.sqrt(0.25 / minimum)
        lines.append(
            f"- 有成功运行格子的 n_ok 为 {minimum}–{maximum}；"
            "表中 n_attempted 是尝试数，n_ok 是成功数。"
        )
        lines.append(
            f"- 以最小格子 n_ok={minimum} 计算，二项比例最保守的 "
            f"95% 半宽约为 {margin:.1%}。"
        )
    else:
        lines.append("- 所有格子均无成功运行，无法评估不确定性。")
    missing = [
        f"{cell.scenario_id}/{cell.arm}"
        for cell in cells
        if cell.n_attempted == 0
    ]
    if missing:
        lines.append("- 未尝试格子：" + "、".join(missing) + "。")
    all_failed = [
        cell for cell in attempted if cell.n_ok == 0 and cell.n_error > 0
    ]
    for cell in all_failed:
        reasons = _error_reasons(rows, cell.scenario_id, cell.arm)
        lines.append(
            f"- {cell.arm} 在 {cell.scenario_id} 上 {cell.n_attempted} 次全部失败，"
            f"该格不参与跨设定平均。失败原因：{reasons}。"
        )
    partial_errors = [
        cell for cell in attempted if 0 < cell.n_error < cell.n_attempted
    ]
    for cell in partial_errors:
        reasons = _error_reasons(rows, cell.scenario_id, cell.arm)
        lines.append(
            f"- {cell.arm} 在 {cell.scenario_id} 上失败 {cell.n_error}/"
            f"{cell.n_attempted} 次。失败原因：{reasons}。"
        )
    small = [cell for cell in populated if cell.n_ok < 30]
    if small:
        lines.append(
            f"- 有 {len(small)} 个格子的 n_ok<30；这些格子只作描述，不作显著性结论。"
        )
    lines.append(
        "- 第 1 段括号内的 95% 区间来自共同场景差值的正态近似；共同场景少于两个时不估区间。"
    )
    return "\n".join(lines) + "\n"


def _paired_scenario_values(
    cells: list[Cell],
    baseline: str,
    metric: Metric,
) -> tuple[float, float, list[float]]:
    lookup = {(cell.scenario_id, cell.arm): cell for cell in cells}
    scenarios = sorted({cell.scenario_id for cell in cells})
    primary_values = []
    comparison_values = []
    differences = []
    for scenario_id in scenarios:
        primary = lookup[(scenario_id, "shijie")].values[metric.key]
        comparison = lookup[(scenario_id, baseline)].values[metric.key]
        if primary is None or comparison is None:
            continue
        primary_values.append(primary)
        comparison_values.append(comparison)
        differences.append(primary - comparison)
    if not differences:
        return 0.0, 0.0, []
    return mean(primary_values), mean(comparison_values), differences


def _difference_interval(differences: list[float], metric: Metric) -> str:
    if len(differences) < 2:
        return "95% 区间不可估"
    center = mean(differences)
    half_width = 1.96 * stdev(differences) / math.sqrt(len(differences))
    low = center - half_width
    high = center + half_width
    if metric.percentage:
        return f"95% 区间 [{low * 100:+.1f}, {high * 100:+.1f}] 个百分点"
    return f"95% 区间 [{low:+.4f}, {high:+.4f}]"


def _weaker_scenarios(cells: list[Cell]) -> list[str]:
    lookup = {(cell.scenario_id, cell.arm): cell for cell in cells}
    scenarios = sorted({cell.scenario_id for cell in cells})
    findings = []
    for scenario_id in scenarios:
        primary = lookup[(scenario_id, "shijie")]
        for baseline in ARMS[1:]:
            comparison = lookup[(scenario_id, baseline)]
            worse = []
            for metric in METRICS:
                left = primary.values[metric.key]
                right = comparison.values[metric.key]
                if left is None or right is None:
                    continue
                is_worse = left < right if metric.higher_is_better else left > right
                if is_worse and not math.isclose(left, right, abs_tol=1e-12):
                    worse.append(
                        f"{metric.label} {_format_value(left, metric)} 对 "
                        f"{_format_value(right, metric)}"
                    )
            if worse:
                findings.append(
                    f"{scenario_id} 对 {baseline}：" + "；".join(worse) + "。"
                )
    return findings


def _comparison_count(cells: list[Cell]) -> int:
    lookup = {(cell.scenario_id, cell.arm): cell for cell in cells}
    scenarios = sorted({cell.scenario_id for cell in cells})
    return sum(
        lookup[(scenario_id, "shijie")].n_ok > 0
        and lookup[(scenario_id, baseline)].n_ok > 0
        for scenario_id in scenarios
        for baseline in ARMS[1:]
    )


def _error_reasons(
    observations: Iterable[Observation],
    scenario_id: str,
    arm: str,
) -> str:
    counts: dict[tuple[str, str], int] = {}
    for row in observations:
        if row.scenario_id != scenario_id or row.arm != arm or not row.error:
            continue
        exception_type = row.exception_type or "UnknownError"
        message = " ".join((row.exception_message or "未提供错误消息").split())
        key = (exception_type, message)
        counts[key] = counts.get(key, 0) + 1
    if not counts:
        return "未记录异常详情"
    return "；".join(
        f"{exception_type}: {message}（{count} 次）"
        for (exception_type, message), count in sorted(counts.items())
    )


def _mean_available(values: Iterable[float | None]) -> float | None:
    selected = [value for value in values if value is not None]
    return mean(selected) if selected else None


def _format_value(value: float | None, metric: Metric) -> str:
    if value is None:
        return "—"
    if metric.percentage:
        return f"{value:.1%}"
    return f"{value:.4f}"


def _format_rate(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def _format_delta(value: float, metric: Metric) -> str:
    if metric.percentage:
        return f"{value * 100:+.1f} 个百分点"
    return f"{value:+.4f}"


def _bool_or_none(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if value in {0, 1}:
        return bool(value)
    raise ValueError(f"布尔指标取值无效: {value!r}")


def _string_or_none(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"文本字段取值无效: {value!r}")
    return value


def _rate_or_none(numerator: int, denominator: int) -> float | None:
    return float(numerator / denominator) if denominator else None


def _float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"数值指标必须有限: {value!r}")
    return result


def main() -> int:
    args = _arguments()
    paths = discover_inputs(args.runs_root, args.input)
    report = render_report(load_observations(paths))
    if args.output is None:
        print(report, end="")
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8")
        print("report_written=true")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

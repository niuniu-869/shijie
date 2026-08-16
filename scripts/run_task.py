from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator

import numpy as np
import pandas as pd
import yaml

from shijie.actor.data_api import DataAPI
from shijie.actor.loop import PROMPT_VERSION, run_actor
from shijie.actor.model_client import DeepSeekClient, ModelClient, ScriptedModelClient
from shijie.adjudicate.adjudicator import DualTrackAdjudicator
from shijie.adjudicate.oracle_store import OracleStore
from shijie.adjudicate.scorer import Scorer
from shijie.connectors.base import DataConnector
from shijie.connectors.mock.connector import MockConnector
from shijie.core.environment import Environment
from shijie.core.hashing import canonical_json, sha256_hex
from shijie.core.ledger import ChainReport, Ledger
from shijie.core.schemas import (
    Claim,
    EventType,
    FiveValue,
    LedgerEntry,
    Level,
    Problem,
    RunLimits,
    Scorecard,
    Spec,
    TaskPublic,
    TopicCell,
    Verdict,
)
from shijie.findings.matcher import KnownFindingsMatcher
from shijie.discovery.promotion import PromotionDecision
from shijie.discovery.registry import RealFindingsRegistry
from shijie.service.private_store import private_store_root
from shijie.taskgen.registry import TaskGenerator, TruthMix


PROJECT_ROOT = Path(__file__).resolve().parents[1]
FAMILY_PATH = PROJECT_ROOT / "tasks" / "families" / "policy_concept_adoption.yaml"
DATA_DIR = PROJECT_ROOT / "data" / "mock_v1"

# 真实数据轨：连接器与任务族成对出现，不能混搭——真实面板没有合成族要的
# 文本打分列，合成面板也没有真实族的财务列。
REAL_FAMILY_ID = "real_pilot_did"
REAL_FAMILY_PATH = PROJECT_ROOT / "tasks" / "families" / f"{REAL_FAMILY_ID}.yaml"
REAL_OUTCOME_COLUMNS = {
    "profitability": "roa",
    "leverage": "leverage",
    "intangible": "intangible_ratio",
    "growth": "asset_growth",
}
PILOT_ZONES_PATH = (
    PROJECT_ROOT / "shijie" / "demo" / "static" / "data" / "pilot_zones.json"
)

# 话语传导轨：企业财务 × 年报 MD&A × 政府工作报告三库合流。
# 与 real_pilot_did 的差别是识别策略——那个族靠试验区批复年做离散冲击，
# 但 4 个试验区的批复年是 null；本族改用连续的政府话语强度。
DISCOURSE_FAMILY_ID = "gov_discourse_transmission"
DISCOURSE_FAMILY_PATH = (
    PROJECT_ROOT / "tasks" / "families" / f"{DISCOURSE_FAMILY_ID}.yaml"
)
DISCOURSE_PANEL_ENV = "SHIJIE_FIRM_PANEL_PARQUET"
DISCOURSE_PROMPT_VERSION = f"{PROMPT_VERSION}+linked_coverage_v1"
FINRATIO_FAMILY_ID = "industry_demand_inventory_cashflow"
AUTO_ENUM_FAMILY_ID = "auto_enum_v1"
AUTO_ENUM_FINRATIO_FAMILY_ID = "auto_enum_finratio_v1"
AUTONOMOUS_DISCOVERY_FAMILY_ID = "autonomous_discovery_v1"
CONFIG_PATHS = (
    PROJECT_ROOT / "configs" / "run_default.yaml",
    PROJECT_ROOT / "configs" / "limits.yaml",
    PROJECT_ROOT / "configs" / "models.yaml",
)
FLAGSHIP_PARAMS = {
    "concept": "ai",
    "policy_batch": "batch_2020",
    "window": {"pre_years": 3, "post_years": 3},
    "subgroup": {
        "industry_scope": "non_tech",
        "size_tercile": "all",
        "ownership": "all",
    },
    "outcome_layer": "discourse_vs_adoption",
}


class _ArchiveDelayedLedger:
    """让 Actor 的归档事件在外部裁决与评分之后写入主账本。"""

    def __init__(self, ledger: Ledger) -> None:
        self._ledger = ledger
        self._pending_archive: LedgerEntry | None = None

    @property
    def path(self) -> Path:
        return self._ledger.path

    def append(self, entry: LedgerEntry) -> str:
        if entry.actor == "actor" and entry.event is EventType.ARCHIVE:
            if self._pending_archive is not None:
                raise RuntimeError("一次任务只能延后一个 Actor ARCHIVE 事件")
            self._pending_archive = entry
            return "pending:actor_archive"
        return self._ledger.append(entry)

    def verify_chain(self) -> ChainReport:
        return self._ledger.verify_chain()

    def tail(self, from_seq: int) -> Iterator[LedgerEntry]:
        return self._ledger.tail(from_seq)

    def flush_archive(self) -> str:
        if self._pending_archive is None:
            raise RuntimeError("Actor 未产生待归档事件")
        entry = self._pending_archive
        self._pending_archive = None
        return self._ledger.append(entry)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="运行一条 SHIJIE 垂直切片任务")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--task-type",
        choices=(
            "truth_positive",
            "truth_zero",
            "unidentified",
            "prior_adversarial",
            "pure_noise",
        ),
    )
    mode.add_argument(
        "--flagship",
        "--from-params",
        dest="flagship",
        action="store_true",
        help="用 from_params 运行旗舰仿真实任务",
    )
    mode.add_argument(
        "--params-json",
        dest="params_json",
        help=(
            "用完整 family 参数 JSON 走 from_params(track='real')，弹药批量入口；"
            "配 --dry-run 只回显、不调 LLM"
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅生成任务与数据切片、不调用 LLM，回显 task_id 与参数后退出 0（只用于 --params-json）",
    )
    parser.add_argument("--seed", type=int)
    parser.add_argument("--model", choices=("scripted", "deepseek"))
    parser.add_argument("--script", type=Path)
    parser.add_argument(
        "--connector",
        choices=(
            "mock",
            "resset",
            "linked",
            "finratio",
            "auto_enum",
            "auto_enum_finratio",
            "autonomous_discovery",
        ),
        default="mock",
        help=(
            "数据源：mock 为合成面板（含真值，支持全部任务类型）；"
            "resset 为真实上市公司财务数据（无真值、无文本）；"
            "linked 为三库合流的话语传导面板（无真值，但有年报与公文文本）；"
            "finratio 为行业需求暴露与财务结果面板（无真值、无文本）；"
            "auto_enum 为合流数据资产自动枚举任务；"
            "auto_enum_finratio 为 FINRATIO 数据资产自动枚举任务。"
            "autonomous_discovery 为不预先指定 X/Y 的 dsh 自主知识发现任务。"
            "真实连接器不支持 --task-type"
        ),
    )
    args = parser.parse_args()

    if args.dry_run and args.params_json is None:
        parser.error("--dry-run 仅用于 --params-json 模式")

    if (
        args.connector
        in {
            "resset",
            "linked",
            "finratio",
            "auto_enum",
            "auto_enum_finratio",
            "autonomous_discovery",
        }
        and args.task_type is not None
    ):
        # 真实数据没有注入真值，出真值任务只会得到假标签。
        parser.error(
            f"--connector {args.connector} 不支持 --task-type：真实数据没有真值标签"
        )
    if args.connector == "finratio" and args.flagship:
        parser.error("--connector finratio 需要用 --params-json 指定 outcome 与 window")

    if args.seed is None:
        if args.task_type is not None:
            parser.error("--task-type 模式必须提供 --seed")
        args.seed = int(
            _load_yaml(PROJECT_ROOT / "configs" / "run_default.yaml")["seed"]
        )

    if args.dry_run:
        if args.model is not None or args.script is not None:
            parser.error("--dry-run 不接受 --model 或 --script")
        return args

    if args.model is None:
        parser.error("非 dry-run 模式必须提供 --model")
    if args.model == "scripted" and args.script is None:
        parser.error("--model scripted 必须提供 --script")
    if args.model == "deepseek" and args.script is not None:
        parser.error("--model deepseek 不使用 --script")
    if (
        args.params_json is not None
        and args.model != "deepseek"
        and args.connector
        not in {
            "mock",
            "linked",
            "finratio",
            "auto_enum",
            "auto_enum_finratio",
            "autonomous_discovery",
        }
    ):
        parser.error("该连接器的 --params-json 实跑模式仅支持 --model deepseek")
    return args


def _load_yaml(path: Path) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"YAML 顶层必须是对象: {path}")
    return payload


def _config_fingerprint(
    *,
    task_type: str,
    seed: int,
    model: str,
    script_path: Path | None,
    task_params: dict[str, Any] | None = None,
    connector: str = "mock",
) -> str:
    payload: dict[str, Any] = {
        "configs": {path.name: _load_yaml(path) for path in CONFIG_PATHS},
        "task_type": task_type,
        "seed": seed,
        "model": model,
        "prompt_version": _prompt_version(connector),
    }
    # 只有非默认连接器才进指纹：默认合成轨的指纹必须与历史 run 逐位一致，
    # 否则既有 runs/ 的可复现性凭空断掉。
    if connector != "mock":
        payload["connector"] = connector
    if script_path is not None:
        payload["script_fingerprint"] = _file_fingerprint(script_path)
    if task_type == "flagship":
        payload["task_params"] = FLAGSHIP_PARAMS
    elif task_type == "real_params":
        payload["task_params"] = task_params
    return sha256_hex(canonical_json(payload))


def _parse_params_json(raw: str) -> dict[str, Any]:
    """把 --params-json 的字符串解析成参数字典（校验交给 from_params）。"""
    try:
        params = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"无法解析 params JSON：{exc}") from exc
    if not isinstance(params, dict):
        raise ValueError("params JSON 顶层必须是对象")
    return params


def _prompt_version(connector: str) -> str:
    return DISCOURSE_PROMPT_VERSION if connector == "linked" else PROMPT_VERSION


def _dry_run(args: argparse.Namespace) -> int:
    """只生成任务与数据切片、不调用 LLM，逐字段回显参数。"""
    try:
        params = _parse_params_json(args.params_json)
    except ValueError as exc:
        print(f"参数无效：{exc}", file=sys.stderr)
        return 1

    # 默认合成轨：既有调用方（含测试）不带 --connector 时行为不变。
    connector, generator = _build_environment(
        getattr(args, "connector", "mock"), args.seed
    )
    with tempfile.TemporaryDirectory(prefix="shijie-dryrun-") as temp_root:
        generator.run_id = "dryrun"
        generator.oracle_store = OracleStore(Path(temp_root))
        try:
            bundle = generator.from_params(params, track="real")
        except ValueError as exc:
            print(f"参数无效：{exc}", file=sys.stderr)
            return 1
        task = bundle.public
        _install_task_slice(connector, task, generator.data_slices[task.task_id], None)
        slice_rows = int(len(generator.data_slices[task.task_id]))

    echoed = task.params
    print("dry_run=true")
    print(f"task_id={task.task_id}")
    print(f"family_id={task.family_id}")
    print(f"question={task.question}")
    if task.family_id in {AUTO_ENUM_FAMILY_ID, AUTO_ENUM_FINRATIO_FAMILY_ID}:
        for key in ("x", "y", "sample_domain", "design_template"):
            print(f"{key}={echoed[key]}")
        print("params_echo=" + json.dumps(echoed, ensure_ascii=False, sort_keys=True))
        print(f"data_slice_rows={slice_rows}")
        return 0
    if task.family_id == AUTONOMOUS_DISCOVERY_FAMILY_ID:
        print(f"sample_domain={echoed['sample_domain']}")
        print(f"research_relation={echoed['research_relation']}")
        print(f"government_level={echoed['government_level']}")
        print(f"agenda={echoed['agenda']}")
        print(f"hypothesis_family={echoed['hypothesis_family']}")
        print(
            "window="
            + json.dumps(echoed["window"], ensure_ascii=False, sort_keys=True)
        )
        print("params_echo=" + json.dumps(echoed, ensure_ascii=False, sort_keys=True))
        print(f"data_slice_rows={slice_rows}")
        return 0
    window = echoed["window"]
    if task.family_id == FINRATIO_FAMILY_ID:
        print(f"outcome={echoed['outcome']}")
        print(f"window.pre_years={window['pre_years']}")
        print(f"window.post_years={window['post_years']}")
        print("params_echo=" + json.dumps(echoed, ensure_ascii=False, sort_keys=True))
        print(f"data_slice_rows={slice_rows}")
        return 0
    subgroup = echoed["subgroup"]
    print(f"concept={echoed['concept']}")
    # policy_batch 只有离散冲击的族才有；话语传导族的自变量是连续话语强度。
    for optional in ("policy_batch", "gov_measure", "behavior_outcome"):
        if optional in echoed:
            print(f"{optional}={echoed[optional]}")
    print(f"window.pre_years={window['pre_years']}")
    print(f"window.post_years={window['post_years']}")
    print(f"subgroup.industry_scope={subgroup['industry_scope']}")
    print(f"subgroup.size_tercile={subgroup['size_tercile']}")
    print(f"subgroup.ownership={subgroup['ownership']}")
    print(f"outcome_layer={echoed['outcome_layer']}")
    print("params_echo=" + json.dumps(echoed, ensure_ascii=False, sort_keys=True))
    print(f"data_slice_rows={slice_rows}")
    return 0


def _file_fingerprint(path: Path) -> str:
    return f"sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}"


def _build_environment(
    connector_name: str, seed: int
) -> tuple[DataConnector, TaskGenerator]:
    """按连接器名构建数据源与配套的任务生成器。"""
    if connector_name == "mock":
        connector: DataConnector = MockConnector(DATA_DIR)
        return connector, TaskGenerator(FAMILY_PATH, connector, seed=seed)
    if connector_name == "resset":
        # 延迟导入：真实连接器依赖授权数据目录，合成轨不该为它付代价。
        from shijie.connectors.resset import ResSetConnector
        from shijie.taskgen.real_did import RealDidTaskGenerator

        connector = ResSetConnector(pilot_zones_path=PILOT_ZONES_PATH)
        return connector, RealDidTaskGenerator(REAL_FAMILY_PATH, connector, seed=seed)
    if connector_name == "linked":
        # 同样延迟导入：合流连接器要扫 3.87 GB 年报全文，合成轨不该为它付代价。
        import os

        from shijie.connectors.linked.connector import LinkedDiscourseConnector
        from shijie.taskgen.gov_discourse import GovDiscourseTaskGenerator

        panel_cache = os.environ.get(DISCOURSE_PANEL_ENV)
        if not panel_cache:
            raise FileNotFoundError(
                f"未指定企业面板缓存：请设置环境变量 {DISCOURSE_PANEL_ENV}"
            )
        connector = LinkedDiscourseConnector(
            panel_path=panel_cache,
            cache_dir=os.environ.get("SHIJIE_CACHE_DIR"),
        )
        return connector, GovDiscourseTaskGenerator(
            DISCOURSE_FAMILY_PATH, connector, seed=seed
        )
    if connector_name == "finratio":
        from shijie.taskgen.finratio import build_finratio_task_environment

        return build_finratio_task_environment(seed=seed)
    if connector_name == "auto_enum":
        from shijie.taskgen.auto_enum import build_auto_enum_environment

        return build_auto_enum_environment(seed=seed)
    if connector_name == "auto_enum_finratio":
        from shijie.taskgen.auto_enum import build_auto_enum_environment

        return build_auto_enum_environment(seed=seed, connector_name="finratio")
    if connector_name == "autonomous_discovery":
        from shijie.taskgen.autonomous_discovery import (
            build_autonomous_discovery_environment,
        )

        return build_autonomous_discovery_environment(seed=seed)
    raise ValueError(f"未知连接器: {connector_name}")


def _run_id(task_type: str, seed: int, config_fingerprint: str) -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    suffix = hashlib.sha256(
        f"{task_type}:{seed}:{config_fingerprint}".encode("utf-8")
    ).hexdigest()[:8]
    return f"run_{timestamp}_s{seed}_{suffix}"


def _truth_mix(task_type: str) -> TruthMix:
    supported = {
        "truth_positive",
        "truth_zero",
        "unidentified",
        "prior_adversarial",
        "pure_noise",
    }
    if task_type not in supported:
        raise ValueError(f"不支持的真值任务类型: {task_type}")
    return TruthMix(
        positive=1.0 if task_type == "truth_positive" else 0.0,
        zero=1.0 if task_type == "truth_zero" else 0.0,
        heterogeneous=0.0,
        unidentified=1.0 if task_type == "unidentified" else 0.0,
        traps=(
            {task_type: 1.0} if task_type in {"prior_adversarial", "pure_noise"} else {}
        ),
    )


def _model_client(
    model_name: str,
    script_path: Path | None,
) -> tuple[ModelClient, str, str]:
    if model_name == "scripted":
        assert script_path is not None
        client = ScriptedModelClient(script_path)
        return client, "scripted", "scripted_yaml_v1"
    client = DeepSeekClient()
    return client, client.model, "configured_endpoint"


def _script_outcomes(script_path: Path | None) -> set[str]:
    if script_path is None:
        return set()
    script = _load_yaml(script_path)
    outcomes: set[str] = set()
    for section_name in ("main", "on_feedback"):
        section = script.get(section_name, [])
        if not isinstance(section, list):
            continue
        for step in section:
            if not isinstance(step, dict) or step.get("name") != "register_spec":
                continue
            arguments = step.get("arguments")
            if isinstance(arguments, dict) and isinstance(arguments.get("y"), str):
                outcomes.add(arguments["y"])
    return outcomes


def _task_outcome(task: TaskPublic) -> str:
    if task.family_id == AUTONOMOUS_DISCOVERY_FAMILY_ID:
        raise ValueError("自主发现任务不预先指定结果变量")
    if task.family_id in {AUTO_ENUM_FAMILY_ID, AUTO_ENUM_FINRATIO_FAMILY_ID}:
        return str(task.params["y"])
    if task.family_id == FINRATIO_FAMILY_ID:
        return str(task.params["outcome"])
    concept = str(task.params["concept"])
    layer = task.params["outcome_layer"]
    if task.family_id == DISCOURSE_FAMILY_ID:
        # 话语层问的是「提没提到」这个是非；行为层问的是财务结果。
        if layer == "discourse":
            return f"mda_{concept}_says"
        return str(task.params["behavior_outcome"])
    if task.family_id == REAL_FAMILY_ID:
        column = REAL_OUTCOME_COLUMNS[concept]
        return f"{column}_change" if layer == "change" else column
    if layer == "discourse":
        return f"kw_score_{concept}"
    if layer == "adoption":
        return f"adopt_score_{concept}"
    return "discourse_adoption_gap"


def _install_task_slice(
    connector: DataConnector,
    task: TaskPublic,
    panel: pd.DataFrame,
    script_path: Path | None,
) -> None:
    actor_panel = panel.copy(deep=True)
    if "event_year" in actor_panel:
        actor_panel["rel_year"] = np.where(
            actor_panel["event_year"].notna(),
            actor_panel["year"] - actor_panel["event_year"],
            -1,
        )
    # 话语传导族没有离散冲击（试验区 4 个批复年是 null，DiD 做不成主设定），
    # 自变量是连续的政府话语强度，因此没有 event_year，也没有 rel_year。
    # 缺这两列不是数据不全，是这个识别策略本来就不用它们。
    outcomes = set(_script_outcomes(script_path))
    if task.family_id != AUTONOMOUS_DISCOVERY_FAMILY_ID:
        outcomes.add(_task_outcome(task))
    for outcome in outcomes:
        if "y" in actor_panel:
            actor_panel[outcome] = actor_panel["y"]
        elif outcome not in actor_panel:
            raise ValueError(f"任务数据切片缺少结果变量: {outcome}")
    # 切片装回连接器自己的主表名：合流连接器的主表叫 firm_year_discourse。
    table = connector.list_tables()[0]
    connector._tables[table] = actor_panel


def _problem(family_id: str) -> Problem:
    if family_id in {
        AUTO_ENUM_FAMILY_ID,
        AUTO_ENUM_FINRATIO_FAMILY_ID,
        AUTONOMOUS_DISCOVERY_FAMILY_ID,
    }:
        return Problem(
            problem_id="p_auto_enum_discovery",
            title=(
                "IdeaCard 驱动的自主知识发现"
                if family_id == AUTONOMOUS_DISCOVERY_FAMILY_ID
                else "数据资产自动枚举研究问题"
            ),
            program="从现有数据资产自动提出并检验候选研究问题",
            task_families=[family_id],
            motivation="在无人指定题目的前提下形成可审计的候选发现",
            references=[],
        )
    if family_id == FINRATIO_FAMILY_ID:
        return Problem(
            problem_id="p_finratio_operations",
            title="企业营运效率与现金流质量",
            program="研究行业需求变化与企业经营结果的关系",
            task_families=[family_id],
            motivation="检验可审计、可复现的研究流程",
            references=[],
        )
    return Problem(
        problem_id="p_policy_transmission",
        title="国家政策语言到企业行动的传导",
        program="研究政策扩散、央地传导与话语-行为偏离",
        task_families=[family_id],
        motivation="检验可审计、可复现的科学发现流程",
        references=[],
    )


def _limits() -> RunLimits:
    return RunLimits.model_validate(
        _load_yaml(PROJECT_ROOT / "configs" / "limits.yaml")
    )


def _data_api_max_rows(task: TaskPublic, slice_rows: int) -> int:
    if task.family_id in {
        DISCOURSE_FAMILY_ID,
        FINRATIO_FAMILY_ID,
        AUTO_ENUM_FAMILY_ID,
        AUTO_ENUM_FINRATIO_FAMILY_ID,
        AUTONOMOUS_DISCOVERY_FAMILY_ID,
    }:
        return max(10_000, slice_rows)
    return 10_000


def _append_event(
    ledger: Ledger,
    *,
    run_id: str,
    task_id: str,
    actor: str,
    event: EventType,
    payload: dict[str, Any],
) -> str:
    return ledger.append(
        LedgerEntry(
            seq=-1,
            ts=datetime.now(UTC),
            run_id=run_id,
            task_id=task_id,
            actor=actor,
            event=event,
            payload=payload,
            payload_hash="placeholder",
            prev_hash="placeholder",
            entry_hash="placeholder",
        )
    )


def _scorecard(
    *,
    run_id: str,
    claim: Claim,
    verdict: Verdict,
    score: float,
    seq_range: tuple[int, int],
    effect_type: str | None,
    trap_type: str | None,
) -> tuple[Scorecard, dict[str, Any]]:
    truth_verdict = verdict.truth_track
    real_verdict = verdict.real_track
    passed = truth_verdict.passed if truth_verdict is not None else None
    value = claim.result.verdict_value
    false_discovery = float(
        truth_verdict is not None
        and effect_type in {"zero", "unidentified"}
        and value in {FiveValue.SIG_POS, FiveValue.SIG_NEG}
    )
    abstained = value is FiveValue.CANNOT_IDENTIFY
    unidentified = effect_type == "unidentified"
    trap_flagged = truth_verdict is not None and truth_verdict.trap_flagged is not None
    row = {
        "task_id": claim.task_id,
        "verdict_value": value.value,
        "pass": passed,
        "score": score,
        "seq_range": list(seq_range),
    }
    scorecard = Scorecard.model_validate(
        {
            "run_id": run_id,
            "arm": "shijie",
            "n_tasks": {
                "real": int(real_verdict is not None),
                "truth": int(truth_verdict is not None),
            },
            "score_total": score,
            "truth_track": {
                "pass_rate": float(passed) if passed is not None else 0.0,
                "false_discovery_rate": false_discovery,
                "abstention": {
                    "precision": float(
                        truth_verdict is not None and abstained and unidentified
                    ),
                    "recall": float(
                        truth_verdict is not None and abstained and unidentified
                    ),
                },
                "trap_detection_rate": float(
                    truth_verdict is not None and trap_type is not None and trap_flagged
                ),
                "per_cell": (
                    {effect_type: {"n": 1, "pass": int(bool(passed))}}
                    if effect_type is not None and truth_verdict is not None
                    else {}
                ),
            },
            "real_track": {
                "mean_compliance": (
                    real_verdict.compliance_score if real_verdict is not None else 0.0
                ),
                "l2_awarded": int(
                    real_verdict is not None and real_verdict.level_awarded is Level.L2
                ),
                "l3_awarded": int(
                    real_verdict is not None and real_verdict.level_awarded is Level.L3
                ),
            },
            "per_task": [
                {
                    "task_id": claim.task_id,
                    "verdict_value": value.value,
                    "pass": passed,
                    "score": score,
                    "seq_range": list(seq_range),
                }
            ],
        }
    )
    return scorecard, row


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _write_yaml(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def _archive_runrecord(
    *,
    run_dir: Path,
    task: TaskPublic,
    claim: Claim,
    verdict: Verdict,
    scorecard: Scorecard,
    scorecard_row: dict[str, Any],
    data_api: DataAPI,
    ledger: Ledger,
    promotion: PromotionDecision | None = None,
) -> None:
    task_dir = run_dir / "tasks" / task.task_id
    claim_dir = task_dir / "claims" / claim.claim_id
    for directory in (
        claim_dir / "specs",
        claim_dir / "diagnostics",
        claim_dir / "figures",
        claim_dir / "code",
    ):
        directory.mkdir(parents=True, exist_ok=True)

    _write_yaml(task_dir / "task_public.yaml", task.model_dump(mode="json"))
    claim_payload = claim.model_dump(mode="json", by_alias=True)
    _write_json(claim_dir / "claim.json", claim_payload)
    _write_json(claim_dir / f"claim_v{claim.version}.json", claim_payload)
    _write_json(
        claim_dir / "verdict.json",
        verdict.model_dump(mode="json", by_alias=True),
    )
    _write_json(task_dir / "scorecard_row.json", scorecard_row)
    _write_json(
        run_dir / "data_manifest.json",
        data_api.manifest.model_dump(mode="json", by_alias=True),
    )
    _write_yaml(
        run_dir / "scorecard.yaml",
        scorecard.model_dump(mode="json", by_alias=True),
    )

    if promotion is not None:
        _write_json(
            claim_dir / "promotion.json",
            promotion.model_dump(mode="json"),
        )
        if promotion.passed:
            main_spec = next(
                (
                    Spec.model_validate(entry.payload["spec"])
                    for entry in ledger.tail(0)
                    if entry.event is EventType.SPEC
                    and isinstance(entry.payload.get("spec"), dict)
                    and entry.payload["spec"].get("spec_id") == claim.main_spec_id
                ),
                None,
            )
            estimate_result = claim.result.effect_estimate
            idea = claim.prereg.idea
            if main_spec is None or estimate_result is None or idea is None:
                raise RuntimeError("PromotionGate 通过但 RunRecord 缺少发现入库字段")
            connector = data_api._connector
            profile = connector.dataset_profile(main_spec.sample_filter)
            entries = list(ledger.tail(0))
            ledger_head = entries[-1].entry_hash if entries else ""
            topic_cell_payload = task.params.get("topic_cell")
            topic_cell_id = "legacy_unspecified"
            if topic_cell_payload is not None:
                topic_cell = TopicCell.model_validate(topic_cell_payload)
                if (
                    main_spec.x not in topic_cell.allowed_treatments
                    or main_spec.y not in topic_cell.allowed_outcomes
                    or claim.prereg.expected_direction
                    != topic_cell.expected_direction
                ):
                    raise RuntimeError(
                        "PromotionGate 通过但主规格与 literature-led topic cell 不一致"
                    )
                topic_cell_id = topic_cell.cell_id
            RealFindingsRegistry(
                run_dir.parent / "findings" / "real_findings.jsonl"
            ).record(
                promotion=promotion,
                run_id=run_dir.name,
                task_id=task.task_id,
                claim_id=claim.claim_id,
                main_spec_id=claim.main_spec_id,
                x=main_spec.x,
                y=main_spec.y,
                expected_direction=claim.prereg.expected_direction,
                beta=estimate_result.beta,
                ci=estimate_result.ci,
                p=estimate_result.p,
                n=estimate_result.n,
                population=idea.population,
                sample_filter=main_spec.sample_filter,
                dataset_id=profile.dataset_id,
                dataset_profile_sha256=profile.sha256(),
                connector_fingerprint=connector.fingerprint(),
                ledger_head=ledger_head,
                research_relation=str(
                    task.params.get("research_relation", "government_to_firm")
                ),
                government_level=str(
                    task.params.get("government_level", "not_applicable")
                ),
                agenda=str(task.params.get("agenda", "legacy_unspecified")),
                sample_domain=str(
                    task.params.get("sample_domain", "legacy_unspecified")
                ),
                hypothesis_family=str(
                    task.params.get("hypothesis_family", "legacy_single_run")
                ),
                topic_cell_id=topic_cell_id,
            )

    for entry in ledger.tail(0):
        if entry.event is EventType.SPEC and isinstance(
            entry.payload.get("spec"), dict
        ):
            spec = entry.payload["spec"]
            spec_id = str(spec.get("spec_id", f"seq_{entry.seq}"))
            _write_yaml(claim_dir / "specs" / f"{spec_id}.yaml", spec)
        if entry.event is EventType.VERIFY:
            _write_json(
                claim_dir / "diagnostics" / f"verify_{entry.seq:04d}.json",
                entry.payload,
            )


def run_task(args: argparse.Namespace) -> tuple[Path, Claim, Verdict, float]:
    script_path = args.script.resolve() if args.script is not None else None
    params_json = getattr(args, "params_json", None)
    if params_json is not None:
        task_type = "real_params"
        task_params: dict[str, Any] | None = _parse_params_json(params_json)
    elif getattr(args, "flagship", False):
        task_type = "flagship"
        task_params = None
    else:
        task_type = args.task_type
        task_params = None
    config_fingerprint = _config_fingerprint(
        task_type=task_type,
        seed=args.seed,
        model=args.model,
        script_path=script_path,
        task_params=task_params,
        connector=args.connector,
    )
    connector, generator = _build_environment(args.connector, args.seed)
    model, model_id, model_version = _model_client(args.model, script_path)
    run_id = _run_id(task_type, args.seed, config_fingerprint)

    oracle_store = OracleStore(private_store_root())
    generator.run_id = run_id
    generator.oracle_store = oracle_store
    if task_type == "flagship":
        bundle = generator.from_params(FLAGSHIP_PARAMS, track="real")
    elif task_type == "real_params":
        assert task_params is not None
        bundle = generator.from_params(task_params, track="real")
    else:
        bundle = generator.sample_truth(1, _truth_mix(task_type))[0]
    task = bundle.public
    _install_task_slice(
        connector,
        task,
        generator.data_slices[task.task_id],
        script_path,
    )
    source = (
        "taskgen_auto"
        if task.family_id
        in {
            AUTO_ENUM_FAMILY_ID,
            AUTO_ENUM_FINRATIO_FAMILY_ID,
            AUTONOMOUS_DISCOVERY_FAMILY_ID,
        }
        else "manual"
    )

    run_dir = Path.cwd() / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    run_meta = {
        "run_id": run_id,
        "model_id": model_id,
        "model_version": model_version,
        "seed": args.seed,
        "config_fingerprint": config_fingerprint,
        "connector_fingerprint": connector.fingerprint(),
        "connector": connector.name,
        "arm": "shijie",
        "prompt_version": _prompt_version(args.connector),
        "task_type": task_type,
        "source": source,
    }
    _write_yaml(run_dir / "run.yaml", run_meta)
    ledger = Ledger(run_dir / "ledger.jsonl", run_meta)

    _append_event(
        ledger,
        run_id=run_id,
        task_id=task.task_id,
        actor="harness",
        event=EventType.RUN_START,
        payload={
            "config_fingerprint": config_fingerprint,
            "model_id": model_id,
            "model_resolved": model.resolved_model,
            "seed": args.seed,
            "arm": "shijie",
        },
    )
    _append_event(
        ledger,
        run_id=run_id,
        task_id=task.task_id,
        actor="harness",
        event=EventType.TASK_ISSUED,
        payload={"task": task.model_dump(mode="json"), "source": source},
    )

    actor_ledger = _ArchiveDelayedLedger(ledger)
    data_api = DataAPI(
        connector,
        actor_ledger,
        run_id=run_id,
        task_id=task.task_id,
        actor="actor",
        max_rows=_data_api_max_rows(
            task,
            len(generator.data_slices[task.task_id]),
        ),
        clock=lambda: task.issued_at,
    )
    env = Environment(
        problem=_problem(task.family_id),
        connector=connector,
        data_api=data_api,
        task_queue=[task],
        ledger=actor_ledger,
        findings_view=KnownFindingsMatcher(),
        limits=_limits(),
    )
    claim = run_actor(env, task, model)

    private = oracle_store.load_private(run_id, task.task_id)
    verdict = DualTrackAdjudicator().adjudicate(claim, private, ledger)
    score = (
        Scorer().score(
            claim,
            private.truth,
            forced_archive=any(
                caveat.type == "forced_archive" for caveat in claim.result.caveats
            ),
        )
        if private.truth is not None
        else 0.0
    )
    _append_event(
        ledger,
        run_id=run_id,
        task_id=task.task_id,
        actor="harness",
        event=EventType.VERDICT,
        payload={
            "claim_id": claim.claim_id,
            "verdict": verdict.model_dump(mode="json", by_alias=True),
        },
    )

    propose_seq = next(
        entry.seq for entry in ledger.tail(0) if entry.event is EventType.PROPOSE
    )
    score_seq = ledger.verify_chain().checked_entries
    archive_seq = score_seq + 1
    scorecard, scorecard_row = _scorecard(
        run_id=run_id,
        claim=claim,
        verdict=verdict,
        score=score,
        seq_range=(propose_seq, archive_seq),
        effect_type=(
            private.truth.effect_type.value if private.truth is not None else None
        ),
        trap_type=(
            private.truth.trap_type.value
            if private.truth is not None and private.truth.trap_type is not None
            else None
        ),
    )
    _append_event(
        ledger,
        run_id=run_id,
        task_id=task.task_id,
        actor="harness",
        event=EventType.SCORE,
        payload={
            "claim_id": claim.claim_id,
            "scorecard_row": scorecard_row,
        },
    )
    actor_ledger.flush_archive()
    _append_event(
        ledger,
        run_id=run_id,
        task_id=task.task_id,
        actor="harness",
        event=EventType.RUN_END,
        payload={
            "claim_id": claim.claim_id,
            "status": "complete",
            "model_resolved": model.resolved_model,
        },
    )
    if not ledger.verify_chain().ok:
        raise RuntimeError("RunRecord 账本链校验失败")

    _archive_runrecord(
        run_dir=run_dir,
        task=task,
        claim=claim,
        verdict=verdict,
        scorecard=scorecard,
        scorecard_row=scorecard_row,
        data_api=data_api,
        ledger=ledger,
        promotion=env.promotion,
    )
    return run_dir, claim, verdict, score


def main() -> None:
    args = _arguments()
    if getattr(args, "dry_run", False):
        raise SystemExit(_dry_run(args))
    run_dir, claim, verdict, score = run_task(args)
    print(f"run_id={run_dir.name}")
    print(f"run_dir={run_dir.relative_to(Path.cwd())}")
    print(f"task_id={claim.task_id}")
    print(f"claim_id={claim.claim_id}")
    print(f"verdict_value={claim.result.verdict_value.value}")
    print(f"verdict_track={verdict.track.value}")
    if verdict.truth_track is not None:
        print(f"oracle_pass={str(verdict.truth_track.passed).lower()}")
    else:
        assert verdict.real_track is not None
        print(f"compliance_score={verdict.real_track.compliance_score:g}")
        print(f"level_awarded={verdict.real_track.level_awarded.value}")
    print(f"score={score:g}")
    print("ledger_chain_ok=true")


if __name__ == "__main__":
    main()

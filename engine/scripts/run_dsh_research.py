#!/usr/bin/env python3
"""让 dsh 自己跑完一条研究任务，并写出与 run_task.py 同构的 run 目录。

链路（契约见 docs/design/dsh-research-seam.md）：
    本脚本 → DeepSeekHarness（dsh 模型循环）
           → dsh-shijie-tools 插件（12 个工具）
           → python -m shijie.service（per-task RPC 服务，绑 _ActorRuntime）
           → 账本 / 预注册状态机 / 强制弃权 / 真值隔离全在 Python 侧

任务绑定走环境变量：插件 spawn 服务时只传 --workdir，但透传了整个 process.env。

用法：
    .venv/bin/python engine/scripts/run_dsh_research.py \
        --connector auto_enum --params-json '<generator_params>' --seed 42
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DSH_ROOT = Path(os.environ.get("DSH_ROOT", str(REPO_ROOT.parent / "dsh")))
SDK_SRC = DSH_ROOT / "python" / "sdk" / "src"
RUNTIME_BIN = DSH_ROOT / "packages" / "examples" / "jsonrpc-demo" / "lib" / "bin.js"

sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(SDK_SRC))


def session_root_for(seed: int, *, pid: int | None = None) -> Path:
    """Place retained dsh sessions on a configurable, spacious filesystem."""

    base = Path(
        os.environ.get(
            "SHIJIE_DSH_SESSION_ROOT",
            str(REPO_ROOT / ".dsh-sessions"),
        )
    )
    return base / f"research-{seed}-{pid if pid is not None else os.getpid()}"


def _load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def _prompt(params: dict, question: str | None) -> str:
    """给 dsh 的任务指令。研究规则本身在 skill 里，这里只交代任务与工序。"""

    if "x" in params and "y" in params:
        default_ask = f"检验处理变量 {params['x']} 与结果变量 {params['y']} 之间是否存在系统性关联"
    else:
        default_ask = "在给定数据范围内自主提出并检验一条经管实证研究主张"
    ask = question or default_ask
    return (
        f"你的任务：{ask}。\n\n"
        "硬性边界：propose_claim 成功前绝对不要调用 bash、read、write、edit，"
        "不要查找 parquet、数据库、缓存或源码；这些调用会让本次运行永久失去晋级资格。\n"
        "请按本项目的研究工序完成一条完整的研究运行：\n"
        "1. 若任务未指定 X/Y，先加载 research-question-framing；随后加载至少一份 design 族方法说明书；\n"
        "2. 用 list_data / query_panel 了解可用字段、口径与已披露的数据缺陷；\n"
        "3. 在未查看 X-Y 联合结果时形成 IdeaCard，并随 propose_claim 一次性冻结假设、方向、设计与诊断；\n"
        "4. 调 register_spec 登记主规格，再调 estimate 估计；\n"
        "5. 若主系数 p>=0.05、方向不符或置信区间跨零，立即 finalize_claim 为 null，"
        "不要继续规格搜索；只有主回归达到晋级门时才完成预注册诊断；\n"
        "   主估计返回后禁止再调用 run_python、run_speccurve、bash 或 read；"
        "显著时只调用一次 run_diagnostics 完成已承诺诊断，然后立即 finalize_claim；\n"
        "6. 最后调 finalize_claim 给出五值结论与 caveats。\n\n"
        "不要跳过预注册直接注册规格。结论该是什么就是什么，"
        "证据不足时如实报 null 或 cannot_identify。"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="让 dsh 跑完一条真实研究任务")
    parser.add_argument("--connector", required=True)
    parser.add_argument("--params-json", required=True)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--model", default="deepseek-v4-flash")
    parser.add_argument("--config", default="shijie.cordis.yml")
    parser.add_argument("--question")
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--keep-session", action="store_true")
    args = parser.parse_args()

    _load_env(REPO_ROOT / ".env")
    try:
        params = json.loads(args.params_json)
    except json.JSONDecodeError as exc:
        print(f"--params-json 不是合法 JSON：{exc}", file=sys.stderr)
        return 2

    workdir = REPO_ROOT
    # 任务绑定：插件透传 env，服务侧读这四个变量（shijie/service/__main__.py）
    os.environ["SHIJIE_CONNECTOR"] = args.connector
    os.environ["SHIJIE_TASK_PARAMS_JSON"] = json.dumps(params, ensure_ascii=False)
    os.environ["SHIJIE_SEED"] = str(args.seed)
    os.environ["SHIJIE_SERVICE_WORKDIR"] = str(workdir)
    os.environ.pop("SHIJIE_TASK_TYPE", None)

    # 服务把自己的 run_id 写到这里。早先靠「运行前后 runs/ 目录集合作差」认领，
    # 4 并发下会认领到兄弟进程刚建的目录——实测两条运行明明已归档，
    # 却因为读了别人的半成品目录被记成 ARCHIVE 无、rc=1。
    run_id_file = Path(tempfile.gettempdir()) / f"shijie-runid-{os.getpid()}"
    run_id_file.unlink(missing_ok=True)
    os.environ["SHIJIE_RUN_ID_FILE"] = str(run_id_file)

    before = (
        {p.name for p in (workdir / "runs").glob("run_*")}
        if (workdir / "runs").exists()
        else set()
    )

    from deepseek_harness import DeepSeekHarness  # noqa: E402

    session_root = session_root_for(int(args.seed))
    if session_root.exists():
        shutil.rmtree(session_root)
    session_root.mkdir(parents=True, exist_ok=True)

    config_path = REPO_ROOT / "engine" / "configs" / args.config
    started = time.monotonic()
    result = None
    try:
        with DeepSeekHarness(
            model=args.model,
            cordis=str(config_path),
            session_root=str(session_root),
            cwd=str(REPO_ROOT),
            launch_args_override=("node", str(RUNTIME_BIN)),
            request_timeout_seconds=args.timeout,
        ) as harness:
            result = harness.run(_prompt(params, args.question))
    except Exception as exc:  # noqa: BLE001 - 失败要吵，不许静默半跑
        print(f"dsh 会话失败：{type(exc).__name__}: {exc}", file=sys.stderr)

    elapsed = time.monotonic() - started

    # 服务在 SIGTERM/正常退出时会归档（close_session），这里只负责找出自己的 run 目录
    run_id = None
    if run_id_file.is_file():
        run_id = run_id_file.read_text(encoding="utf-8").strip() or None
        run_id_file.unlink(missing_ok=True)
    if run_id is None:
        # 服务没写 run_id（启动就失败）时才退回目录作差，并且只在没有并发时可信。
        new_runs = sorted({p.name for p in (workdir / "runs").glob("run_*")} - before)
        if not new_runs:
            print("没有产出任何 run 目录——服务未绑定任务或未归档", file=sys.stderr)
            return 1
        run_id = new_runs[-1]
        print(
            "警告：服务未写出 run_id，退回目录作差认领，并发下不可信", file=sys.stderr
        )
    run_dir = workdir / "runs" / run_id
    ledger_path = run_dir / "ledger.jsonl"
    events = [
        json.loads(line)
        for line in ledger_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    kinds = {e["event"] for e in events}

    headers = []
    if result is not None:
        headers = [e for e in result.events if e.get("type") == "request/header"]
    tool_counts = [
        len(h.get("data", {}).get("header", {}).get("tools", [])) for h in headers
    ]

    print(f"run_id            {run_id}")
    print(f"run_dir           {run_dir}")
    # 会话目录按 pid 命名，批次并发时外面拿不到；打出来才能把 run 和会话日志对上，
    # 独立复核 DoD 8 的工具面时不必依赖本脚本自报的 tool_counts。
    print(f"session_dir       {session_root if args.keep_session else '(已删除)'}")
    print(f"耗时              {elapsed:.1f}s")
    print(f"账本事件数        {len(events)}  类型 {sorted(kinds)}")
    print(f"request/header 数 {len(headers)}  每条工具数 {tool_counts}")
    archived = [e for e in events if e["event"] == "ARCHIVE"]
    print(f"ARCHIVE           {'有' if archived else '无'}")
    if archived:
        claim = archived[-1]["payload"].get("claim", {})
        # caveats 挂在 claim.result 下，不在 claim 顶层：早先读顶层，
        # 于是每条运行都报「caveats 条数 0」，而实际有 8–10 条。
        caveats = (claim.get("result") or {}).get("caveats") or []
        forced = any(
            "forced_archive" in json.dumps(c, ensure_ascii=False) for c in caveats
        )
        print(f"forced_archive    {forced}")
        print(f"caveats 条数      {len(caveats)}")
    if not args.keep_session:
        shutil.rmtree(session_root, ignore_errors=True)
    return 0 if archived else 1


if __name__ == "__main__":
    raise SystemExit(main())

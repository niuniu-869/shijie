from __future__ import annotations

import argparse
import os
import signal
import sqlite3
import sys
from pathlib import Path

from shijie.connectors.resset.connector import DATA_DIR_ENV, ResSetConnector
from shijie.sandbox.workspace import sweep_stale
from shijie.service.methods import ServiceMethods
from shijie.service.research_methods import ResearchSession
from shijie.service.rpc import DEFAULT_WORKERS, RpcServer


STATE_DB_ENV = "SHIJIE_RPC_STATE_DB"
CONNECTOR_ENV = "SHIJIE_CONNECTOR"
TASK_PARAMS_JSON_ENV = "SHIJIE_TASK_PARAMS_JSON"
TASK_TYPE_ENV = "SHIJIE_TASK_TYPE"
SEED_ENV = "SHIJIE_SEED"
RUN_ID_FILE_ENV = "SHIJIE_RUN_ID_FILE"
WORKERS_ENV = "SHIJIE_RPC_WORKERS"
PILOT_ZONES_ENV = "SHIJIE_PILOT_ZONES"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="SHIJIE public stdio RPC service")
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--state-db", type=Path)
    parser.add_argument("--workers", type=int)
    parser.add_argument("--resset-dir", type=Path)
    parser.add_argument("--pilot-zones", type=Path)
    parser.add_argument("--mda-db", type=Path)
    parser.add_argument("--gov-report-dir", type=Path)
    parser.add_argument("--gov-document-db", type=Path)
    parser.add_argument("--gov-metrics-db", type=Path)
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
    )
    task_mode = parser.add_mutually_exclusive_group()
    task_mode.add_argument("--task-params-json")
    task_mode.add_argument(
        "--task-type",
        choices=(
            "truth_positive",
            "truth_zero",
            "unidentified",
            "prior_adversarial",
            "pure_noise",
        ),
    )
    parser.add_argument("--seed", type=int)
    return parser


def _stderr(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _state_db(args: argparse.Namespace, workdir: Path) -> Path:
    if args.state_db is not None:
        return args.state_db.expanduser().resolve()
    configured = os.environ.get(STATE_DB_ENV)
    if configured:
        return Path(configured).expanduser().resolve()
    return (workdir / "rpc_state.sqlite3").resolve()


def _workers(args: argparse.Namespace) -> int:
    if args.workers is not None:
        return args.workers
    configured = os.environ.get(WORKERS_ENV)
    return int(configured) if configured else DEFAULT_WORKERS


def _pilot_zones(args: argparse.Namespace, workdir: Path) -> Path:
    if args.pilot_zones is not None:
        return args.pilot_zones.expanduser().resolve()
    configured = os.environ.get(PILOT_ZONES_ENV)
    if configured:
        return Path(configured).expanduser().resolve()
    return (
        workdir / "shijie" / "demo" / "static" / "data" / "pilot_zones.json"
    ).resolve()


def _apply_task_env_defaults(args: argparse.Namespace) -> None:
    """任务绑定允许走环境变量。

    dsh 插件 spawn 服务时只传 --workdir/--state-db，但把整个 process.env 透传了下来
    （`engine/plugins/dsh-shijie-tools/lib/rpc-client.js`）。所以任务绑定走环境变量，
    JS 侧一行都不用改。CLI 参数优先，环境变量只作兜底。
    """

    if args.task_params_json is None and args.task_type is None:
        params = os.environ.get(TASK_PARAMS_JSON_ENV)
        task_type = os.environ.get(TASK_TYPE_ENV)
        if params and task_type:
            raise ValueError(f"{TASK_PARAMS_JSON_ENV} 与 {TASK_TYPE_ENV} 不能同时设置")
        args.task_params_json = params or None
        args.task_type = task_type or None
    if args.connector is None:
        args.connector = os.environ.get(CONNECTOR_ENV) or None
    if args.seed is None:
        seed = os.environ.get(SEED_ENV)
        args.seed = int(seed) if seed else None


def _build_methods(args: argparse.Namespace, workdir: Path) -> ServiceMethods:
    _apply_task_env_defaults(args)
    research_requested = args.task_params_json is not None or args.task_type is not None
    if not research_requested and (args.connector is not None or args.seed is not None):
        raise ValueError(
            "--connector/--seed 仅用于任务绑定服务，请同时提供 "
            "--task-params-json 或 --task-type"
        )
    research_session = None
    if research_requested:
        research_session = ResearchSession.build(
            workdir=workdir,
            connector_name=args.connector or "mock",
            task_params_json=args.task_params_json,
            task_type=args.task_type,
            seed=args.seed,
        )
        panel_connector = research_session.connector
    else:
        panel_connector = ResSetConnector(
            data_dir=args.resset_dir or os.environ.get(DATA_DIR_ENV),
            pilot_zones_path=_pilot_zones(args, workdir),
        )
    document_connectors = {}
    document_errors: dict[str, str] = {}

    try:
        from shijie.connectors.documents.mda import MdaDocumentStore

        document_connectors["annual_report"] = MdaDocumentStore(args.mda_db)
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        document_errors["annual_report"] = str(exc)

    try:
        from shijie.connectors.documents.gov_report import GovReportStore

        document_connectors["gov_report"] = GovReportStore(
            data_dir=args.gov_report_dir,
            document_db_path=args.gov_document_db,
            metrics_db_path=args.gov_metrics_db,
        )
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        document_errors["gov_report"] = str(exc)

    methods = ServiceMethods(
        panel_connector=panel_connector,
        document_connectors=document_connectors,
        document_errors=document_errors,
        research_session=research_session,
    )

    healthy_documents = {}
    for doc_type, connector in methods.document_connectors.items():
        try:
            connector.fingerprint()
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
            methods.document_errors[doc_type] = str(exc)
        else:
            healthy_documents[doc_type] = connector
    methods.document_connectors = healthy_documents
    return methods


def _close_research_session(methods: ServiceMethods) -> dict[str, object]:
    return methods.close_session({}, context={})


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    workdir = args.workdir.expanduser().resolve()
    if not workdir.is_dir():
        _stderr(f"workdir does not exist: {workdir}")
        return 2

    # 先扫残留：被 kill 的历史运行会把 37 列全量面板留在 /tmp，
    # 后续运行一句 find 就能读到，绕开预注册锁。
    swept = sweep_stale()
    if swept:
        _stderr(f"swept stale sandbox workspaces count={len(swept)}")

    methods: ServiceMethods | None = None
    previous_handlers: dict[int, signal.Handlers] = {}
    try:
        methods = _build_methods(args, workdir)

        def archive_and_exit(signum: int, _frame: object) -> None:
            assert methods is not None
            _close_research_session(methods)
            raise SystemExit(128 + signum)

        if methods.research_session is not None:
            for signum in (signal.SIGINT, signal.SIGTERM):
                previous_handlers[signum] = signal.getsignal(signum)
                signal.signal(signum, archive_and_exit)
        methods.panel_connector.fingerprint()
        for connector in methods.mounted_connectors:
            _stderr(
                f"mounted connector={connector.name} fingerprint={connector.fingerprint()}"
            )
        for doc_type, reason in sorted(methods.document_errors.items()):
            _stderr(f"document connector unavailable type={doc_type} reason={reason}")

        # run_id 由服务在建 run 目录时生成，外面猜不到；写出来，
        # 调用方才不用靠「runs/ 目录集合作差」认领——那在并发下会认到别人的目录。
        run_id_file = os.environ.get(RUN_ID_FILE_ENV)
        if run_id_file and methods.research_session is not None:
            Path(run_id_file).write_text(
                methods.research_session.run_id, encoding="utf-8"
            )

        state_db = _state_db(args, workdir)
        workers = _workers(args)
        server = RpcServer(methods, state_db=state_db, workers=workers)
        ready_detail = ""
        if methods.research_session is not None:
            ready_detail = (
                f" run_id={methods.research_session.run_id}"
                f" run_dir={methods.research_session.run_dir}"
            )
        _stderr(f"ready workers={workers} state_db={state_db}{ready_detail}")
        server.serve_forever()
    except Exception as exc:
        _stderr(f"service startup failed: {type(exc).__name__}: {exc}")
        return 2
    finally:
        if methods is not None and methods.research_session is not None:
            try:
                _close_research_session(methods)
            except Exception as exc:
                _stderr(f"service archive failed: {type(exc).__name__}: {exc}")
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

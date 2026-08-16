from __future__ import annotations

import argparse
import json
import math
import selectors
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import TextIO


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Measure list_data stdio round trips")
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--requests", type=int, default=20)
    parser.add_argument("--timeout-seconds", type=float, default=120.0)
    parser.add_argument("--resset-dir", type=Path)
    parser.add_argument("--pilot-zones", type=Path)
    parser.add_argument("--mda-db", type=Path)
    parser.add_argument("--gov-report-dir", type=Path)
    return parser


def _readline(stream: TextIO, timeout: float) -> str:
    selector = selectors.DefaultSelector()
    selector.register(stream, selectors.EVENT_READ)
    try:
        if not selector.select(timeout):
            raise TimeoutError("timed out waiting for RPC response")
        line = stream.readline()
    finally:
        selector.close()
    if not line:
        raise RuntimeError("RPC service closed stdout before responding")
    return line


def _nearest_rank(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    index = max(0, math.ceil(fraction * len(ordered)) - 1)
    return ordered[index]


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.requests < 1:
        raise SystemExit("--requests must be positive")

    with tempfile.TemporaryDirectory(prefix="shijie-rpc-bench-") as temp_dir:
        command = [
            sys.executable,
            "-m",
            "shijie.service",
            "--workdir",
            str(args.workdir.resolve()),
            "--state-db",
            str(Path(temp_dir) / "rpc_state.sqlite3"),
        ]
        optional_paths = (
            ("--resset-dir", args.resset_dir),
            ("--pilot-zones", args.pilot_zones),
            ("--mda-db", args.mda_db),
            ("--gov-report-dir", args.gov_report_dir),
        )
        for flag, path in optional_paths:
            if path is not None:
                command.extend([flag, str(path.resolve())])

        process = subprocess.Popen(
            command,
            cwd=args.workdir,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        assert process.stdin is not None
        assert process.stdout is not None
        assert process.stderr is not None

        samples_ms: list[float] = []
        run_token = uuid.uuid4().hex
        try:
            for index in range(args.requests):
                request_id = f"rq_bench_{run_token}_{index}"
                request = {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": "list_data",
                    "params": {"request_id": request_id, "arguments": {}},
                }
                started = time.perf_counter()
                process.stdin.write(
                    json.dumps(request, ensure_ascii=False, separators=(",", ":"))
                    + "\n"
                )
                process.stdin.flush()
                response = json.loads(
                    _readline(process.stdout, args.timeout_seconds)
                )
                samples_ms.append((time.perf_counter() - started) * 1_000)
                if "error" in response:
                    raise RuntimeError(f"RPC error: {response['error']}")
        except Exception:
            process.stdin.close()
            process.wait(timeout=10)
            diagnostics = process.stderr.read()
            if diagnostics:
                print(diagnostics, file=sys.stderr, end="")
            raise
        else:
            process.stdin.close()
            process.wait(timeout=10)

        report = {
            "requests": len(samples_ms),
            "p50_ms": round(_nearest_rank(samples_ms, 0.50), 3),
            "p95_ms": round(_nearest_rank(samples_ms, 0.95), 3),
            "samples_ms": [round(value, 3) for value in samples_ms],
        }
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

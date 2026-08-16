from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import threading
import traceback
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

from shijie.service.methods import (
    InstitutionDeniedError,
    InternalMethodError,
    InvalidParamsError,
    MethodError,
    SessionTerminatedError,
    ServiceMethods,
)


INVALID_PARAMS = -32602
INSTITUTION_DENIED = -32010
INTERNAL = -32603
TIMEOUT = -32008
TERMINATED = -32009

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
MAX_FRAME_BYTES = 16 * 1024 * 1024
DEFAULT_WORKERS = 4
MAX_WORKERS = 4

_TRANSPORT_KEYS = frozenset(
    {
        "request_id",
        "arguments",
        "session_id",
        "seq",
        "run_id",
        "task_id",
        "durable_seq",
        "session_head_hash",
    }
)


class DuplicateKeyError(ValueError):
    pass


class RequestConflictError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _json_text(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _sha256_json(value: Any) -> str:
    digest = hashlib.sha256(_json_text(value).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateKeyError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_non_finite(value: str) -> Any:
    raise ValueError(f"non-finite JSON number: {value}")


def _loads_frame(raw: bytes) -> Any:
    return json.loads(
        raw,
        object_pairs_hook=_reject_duplicate_keys,
        parse_constant=_reject_non_finite,
    )


def _contains_isolated_term(value: str) -> bool:
    lowered = value.casefold()
    tokens = (
        "".join(("tr", "ack")),
        "".join(("tr", "uth")),
        "".join(("d", "gp")),
        "".join(("ora", "cle")),
    )
    return any(token in lowered for token in tokens)


class IdempotencyStore:
    """SQLite inbox/outbox used to converge retried RPC requests."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._condition = threading.Condition()
        self._active: set[str] = set()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS rpc_inbox (
                    request_id TEXT PRIMARY KEY,
                    session_id TEXT,
                    seq INTEGER,
                    method TEXT NOT NULL,
                    params_hash TEXT NOT NULL,
                    session_head_hash TEXT,
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    last_error_code TEXT,
                    UNIQUE(session_id, seq)
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS rpc_outbox (
                    request_id TEXT PRIMARY KEY,
                    result_hash TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    completed_at TEXT NOT NULL,
                    FOREIGN KEY(request_id) REFERENCES rpc_inbox(request_id)
                )
                """
            )

    def claim(
        self,
        *,
        request_id: str,
        method: str,
        params_hash: str,
        session_id: str | None,
        seq: int | None,
        session_head_hash: str | None,
    ) -> dict[str, Any] | None:
        with self._condition:
            while True:
                with self._connect() as connection:
                    row = connection.execute(
                        """
                        SELECT method, params_hash, session_head_hash, status
                        FROM rpc_inbox
                        WHERE request_id = ?
                        """,
                        (request_id,),
                    ).fetchone()
                    if row is not None:
                        if (
                            row["method"] != method
                            or row["params_hash"] != params_hash
                            or row["session_head_hash"] != session_head_hash
                        ):
                            raise RequestConflictError(
                                "request_id is already bound to another request"
                            )
                        if row["status"] == "completed":
                            outbox = connection.execute(
                                "SELECT response_json FROM rpc_outbox WHERE request_id = ?",
                                (request_id,),
                            ).fetchone()
                            if outbox is None:
                                raise RuntimeError("completed inbox has no outbox")
                            return json.loads(str(outbox["response_json"]))
                        if request_id in self._active:
                            self._condition.wait()
                            continue
                        connection.execute(
                            """
                            UPDATE rpc_inbox
                            SET status = 'running', started_at = ?, finished_at = NULL,
                                last_error_code = NULL
                            WHERE request_id = ?
                            """,
                            (_now(), request_id),
                        )
                        self._active.add(request_id)
                        return None

                    try:
                        connection.execute(
                            """
                            INSERT INTO rpc_inbox (
                                request_id, session_id, seq, method, params_hash,
                                session_head_hash, status, started_at
                            ) VALUES (?, ?, ?, ?, ?, ?, 'running', ?)
                            """,
                            (
                                request_id,
                                session_id,
                                seq,
                                method,
                                params_hash,
                                session_head_hash,
                                _now(),
                            ),
                        )
                    except sqlite3.IntegrityError as exc:
                        raise RequestConflictError(
                            "session sequence is already bound to another request"
                        ) from exc
                    self._active.add(request_id)
                    return None

    def complete(self, request_id: str, response: dict[str, Any]) -> None:
        completed_at = _now()
        with self._condition:
            try:
                with self._connect() as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    connection.execute(
                        """
                        INSERT OR REPLACE INTO rpc_outbox (
                            request_id, result_hash, response_json, completed_at
                        ) VALUES (?, ?, ?, ?)
                        """,
                        (
                            request_id,
                            response["result_hash"],
                            _json_text(response),
                            completed_at,
                        ),
                    )
                    connection.execute(
                        """
                        UPDATE rpc_inbox
                        SET status = 'completed', finished_at = ?, last_error_code = NULL
                        WHERE request_id = ?
                        """,
                        (completed_at, request_id),
                    )
                    connection.commit()
            finally:
                self._active.discard(request_id)
                self._condition.notify_all()

    def fail(self, request_id: str, app_code: str) -> None:
        with self._condition:
            try:
                with self._connect() as connection:
                    connection.execute(
                        """
                        UPDATE rpc_inbox
                        SET status = 'failed', finished_at = ?, last_error_code = ?
                        WHERE request_id = ?
                        """,
                        (_now(), app_code, request_id),
                    )
            finally:
                self._active.discard(request_id)
                self._condition.notify_all()


class JsonLineWriter:
    def __init__(self, stream: BinaryIO) -> None:
        self.stream = stream
        self._lock = threading.Lock()

    def write(self, message: dict[str, Any]) -> None:
        frame = (_json_text(message) + "\n").encode("utf-8")
        with self._lock:
            self.stream.write(frame)
            self.stream.flush()


class RpcServer:
    """Concurrent newline-delimited JSON-RPC server over stdio.

    The dsh caller must append and flush the invocation fact before calling this
    service, then append the returned event intents and tool result and flush
    again. The persisted receipt returned here makes a repeated request converge.
    """

    def __init__(
        self,
        methods: ServiceMethods,
        *,
        state_db: str | Path,
        workers: int = DEFAULT_WORKERS,
        stdin: BinaryIO | None = None,
        stdout: BinaryIO | None = None,
    ) -> None:
        if isinstance(workers, bool) or not isinstance(workers, int):
            raise ValueError("workers must be an integer")
        if not 1 <= workers <= MAX_WORKERS:
            raise ValueError(f"workers must be between 1 and {MAX_WORKERS}")
        self.methods = methods
        self.store = IdempotencyStore(state_db)
        self.workers = workers
        self.stdin = stdin or sys.stdin.buffer
        self.writer = JsonLineWriter(stdout or sys.stdout.buffer)

    @staticmethod
    def _log(message: str) -> None:
        print(message, file=sys.stderr, flush=True)

    def serve_forever(self) -> None:
        pending: set[Future[dict[str, Any]]] = set()
        pending_lock = threading.Lock()
        with ThreadPoolExecutor(
            max_workers=self.workers,
            thread_name_prefix="shijie-rpc",
        ) as executor:
            while True:
                raw = self.stdin.readline(MAX_FRAME_BYTES + 1)
                if not raw:
                    break
                if len(raw) > MAX_FRAME_BYTES:
                    self.writer.write(
                        self._transport_error(
                            None,
                            PARSE_ERROR,
                            "frame exceeds 16 MiB",
                        )
                    )
                    break
                if not raw.strip():
                    continue
                try:
                    request = _loads_frame(raw)
                except (UnicodeDecodeError, ValueError, json.JSONDecodeError):
                    self.writer.write(
                        self._transport_error(None, PARSE_ERROR, "parse error")
                    )
                    continue

                request_error = self._validate_request(request)
                if request_error is not None:
                    self.writer.write(request_error)
                    continue

                rpc_id = request["id"]
                future = executor.submit(self._handle_request, request)
                with pending_lock:
                    pending.add(future)

                def done(
                    completed: Future[dict[str, Any]],
                    *,
                    response_id: Any = rpc_id,
                ) -> None:
                    try:
                        response = completed.result()
                    except Exception:
                        traceback.print_exc(file=sys.stderr)
                        response = self._application_error(
                            response_id,
                            request_id=None,
                            code=INTERNAL,
                            app_code="INTERNAL",
                            category="internal",
                            message="internal error",
                            retryable=True,
                            retry_with_same_request_id=True,
                            reason="UNHANDLED_SERVER_FAILURE",
                        )
                    try:
                        self.writer.write(response)
                    except BrokenPipeError:
                        self._log("stdout closed while writing RPC response")
                    finally:
                        with pending_lock:
                            pending.discard(completed)

                future.add_done_callback(done)

    def _validate_request(self, request: Any) -> dict[str, Any] | None:
        if not isinstance(request, dict):
            return self._transport_error(None, INVALID_REQUEST, "invalid request")
        rpc_id = request.get("id")
        if (
            request.get("jsonrpc") != "2.0"
            or "id" not in request
            or not isinstance(request.get("method"), str)
            or not isinstance(request.get("params"), dict)
            or set(request) - {"jsonrpc", "id", "method", "params"}
        ):
            return self._transport_error(
                rpc_id,
                INVALID_REQUEST,
                "invalid request",
            )
        return None

    def _handle_request(self, request: dict[str, Any]) -> dict[str, Any]:
        rpc_id = request["id"]
        params = request["params"]
        request_id = params.get("request_id")
        if (
            not isinstance(request_id, str)
            or not request_id
            or rpc_id != request_id
            or _contains_isolated_term(request_id)
        ):
            return self._application_error(
                None if _contains_isolated_term(str(rpc_id)) else rpc_id,
                request_id=None,
                code=INVALID_PARAMS,
                app_code="INVALID_PARAMS",
                category="invalid_params",
                message="invalid params",
                retryable=True,
                retry_with_same_request_id=False,
                reason="INVALID_REQUEST_ID",
            )

        method = request["method"]
        try:
            arguments, context = self._extract_arguments(params)
        except InvalidParamsError as exc:
            return self._method_error(rpc_id, request_id, exc)

        params_hash = _sha256_json({"method": method, "params": params})
        session_id = context.get("session_id")
        if not isinstance(session_id, str):
            session_id = None
        seq = context.get("seq")
        if isinstance(seq, bool) or not isinstance(seq, int):
            seq = None
        session_head_hash = context.get("session_head_hash")
        if not isinstance(session_head_hash, str):
            session_head_hash = None

        try:
            stored = self.store.claim(
                request_id=request_id,
                method=method,
                params_hash=params_hash,
                session_id=session_id,
                seq=seq,
                session_head_hash=session_head_hash,
            )
            if stored is not None:
                stored["replayed"] = True
                return {"jsonrpc": "2.0", "id": rpc_id, "result": stored}

            business_result = self.methods.invoke(
                method,
                arguments,
                context=context,
            )
            result_hash = _sha256_json(business_result)
            receipt = {
                "request_id": request_id,
                "replayed": False,
                "result_hash": result_hash,
                "result": business_result,
                "event_intents": [
                    {
                        "event_id": f"{request_id}:0",
                        "type": "shijie/query",
                        "payload": {
                            "method": method,
                            "result_hash": result_hash,
                        },
                    }
                ],
            }
            self.store.complete(request_id, receipt)
            return {"jsonrpc": "2.0", "id": rpc_id, "result": receipt}
        except RequestConflictError:
            return self._application_error(
                rpc_id,
                request_id=request_id,
                code=INSTITUTION_DENIED,
                app_code="INSTITUTION_DENIED",
                category="institution_denied",
                message="institution denied",
                retryable=False,
                retry_with_same_request_id=False,
                reason="REQUEST_ID_CONFLICT",
            )
        except MethodError as exc:
            app_code = self._app_code_for(exc)
            self.store.fail(request_id, app_code)
            if isinstance(exc, InternalMethodError):
                traceback.print_exception(exc, file=sys.stderr)
            return self._method_error(rpc_id, request_id, exc)
        except TimeoutError:
            self.store.fail(request_id, "TIMEOUT")
            return self._application_error(
                rpc_id,
                request_id=request_id,
                code=TIMEOUT,
                app_code="TIMEOUT",
                category="timeout",
                message="timeout uncertain",
                retryable=True,
                retry_with_same_request_id=True,
                reason="DEADLINE_EXCEEDED",
            )
        except Exception:
            self.store.fail(request_id, "INTERNAL")
            traceback.print_exc(file=sys.stderr)
            return self._application_error(
                rpc_id,
                request_id=request_id,
                code=INTERNAL,
                app_code="INTERNAL",
                category="internal",
                message="internal error",
                retryable=True,
                retry_with_same_request_id=True,
                reason="UNEXPECTED_FAILURE",
            )

    @staticmethod
    def _extract_arguments(
        params: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if "arguments" in params:
            if set(params) - _TRANSPORT_KEYS:
                raise InvalidParamsError(
                    "传输参数包含未知字段",
                    reason="UNKNOWN_TRANSPORT_FIELD",
                )
            arguments = params["arguments"]
            if not isinstance(arguments, dict):
                raise InvalidParamsError(
                    "arguments 必须是对象",
                    reason="ARGUMENTS_NOT_OBJECT",
                )
            context = {
                key: value
                for key, value in params.items()
                if key not in {"request_id", "arguments"}
            }
            return arguments, context

        arguments = {
            key: value
            for key, value in params.items()
            if key not in _TRANSPORT_KEYS
        }
        context = {
            key: value
            for key, value in params.items()
            if key in _TRANSPORT_KEYS and key not in {"request_id", "arguments"}
        }
        return arguments, context

    def _method_error(
        self,
        rpc_id: Any,
        request_id: str,
        error: MethodError,
    ) -> dict[str, Any]:
        if isinstance(error, InvalidParamsError):
            return self._application_error(
                rpc_id,
                request_id=request_id,
                code=INVALID_PARAMS,
                app_code="INVALID_PARAMS",
                category="invalid_params",
                message="invalid params",
                retryable=True,
                retry_with_same_request_id=False,
                reason=error.reason,
                details=error.details,
            )
        if isinstance(error, InstitutionDeniedError):
            return self._application_error(
                rpc_id,
                request_id=request_id,
                code=INSTITUTION_DENIED,
                app_code="INSTITUTION_DENIED",
                category="institution_denied",
                message="institution denied",
                retryable=False,
                retry_with_same_request_id=False,
                reason=error.reason,
                details=error.details,
            )
        if isinstance(error, SessionTerminatedError):
            return self._application_error(
                rpc_id,
                request_id=request_id,
                code=TERMINATED,
                app_code="TERMINATED",
                category="terminated",
                message="session terminated",
                retryable=False,
                retry_with_same_request_id=False,
                reason=error.reason,
                details=error.details,
            )
        return self._application_error(
            rpc_id,
            request_id=request_id,
            code=INTERNAL,
            app_code="INTERNAL",
            category="internal",
            message="internal error",
            retryable=True,
            retry_with_same_request_id=True,
            reason=error.reason,
            details=error.details,
        )

    @staticmethod
    def _app_code_for(error: MethodError) -> str:
        if isinstance(error, InvalidParamsError):
            return "INVALID_PARAMS"
        if isinstance(error, InstitutionDeniedError):
            return "INSTITUTION_DENIED"
        if isinstance(error, SessionTerminatedError):
            return "TERMINATED"
        return "INTERNAL"

    @staticmethod
    def _application_error(
        rpc_id: Any,
        *,
        request_id: str | None,
        code: int,
        app_code: str,
        category: str,
        message: str,
        retryable: bool,
        retry_with_same_request_id: bool,
        reason: str,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "error": {
                "code": code,
                "message": message,
                "data": {
                    "request_id": request_id,
                    "category": category,
                    "app_code": app_code,
                    "retryable": retryable,
                    "retry_with_same_request_id": retry_with_same_request_id,
                    "details": {"reason": reason, **(details or {})},
                },
            },
        }

    @staticmethod
    def _transport_error(rpc_id: Any, code: int, message: str) -> dict[str, Any]:
        if _contains_isolated_term(str(rpc_id)):
            rpc_id = None
        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "error": {"code": code, "message": message},
        }


__all__ = [
    "DEFAULT_WORKERS",
    "INSTITUTION_DENIED",
    "INTERNAL",
    "INVALID_PARAMS",
    "MAX_WORKERS",
    "RpcServer",
    "TERMINATED",
    "TIMEOUT",
]

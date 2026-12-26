"""Local SQLite primary implementing the libsql 0.1.11 sync endpoints."""

from __future__ import annotations

import base64
import json
import multiprocessing
import os
import sqlite3
import threading
import time
import uuid
from collections.abc import Generator
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from multiprocessing.connection import Connection
from pathlib import Path
from typing import NotRequired, TypedDict

WireObject = dict[str, object]

_FRAME_SIZE = 24 + 4096


class Value(TypedDict):
    type: str
    value: NotRequired[str | int | float]
    base64: NotRequired[str]


class Statement(TypedDict, total=False):
    sql: str | None
    sql_id: int
    args: list[Value]


class Condition(TypedDict):
    type: str
    step: NotRequired[int]
    cond: NotRequired[Condition]
    conds: NotRequired[list[Condition]]


class Step(TypedDict):
    stmt: Statement
    condition: NotRequired[Condition | None]


class Batch(TypedDict):
    steps: list[Step]


class Request(Statement):
    type: str
    stmt: NotRequired[Statement]
    batch: NotRequired[Batch]


class Post(TypedDict, total=False):
    baton: str | None
    requests: list[Request]
    batch: Batch


def _decode(value: Value) -> str | int | float | bytes | None:
    match value["type"]:
        case "null":
            return None
        case "integer":
            assert "value" in value
            return int(value["value"])
        case "float":
            assert "value" in value
            return float(value["value"])
        case "text":
            assert "value" in value
            return str(value["value"])
        case "blob":
            assert "base64" in value
            return base64.b64decode(value["base64"] + "==")
    raise ValueError(value)


def _encode(value: object) -> WireObject:
    if value is None:
        return {"type": "null"}
    if isinstance(value, int):
        return {"type": "integer", "value": str(value)}
    if isinstance(value, float):
        return {"type": "float", "value": value}
    if isinstance(value, str):
        return {"type": "text", "value": value}
    if isinstance(value, bytes):
        return {"type": "blob", "base64": base64.b64encode(value).decode().rstrip("=")}
    raise TypeError(type(value))


def _error(error: sqlite3.Error) -> WireObject:
    return {"message": str(error), "code": getattr(error, "sqlite_errorname", "SQLITE_ERROR")}


@dataclass
class Result:
    cols: list[WireObject]
    rows: list[list[WireObject]]
    affected_row_count: int
    last_insert_rowid: str

    def objects(self) -> WireObject:
        return {
            "cols": list(self.cols),
            "rows": [list(row) for row in self.rows],
            "affected_row_count": self.affected_row_count,
            "last_insert_rowid": self.last_insert_rowid,
            "replication_index": None,
        }


@dataclass
class Stream:
    connection: sqlite3.Connection
    statements: dict[int, str] = field(default_factory=dict)
    idle_since: float = field(default_factory=time.monotonic)
    active_requests: int = 0

    def sql(self, statement: Statement) -> str:
        sql = statement.get("sql")
        if sql is not None:
            return sql
        assert "sql_id" in statement
        return self.statements[statement["sql_id"]]

    def execute(self, statement: Statement) -> Result:
        cursor = self.connection.execute(
            self.sql(statement), [_decode(arg) for arg in statement.get("args", [])]
        )
        return Result(
            [{"name": column[0], "decltype": None} for column in cursor.description or []],
            [[_encode(value) for value in row] for row in cursor.fetchall()],
            max(cursor.rowcount, 0),
            str(cursor.lastrowid or 0),
        )

    def condition(
        self, cond: Condition, results: list[Result | None], errors: list[WireObject | None]
    ) -> bool:
        match cond["type"]:
            case "ok":
                assert "step" in cond
                return results[cond["step"]] is not None
            case "error":
                assert "step" in cond
                return errors[cond["step"]] is not None
            case "not":
                assert "cond" in cond
                return not self.condition(cond["cond"], results, errors)
            case "is_autocommit":
                return not self.connection.in_transaction
            case "and":
                assert "conds" in cond
                return all(self.condition(item, results, errors) for item in cond["conds"])
            case "or":
                assert "conds" in cond
                return any(self.condition(item, results, errors) for item in cond["conds"])
        raise ValueError(cond)

    def batch(self, batch: Batch) -> tuple[list[Result | None], list[WireObject | None]]:
        results: list[Result | None] = []
        errors: list[WireObject | None] = []
        for step in batch["steps"]:
            result = None
            error = None
            cond = step.get("condition")
            if cond is None or self.condition(cond, results, errors):
                try:
                    result = self.execute(step["stmt"])
                except sqlite3.Error as exc:
                    error = _error(exc)
            results.append(result)
            errors.append(error)
        return results, errors

    def request(self, request: Request) -> WireObject:
        kind = request["type"]
        match kind:
            case "close":
                pass
            case "store_sql":
                assert "sql_id" in request
                self.statements[request["sql_id"]] = self.sql(request)
            case "close_sql":
                assert "sql_id" in request
                self.statements.pop(request["sql_id"], None)
            case "get_autocommit":
                return {"type": kind, "is_autocommit": not self.connection.in_transaction}
            case "execute":
                assert "stmt" in request
                return {"type": kind, "result": self.execute(request["stmt"]).objects()}
            case "batch":
                assert "batch" in request
                results, errors = self.batch(request["batch"])
                return {
                    "type": kind,
                    "result": {
                        "step_results": [
                            result.objects() if result else None for result in results
                        ],
                        "step_errors": list(errors),
                        "replication_index": None,
                    },
                }
            case "sequence":
                pending = ""
                for part in self.sql(request).split(";"):
                    pending += part + ";"
                    if sqlite3.complete_statement(pending):
                        if pending.strip(" \n;"):
                            self.connection.execute(pending)
                        pending = ""
            case "describe":
                sql = self.sql(request)
                cols: list[WireObject] = []
                params = [{"name": None} for _ in range(sql.count("?"))]
                if sql.lstrip().upper().startswith(("SELECT", "WITH RECURSIVE")):
                    inner = sql.rstrip().rstrip(";")
                    cursor = self.connection.execute(
                        f"SELECT * FROM ({inner}) LIMIT 0", [None] * len(params)
                    )
                    cols = [{"name": col[0], "decltype": None} for col in cursor.description or []]
                return {
                    "type": kind,
                    "result": {
                        "params": list(params),
                        "cols": list(cols),
                        "is_explain": False,
                        "is_readonly": bool(cols),
                    },
                }
            case _:
                raise ValueError(request)
        return {"type": kind}


class Primary:
    def __init__(self, directory: Path, delay: float) -> None:
        self.path = directory / "primary.db"
        self.delay = delay
        self.lock = threading.Lock()
        self.streams: dict[str, Stream] = {}
        self.exports = 0
        self.committed = 0
        with closing(self.connect()) as connection:
            connection.execute("PRAGMA page_size=4096")
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("CREATE TABLE boot (value INTEGER)")
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.base = self.path.read_bytes()
        self.keeper = self.connect()
        self.keeper.execute("INSERT INTO boot VALUES (1)")

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.path, isolation_level=None, check_same_thread=False, timeout=10
        )
        connection.execute("PRAGMA wal_autocheckpoint=0")
        return connection

    def frames(self, start: int, end: int) -> bytes:
        with self.lock, self.path.with_suffix(".db-wal").open("rb") as wal:
            salt = wal.read(32)[16:24]
            size = os.fstat(wal.fileno()).st_size
            offset = 32 + self.committed * _FRAME_SIZE
            while offset + _FRAME_SIZE <= size:
                wal.seek(offset)
                header = wal.read(24)
                if header[8:16] != salt:
                    break
                offset += _FRAME_SIZE
                if int.from_bytes(header[4:8], "big"):
                    self.committed = (offset - 32) // _FRAME_SIZE
            count = min(end - 1, self.committed) - start + 1
            if count <= 0:
                return b""
            wal.seek(32 + (start - 1) * _FRAME_SIZE)
            return wal.read(count * _FRAME_SIZE)

    def expire(self, stop: threading.Event) -> None:
        while not stop.wait(0.1):
            with self.lock:
                now = time.monotonic()
                expired = [
                    key
                    for key, stream in self.streams.items()
                    if stream.active_requests == 0 and now - stream.idle_since > 2
                ]
                for key in expired:
                    self.streams.pop(key).connection.close()


def _cursor(stream: Stream, batch: Batch, baton: str) -> bytes:
    lines: list[WireObject] = [{"baton": baton, "base_url": None}]
    results, errors = stream.batch(batch)
    for index, (result, error) in enumerate(zip(results, errors, strict=True)):
        if error is not None:
            lines.append({"type": "step_error", "step": index, "error": error})
        if result is not None:
            lines.append({"type": "step_begin", "step": index, "cols": list(result.cols)})
            lines.extend({"type": "row", "row": list(row)} for row in result.rows)
            lines.append(
                {
                    "type": "step_end",
                    "affected_row_count": result.affected_row_count,
                    "last_insert_rowid": result.last_insert_rowid,
                }
            )
    return "".join(json.dumps(line) + "\n" for line in lines).encode()


def _handler(primary: Primary) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        disable_nagle_algorithm = True

        def reply(self, status: int, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            time.sleep(primary.delay)
            parts = self.path.strip("/").split("/")
            if parts == ["info"]:
                self.reply(200, b'{"current_generation":1}')
            elif parts == ["export", "1"]:
                with primary.lock:
                    primary.exports += 1
                    (primary.path.parent / "exports").write_text(str(primary.exports))
                self.reply(200, primary.base)
            elif len(parts) == 4 and parts[:2] == ["sync", "1"]:
                data = primary.frames(int(parts[2]), int(parts[3]))
                if data:
                    self.reply(200, data)
                else:
                    self.reply(400, b'{"generation":1}')
            else:
                self.reply(404, b"")

        def do_POST(self) -> None:
            request: Post = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            baton = request.get("baton")
            with primary.lock:
                if baton is None:
                    baton = uuid.uuid4().hex
                    primary.streams[baton] = Stream(primary.connect())
                stream = primary.streams.get(baton)
                if stream is not None:
                    stream.active_requests += 1
            if stream is None:
                self.reply(400, b'{"message":"stream expired"}')
                return
            closed = False
            try:
                time.sleep(primary.delay)
                if self.path == "/v3/cursor":
                    assert "batch" in request
                    body = _cursor(stream, request["batch"], baton)
                else:
                    responses: list[WireObject] = []
                    assert "requests" in request
                    for item in request["requests"]:
                        try:
                            responses.append({"type": "ok", "response": stream.request(item)})
                        except sqlite3.Error as exc:
                            responses.append({"type": "error", "error": _error(exc)})
                        closed |= item["type"] == "close"
                    body = json.dumps(
                        {"baton": None if closed else baton, "base_url": None, "results": responses}
                    ).encode()
                self.reply(200, body)
            finally:
                with primary.lock:
                    stream.active_requests -= 1
                    stream.idle_since = time.monotonic()
                    if closed and stream.active_requests == 0:
                        primary.streams.pop(baton).connection.close()

        def log_message(self, format: str, *args: object) -> None:
            pass

    return Handler


class _Server(ThreadingHTTPServer):
    request_queue_size = 128


@dataclass(frozen=True)
class PrimaryInfo:
    path: Path

    @property
    def exports(self) -> int:
        return int((self.path.parent / "exports").read_text())


def _serve(directory: Path, delay: float, ready: Connection) -> None:
    primary = Primary(directory, delay)
    stop = threading.Event()
    cleaner = threading.Thread(target=primary.expire, args=(stop,))
    with _Server(("127.0.0.1", 0), _handler(primary)) as server:
        serving = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        serving.start()
        cleaner.start()
        try:
            ready.send(f"http://127.0.0.1:{server.server_port}")
            ready.poll(150)
            ready.close()
        finally:
            server.shutdown()
            serving.join()
            stop.set()
            cleaner.join()
    for stream in primary.streams.values():
        stream.connection.close()
    primary.keeper.close()


@contextmanager
def serve_primary(
    directory: Path, delay: float = 0.02
) -> Generator[tuple[PrimaryInfo, str], None, None]:
    context = multiprocessing.get_context("spawn")
    receive, send = context.Pipe()
    process = context.Process(target=_serve, args=(directory, delay, send))
    process.start()
    send.close()
    try:
        assert receive.poll(10), "replica primary did not start"
        url = receive.recv()
        assert isinstance(url, str)
        yield PrimaryInfo(directory / "primary.db"), url
    finally:
        with suppress(BrokenPipeError, EOFError):
            receive.send(None)
        receive.close()
        process.join(5)
        if process.is_alive():
            process.kill()
            process.join()

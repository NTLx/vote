"""Narrow database interface for Vote's SQLite and Hrana 3 HTTP backends.

https://github.com/tursodatabase/libsql/blob/main/docs/HRANA_3_SPEC.md
Each remote connection owns a server stream; ambiguous writes are never retried.
"""
import base64
import http.client
import json
import os
import re
import sqlite3
from collections.abc import Mapping
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


def remote_settings():
    url = os.environ.get("TURSO_DATABASE_URL", "").strip()
    token = os.environ.get("TURSO_AUTH_TOKEN", "").strip()
    if os.environ.get("VERCEL") == "1" or url or token:
        if not url or not token:
            raise RuntimeError("TURSO_DATABASE_URL and TURSO_AUTH_TOKEN are required")
        return url, token
    return None


def connect(path):
    settings = remote_settings()
    if settings:
        return RemoteConnection(*settings)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


class Row:
    def __init__(self, columns, values):
        self.columns = columns
        self.values = values

    def keys(self):
        return self.columns

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                key = self.columns.index(key)
            except ValueError:
                raise IndexError("No such column") from None
        return self.values[key]

    def __iter__(self):
        return iter(self.values)

    def __len__(self):
        return len(self.values)


def encode(value):
    if value is None:
        return {"type": "null"}
    if isinstance(value, int):
        if not -(2**63) <= value < 2**63:
            raise OverflowError("SQLite INTEGER out of range")
        return {"type": "integer", "value": str(int(value))}
    if isinstance(value, float):
        return {"type": "float", "value": value}
    if isinstance(value, str):
        return {"type": "text", "value": value}
    if isinstance(value, bytes):
        return {"type": "blob", "base64": base64.b64encode(value).decode("ascii")}
    raise TypeError("Unsupported SQL parameter type")


def decode(value):
    kind = value["type"]
    if kind == "null":
        return None
    if kind == "integer":
        return int(value["value"])
    if kind == "text":
        return value["value"]
    if kind == "float":
        return float("nan") if value["value"] is None else float(value["value"])
    if kind == "blob":
        data = value["base64"]
        return base64.b64decode(data + "=" * (-len(data) % 4))
    raise sqlite3.DatabaseError("Unknown remote SQL value type")


def statement(sql, parameters=()):
    stmt = {"sql": sql, "want_rows": True}
    if isinstance(parameters, Mapping):
        # Vote's static SQL uses colon-prefixed identifiers. Like SQLite,
        # ignore extra mapping keys (shared query parameters).
        names = dict.fromkeys(re.findall(r":([A-Za-z_][A-Za-z_0-9]*)", sql))
        stmt["named_args"] = [{"name": name, "value": encode(parameters[name])} for name in names]
    else:
        stmt["args"] = [encode(value) for value in parameters]
    return stmt


class Result:
    def __init__(self, data):
        columns = [col["name"] for col in data["cols"]]
        self.rows = iter(Row(columns, [decode(v) for v in row]) for row in data["rows"])
        self.rowcount = int(data["affected_row_count"])

    def __iter__(self):
        return self.rows

    def fetchone(self):
        return next(self.rows, None)

    def fetchall(self):
        return list(self.rows)


def sql_error(error):
    code = error.get("extended_code") or error.get("code") or ""
    if code.startswith("SQLITE_CONSTRAINT"):
        return sqlite3.IntegrityError("Remote SQL constraint violation")
    # Never expose tokens, endpoint URLs, SQL arguments or response bodies.
    return sqlite3.OperationalError("Remote SQL failed: " + code if re.fullmatch(r"[A-Z_0-9]+", code) else "Remote SQL failed")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def checked_url(url):
    if url.startswith("libsql://"):
        url = "https://" + url[len("libsql://"):]
    parsed = urlsplit(url)
    if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
            or (parsed.scheme != "https" and not (
                parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1")
                and os.environ.get("VERCEL") != "1"))):
        raise RuntimeError("Turso requires HTTPS (HTTP is allowed only for local tests)")
    return url.rstrip("/")


class RemoteConnection:
    def __init__(self, url, token):
        self.base_url = checked_url(url)
        self.original_host = urlsplit(self.base_url).hostname
        self.token = token
        self.baton = None
        self.in_transaction = False
        self.closed = False
        self.opener = build_opener(NoRedirect())
        try:
            self.execute("PRAGMA foreign_keys = ON")
            row = self.execute("PRAGMA foreign_keys").fetchone()
            if row is None or row[0] != 1:
                raise sqlite3.OperationalError("Remote database must enforce foreign keys")
        except BaseException:
            self.close()
            raise

    def _pipeline(self, requests):
        if self.closed:
            raise sqlite3.ProgrammingError("Remote connection is closed")
        try:
            request = Request(
                self.base_url + "/v3/pipeline",
                data=json.dumps({"baton": self.baton, "requests": requests}, allow_nan=False).encode(),
                headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"},
                method="POST",
            )
            with self.opener.open(request, timeout=10) as response:
                payload = json.load(response)
            self.baton = payload["baton"]
            if payload.get("base_url"):
                target = checked_url(payload["base_url"])
                host = urlsplit(target).hostname
                if host != self.original_host and not (
                    self.original_host.endswith(".turso.io") and host.endswith(".turso.io")
                ):
                    raise ValueError("Unexpected remote database host")
                self.base_url = target
            results = payload["results"]
            if len(results) != len(requests):
                raise ValueError("Incomplete remote SQL response")
            return results
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, RuntimeError):
            # Never replay an ambiguous write or continue a transaction on
            # a new stream after a transport failure.
            self.closed = True
            self.baton = None
            raise sqlite3.OperationalError("Remote database transport failed; operation not retried") from None

    def _batch(self, statements, expected_transaction):
        if not statements:
            return []
        steps = []
        for stmt in statements:
            conditions = []
            if self.in_transaction:
                conditions.append({"type": "not", "cond": {"type": "is_autocommit"}})
            if steps:
                conditions.append({"type": "ok", "step": len(steps) - 1})
            step = {"stmt": stmt}
            if conditions:
                step["condition"] = conditions[0] if len(conditions) == 1 else {"type": "and", "conds": conditions}
            steps.append(step)
        batch, state = self._pipeline([
            {"type": "batch", "batch": {"steps": steps}},
            {"type": "get_autocommit"},
        ])
        if state["type"] != "ok":
            self.close()
            raise sqlite3.OperationalError("Remote transaction state unavailable")
        self.in_transaction = not state["response"]["is_autocommit"]
        if batch["type"] != "ok":
            raise sql_error(batch["error"])
        data = batch["response"]["result"]
        for error in data["step_errors"]:
            if error is not None:
                raise sql_error(error)
        if (self.in_transaction != expected_transaction
                or (self.in_transaction and not self.baton)
                or any(result is None for result in data["step_results"])):
            self.close()
            raise sqlite3.OperationalError("Remote transaction was lost or a statement was skipped")
        return [Result(result) for result in data["step_results"]]

    def execute(self, sql, parameters=()):
        command = sql.strip().split()[0].upper()
        if command in ("INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "ALTER", "DROP") and not self.in_transaction:
            raise sqlite3.ProgrammingError("Remote writes require an explicit transaction")
        expected = command == "BEGIN" or (self.in_transaction and command not in ("COMMIT", "ROLLBACK"))
        return self._batch([statement(sql, parameters)], expected)[0]

    def executemany(self, sql, parameters):
        if not self.in_transaction:
            raise sqlite3.ProgrammingError("Remote batch requires an explicit transaction")
        return self._batch([statement(sql, args) for args in parameters], True)

    def executescript(self, script):
        if not self.in_transaction:
            raise sqlite3.ProgrammingError("Remote schema requires an explicit transaction")
        statements = []
        pending = ""
        for line in script.splitlines(keepends=True):
            pending += line
            if sqlite3.complete_statement(pending):
                statements.append(statement(pending))
                pending = ""
        if pending.strip():
            raise sqlite3.ProgrammingError("Incomplete schema statement")
        self._batch(statements, True)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if self.closed:
            if exc_type is None:
                raise sqlite3.OperationalError("Remote transaction is unavailable")
            return
        if self.in_transaction:
            if exc_type is None:
                self.execute("COMMIT")
            else:
                try:
                    self.execute("ROLLBACK")
                except sqlite3.Error:
                    self.close()

    def close(self):
        if not self.closed and self.baton:
            try:
                self._pipeline([{"type": "close"}])
            except sqlite3.Error:
                pass
        self.closed = True
        self.baton = None

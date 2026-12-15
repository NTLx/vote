"""Contract checks for the remote SQL adapter.

Real-server checks are enabled only for the disposable loopback CI service.
"""
import os
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from unittest.mock import patch

from database import RemoteConnection, Row, checked_url, decode, encode, remote_settings, statement


class DatabaseContractTest(unittest.TestCase):
    def test_named_parameters_ignore_unused_and_keep_large_ids(self):
        stmt = statement("SELECT :id, :id, :name", {"id": -(2**63), "name": "场地", "unused": 1})
        self.assertEqual(stmt["named_args"], [
            {"name": "id", "value": {"type": "integer", "value": str(-(2**63))}},
            {"name": "name", "value": {"type": "text", "value": "场地"}},
        ])
        self.assertEqual(decode(encode(2**63 - 1)), 2**63 - 1)
        with self.assertRaises(OverflowError):
            encode(2**63)

    def test_row_supports_sqlite_access(self):
        row = Row(["id", "label"], [-1, "A"])
        self.assertEqual(row[0], -1)
        self.assertEqual(row["label"], "A")
        self.assertEqual(dict(row), {"id": -1, "label": "A"})
        self.assertEqual(tuple(row), (-1, "A"))
        with self.assertRaises(IndexError):
            row["absent"]

    def test_vercel_never_falls_back_to_local_disk(self):
        with patch.dict(os.environ, {"VERCEL": "1"}, clear=True):
            with self.assertRaises(RuntimeError):
                remote_settings()
            with self.assertRaises(RuntimeError):
                checked_url("http://127.0.0.1:8080")
        with patch.dict(os.environ, {"TURSO_DATABASE_URL": "libsql://example.turso.io"}, clear=True):
            with self.assertRaises(RuntimeError):
                remote_settings()
        self.assertEqual(checked_url("libsql://example.turso.io"), "https://example.turso.io")


@unittest.skipUnless(os.environ.get("VOTE_TEST_REMOTE") == "1", "requires disposable libSQL service")
class RemoteDatabaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get("TURSO_DATABASE_URL") != "http://127.0.0.1:8080":
            raise RuntimeError("Refusing to test against a non-loopback database")

    def connection(self):
        return RemoteConnection(os.environ["TURSO_DATABASE_URL"], os.environ["TURSO_AUTH_TOKEN"])

    def test_transaction_rollback_foreign_keys_returning_and_persistence(self):
        with closing(self.connection()) as first, closing(self.connection()) as second:
            with first:
                first.execute("BEGIN IMMEDIATE")
                first.execute("CREATE TABLE IF NOT EXISTS contract_parent (id INTEGER PRIMARY KEY)")
                first.execute("CREATE TABLE IF NOT EXISTS contract_child (id INTEGER PRIMARY KEY, parent_id INTEGER REFERENCES contract_parent(id) ON DELETE CASCADE)")
                first.execute("DELETE FROM contract_child")
                first.execute("DELETE FROM contract_parent")
                large = -(2**53 + 1)
                row = first.execute("INSERT INTO contract_parent VALUES (:id) RETURNING id", {"id": large}).fetchone()
                self.assertEqual(row["id"], large)
                self.assertEqual(first.execute("INSERT INTO contract_child VALUES (?, ?)", (1, large)).rowcount, 1)
            self.assertEqual(second.execute("SELECT id FROM contract_parent").fetchone()[0], large)
            with self.assertRaises(sqlite3.IntegrityError):
                with first:
                    first.execute("BEGIN IMMEDIATE")
                    first.execute("DELETE FROM contract_parent WHERE id = ?", (large,))
                    first.execute("INSERT INTO contract_child VALUES (2, 42)")
            self.assertEqual(second.execute("SELECT COUNT(*) FROM contract_child").fetchone()[0], 1)
            with first:
                first.execute("BEGIN IMMEDIATE")
                first.execute("DELETE FROM contract_parent")
            self.assertEqual(second.execute("SELECT COUNT(*) FROM contract_child").fetchone()[0], 0)

    def test_missing_transaction_cannot_write(self):
        with closing(self.connection()) as db:
            with self.assertRaises(sqlite3.ProgrammingError):
                db.execute("DELETE FROM polls")

    def test_server_side_guard_prevents_write_after_lost_transaction(self):
        with closing(self.connection()) as db:
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE IF NOT EXISTS contract_guard (id INTEGER PRIMARY KEY)")
                db.execute("DELETE FROM contract_guard")
            db.execute("BEGIN IMMEDIATE")
            # Simulate a server-side rollback while the caller still believes
            # it holds a transaction. The next write must be skipped.
            db._pipeline([{"type": "execute", "stmt": {"sql": "ROLLBACK"}}])
            with self.assertRaises(sqlite3.Error):
                db.execute("INSERT INTO contract_guard VALUES (1)")
        with closing(self.connection()) as verifier:
            self.assertEqual(verifier.execute("SELECT COUNT(*) FROM contract_guard").fetchone()[0], 0)

    def test_independent_streams_allocate_distinct_ids(self):
        with closing(self.connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS contract_sequence (id INTEGER PRIMARY KEY, last_id INTEGER NOT NULL)")
            db.execute("INSERT OR REPLACE INTO contract_sequence VALUES (1, 0)")
        barrier = Barrier(2)

        def allocate():
            with closing(self.connection()) as db:
                barrier.wait(timeout=5)
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    return db.execute("UPDATE contract_sequence SET last_id = last_id - 1 WHERE id = 1 RETURNING last_id").fetchone()[0]

        with ThreadPoolExecutor(max_workers=2) as executor:
            ids = list(executor.map(lambda _: allocate(), range(2)))
        self.assertEqual(set(ids), {-1, -2})
        with closing(self.connection()) as db:
            self.assertEqual(db.execute("SELECT last_id FROM contract_sequence").fetchone()[0], -2)

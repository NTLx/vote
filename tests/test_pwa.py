import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, contextmanager
from datetime import date, timedelta
from pathlib import Path

TEST_ROOT = tempfile.TemporaryDirectory(prefix="vote-pwa-tests-")
os.environ["SECRET_KEY"] = "test-secret-key"
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "test-admin-password"
os.environ["VOTE_DATABASE"] = str(Path(TEST_ROOT.name) / "vote.sqlite3")
os.environ["VOTE_BUILD_ID"] = "pwa-test-build"

# The remote matrix may only use the ephemeral loopback CI server.
REMOTE_TEST = os.environ.get("VOTE_TEST_REMOTE") == "1"
if REMOTE_TEST:
    if os.environ.get("TURSO_DATABASE_URL") != "http://127.0.0.1:8080":
        raise RuntimeError("Remote tests require the isolated loopback libSQL server")
elif os.environ.get("TURSO_DATABASE_URL") or os.environ.get("TURSO_AUTH_TOKEN") or os.environ.get("VERCEL") == "1":
    raise RuntimeError("Refusing to run database fixtures against a configured deployment")

import app as vote_app  # noqa: E402
from app import app, ensure_option_status_columns  # noqa: E402


class FixtureResult:
    def __init__(self, result, row_factory):
        self.result = result
        self.row_factory = row_factory

    def convert(self, row):
        return row if row is None or self.row_factory else tuple(row)

    def fetchone(self):
        return self.convert(self.result.fetchone())

    def fetchall(self):
        return [self.convert(row) for row in self.result.fetchall()]

    def __iter__(self):
        return (self.convert(row) for row in self.result)


class FixtureConnection:
    def __init__(self, conn):
        self.conn = conn
        self.row_factory = None

    def execute(self, sql, args=()):
        return FixtureResult(self.conn.execute(sql, args), self.row_factory)

    def executemany(self, sql, args):
        return self.conn.executemany(sql, args)

    def executescript(self, script):
        return self.conn.executescript(script)


@contextmanager
def fixture_database(path):
    if REMOTE_TEST:
        with closing(vote_app.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield FixtureConnection(db)
    else:
        with closing(sqlite3.connect(path)) as db, db:
            yield db


class PwaRoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.config.update(TESTING=True)
        cls.client = app.test_client()

    def test_manifest_declares_standalone_root_app(self):
        response = self.client.get("/static/manifest.webmanifest?v=pwa-test-build")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/manifest+json")
        manifest = json.loads(response.get_data(as_text=True))
        response.close()
        self.assertEqual(manifest["start_url"], "/")
        self.assertEqual(manifest["scope"], "/")
        self.assertEqual(manifest["display"], "standalone")
        icon_sizes = " ".join(icon["sizes"] for icon in manifest["icons"])
        self.assertIn("192x192", icon_sizes)
        self.assertIn("512x512", icon_sizes)
        self.assertTrue(any(icon["sizes"] == "400x400" for icon in manifest["icons"]))
        icon = self.client.get("/static/pwa/icon.svg")
        self.assertEqual(icon.status_code, 200)
        self.assertEqual(icon.mimetype, "image/svg+xml")
        icon.close()

    def test_service_worker_has_root_scope_and_is_not_http_cached(self):
        response = self.client.get("/sw.js?v=pwa-test-build")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("Service-Worker-Allowed"), "/")
        self.assertIn("no-store", response.headers.get("Cache-Control", ""))
        self.assertIn("install", response.get_data(as_text=True))
        response.close()

    def test_pwa_csp_is_same_origin_only(self):
        response = self.client.get("/scoreboard")
        policy = response.headers["Content-Security-Policy"]
        self.assertIn("worker-src 'self'", policy)
        self.assertIn("manifest-src 'self'", policy)
        self.assertIn("connect-src 'self'", policy)
        self.assertIn("media-src 'self'", policy)

    def test_offline_pages_are_public_and_contain_no_csrf_form_data(self):
        for path in ("/offline", "/offline/scoreboard"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers.get("X-Vote-Build-Id"), "pwa-test-build")
                html = response.get_data(as_text=True)
                self.assertNotIn("csrf", html.lower())
                if path == "/offline":
                    self.assertIn('data-l10n-text-en="Cannot connect to the Vote server"', html)
                self.assertIn("no-store", response.headers.get("Cache-Control", ""))
                self.assertIsNone(response.headers.get("Set-Cookie"))

    def test_offline_scoreboard_uses_versioned_local_assets_and_whistle(self):
        response = self.client.get("/offline/scoreboard")
        html = response.get_data(as_text=True)
        self.assertIn("scoreboard.css?v=pwa-test-build", html)
        self.assertIn("scoreboard.js?v=pwa-test-build", html)
        self.assertIn("whistle.mp3?v=pwa-test-build", html)
        self.assertIn("score-offline-status", html)

    def test_dynamic_pages_are_never_http_cached(self):
        for path in ("/", "/scoreboard", "/aa"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertIn("no-store", response.headers.get("Cache-Control", ""))

    def test_base_template_versions_shared_assets(self):
        response = self.client.get("/scoreboard")
        html = response.get_data(as_text=True)
        self.assertIn("site.css?v=pwa-test-build", html)
        self.assertIn("language.js?v=pwa-test-build", html)
        self.assertIn("pwa.js?v=pwa-test-build", html)
        self.assertIn("manifest.webmanifest?v=pwa-test-build", html)

    def test_worker_only_caches_static_assets_and_never_takes_over_mid_match(self):
        response = self.client.get("/sw.js")
        script = response.get_data(as_text=True)
        response.close()
        self.assertIn('if (request.method !== "GET") return;', script)
        self.assertIn('url.pathname.startsWith("/static/")', script)
        self.assertIn('url.pathname === "/scoreboard"', script)
        self.assertIn("__vote_pwa_ready__", script)
        self.assertNotIn("skipWaiting", script)


    def test_score_reset_confirmation_is_shared_by_online_and_offline_scoreboards(self):
        for path in ("/scoreboard", "/offline/scoreboard"):
            with self.subTest(path=path):
                response = self.client.get(path)
                html = response.get_data(as_text=True)
                self.assertEqual(response.status_code, 200)
                self.assertIn('id="score-reset"', html)
                self.assertIn('id="score-reset-dialog"', html)
                self.assertIn('value="reset"', html)
                self.assertIn("确认重置", html)
                response.close()

        response = self.client.get("/static/scoreboard.js?v=pwa-test-build")
        script = response.get_data(as_text=True)
        self.assertIn("resetDialog.showModal()", script)
        self.assertIn('event.submitter?.value !== "reset"', script)
        response.close()



class OptionStatusRoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_database = vote_app.DATABASE
        cls.database_path = Path(TEST_ROOT.name) / "option-status.sqlite3"
        vote_app.DATABASE = cls.database_path
        with fixture_database(cls.database_path) as db:
            schema = Path(__file__).resolve().parents[1] / "schema.sql"
            db.executescript(schema.read_text(encoding="utf-8"))
        cls.client = app.test_client()

    @classmethod
    def tearDownClass(cls):
        vote_app.DATABASE = cls.original_database

    def setUp(self):
        self.client.set_cookie("vote_language", "zh-CN")
        with fixture_database(vote_app.DATABASE) as db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("DELETE FROM selections")
            db.execute("DELETE FROM options")
            db.execute("DELETE FROM polls")
            db.execute("DELETE FROM admin_profile")
            db.execute("DELETE FROM voters")
            db.execute("INSERT OR REPLACE INTO poll_sequence (id, last_id) VALUES (1, 0)")
            db.execute("INSERT OR REPLACE INTO option_id_sequence (id, last_id) VALUES (1, 0)")
            db.executemany(
                """
                INSERT INTO voters (id, nickname, nickname_key, password_hash, auth_version)
                VALUES (?, ?, ?, ?, 0)
                """,
                [
                    ("creator", "Creator", "creator", "registered"),
                    ("stranger", "Stranger", "stranger", "registered"),
                    ("admin-voter", "Admin", "admin", "registered"),
                ],
            )
            db.execute("INSERT INTO admin_profile (id, voter_id) VALUES (1, 'admin-voter')")
            db.execute(
                """
                INSERT INTO polls
                    (id, title, description, mode, is_open, creator_id, deadline, last_activity_at, created_at)
                VALUES (1, 'Practice poll', '', 'multiple', 1, 'creator', NULL,
                        '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')
                """
            )
            db.executemany(
                """
                INSERT INTO options (id, poll_id, label, status_type, status_text)
                VALUES (?, 1, ?, '', '')
                """,
                [(10, "Court A"), (11, "Court B"), (12, "Court C")],
            )
            db.execute("INSERT INTO selections (option_id, voter_id) VALUES (10, 'stranger')")

    def authenticate(self, voter_id="creator", admin=False):
        with self.client.session_transaction() as session:
            session.clear()
            session["csrf"] = "test-csrf"
            if admin:
                session["admin_until"] = 2**31
            else:
                session["voter_id"] = voter_id
                session["voter_auth_version"] = 0

    def post_statuses(self, statuses=None):
        statuses = statuses or {}
        data = {"csrf": "test-csrf"}
        for option_id in (10, 11, 12):
            status_type, status_text = statuses.get(option_id, ("", ""))
            data[f"status_{option_id}"] = status_type
            data[f"custom_status_{option_id}"] = status_text
        return self.client.post("/polls/1/option-statuses", data=data)

    def option_rows(self):
        with fixture_database(vote_app.DATABASE) as db:
            return db.execute(
                "SELECT id, status_type, status_text FROM options ORDER BY id"
            ).fetchall()

    def test_account_registration_login_and_password_change(self):
        client = app.test_client()

        def post(path, **data):
            with client.session_transaction() as session:
                session.setdefault("csrf", "test-csrf")
                data["csrf"] = session["csrf"]
            return client.post(path, data=data)

        self.assertEqual(post("/account/register", nickname="New Member", password="initial-password").status_code, 303)
        with client.session_transaction() as session:
            voter_id = session["voter_id"]
        self.assertEqual(post("/account/logout").status_code, 303)
        self.assertEqual(post("/account/register", nickname="ＮＥＷ　ＭＥＭＢＥＲ", password="another-password").status_code, 422)
        self.assertEqual(post("/account/login", nickname="new member", password="initial-password").status_code, 303)
        self.assertEqual(post("/account/password", current_password="initial-password", new_password="updated-password", confirm_password="updated-password").status_code, 303)
        self.assertEqual(post("/account/logout").status_code, 303)
        self.assertEqual(post("/account/login", nickname="New Member", password="initial-password").status_code, 422)
        self.assertEqual(post("/account/login", nickname="New Member", password="updated-password").status_code, 303)
        with client.session_transaction() as session:
            self.assertEqual(session["voter_id"], voter_id)
            self.assertEqual(session["voter_auth_version"], 1)
        with fixture_database(vote_app.DATABASE) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM voters WHERE nickname_key = ?", ("new member",)).fetchone()[0], 1)

    def test_database_survives_new_application_process_and_aa_read(self):
        before = app.test_client().get("/aa/polls/1")
        self.assertEqual(before.status_code, 200)
        self.assertEqual(len(before.json["options"]), 3)
        self.assertTrue(before.json["votes"])
        # Re-import the application in a fresh process against the same
        # disposable database; startup migrations must retain the data.
        subprocess.run(
            [sys.executable, "-c", "import app; assert app.app.test_client().get('/healthz').status_code == 200"],
            cwd=Path(__file__).resolve().parents[1],
            env={**os.environ, "VOTE_DATABASE": str(vote_app.DATABASE)},
            check=True, timeout=30,
        )
        after = app.test_client().get("/aa/polls/1")
        self.assertEqual(after.status_code, 200)
        self.assertEqual(after.json, before.json)

    def test_creator_can_set_statuses_and_public_badges_do_not_change_votes_or_activity(self):
        self.authenticate()
        response = self.post_statuses({
            10: ("confirmed", ""),
            11: ("cancelled", ""),
            12: ("custom", "场地待确认"),
        })
        self.assertEqual(response.status_code, 303)
        self.assertEqual(
            self.option_rows(),
            [
                (10, "confirmed", ""),
                (11, "cancelled", ""),
                (12, "custom", "场地待确认"),
            ],
        )

        with fixture_database(vote_app.DATABASE) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM selections").fetchone()[0], 1)
            self.assertEqual(
                db.execute("SELECT last_activity_at FROM polls WHERE id = 1").fetchone()[0],
                "2026-12-01T00:00:00Z",
            )

        page = self.client.get("/polls/1").get_data(as_text=True)
        self.assertIn("option-status-badge status-confirmed", page)
        self.assertIn("option-status-badge status-cancelled", page)
        self.assertIn("option-status-badge status-custom", page)
        self.assertIn("已订场", page)
        self.assertIn("已取消", page)
        self.assertIn("场地待确认", page)

    def test_empty_status_is_hidden_and_can_be_cleared(self):
        self.authenticate()
        self.assertEqual(
            self.post_statuses({10: ("confirmed", "")}).status_code,
            303,
        )
        self.assertIn("option-status-badge", self.client.get("/polls/1").get_data(as_text=True))

        self.assertEqual(self.post_statuses().status_code, 303)
        page = self.client.get("/polls/1").get_data(as_text=True)
        self.assertNotIn("option-status-badge", page)
        self.assertEqual(self.option_rows(), [(10, "", ""), (11, "", ""), (12, "", "")])

    def test_status_can_be_edited_after_poll_closes(self):
        with fixture_database(vote_app.DATABASE) as db:
            db.execute("UPDATE polls SET is_open = 0 WHERE id = 1")
        self.authenticate()
        editor = self.client.get("/polls/1/edit")
        self.assertEqual(editor.status_code, 200)
        self.assertIn("option-status-form", editor.get_data(as_text=True))
        self.assertEqual(
            self.post_statuses({10: ("confirmed", "")}).status_code,
            303,
        )
        self.assertEqual(self.option_rows()[0], (10, "confirmed", ""))

    def test_only_creator_or_admin_can_update_status(self):
        self.authenticate("stranger")
        self.assertEqual(
            self.post_statuses({10: ("confirmed", "")}).status_code,
            403,
        )
        self.authenticate(admin=True)
        self.assertEqual(
            self.post_statuses({10: ("confirmed", "")}).status_code,
            303,
        )

    def test_custom_status_limit_uses_display_width(self):
        self.authenticate()
        ten_chinese = "一二三四五六七八九十"
        self.assertEqual(
            self.post_statuses({12: ("custom", ten_chinese)}).status_code,
            303,
        )
        self.assertEqual(self.option_rows()[2], (12, "custom", ten_chinese))

        eleven_chinese = ten_chinese + "一"
        self.assertEqual(
            self.post_statuses({12: ("custom", eleven_chinese)}).status_code,
            422,
        )
        self.assertEqual(self.option_rows()[2], (12, "custom", ten_chinese))

        twenty_english = "a" * 20
        self.assertEqual(
            self.post_statuses({12: ("custom", twenty_english)}).status_code,
            303,
        )
        self.assertEqual(self.option_rows()[2], (12, "custom", twenty_english))
        self.assertEqual(
            self.post_statuses({12: ("custom", "a" * 21)}).status_code,
            422,
        )

    def test_custom_status_cannot_be_empty_or_use_unknown_type(self):
        self.authenticate()
        self.assertEqual(
            self.post_statuses({10: ("custom", "   ")}).status_code,
            422,
        )
        data = {
            "csrf": "test-csrf",
            "status_10": "unknown",
            "custom_status_10": "",
            "status_11": "",
            "custom_status_11": "",
            "status_12": "",
            "custom_status_12": "",
        }
        self.assertEqual(self.client.post("/polls/1/option-statuses", data=data).status_code, 400)

    def test_renaming_an_option_preserves_its_status(self):
        self.authenticate()
        self.assertEqual(
            self.post_statuses({10: ("confirmed", "")}).status_code,
            303,
        )
        response = self.client.post("/polls/1/edit", data={
            "csrf": "test-csrf",
            "title": "Updated practice poll",
            "description": "",
            "mode": "multiple",
            "option_10": "Court A renamed",
            "option_11": "Court B",
            "option_12": "Court C",
            "options": "",
            "deadline": "",
        })
        self.assertEqual(response.status_code, 303)
        with fixture_database(vote_app.DATABASE) as db:
            self.assertEqual(
                db.execute("SELECT label, status_type FROM options WHERE id = 10").fetchone(),
                ("Court A renamed", "confirmed"),
            )

    def test_status_labels_are_translated_in_english(self):
        self.authenticate()
        self.assertEqual(
            self.post_statuses({
                10: ("confirmed", ""),
                11: ("cancelled", ""),
                12: ("custom", "Court delayed"),
            }).status_code,
            303,
        )
        self.client.set_cookie("vote_language", "en")
        page = self.client.get("/polls/1").get_data(as_text=True)
        self.assertIn("Court booked", page)
        self.assertIn("Cancelled", page)
        self.assertIn("Court delayed", page)
        editor = self.client.get("/polls/1/edit").get_data(as_text=True)
        self.assertIn("Option status", editor)
        self.assertIn("Custom status", editor)

    def test_poll_creation_is_logged_with_initial_content(self):
        self.authenticate()
        response = self.client.post("/polls/new", data={
            "csrf": "test-csrf",
            "title": "Weekend badminton",
            "description": "Meet at the north entrance",
            "mode": "multiple",
            "options": "Court A\nCourt B",
            "deadline": "2026-12-31",
        })
        self.assertEqual(response.status_code, 303)
        with fixture_database(vote_app.DATABASE) as db:
            event = db.execute(
                """
                SELECT poll_id, event_type, actor_name, description, description_en, created_at
                FROM poll_activity WHERE poll_id = 2
                """
            ).fetchone()
        self.assertIsNotNone(event)
        self.assertEqual(event[0:3], (2, "created", "Creator"))
        self.assertIn("Weekend badminton", event[3])
        self.assertIn("Court A", event[3])
        self.assertIn("Court B", event[4])
        self.assertTrue(event[5])

    def test_vote_changes_are_grouped_and_record_each_option(self):
        self.authenticate("stranger")
        with fixture_database(vote_app.DATABASE) as db:
            db.execute("DELETE FROM selections WHERE voter_id = 'stranger'")
        submissions = (
            "csrf=test-csrf&option=10&option=12",
            "csrf=test-csrf&option=11&option=12",
            "csrf=test-csrf&action=withdraw",
        )
        for data in submissions:
            response = self.client.post(
                "/polls/1/vote", data=data,
                content_type="application/x-www-form-urlencoded",
            )
            self.assertEqual(response.status_code, 303)

        with fixture_database(vote_app.DATABASE) as db:
            events = db.execute(
                """
                SELECT event_type, actor_name, description, description_en, created_at
                FROM poll_activity WHERE poll_id = 1 ORDER BY id
                """
            ).fetchall()
        self.assertEqual(len(events), 3)
        self.assertTrue(all(event[0] == "vote" and event[1] == "Stranger" and event[4] for event in events))
        self.assertIn("Court A", events[0][2])
        self.assertIn("Court C", events[0][2])
        self.assertIn("Court A", events[1][2])
        self.assertIn("Court B", events[1][2])
        self.assertIn("Court B", events[2][2])
        self.assertIn("Court C", events[2][2])
        self.assertIn("Voted for", events[0][3])
        self.assertIn("Withdrew vote", events[2][3])

    def test_poll_edit_changes_are_combined_in_one_history_entry(self):
        self.authenticate()
        response = self.client.post("/polls/1/edit", data={
            "csrf": "test-csrf",
            "title": "Practice poll revised",
            "description": "Bring indoor shoes",
            "option_10": "Court A indoor",
            "option_11": "Court B",
            "option_12": "Court C",
            "options": "Court D\nCourt E",
            "deadline": "",
        })
        self.assertEqual(response.status_code, 303)
        with fixture_database(vote_app.DATABASE) as db:
            events = db.execute(
                "SELECT event_type, description, description_en FROM poll_activity WHERE poll_id = 1"
            ).fetchall()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][0], "edited")
        for value in ("Practice poll", "Practice poll revised", "Bring indoor shoes", "Court A", "Court D", "Court E"):
            self.assertIn(value, events[0][1])
        self.assertIn("Title:", events[0][2])
        self.assertIn("Added options:", events[0][2])

    def test_option_status_updates_are_grouped_and_noops_are_not_logged(self):
        self.authenticate()
        statuses = {
            10: ("confirmed", ""),
            11: ("cancelled", ""),
            12: ("custom", "Court delayed"),
        }
        self.assertEqual(self.post_statuses(statuses).status_code, 303)
        self.assertEqual(self.post_statuses(statuses).status_code, 303)
        with fixture_database(vote_app.DATABASE) as db:
            events = db.execute(
                "SELECT event_type, description, description_en FROM poll_activity WHERE poll_id = 1"
            ).fetchall()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][0], "option_status")
        for value in ("Court A", "Court B", "Court C", "已订场", "已取消", "Court delayed"):
            self.assertIn(value, events[0][1])
        self.assertIn("Court booked", events[0][2])
        self.assertIn("Cancelled", events[0][2])

    def test_deadline_and_open_close_changes_are_recorded(self):
        self.authenticate()
        self.assertEqual(self.client.post("/polls/1/deadline", data={
            "csrf": "test-csrf", "deadline": "2026-12-31",
        }).status_code, 303)
        for operation in ("close:1", "open:1"):
            self.assertEqual(self.client.post("/admin/polls/manage", data={
                "csrf": "test-csrf", "operation": operation,
            }).status_code, 303)
        with fixture_database(vote_app.DATABASE) as db:
            events = db.execute(
                "SELECT event_type, description FROM poll_activity WHERE poll_id = 1 ORDER BY id"
            ).fetchall()
        self.assertEqual([event[0] for event in events], ["deadline", "poll_status", "poll_status"])
        self.assertIn("2026-12-31", events[0][1])
        self.assertIn("关闭", events[1][1])
        self.assertIn("重新开放", events[2][1])

    def test_history_button_page_and_english_history_are_rendered(self):
        self.authenticate("stranger")
        with fixture_database(vote_app.DATABASE) as db:
            db.execute("DELETE FROM selections WHERE voter_id = 'stranger'")
        self.assertEqual(self.client.post(
            "/polls/1/vote", data="csrf=test-csrf&option=10",
            content_type="application/x-www-form-urlencoded",
        ).status_code, 303)
        poll_page = self.client.get("/polls/1").get_data(as_text=True)
        self.assertIn("查看修改记录", poll_page)
        self.assertIn("/polls/1/history", poll_page)

        history = self.client.get("/polls/1/history")
        self.assertEqual(history.status_code, 200)
        html = history.get_data(as_text=True)
        self.assertIn("修改记录", html)
        self.assertIn("Stranger", html)
        self.assertIn("Court A", html)
        self.assertIn("datetime=", html)

        self.client.set_cookie("vote_language", "en")
        english_poll = self.client.get("/polls/1").get_data(as_text=True)
        english = self.client.get("/polls/1/history").get_data(as_text=True)
        self.assertIn("View change history", english_poll)
        self.assertIn("Change history", english)
        self.assertIn("Voted for", english)

    def test_history_records_include_bilingual_attributes_for_live_language_switch(self):
        with fixture_database(vote_app.DATABASE) as db:
            db.execute(
                """
                INSERT INTO poll_activity
                    (poll_id, event_type, actor_name, actor_name_en, description, description_en)
                VALUES (1, 'edited', '张三', 'Zhang San', '投票已创建', 'Poll created')
                """
            )
        html = self.client.get("/polls/1/history").get_data(as_text=True)
        self.assertIn('data-l10n-text-zh="张三"', html)
        self.assertIn('data-l10n-text-en="Zhang San"', html)
        self.assertIn('data-l10n-text-zh="投票已创建"', html)
        self.assertIn('data-l10n-text-en="Poll created"', html)
        self.assertIn(">张三</strong>", html)
        self.assertIn(">投票已创建</p>", html)

    def test_deleting_poll_cascades_all_history_records(self):
        self.authenticate()
        self.assertEqual(self.post_statuses({10: ("confirmed", "")}).status_code, 303)
        with fixture_database(vote_app.DATABASE) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM poll_activity WHERE poll_id = 1").fetchone()[0], 1)
        response = self.client.post("/admin/polls/manage", data={
            "csrf": "test-csrf", "operation": "confirm-delete:1",
        })
        self.assertEqual(response.status_code, 303)
        with fixture_database(vote_app.DATABASE) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM poll_activity WHERE poll_id = 1").fetchone()[0], 0)
            self.assertIsNone(db.execute("SELECT id FROM polls WHERE id = 1").fetchone())

    def test_legacy_options_table_migration_preserves_existing_rows(self):
        with sqlite3.connect(":memory:") as db:
            db.execute(
                "CREATE TABLE options (id INTEGER PRIMARY KEY, poll_id INTEGER NOT NULL, label TEXT NOT NULL)"
            )
            db.execute("INSERT INTO options (id, poll_id, label) VALUES (7, 1, 'Legacy option')")
            ensure_option_status_columns(db)
            self.assertEqual(
                db.execute("SELECT id, label, status_type, status_text FROM options").fetchone(),
                (7, "Legacy option", "", ""),
            )


    def test_activity_week_date_is_normalized_to_monday(self):
        self.assertEqual(vote_app.normalize_activity_week("2026-12-13"), "2026-12-07")
        self.assertIsNone(vote_app.normalize_activity_week(""))
        self.assertEqual(date.fromisoformat(vote_app.poll_week_start()).weekday(), 0)
        with self.assertRaises(ValueError):
            vote_app.normalize_activity_week("2026-02-30")

    def test_legacy_polls_table_migration_preserves_existing_rows(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE polls (id INTEGER PRIMARY KEY, title TEXT NOT NULL)")
            db.execute("INSERT INTO polls (id, title) VALUES (7, 'Legacy poll')")
            vote_app.ensure_activity_week_column(db)
            columns = {row[1] for row in db.execute("PRAGMA table_info(polls)")}
            self.assertIn("activity_week_start", columns)
            self.assertEqual(db.execute("SELECT id, title, activity_week_start FROM polls").fetchone(), (7, "Legacy poll", None))

    def test_create_poll_saves_normalized_activity_week_and_bilingual_history(self):
        self.authenticate()
        current = date.fromisoformat(vote_app.poll_week_start())
        response = self.client.post("/polls/new", data={
            "csrf": "test-csrf", "title": "Weekend badminton", "description": "",
            "mode": "multiple", "options": "Court D\nCourt E", "deadline": "",
            "activity_week": (current + timedelta(days=4)).isoformat(),
        })
        self.assertEqual(response.status_code, 303)
        with fixture_database(vote_app.DATABASE) as db:
            self.assertEqual(db.execute("SELECT activity_week_start FROM polls WHERE id = 2").fetchone()[0], current.isoformat())
            event = db.execute("SELECT event_type, description, description_en FROM poll_activity WHERE poll_id = 2").fetchone()
            self.assertEqual(
                {row[0] for row in db.execute("SELECT id FROM options WHERE poll_id = 2")},
                {-1, -2},
            )
        self.assertEqual(event[0], "created")
        self.assertIn("活动周", event[1])
        self.assertIn("activity week:", event[2])
        poll_html = self.client.get("/polls/2").get_data(as_text=True)
        self.assertLess(poll_html.index("Court D"), poll_html.index("Court E"))

    def test_management_keyword_matches_unicode_normalized_option(self):
        self.authenticate()
        response = self.client.get("/admin", query_string={"keyword": "ＣＯＵＲＴ　Ａ"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("Practice poll", response.get_data(as_text=True))
        response = self.client.get("/admin", query_string={"keyword": "no-such-option"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Practice poll", response.get_data(as_text=True))

    def test_invalid_activity_week_does_not_create_poll(self):
        self.authenticate()
        response = self.client.post("/polls/new", data={
            "csrf": "test-csrf", "title": "Invalid week", "description": "",
            "mode": "single", "options": "Court D\nCourt E", "deadline": "",
            "activity_week": "2026-02-30",
        })
        self.assertEqual(response.status_code, 422)
        with fixture_database(vote_app.DATABASE) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM polls").fetchone()[0], 1)

    def test_open_poll_edit_updates_activity_week_in_same_history_entry(self):
        self.authenticate()
        current = date.fromisoformat(vote_app.poll_week_start())
        response = self.client.post("/polls/1/edit", data={
            "csrf": "test-csrf", "title": "Practice poll revised",
            "description": "Bring indoor shoes", "mode": "multiple",
            "option_10": "Court A", "option_11": "Court B", "option_12": "Court C",
            "options": "", "deadline": "",
            "activity_week": (current + timedelta(days=9)).isoformat(),
        })
        self.assertEqual(response.status_code, 303)
        expected_week = (current + timedelta(days=7)).isoformat()
        with fixture_database(vote_app.DATABASE) as db:
            self.assertEqual(db.execute("SELECT activity_week_start FROM polls WHERE id = 1").fetchone()[0], expected_week)
            events = db.execute("SELECT event_type, description, description_en FROM poll_activity WHERE poll_id = 1").fetchall()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][0], "edited")
        self.assertIn("活动周", events[0][1])
        self.assertIn("Activity week", events[0][2])
        self.assertIn("Practice poll revised", events[0][1])

    def test_open_poll_edit_without_activity_week_field_preserves_existing_assignment(self):
        current = date.fromisoformat(vote_app.poll_week_start())
        with fixture_database(vote_app.DATABASE) as db:
            db.execute("UPDATE polls SET activity_week_start = ? WHERE id = 1", (current.isoformat(),))
        self.authenticate()
        response = self.client.post("/polls/1/edit", data={
            "csrf": "test-csrf", "title": "Practice poll", "description": "",
            "mode": "multiple", "option_10": "Court A", "option_11": "Court B",
            "option_12": "Court C", "options": "", "deadline": "",
        })
        self.assertEqual(response.status_code, 303)
        with fixture_database(vote_app.DATABASE) as db:
            self.assertEqual(db.execute("SELECT activity_week_start FROM polls WHERE id = 1").fetchone()[0], current.isoformat())
            self.assertEqual(db.execute("SELECT COUNT(*) FROM poll_activity WHERE poll_id = 1").fetchone()[0], 0)

    def test_invalid_activity_week_edit_preserves_option_status_values(self):
        self.authenticate()
        with fixture_database(vote_app.DATABASE) as db:
            db.execute("UPDATE options SET status_type = 'confirmed' WHERE id = 10")
            db.execute("UPDATE options SET status_type = 'custom', status_text = 'Indoor court' WHERE id = 11")
        response = self.client.post("/polls/1/edit", data={
            "csrf": "test-csrf", "title": "Practice poll", "description": "",
            "mode": "multiple", "option_10": "Court A", "option_11": "Court B",
            "option_12": "Court C", "options": "", "deadline": "",
            "activity_week": "2026-02-30",
        })
        self.assertEqual(response.status_code, 422)
        html = response.get_data(as_text=True)
        self.assertIn('<option value="confirmed" selected', html)
        self.assertIn('name="custom_status_11"', html)
        self.assertIn('value="Indoor court"', html)

    def test_closed_poll_activity_week_can_be_changed_without_reopening(self):
        with fixture_database(vote_app.DATABASE) as db:
            db.execute("UPDATE polls SET is_open = 0 WHERE id = 1")
        self.authenticate()
        editor = self.client.get("/polls/1/edit")
        self.assertEqual(editor.status_code, 200)
        self.assertIn("activity-week-form", editor.get_data(as_text=True))
        current = date.fromisoformat(vote_app.poll_week_start())
        response = self.client.post("/polls/1/activity-week", data={
            "csrf": "test-csrf", "activity_week": (current - timedelta(days=2)).isoformat(),
        })
        self.assertEqual(response.status_code, 303)
        with fixture_database(vote_app.DATABASE) as db:
            poll = db.execute("SELECT activity_week_start, is_open FROM polls WHERE id = 1").fetchone()
            event_count = db.execute("SELECT COUNT(*) FROM poll_activity WHERE poll_id = 1").fetchone()[0]
        self.assertEqual(poll, ((current - timedelta(days=7)).isoformat(), 0))
        self.assertEqual(event_count, 1)

    def test_homepage_groups_weeks_and_keeps_archive_collapsed(self):
        current = date.fromisoformat(vote_app.poll_week_start())
        weeks = {1: current.isoformat(), 2: (current + timedelta(days=7)).isoformat(),
                 3: (current + timedelta(days=14)).isoformat(), 4: None,
                 5: (current - timedelta(days=7)).isoformat(), 6: (current - timedelta(days=14)).isoformat()}
        with fixture_database(vote_app.DATABASE) as db:
            for poll_id, week in weeks.items():
                if poll_id == 1:
                    db.execute("UPDATE polls SET activity_week_start = ? WHERE id = 1", (week,))
                else:
                    db.execute("""INSERT INTO polls
                        (id, title, description, mode, is_open, creator_id, deadline,
                         activity_week_start, last_activity_at, created_at)
                        VALUES (?, ?, '', 'multiple', 1, 'creator', NULL, ?,
                                '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')""",
                        (poll_id, f"Poll {poll_id}", week))
        with fixture_database(vote_app.DATABASE) as db:
            db.row_factory = sqlite3.Row
            priority = [row["id"] for row in vote_app.list_public_polls(db, activity_week_priority=True)]
            original = [row["id"] for row in vote_app.list_public_polls(db)]
        self.assertEqual(priority, [1, 2, 3, 4, 5, 6])
        self.assertEqual(original, [6, 5, 4, 3, 2, 1])
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('href="/polls/1" aria-current="page"', html)
        for label in ("本周", "下周", "未设置活动周", "历史接龙"):
            self.assertIn(label, html)
        positions = [html.index(f'href="/polls/{poll_id}"') for poll_id in range(1, 7)]
        self.assertEqual(positions, sorted(positions))
        archive = html.split('<details class="poll-archive"', 1)[1].split(">", 1)[0]
        self.assertNotIn("open", archive)
        historical = self.client.get("/polls/6").get_data(as_text=True)
        self.assertIn('href="/polls/6" aria-current="page"', historical)
        archive = historical.split('<details class="poll-archive"', 1)[1].split(">", 1)[0]
        self.assertIn("open", archive)
        self.client.set_cookie("vote_language", "en")
        english = self.client.get("/").get_data(as_text=True)
        for label in ("This week", "Next week", "No activity week", "Past sign-ups"):
            self.assertIn(label, english)

    def test_option_deletion_requires_confirmation_and_preserves_audit_history(self):
        with fixture_database(vote_app.DATABASE) as db:
            db.execute("DELETE FROM selections WHERE option_id = 10")
            db.execute("INSERT INTO selections (option_id, voter_id) VALUES (11, 'creator')")
        self.authenticate("stranger")
        vote = self.client.post("/polls/1/vote", data="csrf=test-csrf&option=10",
                                content_type="application/x-www-form-urlencoded")
        self.assertEqual(vote.status_code, 303)
        self.authenticate()
        editor = self.client.get("/polls/1/edit").get_data(as_text=True)
        self.assertIn("/polls/1/options/10/delete", editor)
        confirmation = self.client.get("/polls/1/options/10/delete")
        self.assertEqual(confirmation.status_code, 200)
        html = confirmation.get_data(as_text=True)
        self.assertIn("1 张选票", html)
        self.assertIn('name="expected_vote_count" value="1"', html)
        self.assertIn("Court A", html)
        self.assertIn("此操作不可撤销", html)
        response = self.client.post("/polls/1/options/10/delete", data={
            "csrf": "test-csrf", "confirm": "delete",
            "expected_vote_count": "1", "expected_option_label": "Court A",
        })
        self.assertEqual(response.status_code, 303)
        with fixture_database(vote_app.DATABASE) as db:
            self.assertEqual(db.execute("SELECT id FROM options WHERE poll_id = 1 ORDER BY id").fetchall(), [(11,), (12,)])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM selections WHERE option_id = 10").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM selections WHERE option_id = 11 AND voter_id = 'creator'").fetchone()[0], 1)
            events = db.execute("SELECT event_type, description, description_en FROM poll_activity WHERE poll_id = 1 ORDER BY id").fetchall()
        self.assertEqual([event[0] for event in events], ["vote", "edited"])
        self.assertIn("Court A", events[0][1])
        self.assertIn("删除选项", events[1][1])
        self.assertIn("1 张选票", events[1][1])
        self.assertIn("Removed option", events[1][2])
        zh_history = self.client.get("/polls/1/history").get_data(as_text=True)
        self.assertIn("Court A", zh_history)
        self.assertIn("删除选项", zh_history)
        self.client.set_cookie("vote_language", "en")
        en_history = self.client.get("/polls/1/history").get_data(as_text=True)
        self.assertIn("Removed option", en_history)
        public_poll = self.client.get("/polls/1").get_data(as_text=True)
        self.assertNotIn("Court A", public_poll)
        self.assertIn("Court B", public_poll)

    def test_deleted_option_id_is_never_reused_for_a_new_option(self):
        self.authenticate()
        deleted = self.client.post("/polls/1/options/12/delete", data={
            "csrf": "test-csrf", "confirm": "delete",
            "expected_vote_count": "0", "expected_option_label": "Court C",
        })
        self.assertEqual(deleted.status_code, 303)

        added = self.client.post("/polls/1/edit", data={
            "csrf": "test-csrf", "title": "Practice poll", "description": "",
            "mode": "multiple", "option_10": "Court A", "option_11": "Court B",
            "options": "Court D", "deadline": "",
        })
        self.assertEqual(added.status_code, 303)
        with fixture_database(vote_app.DATABASE) as db:
            new_option = db.execute(
                "SELECT id, label FROM options WHERE poll_id = 1 AND label = 'Court D'"
            ).fetchone()
        self.assertIsNotNone(new_option)
        self.assertLess(new_option[0], 0)
        self.assertNotEqual(new_option[0], 12)

        poll_html = self.client.get("/polls/1").get_data(as_text=True)
        self.assertLess(poll_html.index("Court A"), poll_html.index("Court B"))
        self.assertLess(poll_html.index("Court B"), poll_html.index("Court D"))
        editor_html = self.client.get("/polls/1/edit").get_data(as_text=True)
        self.assertLess(editor_html.index("Court A"), editor_html.index("Court B"))
        self.assertLess(editor_html.index("Court B"), editor_html.index("Court D"))

        negative_delete_path = f"/polls/1/options/{new_option[0]}/delete"
        confirmation = self.client.get(negative_delete_path)
        self.assertEqual(confirmation.status_code, 200)
        deleted_new_option = self.client.post(negative_delete_path, data={
            "csrf": "test-csrf", "confirm": "delete",
            "expected_vote_count": "0", "expected_option_label": "Court D",
        })
        self.assertEqual(deleted_new_option.status_code, 303)

        self.authenticate("stranger")
        stale_vote = self.client.post(
            "/polls/1/vote", data="csrf=test-csrf&option=12",
            content_type="application/x-www-form-urlencoded",
        )
        self.assertEqual(stale_vote.status_code, 400)
        with fixture_database(vote_app.DATABASE) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM selections WHERE option_id = 12").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM options WHERE id = ?", (new_option[0],)).fetchone()[0], 0)

    def test_option_deletion_rechecks_vote_count_and_option_label_before_commit(self):
        self.authenticate()
        self.assertEqual(self.client.get("/polls/1/options/10/delete").status_code, 200)
        invalid_count = self.client.post("/polls/1/options/10/delete", data={
            "csrf": "test-csrf", "confirm": "delete",
            "expected_vote_count": "9" * 20, "expected_option_label": "Court A",
        })
        self.assertEqual(invalid_count.status_code, 400)
        with fixture_database(vote_app.DATABASE) as db:
            db.execute("INSERT INTO selections (option_id, voter_id) VALUES (10, 'creator')")
        stale = self.client.post("/polls/1/options/10/delete", data={
            "csrf": "test-csrf", "confirm": "delete",
            "expected_vote_count": "1", "expected_option_label": "Court A",
        })
        self.assertEqual(stale.status_code, 409)
        self.assertIn("2 张选票", stale.get_data(as_text=True))
        with fixture_database(vote_app.DATABASE) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM selections WHERE option_id = 10").fetchone()[0], 2)
            db.execute("UPDATE options SET label = 'Court A revised' WHERE id = 10")
        renamed_stale = self.client.post("/polls/1/options/10/delete", data={
            "csrf": "test-csrf", "confirm": "delete",
            "expected_vote_count": "2", "expected_option_label": "Court A",
        })
        self.assertEqual(renamed_stale.status_code, 409)
        self.assertIn("Court A revised", renamed_stale.get_data(as_text=True))
        confirmed = self.client.post("/polls/1/options/10/delete", data={
            "csrf": "test-csrf", "confirm": "delete",
            "expected_vote_count": "2", "expected_option_label": "Court A revised",
        })
        self.assertEqual(confirmed.status_code, 303)

    def test_option_deletion_never_removes_the_last_option(self):
        self.authenticate()
        first = self.client.post("/polls/1/options/10/delete", data={
            "csrf": "test-csrf", "confirm": "delete",
            "expected_vote_count": "1", "expected_option_label": "Court A",
        })
        self.assertEqual(first.status_code, 303)

        second_confirmation = self.client.get("/polls/1/options/11/delete")
        self.assertEqual(second_confirmation.status_code, 200)
        self.assertIn("确认删除此选项", second_confirmation.get_data(as_text=True))
        second = self.client.post("/polls/1/options/11/delete", data={
            "csrf": "test-csrf", "confirm": "delete",
            "expected_vote_count": "0", "expected_option_label": "Court B",
        })
        self.assertEqual(second.status_code, 303)

        editor = self.client.get("/polls/1/edit").get_data(as_text=True)
        self.assertIn("至少保留一个选项", editor)
        self.assertNotIn("/polls/1/options/12/delete", editor)
        blocked = self.client.get("/polls/1/options/12/delete")
        self.assertEqual(blocked.status_code, 200)
        self.assertIn("至少保留一个选项", blocked.get_data(as_text=True))
        rejected = self.client.post("/polls/1/options/12/delete", data={
            "csrf": "test-csrf", "confirm": "delete",
            "expected_vote_count": "0", "expected_option_label": "Court C",
        })
        self.assertEqual(rejected.status_code, 409)
        with fixture_database(vote_app.DATABASE) as db:
            self.assertEqual(
                db.execute("SELECT id FROM options WHERE poll_id = 1").fetchall(),
                [(12,)],
            )

    def test_single_option_poll_can_be_created_voted_on_and_edited(self):
        self.authenticate()
        empty = self.client.post("/polls/new", data={
            "csrf": "test-csrf", "title": "Event signup", "description": "",
            "mode": "single", "options": "", "deadline": "",
        })
        self.assertEqual(empty.status_code, 422)

        created = self.client.post("/polls/new", data={
            "csrf": "test-csrf", "title": "Event signup", "description": "",
            "mode": "single", "options": "报名", "deadline": "",
        })
        self.assertEqual(created.status_code, 303)
        with fixture_database(vote_app.DATABASE) as db:
            poll_id = db.execute(
                "SELECT id FROM polls WHERE title = 'Event signup'"
            ).fetchone()[0]
            option_id, label = db.execute(
                "SELECT id, label FROM options WHERE poll_id = ?", (poll_id,)
            ).fetchone()
        self.assertEqual(label, "报名")
        self.assertIn("报名", self.client.get(f"/polls/{poll_id}").get_data(as_text=True))

        self.authenticate("stranger")
        voted = self.client.post(
            f"/polls/{poll_id}/vote", data=f"csrf=test-csrf&option={option_id}",
            content_type="application/x-www-form-urlencoded",
        )
        self.assertEqual(voted.status_code, 303)
        with fixture_database(vote_app.DATABASE) as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM selections WHERE option_id = ?", (option_id,)).fetchone()[0],
                1,
            )

        self.authenticate()
        edited = self.client.post(f"/polls/{poll_id}/edit", data={
            "csrf": "test-csrf", "title": "Event signup", "description": "",
            f"option_{option_id}": "报名人数", "options": "", "deadline": "",
        })
        self.assertEqual(edited.status_code, 303)
        with fixture_database(vote_app.DATABASE) as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM options WHERE poll_id = ?", (poll_id,)).fetchone()[0],
                1,
            )
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM selections WHERE option_id = ?", (option_id,)).fetchone()[0],
                1,
            )
            self.assertEqual(
                db.execute("SELECT label FROM options WHERE id = ?", (option_id,)).fetchone()[0],
                "报名人数",
            )

    def test_option_deletion_checks_owner_open_state_and_option_poll_pair(self):
        self.authenticate("stranger")
        self.assertEqual(self.client.get("/polls/1/options/10/delete").status_code, 403)
        self.authenticate()
        self.assertEqual(self.client.get("/polls/1/options/999/delete").status_code, 404)
        self.assertEqual(self.client.get("/polls/1/options/9223372036854775808/delete").status_code, 404)
        self.assertEqual(self.client.get("/polls/1/options/-9223372036854775809/delete").status_code, 404)
        with fixture_database(vote_app.DATABASE) as db:
            db.execute("UPDATE polls SET is_open = 0 WHERE id = 1")
        self.assertEqual(self.client.get("/polls/1/options/10/delete").status_code, 403)


if __name__ == "__main__":
    unittest.main()

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

TEST_ROOT = tempfile.TemporaryDirectory(prefix="vote-pwa-tests-")
os.environ["SECRET_KEY"] = "test-secret-key"
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "test-admin-password"
os.environ["VOTE_DATABASE"] = str(Path(TEST_ROOT.name) / "vote.sqlite3")
os.environ["VOTE_BUILD_ID"] = "pwa-test-build"

import app as vote_app  # noqa: E402
from app import app, ensure_option_status_columns  # noqa: E402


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
        with sqlite3.connect(cls.database_path) as db:
            schema = Path(__file__).resolve().parents[1] / "schema.sql"
            db.executescript(schema.read_text(encoding="utf-8"))
        cls.client = app.test_client()

    @classmethod
    def tearDownClass(cls):
        vote_app.DATABASE = cls.original_database

    def setUp(self):
        self.client.set_cookie("vote_language", "zh-CN")
        with sqlite3.connect(vote_app.DATABASE) as db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("DELETE FROM selections")
            db.execute("DELETE FROM options")
            db.execute("DELETE FROM polls")
            db.execute("DELETE FROM admin_profile")
            db.execute("DELETE FROM voters")
            db.execute("INSERT OR REPLACE INTO poll_sequence (id, last_id) VALUES (1, 0)")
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
        with sqlite3.connect(vote_app.DATABASE) as db:
            return db.execute(
                "SELECT id, status_type, status_text FROM options ORDER BY id"
            ).fetchall()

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

        with sqlite3.connect(vote_app.DATABASE) as db:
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
        with sqlite3.connect(vote_app.DATABASE) as db:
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
        with sqlite3.connect(vote_app.DATABASE) as db:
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
        with sqlite3.connect(vote_app.DATABASE) as db:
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
        with sqlite3.connect(vote_app.DATABASE) as db:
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

        with sqlite3.connect(vote_app.DATABASE) as db:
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
        with sqlite3.connect(vote_app.DATABASE) as db:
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
        with sqlite3.connect(vote_app.DATABASE) as db:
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
        with sqlite3.connect(vote_app.DATABASE) as db:
            events = db.execute(
                "SELECT event_type, description FROM poll_activity WHERE poll_id = 1 ORDER BY id"
            ).fetchall()
        self.assertEqual([event[0] for event in events], ["deadline", "poll_status", "poll_status"])
        self.assertIn("2026-12-31", events[0][1])
        self.assertIn("关闭", events[1][1])
        self.assertIn("重新开放", events[2][1])

    def test_history_button_page_and_english_history_are_rendered(self):
        self.authenticate("stranger")
        with sqlite3.connect(vote_app.DATABASE) as db:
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

    def test_deleting_poll_cascades_all_history_records(self):
        self.authenticate()
        self.assertEqual(self.post_statuses({10: ("confirmed", "")}).status_code, 303)
        with sqlite3.connect(vote_app.DATABASE) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM poll_activity WHERE poll_id = 1").fetchone()[0], 1)
        response = self.client.post("/admin/polls/manage", data={
            "csrf": "test-csrf", "operation": "confirm-delete:1",
        })
        self.assertEqual(response.status_code, 303)
        with sqlite3.connect(vote_app.DATABASE) as db:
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


if __name__ == "__main__":
    unittest.main()

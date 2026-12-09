import json
import os
import tempfile
import unittest
from pathlib import Path

TEST_ROOT = tempfile.TemporaryDirectory(prefix="vote-pwa-tests-")
os.environ["SECRET_KEY"] = "test-secret-key"
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "test-admin-password"
os.environ["VOTE_DATABASE"] = str(Path(TEST_ROOT.name) / "vote.sqlite3")
os.environ["VOTE_BUILD_ID"] = "pwa-test-build"

from app import app  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()

"""Protect the public one-click deployment contract without provisioning resources."""
import html
import json
import re
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


ROOT = Path(__file__).resolve().parents[1]
DEPLOY_LINK = re.compile(r'https://vercel\.com/new/clone\?[^\s)"<>]+')


class DeployConfigTest(unittest.TestCase):
    def test_public_deploy_buttons_match_and_require_credentials(self):
        links = []
        for filename in ("README.md", "README_EN.md", "docs/index.html"):
            with self.subTest(filename=filename):
                matches = DEPLOY_LINK.findall((ROOT / filename).read_text(encoding="utf-8"))
                self.assertEqual(len(matches), 1)
                links.append(html.unescape(matches[0]))
        self.assertEqual(len(set(links)), 1)
        parsed = urlsplit(links[0])
        self.assertEqual((parsed.scheme, parsed.netloc, parsed.path), (
            "https", "vercel.com", "/new/clone"
        ))
        params = parse_qs(parsed.query, strict_parsing=True)
        self.assertEqual(set(params), {"repository-url", "env", "stores", "envLink"})
        self.assertEqual(params["repository-url"], ["https://github.com/NTLx/vote"])
        self.assertEqual(set(params["env"][0].split(",")), {
            "ADMIN_USERNAME", "ADMIN_PASSWORD", "SECRET_KEY"
        })
        self.assertEqual(json.loads(params["stores"][0]), [{
            "type": "integration",
            "integrationSlug": "tursocloud",
            "productSlug": "database",
            "protocol": "storage",
        }])
        self.assertEqual(params["envLink"], [
            "https://github.com/NTLx/vote#vercel-一键部署"
        ])

    def test_vercel_uses_native_flask_and_single_static_source(self):
        config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
        self.assertEqual(config["framework"], "flask")
        self.assertNotIn("buildCommand", config)
        self.assertTrue((ROOT / "public/static/manifest.webmanifest").is_file())
        self.assertFalse((ROOT / "static").exists())


if __name__ == "__main__":
    unittest.main()

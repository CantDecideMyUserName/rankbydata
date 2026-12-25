import ast
import json
import re
import shutil
import subprocess
import tomllib
import unittest
from pathlib import Path

from django.test import SimpleTestCase

URL = "https://rank.example.com/dashboard/mcp/"
KEY = "rtk_test-key_1"
SIGN_IN_ONLY = {"chatgpt", "gemini"}
NEVER = {"m365-copilot"}


@unittest.skipUnless(shutil.which("node"), "needs node")
class AiAppsTests(SimpleTestCase):
    def apps(self, url=URL, key="", sign_in=False):
        run = subprocess.run(["node", str(Path(__file__).with_name("ai_apps.cjs")), url, key, "yes" if sign_in else ""],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        return {a["id"]: a for g in json.loads(run.stdout) for a in g["apps"]}

    def ways(self, **kw):
        return [(a["id"], w["id"], w["code"], " ".join(w["steps"])) for a in self.apps(**kw).values() for w in a["ways"]]

    def test_snippets_parse_and_hold_the_address(self):
        seen = {"json": 0, "curl": 0, "toml": 0, "python": 0}
        for app, way, code, _ in self.ways(key=KEY, sign_in=True):
            with self.subTest(app=app, way=way):
                self.assertIn(URL, code)
                body = re.search(r"-d '(\{.*\})'$", code, re.S)
                if code.startswith("{"):
                    self.assertIn(URL, json.dumps(json.loads(code)))
                    seen["json"] += 1
                elif body:
                    self.assertIn(URL, json.dumps(json.loads(body[1].replace("""'"$RANK_BY_DATA_KEY"'""", "key"))))
                    seen["curl"] += 1
                elif code.startswith("[mcp_servers"):
                    server = tomllib.loads(code)["mcp_servers"]["rank-by-data"]
                    self.assertEqual((server["url"], server["http_headers"]["Authorization"]), (URL, f"Bearer {KEY}"))
                    seen["toml"] += 1
                elif code.startswith("import "):
                    ast.parse(code)
                    seen["python"] += 1
        self.assertTrue(all(seen.values()), seen)

    def test_key_is_filled_in(self):
        for app, _, code, steps in self.ways(key=KEY):
            with self.subTest(app=app):
                self.assertNotIn("YOUR_KEY", code + steps)
                # forms take the key separately
                self.assertTrue(KEY in code + steps or code == URL)
        for app, _, code, steps in self.ways():
            with self.subTest(app=app):
                self.assertTrue("YOUR_KEY" in code + steps or code == URL)

    def test_sign_in_waits_for_the_server(self):
        off, on = self.apps(), self.apps(sign_in=True)
        self.assertEqual({k for k, a in off.items() if not a["ways"]}, SIGN_IN_ONLY | NEVER)
        self.assertEqual({k for k, a in on.items() if not a["ways"]}, NEVER)
        self.assertNotIn("sign", {w["id"] for a in off.values() for w in a["ways"]})
        for app in SIGN_IN_ONLY:
            self.assertIn("not set up on this server", off[app]["notes"][0])
            self.assertEqual([w["id"] for w in on[app]["ways"]], ["sign"])
            self.assertNotIn("not set up", " ".join(on[app]["notes"]))
        self.assertEqual([w["id"] for w in on["claude"]["ways"]], ["key", "sign"])
        for app, way, code, steps in self.ways(key=KEY, sign_in=True):
            if way == "sign":
                self.assertNotIn(KEY, code + steps, app)

    def test_plain_http_address(self):
        args = lambda url: json.loads(self.apps(url=url)["other"]["ways"][0]["code"])["mcpServers"]["rank-by-data"]["args"]
        self.assertIn("--allow-http", args("http://192.168.1.5:8000/mcp/"))
        self.assertNotIn("--allow-http", args("http://127.0.0.1:8000/mcp/"))
        self.assertNotIn("--allow-http", args(URL))

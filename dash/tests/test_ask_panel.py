import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import LiveServerTestCase, override_settings
from django.urls import get_script_prefix, set_script_prefix

from config.wsgi import under_prefix
from tracker.models import Site

from . import fake_ask
from .helpers import PREFIX, one_at_a_time

PLAYWRIGHT = os.environ.get("PLAYWRIGHT", "playwright-core")


@unittest.skipUnless(shutil.which("node") and Path(PLAYWRIGHT).exists(), "needs node and playwright")
@override_settings(ROOT_URLCONF="dash.tests.fake_ask", PRIVACY_URL="https://site.test/privacy-policy",
                   APP_PREFIX=PREFIX, FORCE_SCRIPT_NAME=PREFIX,
                   STATIC_URL=f"{PREFIX}/static/", SESSION_COOKIE_PATH=PREFIX, CSRF_COOKIE_PATH=PREFIX,
                   WHITENOISE_USE_FINDERS=True, WHITENOISE_AUTOREFRESH=True)
class AskPanelTests(LiveServerTestCase):
    @staticmethod
    def static_handler(app):
        return one_at_a_time(under_prefix(app, PREFIX))

    def test_panel(self):
        self.addCleanup(set_script_prefix, get_script_prefix())
        for domain in ("mine.example", "other.example"):
            Site.objects.create(name=domain, domain=domain)
        self.client.force_login(get_user_model().objects.create_user("boss", is_superuser=True, is_staff=True))
        fake_ask.reset()
        run = subprocess.run(
            ["node", str(Path(__file__).with_name("ask_panel.cjs")), self.live_server_url + PREFIX,
             self.client.cookies["rbd_sessionid"].value, os.environ.get("SHOTS", "")],
            capture_output=True, text=True, timeout=300, env={**os.environ, "PLAYWRIGHT": PLAYWRIGHT})
        self.assertTrue(run.stdout, run.stderr)
        s = json.loads(run.stdout)
        self.assertNotIn("crash", s, s)
        self.assertEqual(s["errors"], [])
        # not agreed yet
        self.assertEqual(s["ideas"], 3)
        self.assertIn("sent to Test Lab", s["consent"])
        self.assertTrue(s["privacy"].endswith("/privacy-policy"))
        self.assertEqual((s["before_agree"], s["focus"]), (0, "a-yes"))
        # agreeing sends what was typed
        self.assertEqual([a["question"] for a in s["after_agree"]], ["first question"])
        self.assertEqual(s["box"], "")
        self.assertIn("8 free questions left", s["left"])
        self.assertEqual(s["key_link"], f"{PREFIX}/account/ai/")
        # nothing from the answer runs
        self.assertIn("<b>fell</b>", s["answer"])
        self.assertIn("<li>two</li>", s["answer"])
        self.assertIn("<td>12</td>", s["answer"])
        self.assertEqual(s["images"], 0)
        self.assertEqual(s["links"], [f"{PREFIX}/mine.example/google/", "https://example.com/"])
        self.assertEqual(s["history"], ["user:first question", "assistant:Clicks **fell*"])
        self.assertEqual((s["while"], s["button"]), ("Stop", "Ask"))
        self.assertIn("part 3", s["stopped"])
        self.assertIn("Stopped", s["stopped"])
        self.assertIn("The answer ended early", s["cut"])
        self.assertEqual(s["kept"], 4)
        # free questions used up
        self.assertIn("You have used your free questions", s["used"])
        self.assertEqual((s["typed"], s["typed_after_reload"]), ("one more", "one more"))
        self.assertTrue(s["no_button"])
        # own key saved
        self.assertEqual((s["own"], s["own_note"]), ("Own AI, ends 4f2a", False))
        self.assertIn("The provider refused this key", s["bad_key"])
        self.assertEqual(s["bad_key_link"], f"{PREFIX}/account/ai/")
        self.assertIn("Add your own AI key", s["none"])
        self.assertEqual(s["other"], ["other.example"])
        self.assertEqual(s["overflow"], 0)

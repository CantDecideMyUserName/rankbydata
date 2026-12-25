import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from django.test import LiveServerTestCase, override_settings
from django.urls import get_script_prefix, set_script_prefix

from config.wsgi import under_prefix
from dash.tests.helpers import PREFIX, one_at_a_time
from dash.tests.test_ask_panel import PLAYWRIGHT

from .base import MINE, SERVER, AskCase, User, span


@unittest.skipUnless(shutil.which("node") and Path(PLAYWRIGHT).exists(), "needs node and playwright")
@override_settings(**{**SERVER, "ASK_FAKE": True}, DEBUG=True, APP_PREFIX=PREFIX, FORCE_SCRIPT_NAME=PREFIX,
                   STATIC_URL=f"{PREFIX}/static/", SESSION_COOKIE_PATH=PREFIX, CSRF_COOKIE_PATH=PREFIX,
                   WHITENOISE_USE_FINDERS=True, WHITENOISE_AUTOREFRESH=True)
class RealPanelTests(LiveServerTestCase):
    @staticmethod
    def static_handler(app):
        return one_at_a_time(under_prefix(app, PREFIX))

    def test_the_real_panel(self):
        self.addCleanup(set_script_prefix, get_script_prefix())
        # open pages sync by themselves
        self.enterContext(mock.patch("tracker.connections.service.spawn"))
        me = User.objects.create_user("me", "me@mail.example")
        AskCase.site(self, MINE, me)
        self.client.force_login(me)
        run = subprocess.run(
            ["node", str(Path(__file__).with_name("panel.cjs")), self.live_server_url + PREFIX,
             self.client.cookies["rbd_sessionid"].value, os.environ.get("SHOTS", ""), MINE],
            capture_output=True, text=True, timeout=150, env={**os.environ, "PLAYWRIGHT": PLAYWRIGHT})
        self.assertTrue(run.stdout, run.stderr)
        s = json.loads(run.stdout)
        self.assertNotIn("crash", s, s)
        self.assertEqual((s["errors"], s["log"]), ([], []))
        self.assertIn("sent to Host AI", s["consent"])
        self.assertEqual(s["sent_early"], 0)
        self.assertIn("from 560 to 280", s["answer"])
        start, end = span(28)
        self.assertEqual(s["source"], f"{PREFIX}/{MINE}/google/?range=custom&start={start}&end={end}&cmp=prev")
        self.assertEqual(s["source_status"], 200)
        self.assertIn("Stopped", s["stopped"])
        self.assertIn("from 560 to 280", s["again"])
        self.assertIn("You have used your free questions", s["used"])
        self.assertEqual((s["saved"], s["own"]), (True, "Claude, ends 0001"))
        self.assertIn("out of credit", s["credit"])
        self.assertIn("not answering right now", s["down"])

import json
import os
import shutil
import subprocess
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import LiveServerTestCase, TestCase, override_settings
from django.urls import get_script_prefix, set_script_prefix
from django.utils import timezone

from config.wsgi import under_prefix
from tracker.models import (
    ContentGroup, GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay, SavedFilter, Site, SyncRun, TopicCluster,
)

from .helpers import PREFIX, one_at_a_time

PLAYWRIGHT = os.environ.get("PLAYWRIGHT", "playwright-core")
HOST = "https://mine.example"
BAD = '<img src=x onerror=alert(1)>'
DAYS = 40
# clicks, impressions, position each day
ROWS = [
    ("red shoes", "/shop/a", 6, 20, 2.0),
    ("red boots", "/guides/g", 3, 30, 4.0),
    ("blue hat", "/shop/a", 2, 50, 8.0),
    (f"blue {BAD}", "/guides/g", 1, 10, 12.0),
]


def seed():
    site = Site.objects.create(name="Mine", domain="mine.example", gsc_property="sc-domain:mine.example")
    end = timezone.localdate() - timedelta(days=3)
    site_day, pages, queries, both = [], [], [], []
    for n in range(DAYS):
        day = end - timedelta(days=n)
        site_day.append(GscSiteDay(site=site, date=day, clicks=12, impressions=110, position=6))
        for q, p, c, i, pos in ROWS:
            queries.append(GscQueryDay(site=site, date=day, query=q, clicks=c, impressions=i, position=pos))
            both.append(GscQueryPageDay(site=site, date=day, query=q, page=HOST + p, clicks=c, impressions=i, position=pos))
        for p in ("/shop/a", "/guides/g"):
            mine = [r for r in ROWS if r[1] == p]
            pages.append(GscPageDay(site=site, date=day, page=HOST + p, clicks=sum(r[2] for r in mine),
                                    impressions=sum(r[3] for r in mine), position=5))
    for model, rows in ((GscSiteDay, site_day), (GscPageDay, pages), (GscQueryDay, queries), (GscQueryPageDay, both)):
        model.objects.bulk_create(rows)
    SyncRun.objects.create(site=site, source="gsc", ok=True, finished=timezone.now())

    def rules(field, value):
        return [{"field": field, "op": "contains", "value": value}]

    red = TopicCluster.objects.create(site=site, name="Red", rules=rules("query", "red"))
    blue = TopicCluster.objects.create(site=site, name=f"Blue {BAD}", rules=rules("query", "blue"))
    ContentGroup.objects.create(site=site, name="Red", rules=rules("page", "/shop/"))
    return site, red, blue


class CompareAssetTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user("boss", is_superuser=True, is_staff=True))
        Site.objects.create(name="Mine", domain="mine.example")

    def test_the_three_performance_pages_load_it(self):
        for page in ("google", "bing", "analytics"):
            html = self.client.get(f"/mine.example/{page}/").content.decode()
            self.assertLess(html.index("kit/bar"), html.index("kit/compare."), page)
            self.assertIn("kit/compare.css", html)
        for page in ("opportunities", "notes", "ai-traffic"):
            self.assertNotIn("kit/compare", self.client.get(f"/mine.example/{page}/").content.decode())


@unittest.skipUnless(shutil.which("node") and Path(PLAYWRIGHT).exists(), "needs node and playwright")
@override_settings(APP_PREFIX=PREFIX, FORCE_SCRIPT_NAME=PREFIX, STATIC_URL=f"{PREFIX}/static/",
                   SESSION_COOKIE_PATH=PREFIX, CSRF_COOKIE_PATH=PREFIX,
                   WHITENOISE_USE_FINDERS=True, WHITENOISE_AUTOREFRESH=True)
class ComparePageTests(LiveServerTestCase):
    @staticmethod
    def static_handler(app):
        return one_at_a_time(under_prefix(app, PREFIX))

    def setUp(self):
        self.addCleanup(set_script_prefix, get_script_prefix())
        cache.clear()
        for what in ("tracker.sources.google.session", "tracker.connections.service.spawn"):
            patch = mock.patch(what, side_effect=RuntimeError("not in tests"))
            patch.start()
            self.addCleanup(patch.stop)

    def test_two_filters_side_by_side(self):
        site, red, blue = seed()
        me = get_user_model().objects.create_user("boss", is_superuser=True, is_staff=True)
        SavedFilter.objects.create(user=me, site=site, name="Hats", params="f=query%3Acontains%3Ahat")
        self.client.force_login(me)
        run = subprocess.run(
            ["node", str(Path(__file__).with_name("compare.cjs")), self.live_server_url + PREFIX,
             self.client.cookies["rbd_sessionid"].value, os.environ.get("SHOTS", ""), str(red.pk), str(blue.pk)],
            capture_output=True, text=True, timeout=300, env={**os.environ, "PLAYWRIGHT": PLAYWRIGHT})
        self.assertTrue(run.stdout, run.stderr)
        s = json.loads(run.stdout)
        self.assertNotIn("crash", s, s)
        self.assertEqual(s["errors"], [])
        one, two = f"f1=cluster:{red.pk}", f"f2=cluster:{blue.pk}"
        # the dialog
        self.assertEqual(s["entry"], "Compare two filters")
        self.assertEqual(s["first"], ["Red"])
        self.assertEqual((s["same"], s["same_go"]), ("Both sides are the same", True))
        self.assertIn("this pattern is not valid", s["regex"])
        self.assertEqual((s["regex_other"], s["typed"]), ("", "("))
        # the page
        self.assertEqual(s["address"], f"?{one}&{two}")
        self.assertEqual(s["names"], ["Red", f"Blue {BAD}"])
        self.assertEqual(s["numbers"]["clicks"], ["252", "+200%", "84"])
        self.assertEqual(s["numbers"]["position"], ["3.2", "↑ 5.5", "8.7"])
        self.assertEqual((s["full"], s["dashed"]), (1, 1))
        self.assertEqual(s["cards"], ["cc", "duo-queries", "duo-pages", "duo-countries", "duo-devices"])
        self.assertFalse(s["dates_compare"])
        self.assertEqual(s["queries"], [["red shoes", "168", "-", "+168"], ["red boots", "84", "-", "+84"],
                                        ["blue hat", "-", "56", "−56"], [f"blue {BAD}", "-", "28", "−28"]])
        self.assertEqual(s["by_difference"][0], "blue hat")
        self.assertEqual(s["images"], 0)
        # address and Back
        self.assertEqual(s["swapped"], [f"Blue {BAD}", "Red"])
        self.assertEqual(s["reload"], [f"Blue {BAD}", "Red"])
        self.assertEqual(s["back"], ["Red", f"Blue {BAD}"])
        self.assertEqual(s["back_again"], [f"?f=cluster:{red.pk}", False, True])
        self.assertEqual(s["stopped"], ["", False, True])
        # saved filters travel as rules
        self.assertEqual(s["saved"], "?f1=query:contains:hat&f2=device:include:MOBILE")
        self.assertEqual(s["saved_names"], ["Hats", "Mobile"])
        # a topic against a section
        self.assertEqual(s["twins"], ["Red, topic", "Red, section"])
        self.assertIn("Topic not found.", s["gone"])
        self.assertIn("Choose a filter for each side", s["half"])
        self.assertEqual(s["overflow"], [])

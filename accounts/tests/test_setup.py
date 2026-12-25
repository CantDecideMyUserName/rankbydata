from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client
from django.utils import timezone

from tracker import sync
from tracker.crypto import encrypt
from tracker.models import BingConnection, BingSiteDay, GoogleConnection, GscSiteDay, Site, SyncRun

from .test_account import MAIL, Base

User = get_user_model()


class SetupTests(Base):
    def info(self, client=None):
        cache.clear()
        r = (client or self.client).get("/api/setup/status/")
        self.assertEqual(r.status_code, 200)
        return r.json()

    def states(self, body):
        return {s["key"]: s["state"] for s in body["steps"]}

    def test_connect_then_sites(self):
        with mock.patch("accounts.onboarding.oauth.available", return_value=True):
            body = self.info()
        self.assertEqual((body["step"], body["steps"][0]["action"]["url"]),
                         ("connect", "/settings/connections/google/start/"))
        conn = self.google()
        body = self.info()
        self.assertEqual((body["step"], body["steps"][1]["action"]["url"]),
                         ("sites", f"/account/connections/?choose={conn.pk}"))

    def test_without_a_google_app_an_admin_uploads_a_key(self):
        self.assertEqual(self.states(self.info())["connect"], "problem")
        boss = User.objects.create_superuser("boss", password="pw-test-123")
        c = Client()
        c.force_login(boss)
        step = self.info(c)["steps"][0]
        self.assertEqual((step["title"], step["state"], step["action"]["url"]),
                         ("Add your Google bot", "now", "/account/connections/"))
        conn = GoogleConnection.objects.create(owner=boss, client_email="bot@x", secret=encrypt("x"), kind=GoogleConnection.KEY)
        body = self.info(c)
        self.assertEqual((body["step"], body["steps"][1]["action"]["url"]),
                         ("sites", f"/account/connections/?choose={conn.pk}"))

    def test_google_ended(self):
        self.google(needs_reconnect=True)
        body = self.info()
        self.assertEqual(self.states(body)["connect"], "problem")

    def test_picking_sites_starts_the_first_sync(self):
        conn = self.google()
        found = {"ann.com": "sc-domain:ann.com"}
        with mock.patch("tracker.connections.actions.google_sites", return_value=(conn, found, {}, [])):
            rows = self.client.get(f"/api/account/connections/google/{conn.pk}/sites/").json()["sites"]
            self.assertEqual([r["domain"] for r in rows], ["ann.com"])
            r = self.send("post", f"/api/account/connections/google/{conn.pk}/sites/", {"sites": ["ann.com"]})
        self.assertEqual((r.status_code, r.json()["added"]), (201, ["ann.com"]))
        self.assertEqual(self.spawned(), [["sync", "--pending", "--site", "ann.com"]])

    def first(self):
        return self.site(self.google(), backfill_pending=True)

    def test_progress(self):
        site = self.first()
        with mock.patch("accounts.onboarding.service.first_running", return_value=True):
            body = self.info()
            self.assertEqual((body["step"], body["sites"][0]["state"], body["sites"][0]["pct"], body["poll"]),
                             ("sync", "waiting", 0, 5))
            now = timezone.now()
            SyncRun.objects.create(site=site, source="gsc", dataset="", ok=True, rows=40, finished=now)
            SyncRun.objects.create(site=site, source="gsc", dataset="country")
            GscSiteDay.objects.create(site=site, date=date(2026, 12, 20), clicks=1, impressions=2, position=3)
            row = self.info()["sites"][0]
        self.assertEqual((row["state"], row["ready"], row["through"]), ("running", True, "2026-12-20"))
        self.assertEqual(row["pct"], round(100 / (1 + len(sync.DATASETS))))
        self.assertEqual((row["sources"][0]["source"], row["sources"][0]["rows"]), ("gsc", 40))
        Site.objects.update(backfill_pending=False)
        body = self.info()
        self.assertEqual((body["done"], body["step"], body["pct"], body["poll"]), (True, "done", 100, None))

    def test_data_ends_on_the_last_full_day(self):
        site, today = self.first(), timezone.localdate()
        SyncRun.objects.create(site=site, source="gsc", dataset="", ok=True, finished=timezone.now())
        for days in (0, 5):
            GscSiteDay.objects.create(site=site, date=today - timedelta(days=days), clicks=1, impressions=2, position=3)
        self.assertLess(self.info()["sites"][0]["through"], today.isoformat())

    def test_a_person_with_only_bing_can_finish(self):
        conn = BingConnection.objects.create(owner=self.ann, secret=encrypt("k"))
        site = Site.objects.create(domain="b.com", bing_conn=conn, bing_site_url="https://b.com/")
        self.assertEqual(self.info()["sites"][0]["sources"][0]["state"], "waiting")
        SyncRun.objects.create(site=site, source="bing", ok=True, finished=timezone.now())
        BingSiteDay.objects.create(site=site, date=date(2026, 12, 20), clicks=1, impressions=2)
        row = self.info()["sites"][0]
        self.assertEqual((row["ready"], row["through"], row["sources"][0]["state"]), (True, "2026-12-20", "done"))

    def test_a_dead_import_starts_again(self):
        self.first()
        with mock.patch("accounts.onboarding.service.first_running", return_value=False):
            self.assertEqual(self.info()["sites"][0]["state"], "waiting")
            self.assertEqual(self.spawned(), [["sync", "--pending", "--site", "ann.com"]])

    def test_a_failed_import_can_be_tried_again(self):
        site = self.first()
        SyncRun.objects.create(site=site, source="gsc", dataset="", ok=False, finished=timezone.now(),
                               error="FileNotFoundError: /srv/key.json")
        with mock.patch("accounts.onboarding.service.first_running", return_value=False):
            body = self.info()
        self.assertNotIn("/home", str(body))
        self.assertEqual((body["sites"][0]["state"], body["steps"][2]["action"]["url"]),
                         ("problem", "/api/setup/retry/"))
        self.assertEqual(self.spawned(), [])
        self.assertEqual(self.send("post", "/api/setup/retry/").json()["started"], ["ann.com"])

    def test_only_my_sites(self):
        self.site(self.google(User.objects.create_user("bob")), "bob.com", backfill_pending=True)
        self.assertEqual(self.info()["sites"], [])
        self.assertEqual(self.send("post", "/api/setup/retry/").json()["started"], [])

    def test_names(self):
        self.assertEqual(self.ann.username, MAIL)

import os
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from accounts.tests.fake import LoginMixin
from tracker.connections import service
from tracker.models import BingConnection, GscSiteDay, Site, SyncRun

User = get_user_model()
URL = "/api/s/mine.example/fresh/"


class FreshTests(LoginMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.log_in_as("walker@example.com")
        self.me = User.objects.get(username="walker@example.com")
        self.site = Site.objects.create(name="Mine", domain="mine.example", gsc_property="sc-domain:mine.example",
                                        bing_conn=BingConnection.objects.create(owner=self.me, secret="x"))
        patch = mock.patch("tracker.connections.service.spawn")
        self.spawn = patch.start()
        self.addCleanup(patch.stop)

    def days_old(self, n):
        GscSiteDay.objects.all().delete()
        day = timezone.localdate() - timedelta(days=n)
        GscSiteDay.objects.create(site=self.site, date=day, clicks=1, impressions=9, position=3)
        return day.isoformat()

    def test_says_how_old_the_data_is(self):
        self.assertEqual(self.client.get(URL).json(),
                         {"ok": True, "through": None, "old": False, "running": False, "pct": None, "due": False, "checked": None,
                          "failed": False, "connected": True})
        for n, old in ((4, False), (5, True)):
            day = self.days_old(n)
            got = self.client.get(URL).json()
            self.assertEqual((got["through"], got["old"]), (day, old))
        run = SyncRun.objects.create(site=self.site, source="gsc", finished=timezone.now(), ok=False, error="secret text")
        got = self.client.get(URL)
        self.assertTrue(got.json()["failed"])
        self.assertNotIn("secret", got.content.decode())
        run.finished = None
        run.save()
        self.assertTrue(self.client.get(URL).json()["running"])
        self.assertEqual(self.client.get(URL + "?source=nope").status_code, 400)

    def test_a_sync_that_waits_its_turn_is_running(self):
        self.days_old(2)
        fd = service.lock(service.source_lock(self.site, "gsc"))
        try:
            got = self.client.get(URL).json()
            self.assertEqual((got["running"], got["due"]), (True, False))
            self.assertFalse(self.client.get(URL + "?source=bing").json()["running"])
            self.assertEqual(self.sync().json()["error"]["code"], "running")
        finally:
            os.close(fd)
        got = self.client.get(URL).json()
        self.assertEqual((got["running"], got["due"]), (False, True))

    def test_the_first_bing_import_shows_its_percentage(self):
        url = URL + "?source=bing"
        self.site.bing_site_url = "https://mine.example/"
        self.site.save()
        fd = service.lock(service.source_lock(self.site, "bing"))
        try:
            got = self.client.get(url).json()
            self.assertEqual((got["running"], got["pct"]), (True, 0))
            SyncRun.objects.create(site=self.site, source="bing", finished=timezone.now(), ok=True)
            SyncRun.objects.create(site=self.site, source="bing", dataset="pages", finished=timezone.now(), ok=True)
            run = SyncRun.objects.create(site=self.site, source="bing", dataset="query_pages", done=50)
            # 3 and 1 and half of 20
            self.assertEqual(self.client.get(url).json()["pct"], 58)
            self.assertIsNone(self.client.get(URL).json()["pct"])
            SyncRun.objects.filter(pk=run.pk).update(finished=timezone.now(), ok=True)
            self.assertIsNone(self.client.get(url).json()["pct"])
        finally:
            os.close(fd)

    def test_new_data_is_due_every_six_hours(self):
        due = lambda: self.client.get(URL).json()["due"]
        self.assertFalse(due())
        self.days_old(2)
        self.assertTrue(due())
        run = SyncRun.objects.create(site=self.site, source="gsc", finished=timezone.now(), ok=False)
        self.assertFalse(due())
        SyncRun.objects.filter(pk=run.pk).update(started=timezone.now() - timedelta(hours=6, minutes=1), ok=True)
        self.assertTrue(due())
        self.assertEqual(self.client.get(URL).json()["checked"], run.finished.isoformat())
        SyncRun.objects.create(site=self.site, source="gsc")
        self.assertFalse(due())
        SyncRun.objects.all().delete()
        Site.objects.update(active=False)
        self.assertFalse(due())
        # reading never starts one
        self.spawn.assert_not_called()

    def test_a_source_that_is_not_connected_starts_nothing(self):
        self.days_old(9)
        self.assertTrue(self.client.get(URL).json()["due"])
        Site.objects.update(gsc_property="")
        got = self.client.get(URL).json()
        self.assertEqual((got["due"], got["connected"], got["old"]), (False, False, True))
        for source in ("google", "bing", "ga4"):
            res = self.client.post(URL, {"source": source}, content_type="application/json")
            self.assertEqual((res.status_code, res.json()["error"]["code"]), (409, "not_connected"))
        self.spawn.assert_not_called()

    def sync(self, url=URL):
        return self.client.post(url, {"source": "google"}, content_type="application/json")

    def test_sync_now_runs_one_site_and_waits(self):
        self.assertEqual(self.sync().json()["running"], True)
        self.assertEqual(self.spawn.call_args[0][0], ["sync", "--site", "mine.example", "--source", "gsc"])
        SyncRun.objects.create(site=self.site, source="gsc", finished=timezone.now(), ok=True)
        res = self.sync()
        self.assertEqual((res.status_code, res.json()["error"]["code"]), (429, "wait"))
        Site.objects.update(active=False)
        self.assertEqual(self.sync().status_code, 409)
        self.assertEqual(self.spawn.call_count, 1)

    def test_not_for_other_peoples_sites(self):
        Site.objects.create(name="Theirs", domain="theirs.example")
        self.assertEqual(self.sync("/api/s/theirs.example/fresh/").status_code, 404)
        self.assertEqual(self.client.get("/api/s/theirs.example/fresh/").status_code, 404)
        self.client.logout()
        self.assertEqual(self.sync().status_code, 401)
        self.spawn.assert_not_called()

import json
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.utils import timezone

from tracker.models import GoogleConnection, GscSiteDay, Site, SyncRun

User = get_user_model()
SHOP = "shop.example.co.uk"


class SettingsTests(TestCase):
    def setUp(self):
        self.pat, self.sam = (User.objects.create_user(n, password="pw-test-123") for n in ("pat", "sam"))
        self.boss = User.objects.create_user("boss", is_staff=True, is_superuser=True)
        conn = GoogleConnection.objects.create(owner=self.pat, client_email="pat@gmail.example", secret="x")
        self.site = Site.objects.create(domain=SHOP, name="Shop", gsc_property=f"sc-domain:{SHOP}", google_conn=conn)
        self.client.force_login(self.pat)
        self.general, self.data = f"/api/s/{SHOP}/settings/general/", f"/api/s/{SHOP}/settings/data/"

    def patch(self, client=None, **data):
        return (client or self.client).patch(self.general, json.dumps(data), content_type="application/json")

    def test_name_and_about(self):
        r = self.patch(name=" Our shop ", about="Sells tea in Leeds.")
        self.assertEqual((r.json()["name"], r.json()["about"]), ("Our shop", "Sells tea in Leeds."))
        self.site.refresh_from_db()
        self.assertEqual(self.site.brand_summary, "Sells tea in Leeds.")
        for bad in ({"name": " "}, {"name": 4}, {"about": "x" * 1001}, {"about": None}):
            self.assertEqual(self.patch(**bad).status_code, 400, bad)

    def test_only_admins_stop_the_sync(self):
        self.assertEqual(self.patch(active=False).status_code, 404)
        boss = Client()
        boss.force_login(self.boss)
        self.assertFalse(self.patch(boss, active=False).json()["active"])

    def test_other_person(self):
        self.client.force_login(self.sam)
        for url in (self.general, self.data):
            self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.patch(name="Mine").status_code, 404)

    def run_at(self, minutes, dataset="", source="gsc", **extra):
        run = SyncRun.objects.create(site=self.site, source=source, dataset=dataset, rows=5, start_date=date(2026, 11, 1),
                                     end_date=date(2026, 11, 2), **extra)
        SyncRun.objects.filter(pk=run.pk).update(started=timezone.now() - timedelta(minutes=minutes))
        return run

    def test_a_cut_off_sync_is_not_shown_as_running(self):
        run = self.run_at(5)
        SyncRun.objects.filter(pk=run.pk).update(start_date=timezone.now().date())
        states = lambda: [s["state"] for s in self.client.get(self.data).json()["syncs"]]
        self.assertEqual(states(), ["running"])
        SyncRun.objects.filter(pk=run.pk).update(started=timezone.now() - timedelta(minutes=50))
        self.assertEqual(states(), ["failed"])

    def test_an_error_page_is_one_short_sentence(self):
        self.run_at(5, source="bing", finished=timezone.now(), ok=False, error="503 Service: <html><body>Down</body></html>")
        self.client.force_login(self.boss)
        self.assertEqual(self.client.get(self.data).json()["syncs"][0]["error"], "Bing did not answer (503).")

    def test_one_row_for_each_sync(self):
        done = {"finished": timezone.now(), "ok": True}
        self.run_at(300, **done)
        self.run_at(21, **done)
        self.run_at(20, "country", **done)
        self.run_at(15, source="ga4", finished=timezone.now(), ok=False,
                    error="403 projects/123 properties/11 PERMISSION_DENIED")
        GscSiteDay.objects.create(site=self.site, date=date(2026, 11, 2), clicks=1, impressions=2, position=3)
        r = self.client.get(self.data)
        syncs = r.json()["syncs"]
        self.assertEqual([(s["source"], s["parts"], s["state"], s["rows"]) for s in syncs],
                         [("Analytics", ["main numbers"], "failed", 5),
                          ("Search Console", ["main numbers", "countries"], "done", 10),
                          ("Search Console", ["main numbers"], "done", 5)])
        self.assertNotContains(r, "PERMISSION_DENIED")
        self.assertNotContains(r, "properties/11")
        google = r.json()["stored"][0]
        self.assertEqual(r.json()["stored"][0]["label"], "Search Console")
        self.assertEqual((google["first"], google["days"], google["connected"]), ("2026-11-02", 1, True))

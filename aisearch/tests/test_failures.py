from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from aisearch.models import AiCountryDay, AiDeviceDay, AiDiscoverCountryDay
from tracker import sync
from tracker.connections import service
from tracker.management.commands.sync import in_order
from tracker.mcp import jobs
from tracker.models import GoogleConnection, GscQueryPageDay, GscSiteDay, GscTypePageDay, GscTypeSiteDay, SyncRun
from tracker.sources import gsc

from . import world as w

User = get_user_model()
SITE = "x.test"
VALUES = {"page": "https://x.test/a", "country": "gbr", "device": "MOBILE", "query": "tea"}


# scope only comes with AI numbers
def google(broken=""):
    def post(url, body, **kw):
        kind = "web" if "scope" not in body else "ai" if body["type"] == "web" else "ai_disc"
        if kind == broken:
            raise RuntimeError("500: down" if kind == "web" else "403: no AI answers here")
        d, end, out = date.fromisoformat(body["startDate"]), date.fromisoformat(body["endDate"]), []
        while d <= end:
            out.append({"keys": [d.isoformat() if k == "date" else VALUES[k] for k in body["dimensions"]],
                        "clicks": 3, "impressions": 30, "position": 4.0})
            d += timedelta(days=1)
        return {"rows": out}

    return mock.patch.object(gsc, "post", side_effect=post)


@override_settings(SYNC_WORKERS=1)
class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ann", password="x", is_staff=True, is_superuser=True)
        self.conn = GoogleConnection.objects.create(owner=self.user, kind="oauth", client_email="ann@example.com",
                                                    account_id="1", secret="x", last_error="old trouble")
        self.site = w.make_site(google_conn=self.conn, backfill_pending=True)
        today = timezone.localdate()
        w.web(self.site, today - 3 * w.DAY, today)
        for name in ("prepared.build.prepare_site", "tracker.management.commands.sync.prepare_site"):
            p = mock.patch(name)
            p.start()
            self.addCleanup(p.stop)

    def run_command(self, *args):
        call_command(*args, stdout=mock.MagicMock())
        self.site.refresh_from_db()
        self.conn.refresh_from_db()

    def runs(self, **kw):
        return dict(SyncRun.objects.filter(site=self.site, **kw).values_list("dataset", "ok"))


class FirstFetchTests(Base):
    def test_opening_a_site_and_the_timer_fetch_ai_answers(self):
        with mock.patch.object(service, "spawn") as spawn:
            self.assertTrue(jobs.start_site_sync(self.site, "gsc"))
        opened = spawn.call_args[0][0]
        for args in (opened, ["sync"]):
            GscTypeSiteDay.objects.all().delete()
            SyncRun.objects.all().delete()
            with self.subTest(args), google(), mock.patch(
                    "tracker.management.commands.fetch_google_updates.fetch_safely"):
                self.run_command(*args)
                for kind in ("ai", "ai_disc"):
                    self.assertTrue(self.runs()[kind])
                    self.assertEqual(GscTypeSiteDay.objects.filter(search_type=kind).earliest("date").date, w.FIRST_DAY)


class FailedFetchTests(Base):
    def test_google_sync_stays_fine(self):
        with google(broken="ai"):
            self.run_command("sync", "--pending", "--site", SITE, "--source", "gsc")
        self.assertEqual(self.runs(ok=False), {"ai": False})
        self.assertEqual(self.runs(ok=True), dict.fromkeys(("", "country", "device", "types", "query_page", "ai_disc"), True))
        self.assertTrue(GscQueryPageDay.objects.exists())
        self.assertEqual((self.conn.last_error, self.site.backfill_pending), ("", False))

    def test_google_sync_stays_fine_without_ai_in_discover(self):
        with google(broken="ai_disc"):
            self.run_command("sync", "--pending", "--site", SITE, "--source", "gsc")
        self.assertEqual(self.runs(ok=False), {"ai_disc": False})
        self.assertTrue(self.runs()["ai"])
        self.assertEqual((self.conn.last_error, self.site.backfill_pending), ("", False))
        self.assertFalse(GscTypeSiteDay.objects.filter(search_type="ai_disc").exists())

    def test_a_failed_google_sync_still_counts(self):
        with google(broken="web"), self.assertRaises(SystemExit):
            self.run_command("sync", "--pending", "--site", SITE, "--source", "gsc")
        self.site.refresh_from_db()
        self.conn.refresh_from_db()
        self.assertTrue(self.runs()["ai"] and self.runs()["ai_disc"])
        self.assertIn("down", self.conn.last_error)
        self.assertTrue(self.site.backfill_pending)

    def test_ai_answers_come_last(self):
        self.assertEqual(sync.DATASETS[-2:], ("ai", "ai_disc"))

    def test_only_ai_answers_failed_says_nothing_about_google(self):
        with google(broken="ai"):
            self.run_command("sync", "--site", SITE, "--source", "gsc", "--datasets", "ai")
        self.assertEqual(self.conn.last_error, "old trouble")
        self.assertIsNone(self.conn.last_ok)

    def test_site_keeps_its_place_in_the_queue(self):
        other, now = w.make_site("y.test"), timezone.now()
        for site, dataset, ok, ago in ((self.site, "", True, 5), (self.site, "ai", False, 4),
                                       (self.site, "ai_disc", False, 4), (other, "", True, 3)):
            run = SyncRun.objects.create(site=site, source="gsc", dataset=dataset, ok=ok, finished=now)
            SyncRun.objects.filter(pk=run.pk).update(started=now - timedelta(hours=ago))
        self.assertEqual(in_order([other, self.site]), [self.site, other])

    def test_what_the_app_says(self):
        self.client.force_login(self.user)
        for kind, name in (("ai", "Google AI answers"), ("ai_disc", "AI in Discover")):
            SyncRun.objects.all().delete()
            with self.subTest(kind), google(broken=kind):
                self.run_command("sync", "--site", SITE, "--source", "gsc")
                self.assertFalse(self.client.get(f"/api/s/{SITE}/fresh/").json()["failed"])
                found = self.client.get(f"/api/s/{SITE}/settings/data/")
                (row,) = found.json()["syncs"]
                self.assertEqual((row["state"], row["error"]), ("done", ""))
                self.assertNotIn(name, row["parts"])
                self.assertNotIn("no AI answers here", found.content.decode())


class NewPropertyTests(Base):
    def test_old_numbers_go(self):
        other = w.make_site("y.test")
        for site in (self.site, other):
            w.ai(site, start=w.LAST)
            w.disc(site, start=w.LAST)
        with mock.patch.object(service, "start_backfill"), self.captureOnCommitCallbacks(execute=True):
            service.use_properties(self.site, self.conn, google="https://www.x.test/")
        for model in (AiCountryDay, AiDeviceDay, AiDiscoverCountryDay, GscTypePageDay, GscTypeSiteDay):
            self.assertEqual(set(model.objects.values_list("site_id", flat=True)), {other.pk}, model)
        self.assertFalse(GscSiteDay.objects.filter(site=self.site).exists())

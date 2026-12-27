import io
import zipfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from accounts import exports, removal
from aisearch.models import AiCountryDay, AiDeviceDay, AiDiscoverCountryDay
from prepared import build, store
from prepared.models import Report
from tracker.models import GoogleConnection, GscTypePageDay, GscTypeSiteDay, SyncRun

from . import world as w

User = get_user_model()
TABLES = (GscTypeSiteDay, GscTypePageDay, AiCountryDay, AiDeviceDay, AiDiscoverCountryDay)


class StoredTests(TestCase):
    def setUp(self):
        cache.clear()
        self.ann, self.bob = User.objects.create_user("ann"), User.objects.create_user("bob")
        self.mine, self.theirs = self.site(self.ann, "ann.test"), self.site(self.bob, "bob.test", times=777)
        self.client.force_login(self.ann)

    def site(self, user, domain, times=1):
        conn = GoogleConnection.objects.create(owner=user, client_email=f"bot@{domain}", secret="x")
        site = w.make_site(domain, google_conn=conn)
        w.web(site, w.LAST - 59 * w.DAY)
        w.ai(site, start=w.LAST - 59 * w.DAY, times=times)
        w.disc(site, start=w.LAST - 59 * w.DAY, times=times)
        self.synced(site)
        return site

    def synced(self, site):
        SyncRun.objects.create(site=site, source="gsc", dataset="ai", ok=True, finished=timezone.now(), end_date=w.LAST)

    def owners(self):
        return [set(m.objects.values_list("site_id", flat=True)) for m in TABLES]

    def test_download_holds_my_ai_answers_only(self):
        held = io.BytesIO()
        with zipfile.ZipFile(held, "w") as zf:
            for model, path in exports.tables():
                exports._write_table(zf, "x", model, model.objects.filter(**{path: self.mine}))
        with zipfile.ZipFile(held) as zf:
            for name, rows in (("gsc_type_site_day", 180), ("gsc_type_page_day", 240), ("ai_country_day", 120),
                               ("ai_device_day", 120), ("ai_discover_country_day", 120)):
                text = zf.read(f"x/{name}.csv").decode()
                self.assertEqual(len(text.splitlines()), rows + 1, name)
                self.assertNotIn("bob.test", text)
                self.assertNotIn("777", text)

    def test_removed_with_the_site(self):
        removal.take_out(self.mine)
        with self.captureOnCommitCallbacks(execute=True):
            call_command("account_cleanup", stdout=io.StringIO())
        self.assertEqual(self.owners(), [{self.theirs.pk}] * 5)
        with self.captureOnCommitCallbacks(execute=True):
            call_command("delete_site", "--site", "bob.test", stdout=io.StringIO())
        self.assertEqual(self.owners(), [set()] * 5)

    def test_settings_lists_it(self):
        held = lambda: self.client.get("/api/s/ann.test/settings/data/").json()["stored"][0]["holds"]
        self.assertIn("AI answers", held())
        self.assertIn("AI in Discover", held())
        GscTypeSiteDay.objects.filter(site=self.mine).update(clicks=0, impressions=0)
        self.assertNotIn("AI answers", held())
        self.assertNotIn("AI in Discover", held())
        self.assertEqual(self.client.get("/api/s/bob.test/settings/data/").status_code, 404)

    def clicks(self, path):
        cache.clear()
        return [r["cur"]["clicks"] for r in self.client.get(f"/api/s/ann.test/{path}").json()["rows"]]

    def test_prepared_report_is_never_old(self):
        path = "countries/?type=ai&range=28d"
        with mock.patch.object(store, "MIN_MS", 0):
            self.assertEqual(self.clicks(path), [56, 28])
            old = Report.objects.get()
            self.assertIn("type=ai", old.ask["query"])
            AiCountryDay.objects.filter(site=self.mine, country="gbr").update(clicks=5)
            self.synced(self.mine)
            self.assertEqual(self.clicks(path), [140, 28])
            # opened ones are made again
            self.synced(self.mine)
            build.prepare_site(self.mine, defaults=False)
            with mock.patch("tracker.api.computed.compute", side_effect=AssertionError("worked out again")):
                self.assertEqual(self.clicks(path), [140, 28])
            web = self.client.get("/api/s/ann.test/chart/?range=28d").json()
            self.assertEqual(web["totals"]["cur"]["clicks"], 280)

    def test_another_person_gets_nothing(self):
        for kind in ("ai", "ai_disc"):
            for section in ("chart", "pages", "countries", "devices", "groups", "new"):
                res = self.client.get(f"/api/s/bob.test/{section}/?type={kind}&range=28d&kind=pages")
                self.assertEqual(res.status_code, 404, section)
                self.assertNotIn("777", res.content.decode())
        self.client.logout()
        self.assertEqual(self.client.get("/api/s/ann.test/countries/?type=ai").status_code, 401)

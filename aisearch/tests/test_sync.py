from datetime import date, timedelta
from unittest import mock

from django.test import TestCase

from aisearch.models import AiCountryDay, AiDeviceDay
from aisearch.sync import FIRST_DAY
from tracker import sync
from tracker.models import GscTypePageDay, GscTypeSiteDay, Site, SyncRun
from tracker.sources import gsc

TODAY = date.today()
KEYS = {"page": ("https://x.test/a",), "country": ("gbr", "USA"), "device": ("MOBILE", "DESKTOP")}


# Google sends no position here
def answer(url, body, **kw):
    d, end, out = date.fromisoformat(body["startDate"]), date.fromisoformat(body["endDate"]), []
    while d <= end:
        for k in KEYS[body["dimensions"][1]] if len(body["dimensions"]) > 1 else ("",):
            out.append({"keys": [d.isoformat(), k][:len(body["dimensions"])], "clicks": 3, "impressions": 30, "ctr": .1})
        d += timedelta(days=1)
    return {"rows": out}


class AiSyncTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="X", domain="x.test", gsc_property="sc-domain:x.test")

    def run_sync(self, *datasets, fake=answer, **kw):
        with mock.patch.object(gsc, "post", side_effect=fake) as post:
            runs = sync.sync_gsc_extra(self.site, datasets=datasets, log=lambda *a: None, **kw)
        return runs, [c.args[1] for c in post.call_args_list]

    def test_asks_only_for_ai_answers_from_the_first_day_google_has(self):
        (run,), asked = self.run_sync("ai")
        self.assertTrue(run.ok, run.error)
        self.assertEqual(run.start_date, FIRST_DAY)
        self.assertEqual({(b["scope"], b["type"]) for b in asked}, {("generativeAi", "web")})
        self.assertEqual(min(b["startDate"] for b in asked), FIRST_DAY.isoformat())
        n = (TODAY - FIRST_DAY).days + 1
        self.assertEqual(run.rows, 6 * n)
        self.assertEqual(GscTypeSiteDay.objects.filter(search_type="ai", position=None, clicks=3).count(), n)
        self.assertEqual(GscTypePageDay.objects.filter(search_type="ai", position=None).count(), n)
        self.assertEqual(set(AiCountryDay.objects.values_list("country", flat=True)), {"gbr", "usa"})
        self.assertEqual(set(AiDeviceDay.objects.values_list("device", flat=True)), {"MOBILE", "DESKTOP"})

    def test_next_run_reads_only_the_last_days(self):
        self.run_sync("ai")
        (run,), asked = self.run_sync("ai")
        self.assertEqual(run.start_date, TODAY - timedelta(days=sync.REFRESH_DAYS))
        self.assertEqual(GscTypeSiteDay.objects.filter(search_type="ai").count(), (TODAY - FIRST_DAY).days + 1)

    def test_other_result_types_and_ai_leave_each_other_alone(self):
        old = TODAY - timedelta(days=2)
        GscTypeSiteDay.objects.create(site=self.site, date=old, search_type="image", clicks=1, impressions=1, position=1)
        self.run_sync("ai")
        self.assertTrue(GscTypeSiteDay.objects.filter(search_type="image", date=old).exists())
        before = GscTypeSiteDay.objects.filter(search_type="ai").count()
        (run,), asked = self.run_sync("types", fake=lambda *a, **k: {})
        self.assertEqual(run.start_date, old - timedelta(days=sync.REFRESH_DAYS))
        self.assertTrue(all("scope" not in b for b in asked))
        self.assertEqual(GscTypeSiteDay.objects.filter(search_type="ai").count(), before)

    def test_a_site_without_ai_answers(self):
        (run,), _ = self.run_sync("ai", fake=lambda *a, **k: {})
        self.assertTrue(run.ok)
        SyncRun.objects.filter(pk=run.pk).update(end_date=TODAY - timedelta(days=1))
        (run,), _ = self.run_sync("ai", fake=lambda *a, **k: {})
        self.assertEqual(run.start_date, TODAY - timedelta(days=1 + sync.REFRESH_DAYS))

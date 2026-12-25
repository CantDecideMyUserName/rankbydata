import json
import os
import random
from datetime import date, timedelta
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db.models import F
from django.db.models.functions import Length
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from tracker import sync, sync_bing
from tracker.connections import service
from tracker.models import (
    BingSiteDay, GscCountryDay, GscDeviceDay, GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay, GscTypePageDay,
    GscTypeSiteDay, LiveCache, Site, SyncRun,
)
from tracker.sources import gsc, gsc_live, live_cache

TODAY = date.today()


def days(start, end):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def row(keys, clicks=1, impressions=10, position=4.5):
    r = {"keys": keys, "clicks": clicks, "impressions": impressions, "ctr": clicks / impressions if impressions else 0}
    if position is not None:
        r["position"] = position
    return r


class FakeGsc:
    def __init__(self, make=None, fail_on=None):
        self.calls = []
        self.make = make or self.default
        self.fail_on = fail_on

    def default(self, start, end, dims, search_type):
        out = []
        for d in days(start, end):
            iso = d.isoformat()
            if dims == ["date", "country"]:
                out += [row([iso, "GBR"], 3, 30, 2.0), row([iso, "usa"], 1, 5, 9.0)]
            elif dims == ["date", "device"]:
                out += [row([iso, "mobile"], 2, 20, 3.0), row([iso, "DESKTOP"], 1, 8, 6.0)]
            elif dims == ["date"]:
                if search_type == "discover":
                    out.append(row([iso], 4, 40, None))
                elif search_type == "video":
                    out.append(row([iso], 0, 0, 0))
                else:
                    out.append(row([iso], 1, 10, 7.0))
            elif dims == ["date", "page"] and search_type in ("discover", "image"):
                out.append(row([iso, "https://x.test/a"], 1, 10, None if search_type == "discover" else 5.0))
        return out

    def __call__(self, prop, start, end, dims, search_type="web", filters=None, row_limit=None, data_state=None,
                 retry=None):
        self.calls.append({"start": start, "end": end, "dims": list(dims), "type": search_type})
        if self.fail_on and self.fail_on(start, list(dims)):
            raise RuntimeError('400 {"error": {"code": 400, "message": "Bad request"}}')
        return iter(self.make(start, end, list(dims), search_type))


class FetchTests(SimpleTestCase):
    def page(self, n):
        return {"rows": [row(["q", "p"]) for _ in range(n)]}

    def test_pages_until_short_page(self):
        with mock.patch.object(gsc, "post", side_effect=[self.page(25000), self.page(3)]) as post:
            rows = list(gsc.fetch("sc-domain:x.test", date(2026, 1, 1), date(2026, 1, 1), ["query", "page"],
                                  search_type="news", filters=[{"dimension": "query", "operator": "contains",
                                                                "expression": "tax"}], data_state="all"))
        self.assertEqual(len(rows), 25003)
        first, second = (c.args[1] for c in post.call_args_list)
        self.assertEqual(first["type"], "googleNews")
        self.assertEqual((first["startRow"], first["rowLimit"]), (0, 25000))
        self.assertEqual((second["startRow"], second["rowLimit"]), (25000, 25000))
        self.assertEqual(first["dimensionFilterGroups"], [{"groupType": "and", "filters": [
            {"dimension": "query", "operator": "contains", "expression": "tax"}]}])
        self.assertEqual(first["dataState"], "all")
        self.assertIn("sc-domain%3Ax.test", post.call_args_list[0].args[0])

    def test_row_limit_stops(self):
        with mock.patch.object(gsc, "post", side_effect=[self.page(25000), self.page(5000)]) as post:
            rows = list(gsc.fetch("p", date(2026, 1, 1), date(2026, 1, 2), ["query"], row_limit=30000))
        self.assertEqual(len(rows), 30000)
        self.assertEqual(post.call_count, 2)
        self.assertEqual(post.call_args_list[1].args[1]["rowLimit"], 5000)

    def test_defaults(self):
        with mock.patch.object(gsc, "post", return_value={}) as post:
            self.assertEqual(list(gsc.fetch("p", date(2026, 1, 1), date(2026, 1, 2), ["date"])), [])
        body = post.call_args.args[1]
        self.assertEqual(body["type"], "web")
        self.assertNotIn("dimensionFilterGroups", body)
        self.assertEqual(body["dataState"], "all")

    def test_api_types(self):
        for name in ("web", "discover", "image", "video"):
            self.assertEqual(gsc.API_TYPE[name], name)
        self.assertEqual(gsc.API_TYPE["news"], "googleNews")


class ExtraSyncTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="X", domain="x.test", gsc_property="sc-domain:x.test")

    def run_extra(self, fake, **kw):
        with mock.patch.object(gsc, "fetch", fake):
            return sync.sync_gsc_extra(self.site, log=lambda *a: None, **kw)

    def test_country_and_device(self):
        fake = FakeGsc()
        runs = self.run_extra(fake, datasets=("country", "device"))
        self.assertEqual([(r.source, r.dataset, r.ok) for r in runs],
                         [("gsc", "country", True), ("gsc", "device", True)])
        n = (TODAY - runs[0].start_date).days + 1
        self.assertEqual(GscCountryDay.objects.filter(site=self.site).count(), 2 * n)
        self.assertEqual(set(GscCountryDay.objects.values_list("country", flat=True)), {"gbr", "usa"})
        self.assertEqual(set(GscDeviceDay.objects.values_list("device", flat=True)), {"MOBILE", "DESKTOP"})
        self.assertEqual(runs[0].rows, 2 * n)
        self.assertTrue(all(c["end"] - c["start"] < timedelta(days=sync.CHUNK_DAYS) for c in fake.calls))

    def test_refresh_window_replaces_only_window(self):
        old = TODAY - timedelta(days=60)
        recent = TODAY - timedelta(days=8)
        GscCountryDay.objects.create(site=self.site, date=old, country="fra", clicks=9, impressions=99, position=1)
        GscCountryDay.objects.create(site=self.site, date=recent, country="fra", clicks=9, impressions=99, position=1)
        fake = FakeGsc()
        (run,) = self.run_extra(fake, datasets=["country"])
        self.assertEqual(run.start_date, recent - timedelta(days=sync.REFRESH_DAYS))
        self.assertEqual(run.end_date, TODAY)
        self.assertTrue(GscCountryDay.objects.filter(date=old, country="fra").exists())
        self.assertFalse(GscCountryDay.objects.filter(date=recent, country="fra").exists())
        self.assertTrue(GscCountryDay.objects.filter(date=recent, country="gbr").exists())

    def test_backfill_window(self):
        GscDeviceDay.objects.create(site=self.site, date=TODAY, device="MOBILE", clicks=1, impressions=1, position=1)
        (run,) = self.run_extra(FakeGsc(), datasets=["device"], backfill=True)
        self.assertEqual(run.start_date, TODAY - timedelta(days=sync.GSC_HISTORY_DAYS))

    def test_empty_dataset_resumes_after_last_run(self):
        (run,) = self.run_extra(FakeGsc(make=lambda *a: []), datasets=["types"])
        self.assertEqual(run.start_date, TODAY - timedelta(days=sync.GSC_HISTORY_DAYS))
        SyncRun.objects.filter(pk=run.pk).update(end_date=TODAY - timedelta(days=2))
        (run,) = self.run_extra(FakeGsc(make=lambda *a: []), datasets=["types"])
        self.assertEqual(run.start_date, TODAY - timedelta(days=2 + sync.REFRESH_DAYS))

    def test_types(self):
        GscTypeSiteDay.objects.create(site=self.site, date=TODAY - timedelta(days=3), search_type="news",
                                      clicks=1, impressions=1, position=1)
        fake = FakeGsc()
        (run,) = self.run_extra(fake, datasets=["types"])
        self.assertTrue(run.ok)
        self.assertEqual({c["type"] for c in fake.calls}, set(sync.TYPES))
        self.assertEqual({tuple(c["dims"]) for c in fake.calls}, {("date",), ("date", "page")})
        start = TODAY - timedelta(days=3 + sync.REFRESH_DAYS)
        n = (TODAY - start).days + 1
        self.assertEqual(GscTypeSiteDay.objects.filter(site=self.site).count(), 4 * n)
        self.assertEqual(GscTypePageDay.objects.filter(site=self.site).count(), 2 * n)
        disc = GscTypeSiteDay.objects.filter(search_type="discover")
        self.assertTrue(all(r.position is None and r.clicks == 4 for r in disc))
        self.assertTrue(all(r.position is None for r in GscTypeSiteDay.objects.filter(search_type="video")))
        self.assertTrue(all(r.position == 7.0 for r in GscTypeSiteDay.objects.filter(search_type="news")))
        self.assertTrue(all(r.position is None for r in GscTypePageDay.objects.filter(search_type="discover")))
        self.assertTrue(all(r.position == 5.0 for r in GscTypePageDay.objects.filter(search_type="image")))

    def test_query_page_one_day_per_request(self):
        keep = TODAY - timedelta(days=30)
        GscQueryPageDay.objects.create(site=self.site, date=keep, query="old", page="https://x.test/",
                                       clicks=1, impressions=1, position=1)
        GscQueryPageDay.objects.create(site=self.site, date=TODAY - timedelta(days=4), query="old",
                                       page="https://x.test/", clicks=1, impressions=1, position=1)
        long_q, long_p = "q" * 350, "https://x.test/" + "p" * 700

        def make(start, end, dims, search_type):
            if dims == ["date"]:
                return [row([d.isoformat()]) for d in days(start, end)]
            return [row(["a", "https://x.test/a"], 2, 20, 1.5), row([long_q, long_p], 1, 1, 30.0),
                    row([long_q + "x", long_p + "y"], 5, 5, 3.0)]

        fake = FakeGsc(make=make)
        (run,) = self.run_extra(fake, datasets=["query_page"])
        start = TODAY - timedelta(days=4 + sync.REFRESH_DAYS)
        self.assertEqual(run.start_date, start)
        self.assertEqual(fake.calls[0], {"start": start, "end": TODAY, "dims": ["date"], "type": "web"})
        per_day = fake.calls[1:]
        self.assertTrue(all(c["start"] == c["end"] and c["dims"] == ["query", "page"] for c in per_day))
        self.assertEqual([c["start"] for c in per_day], list(days(start, TODAY)))
        n = (TODAY - start).days + 1
        self.assertEqual(run.rows, 2 * n)
        self.assertTrue(GscQueryPageDay.objects.filter(date=keep, query="old").exists())
        self.assertFalse(GscQueryPageDay.objects.filter(date=TODAY - timedelta(days=4), query="old").exists())
        cut = GscQueryPageDay.objects.get(date=TODAY, query=long_q[:300])
        self.assertEqual(len(cut.page), 600)
        self.assertEqual(cut.clicks, 5)
        self.assertEqual(GscQueryPageDay.objects.get(date=TODAY, query="a").position, 1.5)

    def test_query_page_skips_days_without_data(self):
        GscQueryPageDay.objects.create(site=self.site, date=TODAY - timedelta(days=3), query="gone",
                                       page="https://x.test/", clicks=1, impressions=1, position=1)
        live = {TODAY - timedelta(days=6), TODAY - timedelta(days=4)}

        def make(start, end, dims, search_type):
            if dims == ["date"]:
                quiet = TODAY - timedelta(days=5)
                return [row([d.isoformat()], 0, 0 if d == quiet else 9) for d in sorted(live | {quiet})]
            return [row(["q", "https://x.test/q"])]

        fake = FakeGsc(make=make)
        (run,) = self.run_extra(fake, datasets=["query_page"])
        self.assertTrue(run.ok)
        self.assertEqual({c["start"] for c in fake.calls[1:]}, live)
        self.assertEqual(set(GscQueryPageDay.objects.values_list("date", flat=True)), live)

    def test_a_young_site_asks_only_for_its_months(self):
        first = TODAY - timedelta(days=40)

        def make(start, end, dims, search_type):
            return [row([d.isoformat(), *["x"] * (len(dims) - 1)]) for d in days(max(first, start), end)]

        fake = FakeGsc(make=make)
        with mock.patch.object(gsc, "fetch", fake):
            run = sync.sync_gsc(self.site, backfill=True, log=lambda *a: None)
        self.assertEqual((run.ok, run.done, run.start_date), (True, 100, TODAY - timedelta(days=sync.GSC_HISTORY_DAYS)))
        self.assertEqual([m.objects.count() for m in (GscSiteDay, GscQueryDay, GscPageDay)], [41, 41, 41])
        self.assertLessEqual(len(fake.calls), 7)
        fake.calls.clear()
        self.run_extra(fake, datasets=["country", "device"], backfill=True)
        self.assertEqual(GscCountryDay.objects.count(), 41)
        self.assertEqual({c["start"] for c in fake.calls}, {first, first + timedelta(days=31)})

    def test_shows_how_far_it_is(self):
        seen = []

        def make(start, end, dims, search_type):
            if dims != ["date"]:
                seen.append(SyncRun.objects.get(dataset="query_page").done)
            return [row([d.isoformat()]) for d in days(start, end)] if dims == ["date"] else []

        self.run_extra(FakeGsc(make=make), datasets=["query_page"], backfill=True)
        self.assertEqual((seen[0], seen), (0, sorted(seen)))
        self.assertGreater(seen[-1], 95)
        self.assertGreater(len(set(seen)), 40)

    def test_failure_marks_run(self):
        GscQueryPageDay.objects.create(site=self.site, date=TODAY - timedelta(days=2), query="q",
                                       page="https://x.test/", clicks=1, impressions=1, position=1)
        fail_day = TODAY - timedelta(days=5)

        def make(start, end, dims, search_type):
            if dims == ["date"]:
                return [row([d.isoformat()]) for d in days(start, end)]
            return [row(["n", "https://x.test/n"])]

        fake = FakeGsc(make=make, fail_on=lambda start, dims: start == fail_day)
        (run,) = self.run_extra(fake, datasets=["query_page"])
        self.assertFalse(run.ok)
        self.assertIn("Bad request", run.error)
        self.assertEqual(run.dataset, "query_page")
        self.assertTrue(GscQueryPageDay.objects.filter(query="q").exists())

    def test_rejects_unknown_dataset(self):
        with self.assertRaises(ValueError):
            sync.sync_gsc_extra(self.site, datasets=["countries"], log=lambda *a: None)

    def test_comma_string_and_no_property(self):
        runs = self.run_extra(FakeGsc(make=lambda *a: []), datasets="device, country")
        self.assertEqual([r.dataset for r in runs], ["country", "device"])
        self.site.gsc_property = ""
        self.assertEqual(self.run_extra(FakeGsc()), [])


def later(**time):
    LiveCache.objects.update(expires=F("expires") - timedelta(**time))


class LiveTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="X", domain="x.test", gsc_property="sc-domain:x.test")
        self.fake = FakeGsc(make=lambda start, end, dims, st: [
            {"keys": ["GBR", "mobile"], "clicks": 2.0, "impressions": 10, "ctr": 0.2, "position": 3.5},
            {"keys": ["usa", "DESKTOP"], "clicks": 0, "impressions": 4, "ctr": 0},
        ])

    def query(self, start=None, end=None, **kw):
        end = end or TODAY - timedelta(days=3)
        start = start or end - timedelta(days=27)
        with mock.patch.object(gsc, "fetch", self.fake):
            return gsc_live.live_query(self.site, start, end, ["country", "device"], **kw)

    def test_rows_and_cache(self):
        rows = self.query(filters=[{"dimension": "query", "operator": "contains", "expression": "tax"}])
        self.assertEqual(rows[0], {"keys": ["gbr", "MOBILE"], "clicks": 2, "impressions": 10, "ctr": 0.2,
                                   "position": 3.5})
        self.assertEqual(rows[1]["keys"], ["usa", "DESKTOP"])
        self.assertIsNone(rows[1]["position"])
        tax = [{"dimension": "query", "operator": "contains", "expression": "tax"}]
        self.assertEqual(self.query(filters=tax), rows)
        self.assertEqual(len(self.fake.calls), 1)
        self.assertEqual(LiveCache.objects.count(), 1)
        self.query(filters=[{"dimension": "query", "operator": "contains", "expression": "vat"}])
        self.assertEqual(len(self.fake.calls), 2)
        self.assertEqual(LiveCache.objects.count(), 2)

    def test_cache_key(self):
        args = ("sc-domain:x.test", date(2026, 1, 1), date(2026, 1, 28), ["query"], [], "web", 50000)
        key = gsc_live.cache_key(*args)
        self.assertEqual(len(key), 64)
        self.assertEqual(key, gsc_live.cache_key(*args))
        self.assertNotEqual(key, gsc_live.cache_key(*args[:5], "image", 50000))
        self.assertNotEqual(key, gsc_live.cache_key(*args[:6], 1000))

    def test_recent_range_expires_after_6_hours(self):
        self.query()
        later(hours=5)
        self.query()
        self.assertEqual(len(self.fake.calls), 1)
        later(hours=2)
        self.query()
        self.assertEqual(len(self.fake.calls), 2)
        self.assertEqual(LiveCache.objects.count(), 1)
        self.query()
        self.assertEqual(len(self.fake.calls), 2)

    def test_old_range_kept_7_days(self):
        end = TODAY - timedelta(days=60)
        self.query(end=end)
        later(days=6)
        self.query(end=end)
        self.assertEqual(len(self.fake.calls), 1)
        later(days=2)
        self.query(end=end)
        self.assertEqual(len(self.fake.calls), 2)

    def test_range_too_old(self):
        self.assertEqual(gsc_live.live_earliest(date(2026, 11, 22)), date(2025, 7, 24))
        with self.assertRaises(gsc_live.LiveRangeError):
            self.query(start=gsc_live.live_earliest() - timedelta(days=1))
        self.assertEqual(self.fake.calls, [])
        self.query(start=gsc_live.live_earliest())
        self.assertEqual(len(self.fake.calls), 1)

    def test_google_error(self):
        self.fake.fail_on = lambda start, dims: True
        with self.assertRaises(gsc_live.LiveError) as cm:
            self.query()
        self.assertEqual(str(cm.exception), "Bad request")
        self.assertEqual(LiveCache.objects.count(), 0)

    def test_rejects_non_re2_regex(self):
        for expr in ("^(?!refund)", "(?<=uk) tax", r"(a)\1"):
            with self.assertRaises(gsc_live.LiveError):
                self.query(filters=[{"dimension": "query", "operator": "includingRegex", "expression": expr}])
        self.assertEqual(self.fake.calls, [])
        ok = {"dimension": "query", "operator": "excludingRegex", "expression": "^(?i)trail (pass|tax)$"}
        self.query(filters=[ok])
        self.assertEqual(len(self.fake.calls), 1)

    def test_passes_type_filters_and_limit(self):
        seen = {}

        def fetch(prop, start, end, dims, search_type="web", filters=None, row_limit=None, data_state=None,
                  retry=None):
            seen.update(prop=prop, type=search_type, filters=filters, limit=row_limit, retry=retry)
            return iter([])

        f = [{"dimension": "page", "operator": "includingRegex", "expression": "^https://x"}]
        with mock.patch.object(gsc, "fetch", fetch):
            gsc_live.live_query(self.site, TODAY - timedelta(days=10), TODAY - timedelta(days=3), ["page"],
                                filters=f, search_type="news", row_limit=1000)
        self.assertEqual(seen, {"prop": "sc-domain:x.test", "type": "news", "filters": f, "limit": 1000,
                                "retry": gsc_live.RETRY})

    def test_sign_in_errors_are_live_errors(self):
        from google.auth.exceptions import RefreshError
        for exc in (FileNotFoundError("key.json"), RefreshError("bad grant"), ValueError("bad key")):
            self.fake.fail_on = None
            with mock.patch.object(gsc, "fetch", side_effect=exc):
                with self.assertRaises(gsc_live.LiveError) as cm:
                    gsc_live.live_query(self.site, TODAY - timedelta(days=10), TODAY - timedelta(days=3), ["page"])
            self.assertEqual(str(cm.exception), "Google sign-in failed.")
        self.assertEqual(LiveCache.objects.count(), 0)

    def test_live_retry_is_short(self):
        from tracker.sources import google
        resp = mock.Mock(status_code=503, text="busy")
        sess = mock.Mock()
        sess.post.return_value = resp
        with mock.patch.object(google, "session", return_value=sess), mock.patch.object(google.time, "sleep") as nap:
            with self.assertRaises(gsc_live.LiveError):
                gsc_live.live_query(self.site, TODAY - timedelta(days=10), TODAY - timedelta(days=3), ["page"])
        self.assertEqual(sess.post.call_count, gsc_live.RETRY["tries"])
        self.assertEqual(sess.post.call_args.kwargs["timeout"], gsc_live.RETRY["timeout"])
        self.assertEqual([c.args[0] for c in nap.call_args_list], [1])

    def test_prune(self):
        soon, old = timezone.now() + timedelta(hours=1), timezone.now() - timedelta(days=3)
        LiveCache.objects.create(key="a" * 64, payload=[])
        LiveCache.objects.create(key="b" * 64, payload=[], expires=soon)
        LiveCache.objects.create(key="c" * 64, payload=[], expires=soon)
        LiveCache.objects.filter(key="c" * 64).update(created=old)
        call_command("prune_live_cache", stdout=mock.MagicMock())
        self.assertEqual(set(LiveCache.objects.values_list("key", flat=True)), {"b" * 64, "c" * 64})
        call_command("prune_live_cache", "--days", "2", stdout=mock.MagicMock())
        self.assertEqual(list(LiveCache.objects.values_list("key", flat=True)), ["b" * 64])

    def test_a_new_answer_clears_the_expired_ones(self):
        other = Site.objects.create(name="Y", domain="y.test")
        for site, key in ((self.site, "a"), (other, "b")):
            LiveCache.objects.create(key=key * 64, site=site, payload=[])
        self.query()
        self.assertFalse(LiveCache.objects.filter(key="a" * 64).exists())
        self.assertTrue(LiveCache.objects.filter(key="b" * 64).exists())

    def test_answers_are_stored_small_and_come_back_equal(self):
        rows = [{"keys": [f"tax rate \u0928 {i}"], "clicks": i, "impressions": 9 * i, "ctr": i / 7, "position": None}
                for i in range(500)]
        live_cache.write(self.site, "k" * 64, rows, TODAY)
        self.assertEqual(live_cache.read("k" * 64), rows)
        size = LiveCache.objects.values_list(Length("payload"), flat=True).get()
        self.assertLess(size * 4, len(json.dumps(rows)))

    def test_a_full_site_drops_what_expires_first(self):
        old = TODAY - timedelta(days=60)
        noise = [random.Random(n).randbytes(500).hex() for n in range(4)]
        with mock.patch.object(live_cache, "MOST_SITE", 1500):
            live_cache.write(self.site, "a" * 64, noise[0], old)
            live_cache.write(self.site, "b" * 64, noise[1], TODAY)
            self.assertEqual(LiveCache.objects.count(), 2)
            live_cache.write(self.site, "c" * 64, noise[2], old)
        self.assertEqual(set(LiveCache.objects.values_list("key", flat=True)), {"a" * 64, "c" * 64})
        with mock.patch.object(live_cache, "MOST_ALL", 1000):
            self.assertEqual(live_cache.prune(), 1)
        self.assertEqual(live_cache.read("c" * 64), noise[2])


class CommandTests(TestCase):
    def setUp(self):
        Site.objects.create(name="X", domain="x.test", gsc_property="sc-domain:x.test")
        ok = mock.MagicMock(ok=True)
        self.patches = {name: mock.patch.object(sync, name, return_value=[ok] if name == "sync_gsc_extra" else ok)
                         for name in ("sync_gsc", "sync_gsc_extra")}
        self.mocks = {name: p.start() for name, p in self.patches.items()}
        self.addCleanup(mock.patch.stopall)

    def call(self, *args):
        call_command("sync", "--site", "x.test", "--source", "gsc", *args, stdout=mock.MagicMock())

    def test_default_runs_core_and_all_extras(self):
        self.call()
        self.mocks["sync_gsc"].assert_called_once()
        self.assertEqual(self.mocks["sync_gsc_extra"].call_args.kwargs["datasets"], list(sync.DATASETS))

    def test_only_new_tables(self):
        self.call("--datasets", "querypage,country", "--backfill")
        self.mocks["sync_gsc"].assert_not_called()
        kw = self.mocks["sync_gsc_extra"].call_args.kwargs
        self.assertEqual(kw["datasets"], ["country", "query_page"])
        self.assertTrue(kw["backfill"])

    def test_only_alias_and_core(self):
        self.call("--only", "core,device")
        self.mocks["sync_gsc"].assert_called_once()
        self.assertEqual(self.mocks["sync_gsc_extra"].call_args.kwargs["datasets"], ["device"])

    def test_no_extra(self):
        self.call("--no-extra")
        self.mocks["sync_gsc"].assert_called_once()
        self.mocks["sync_gsc_extra"].assert_not_called()

    def pending(self):
        Site.objects.create(name="Y", domain="y.test", gsc_property="sc-domain:y.test")
        Site.objects.update(backfill_pending=True, bing_site_url="https://x.test/")
        order = []
        self.mocks["sync_gsc"].side_effect = lambda site, **k: order.append(site.domain) or mock.MagicMock(ok=True)
        self.mocks["sync_gsc_extra"].side_effect = lambda site, **k: order.append(f"{site.domain} rest") or []
        with mock.patch.object(sync_bing, "sync", side_effect=lambda site, **k: order.append(f"{site.domain} bing") or []):
            call_command("sync", "--pending", "--no-reports", stdout=mock.MagicMock())
        self.assertFalse(Site.objects.filter(backfill_pending=True).exists())
        return order

    def test_every_new_site_gets_its_first_numbers_first(self):
        order = self.pending()
        self.assertEqual(set(order[:2]), {"x.test", "y.test"})
        self.assertEqual(sorted(order[2:]), ["x.test bing", "x.test rest", "y.test bing", "y.test rest"])

    def test_bing_is_left_to_its_own_job(self):
        site = Site.objects.get(domain="x.test")
        fd = service.lock(service.source_lock(site, "bing"))
        try:
            self.assertNotIn("x.test bing", self.pending())
        finally:
            os.close(fd)

    def test_bing_is_not_read_twice(self):
        site = Site.objects.get(domain="x.test")
        for dataset in ("", "pages", "query_pages"):
            SyncRun.objects.create(site=site, source="bing", dataset=dataset, ok=True, finished=timezone.now())
        BingSiteDay.objects.create(site=site, date=TODAY, clicks=1, impressions=1)
        order = self.pending()
        self.assertNotIn("x.test bing", order)
        self.assertIn("y.test bing", order)

    def test_bad_dataset(self):
        with self.assertRaises(CommandError):
            self.call("--datasets", "countries")

    def test_failed_extra_exits(self):
        self.mocks["sync_gsc_extra"].return_value = [mock.MagicMock(ok=False)]
        with self.assertRaises(SystemExit):
            self.call()

    def test_prunes_live_cache(self):
        LiveCache.objects.create(key="a" * 64, payload=[])
        self.call("--no-extra")
        self.assertEqual(LiveCache.objects.count(), 0)

    def test_forgets_old_runs_but_not_how_far_they_reached(self):
        site = Site.objects.get()

        def ran(days, start, end, ok=True, dataset="ai"):
            run = SyncRun.objects.create(site=site, source="gsc", dataset=dataset, ok=ok, finished=timezone.now(),
                                         start_date=TODAY - timedelta(days=start), end_date=TODAY - timedelta(days=end))
            SyncRun.objects.filter(pk=run.pk).update(started=timezone.now() - timedelta(days=days))
            return run.pk

        first, ran_far = ran(80, 480, 80), ran(70, 90, 1)
        ran(60, 75, 60)
        ran(50, 65, 50, ok=False)
        good, bad = ran(40, 45, 40), ran(35, 40, 35, ok=False)
        other, new = ran(90, 95, 90, dataset=""), ran(29, 30, 29, dataset="")
        self.call()
        self.assertEqual(set(SyncRun.objects.values_list("pk", flat=True)), {first, ran_far, good, bad, new, other})

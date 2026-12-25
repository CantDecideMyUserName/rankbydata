import csv
import io
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.http import QueryDict
from django.test import TestCase
from django.urls import reverse

from tracker import sync_bing
from tracker.analytics.bing import context, sections, state
from tracker.analytics.errors import StateError
from tracker.models import (
    BingPageWeek, BingQueryPageWeek, BingQueryWeek, BingSiteDay, ContentGroup, Keyword, SavedFilter, Site, SyncRun,
    TopicCluster,
)
from tracker.sources import bing

DOMAIN = "bing.example"
HOST = f"https://{DOMAIN}"
THROUGH = date(2026, 11, 13)
FRIDAYS = [THROUGH - timedelta(weeks=n) for n in range(8, -1, -1)]
A, B, HOME = f"{HOST}/calculators/a", f"{HOST}/guides/b", f"{HOST}/"


def ms(d):
    return f"/Date({int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() * 1000)})/"


def qd(text=""):
    return QueryDict(text)


def ctx_for(site, text="", user=None):
    return context.build_context(site, state.parse_state(qd(text)), user=user)


class Fixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.site = Site.objects.create(name="Bing", domain=DOMAIN, bing_site_url=f"{HOST}/", brand_keywords="mpd")
        d = FRIDAYS[0] - timedelta(days=7)
        days = []
        while d <= THROUGH:
            n = (d - FRIDAYS[0]).days
            days.append(BingSiteDay(site=cls.site, date=d, clicks=20 + n % 5, impressions=400 + n))
            d += timedelta(days=1)
        BingSiteDay.objects.bulk_create(days)
        q, p, qp = [], [], []
        for k, w in enumerate(FRIDAYS):
            q += [
                BingQueryWeek(site=cls.site, week=w, query="trail pass calculator", clicks=10 + k, impressions=100,
                              position=2),
                BingQueryWeek(site=cls.site, week=w, query="mpd", clicks=3, impressions=10, position=1),
                BingQueryWeek(site=cls.site, week=w, query="how much is trail pass", clicks=k % 2, impressions=40,
                              position=12),
            ]
            if k >= 7:
                q.append(BingQueryWeek(site=cls.site, week=w, query="new term", clicks=1, impressions=5, position=30))
            p += [
                BingPageWeek(site=cls.site, week=w, page=A, clicks=12 + k, impressions=120, position=3),
                BingPageWeek(site=cls.site, week=w, page=B, clicks=2, impressions=60, position=8),
                BingPageWeek(site=cls.site, week=w, page=HOME, clicks=4, impressions=20, position=0),
            ]
            qp += [
                BingQueryPageWeek(site=cls.site, week=w, query="trail pass calculator", page=A, clicks=9 + k,
                                  impressions=90, position=2),
                BingQueryPageWeek(site=cls.site, week=w, query="how much is trail pass", page=B, clicks=1,
                                  impressions=30, position=12),
                BingQueryPageWeek(site=cls.site, week=w, query="trail pass calculator", page=B, clicks=1,
                                  impressions=10, position=5),
            ]
        BingQueryWeek.objects.bulk_create(q)
        BingPageWeek.objects.bulk_create(p)
        BingQueryPageWeek.objects.bulk_create(qp)
        cls.user = User.objects.create_user("bing-tester", password="pw-test-123", is_staff=True)

    def setUp(self):
        cache.clear()


class SyncTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="S", domain="s.example", bing_site_url="https://s.example/")
        w1, w2 = date(2026, 11, 6), date(2026, 11, 13)
        self.calls = []

        def call(method, **params):
            self.calls.append((method, params))
            if method == "GetQueryStats":
                return [
                    {"Date": ms(w2), "Query": "Trail Pass", "Clicks": 3, "Impressions": 10, "AvgImpressionPosition": 2},
                    {"Date": ms(w2), "Query": "trail pass", "Clicks": 1, "Impressions": 30, "AvgImpressionPosition": 4},
                ]
            if method == "GetRankAndTrafficStats":
                return [{"Date": ms(w2), "Clicks": 9, "Impressions": 90}]
            if method == "GetPageStats":
                return [
                    {"Date": ms(w1), "Query": "https://s.example/a", "Clicks": 5, "Impressions": 50,
                     "AvgImpressionPosition": 3},
                    {"Date": ms(w2), "Query": "https://s.example/a", "Clicks": 6, "Impressions": 60,
                     "AvgImpressionPosition": -1},
                    {"Date": ms(w2), "Query": "https://s.example/b", "Clicks": 0, "Impressions": 7,
                     "AvgImpressionPosition": 9},
                    {"Date": ms(w2), "Query": "https://s.example/c", "Clicks": 0, "Impressions": 0,
                     "AvgImpressionPosition": 0},
                ]
            if method == "GetPageQueryStats":
                return [{"Date": ms(w2), "Query": "Calc", "Clicks": 2, "Impressions": 20, "AvgImpressionPosition": 1}]
            raise AssertionError(method)

        patcher = mock.patch("tracker.sources.bing.call", side_effect=call)
        patcher.start()
        self.addCleanup(patcher.stop)
        sleep = mock.patch("tracker.sources.limits.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def test_sync_fills_all_tables(self):
        runs = sync_bing.sync(self.site, log=lambda *a: None)
        self.assertEqual([r.dataset for r in runs], ["", "pages", "query_pages"])
        self.assertTrue(all(r.ok for r in runs))
        q = BingQueryWeek.objects.get(site=self.site)
        self.assertEqual((q.query, q.clicks, q.impressions, q.position), ("trail pass", 4, 40, 3.5))
        self.assertEqual(BingSiteDay.objects.get(site=self.site).clicks, 9)
        self.assertEqual(BingPageWeek.objects.filter(site=self.site).count(), 4)
        self.assertEqual(BingPageWeek.objects.get(site=self.site, page="https://s.example/a", week=date(2026, 11, 13))
                         .position, 0)
        pages = [p["page"] for _, p in self.calls if "page" in p]
        self.assertEqual(pages, ["https://s.example/a", "https://s.example/b"])
        qp = BingQueryPageWeek.objects.filter(site=self.site)
        self.assertEqual(sorted(qp.values_list("page", "query")), [("https://s.example/a", "calc"),
                                                                   ("https://s.example/b", "calc")])

    def test_a_busy_bing_is_asked_again(self):
        answers = [bing.BingBusy("ThrottleUser"), bing.BingBusy("503"), ["ok"]]
        with mock.patch("tracker.sources.limits.pause") as pause:
            self.assertEqual(sync_bing._ask(mock.Mock(side_effect=answers)), ["ok"])
            self.assertEqual([c.args[1] for c in pause.call_args_list], [5, 20])
            with self.assertRaisesMessage(RuntimeError, "Bing did not accept the sign-in."):
                sync_bing._ask(mock.Mock(side_effect=RuntimeError("Bing did not accept the sign-in.")))
            with self.assertRaises(bing.BingBusy):
                sync_bing._ask(mock.Mock(side_effect=bing.BingBusy("503")))

    def test_resync_replaces_weeks(self):
        sync_bing.sync(self.site, log=lambda *a: None)
        sync_bing.sync(self.site, log=lambda *a: None)
        self.assertEqual(BingPageWeek.objects.filter(site=self.site).count(), 4)
        self.assertEqual(BingQueryPageWeek.objects.filter(site=self.site).count(), 2)
        self.assertEqual(SyncRun.objects.filter(site=self.site, source="bing").count(), 6)

    def test_weeks_and_pages_bing_leaves_out_stay(self):
        pages = [f"https://s.example/{p}" for p in "abc"]
        weeks = [date(2026, 11, 6), date(2026, 11, 13), date(2026, 11, 20)]
        BingPageWeek.objects.bulk_create(
            [BingPageWeek(site=self.site, week=weeks[1], page=p, clicks=9 - n, impressions=90, position=1)
             for n, p in enumerate(pages)])
        BingQueryPageWeek.objects.bulk_create(
            [BingQueryPageWeek(site=self.site, week=w, query="old", page=p, clicks=1, impressions=1, position=1)
             for w in weeks for p in pages])
        sent = {pages[0]: [weeks[0], weeks[2]], pages[1]: [weeks[1]], pages[2]: ValueError("Bing is down")}

        def answer(url, page):
            if isinstance(sent[page], Exception):
                raise sent[page]
            return [{"Date": ms(w), "Query": "new", "Clicks": 2, "Impressions": 3} for w in sent[page]]

        with mock.patch("tracker.sources.bing.page_query_stats", side_effect=answer):
            with self.assertRaises(ValueError):
                sync_bing._query_pages(self.site, print)
        rows = BingQueryPageWeek.objects.filter(site=self.site)
        self.assertEqual(rows.count(), 9)
        self.assertEqual(set(rows.filter(query="new").values_list("page", "week")),
                         {(pages[0], weeks[0]), (pages[0], weeks[2]), (pages[1], weeks[1])})

    def test_page_cap(self):
        BingPageWeek.objects.bulk_create([BingPageWeek(site=self.site, week=date(2026, 11, 13), page=f"https://s.example/{n}",
                                                       clicks=n, impressions=n + 1, position=1) for n in range(80)])
        self.assertEqual(len(sync_bing.top_pages(self.site)), sync_bing.QUERY_PAGES)
        self.assertEqual(sync_bing.top_pages(self.site)[0], "https://s.example/79")

    def test_nul_bytes_dropped(self):
        r = {"Date": ms(date(2026, 11, 13)), "Query": "4.25%\x00Pay rise"}
        self.assertEqual(sync_bing._query_key(r)[1], "4.25%pay rise")
        self.assertEqual(sync_bing._page_key(r)[1], "4.25%Pay rise")

    def test_no_bing_no_runs(self):
        self.site.bing_site_url = ""
        self.assertEqual(sync_bing.sync(self.site), [])


class StateTests(Fixture):
    def test_unsupported_dims_warn(self):
        st = state.parse_state(qd("f=country:include:gbr&f=query:contains:pass&type=image"))
        self.assertEqual([f.raw for f in st.filters], ["query:contains:pass"])
        self.assertIn("Filter ignored on Bing: Country is United Kingdom", st.warnings)
        self.assertTrue(any("search type" in w for w in st.warnings))
        self.assertEqual(state.state_to_query(st), "f=query%3Acontains%3Apass")
        self.assertIsNone(state.parse_filter("device:include:MOBILE"))

    def test_saved_filter_drops_unsupported(self):
        sf = SavedFilter.objects.create(user=self.user, site=None, name="Mixed",
                                        params="f=device%3Ainclude%3AMOBILE&f=query%3Acontains%3Apass")
        ctx = ctx_for(self.site, f"f=saved:{sf.pk}", self.user)
        self.assertIn("Filter ignored on Bing: Device is Mobile", ctx.warnings)
        self.assertEqual(ctx.filters.levels, frozenset({"query"}))


class ContextTests(Fixture):
    def test_bounds_and_default_day(self):
        ctx = ctx_for(self.site)
        self.assertEqual(ctx.through, THROUGH)
        self.assertEqual((ctx.range.start, ctx.range.end), (date(2026, 10, 17), THROUGH))
        self.assertEqual(ctx.granularity, "day")
        self.assertEqual(ctx.granularities, ["day", "week", "month"])

    def test_filters_force_weeks_ending_on_range_end(self):
        ctx = ctx_for(self.site, "range=7d&g=day&f=query:contains:pass")
        self.assertEqual(ctx.granularity, "week")
        self.assertEqual(ctx.granularities, ["week"])
        self.assertEqual([(b.start, b.end, b.partial) for b in ctx.buckets], [(date(2026, 11, 7), THROUGH, False)])
        ctx = ctx_for(self.site, "range=3m&f=query:contains:pass")
        self.assertEqual(ctx.granularities, ["week", "month"])
        self.assertEqual(ctx.range.days % 7, 0)
        self.assertEqual(ctx.buckets[-1].end, THROUGH)

    def test_lagging_pages_hold_through(self):
        BingSiteDay.objects.create(site=self.site, date=THROUGH + timedelta(days=7), clicks=1, impressions=1)
        BingQueryWeek.objects.create(site=self.site, week=THROUGH + timedelta(days=7), query="x", clicks=1,
                                     impressions=1, position=1)
        self.assertEqual(context.data_bounds(self.site)[1], THROUGH)

    def test_bad_regex_is_state_error(self):
        with self.assertRaises(StateError) as e:
            ctx_for(self.site, "f=query:regex:(")
        self.assertEqual(e.exception.raw, "query:regex:(")


class ChartTests(Fixture):
    def test_unfiltered_totals_match_site_days(self):
        ctx = ctx_for(self.site, "range=28d")
        out = sections.chart(ctx)
        days = BingSiteDay.objects.filter(site=self.site, date__gte=date(2026, 10, 17), date__lte=THROUGH)
        self.assertEqual(out["source"], "site_day+page_week")
        self.assertEqual(out["totals"]["cur"]["clicks"], sum(d.clicks for d in days))
        self.assertEqual(out["totals"]["cur"]["impressions"], sum(d.impressions for d in days))
        self.assertEqual(len(out["buckets"]), 28)
        self.assertEqual(out["series"]["cur"]["clicks"][-1], days.get(date=THROUGH).clicks)
        self.assertTrue(all(v is None for v in out["series"]["cur"]["position"]))
        # page weeks, impression weighted, zero skipped
        self.assertEqual(out["totals"]["cur"]["position"], round((3 * 120 + 8 * 60) / 180, 1))

    def test_week_buckets_carry_position(self):
        out = sections.chart(ctx_for(self.site, "range=28d&g=week"))
        self.assertEqual(len(out["buckets"]), 4)
        self.assertEqual(out["series"]["cur"]["position"], [4.7] * 4)
        self.assertEqual(sum(out["series"]["cur"]["clicks"]), out["totals"]["cur"]["clicks"])

    def test_day_position_warning(self):
        out = sections.chart(ctx_for(self.site, "m=clicks,position"))
        self.assertIn(sections.DAY_POSITION, out["warnings"])

    def test_query_filter_weekly(self):
        out = sections.chart(ctx_for(self.site, "f=query:equals:trail pass calculator"))
        self.assertEqual(out["source"], "query_week")
        weekly = list(BingQueryWeek.objects.filter(site=self.site, query="trail pass calculator",
                                                   week__gte=date(2026, 10, 17)).order_by("week")
                      .values_list("clicks", flat=True))
        self.assertEqual(out["series"]["cur"]["clicks"], weekly)
        self.assertEqual(out["totals"]["cur"]["clicks"], sum(weekly))

    def test_query_and_page_filter(self):
        out = sections.chart(ctx_for(self.site, f"f=query:equals:trail pass calculator&f=page:equals:{B}"))
        self.assertEqual(out["source"], "query_page_week")
        self.assertEqual(out["totals"]["cur"]["clicks"], 4)

    def test_previous_period(self):
        out = sections.chart(ctx_for(self.site, "range=28d&g=week"))
        self.assertEqual(out["prev_buckets"][0], {"start": "2026-09-19", "end": "2026-09-25"})
        self.assertEqual(out["totals"]["change"]["clicks"]["abs"],
                         out["totals"]["cur"]["clicks"] - out["totals"]["prev"]["clicks"])


class ListTests(Fixture):
    def test_queries(self):
        out = sections.queries(ctx_for(self.site, "range=28d"))
        self.assertEqual(out["source"], "query_week")
        top = out["rows"][0]
        self.assertEqual(top["key"], "trail pass calculator")
        self.assertEqual(top["cur"]["clicks"], sum(10 + k for k in range(5, 9)))
        self.assertEqual(top["prev"]["clicks"], sum(10 + k for k in range(1, 5)))
        self.assertEqual(top["serp"], "https://www.bing.com/search?q=trail+pass+calculator")
        self.assertEqual(top["filter"], "query:equals:trail pass calculator")

    def test_page_filter_narrows_queries(self):
        out = sections.queries(ctx_for(self.site, f"range=28d&f=page:equals:{B}"))
        self.assertEqual(out["source"], "query_page_week")
        self.assertEqual({r["key"]: r["cur"]["clicks"] for r in out["rows"]},
                         {"trail pass calculator": 4, "how much is trail pass": 4})

    def test_pages_and_query_filter(self):
        out = sections.pages(ctx_for(self.site, "range=28d"))
        self.assertEqual(out["source"], "page_week")
        self.assertEqual([r["label"] for r in out["rows"]], ["/calculators/a", "/", "/guides/b"])
        out = sections.pages(ctx_for(self.site, "range=28d&f=query:equals:how much is trail pass"))
        self.assertEqual([r["key"] for r in out["rows"]], [B])

    def test_growing_decaying(self):
        out = sections.queries(ctx_for(self.site, "range=28d"), tab="growing")
        self.assertEqual([r["key"] for r in out["rows"]], ["new term", "trail pass calculator"])
        out = sections.queries(ctx_for(self.site, "range=28d&cmp=off"), tab="decaying")
        self.assertEqual(out["notice"], sections.NO_COMPARISON)

    def test_position_and_preset_filters(self):
        out = sections.queries(ctx_for(self.site, "range=28d&f=pos:top3"))
        self.assertEqual({r["key"] for r in out["rows"]}, {"trail pass calculator", "mpd"})
        out = sections.queries(ctx_for(self.site, "range=28d&f=preset:paa"))
        self.assertEqual([r["key"] for r in out["rows"]], ["how much is trail pass"])
        out = sections.pages(ctx_for(self.site, "range=28d&f=pos:11to20"))
        self.assertEqual([r["key"] for r in out["rows"]], [B])

    def test_brand_filter(self):
        out = sections.queries(ctx_for(self.site, "range=28d&f=brand:exclude"))
        self.assertNotIn("mpd", [r["key"] for r in out["rows"]])

    def test_clusters_and_groups(self):
        TopicCluster.objects.create(site=self.site, name="Calc", priority=True,
                                    rules=[{"field": "query", "op": "contains", "value": "calculator"}])
        TopicCluster.objects.create(site=self.site, name="Guides", rules=[
            {"field": "query", "op": "contains", "value": "trail"},
            {"field": "page", "op": "contains", "value": "/guides/"}])
        out = sections.clusters(ctx_for(self.site, "range=28d"))
        self.assertEqual({r["label"]: r["cur"]["clicks"] for r in out["rows"]}, {"Calc": 66, "Guides": 8})
        self.assertEqual(out["source"], "query_week+query_page_week")
        out = sections.groups(ctx_for(self.site, "range=28d"))
        self.assertTrue(out["auto"])
        self.assertEqual({r["label"] for r in out["rows"]}, {"/calculators/", "/guides/", "/"})
        ContentGroup.objects.create(site=self.site, name="Calcs", rules=[{"field": "page", "op": "contains",
                                                                          "value": "/calculators/"}])
        out = sections.groups(ctx_for(self.site, "range=28d"))
        self.assertEqual([(r["label"], r["cur"]["clicks"]) for r in out["rows"]], [("Calcs", 74)])

    def test_priority_pages_filter(self):
        TopicCluster.objects.create(site=self.site, name="How", priority=True,
                                    rules=[{"field": "query", "op": "contains", "value": "how much"}])
        out = sections.pages(ctx_for(self.site, "range=28d&f=priority"))
        self.assertEqual([r["key"] for r in out["rows"]], [B])

    def test_new_and_tracked(self):
        out = sections.new_rankings(ctx_for(self.site, "range=14d"))
        self.assertEqual([r["key"] for r in out["rows"]], ["new term"])
        self.assertEqual(sections.new_rankings(ctx_for(self.site, "cmp=off"))["unavailable"]["code"], "no_comparison")
        Keyword.objects.create(site=self.site, text="mpd")
        Keyword.objects.create(site=self.site, text="never seen")
        out = sections.tracked(ctx_for(self.site, "range=28d"))
        self.assertEqual([(r["key"], r["cur"]["clicks"]) for r in out["rows"]], [("mpd", 12), ("never seen", 0)])


class WeeklySectionTests(Fixture):
    def test_branded_other(self):
        out = sections.branded(ctx_for(self.site, "range=28d"))
        self.assertEqual(out["source"], "site_day+query_week")
        cur = out["totals"]["cur"]
        self.assertEqual(cur["branded"], 12)
        self.assertEqual(cur["branded"] + cur["non_branded"] + cur["other"], cur["total"])
        a, b = date(2026, 10, 16), date(2026, 11, 12)
        days = BingSiteDay.objects.filter(site=self.site, date__gte=a, date__lte=b)
        self.assertEqual(cur["total"], sum(d.clicks for d in days))
        self.assertEqual(len(out["buckets"]), 4)
        out = sections.branded(ctx_for(self.site, "range=28d&f=query:contains:trail"))
        self.assertEqual(out["totals"]["cur"]["other"], 0)

    def test_counting(self):
        out = sections.query_counting(ctx_for(self.site, "range=28d"))
        self.assertEqual(out["series"]["cur"]["total"], [3, 3, 4, 4])
        self.assertEqual(out["series"]["cur"]["1-3"], [2, 2, 2, 2])
        self.assertEqual(out["avg"]["cur"]["total"], 3.5)
        self.assertFalse(out["capped"])
        out = sections.query_counting(ctx_for(self.site, f"range=28d&f=page:equals:{B}"))
        self.assertEqual(out["series"]["cur"]["total"], [2, 2, 2, 2])

    def test_not_synced_pages(self):
        BingPageWeek.objects.filter(site=self.site).delete()
        BingQueryPageWeek.objects.filter(site=self.site).delete()
        self.assertEqual(sections.pages(ctx_for(self.site))["unavailable"]["code"], "not_synced")

    def test_not_connected(self):
        other = Site.objects.create(name="None", domain="none.example")
        self.assertEqual(sections.queries(ctx_for(other))["unavailable"]["code"], "not_connected")



class WholeWeekTests(Fixture):
    def test_both_periods_count_the_same_weeks(self):
        for text in ("range=lm", "range=1d", "range=tq", "range=3m&g=day", "range=lm&cmp=pm", "range=ytd"):
            ctx = ctx_for(self.site, text)
            wk, wcomp, _ = ctx.memo["weekly"]
            self.assertEqual(context.fridays(wk), max(1, context.fridays(ctx.range)), text)
            self.assertEqual(context.fridays(wcomp), context.fridays(wk), text)

    def test_odd_range_compares_whole_weeks(self):
        out = sections.pages(ctx_for(self.site, "range=custom&start=2026-10-22&end=2026-11-13"))
        a = next(r for r in out["rows"] if r["key"] == A)
        self.assertEqual(a["cur"]["clicks"], sum(12 + k for k in range(5, 9)))
        self.assertEqual(a["prev"]["clicks"], sum(12 + k for k in range(1, 5)))

    def test_one_day_shows_a_full_week(self):
        ctx = ctx_for(self.site, "range=1d")
        out = sections.pages(ctx)
        a = next(r for r in out["rows"] if r["key"] == A)
        self.assertEqual((a["cur"]["clicks"], a["prev"]["clicks"]), (20, 19))
        self.assertIn(context.SHORT_WEEK, out["warnings"])
        self.assertEqual(sections.new_rankings(ctx, kind="pages")["total_rows"], 0)
        self.assertEqual(sections.branded(ctx)["totals"]["prev"]["branded"], 3)

class ExpandMetaTests(Fixture):
    def test_expand_and_export(self):
        ctx = ctx_for(self.site, "range=28d")
        out = sections.expand(ctx, "queries", sort="label", search="trail")
        self.assertEqual([r["key"] for r in out["rows"]], ["how much is trail pass", "trail pass calculator"])
        header, rows = sections.export_rows(ctx, "pages")
        self.assertEqual(header[:5], ["Page", "Clicks", "Impressions", "CTR", "Position"])
        self.assertEqual(list(rows)[0][0], A)
        header, rows = sections.export_rows(ctx, "branded")
        self.assertEqual(header, ["Date", "Branded", "Non-branded", "Other"])
        self.assertEqual(len(rows), 4)

    def test_meta_shape(self):
        out = sections.meta(ctx_for(self.site, "range=3m&f=query:contains:trail"))
        for key in ("search_types", "countries", "devices"):
            self.assertNotIn(key, out)
        self.assertTrue(out["weekly"])
        self.assertEqual(out["granularities"], ["week", "month"])
        self.assertEqual(out["query"], "range=3m&f=query%3Acontains%3Atrail")
        self.assertEqual(out["week"], {"last": "2026-11-13", "covers": {"start": "2026-11-06", "end": "2026-11-12"}})


class ApiTests(Fixture):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def url(self, name, *args):
        return reverse(f"rt:api:bing:{name}", args=(DOMAIN, *args))

    def test_sections_answer(self):
        for name in ("meta", "chart", "clusters", "groups", "queries", "pages", "branded", "counting", "new",
                     "tracked"):
            resp = self.client.get(self.url(name), {"range": "28d"})
            self.assertEqual(resp.status_code, 200, name)
            self.assertTrue(resp.json()["ok"], name)

    def test_bad_filter(self):
        resp = self.client.get(self.url("queries"), {"f": "query:regex:("})
        self.assertEqual(resp.status_code, 400)
        meta = self.client.get(self.url("meta"), {"f": "query:regex:("}).json()
        self.assertTrue(meta["chips"][0]["error"])

    def test_csv(self):
        resp = self.client.get(self.url("export", "queries"), {"range": "28d"})
        self.assertIn(f"{DOMAIN}-bing-queries-2026-10-17-2026-11-13.csv", resp["Content-Disposition"])
        rows = list(csv.reader(io.StringIO(resp.content.decode())))
        self.assertEqual(rows[0][0], "Query")

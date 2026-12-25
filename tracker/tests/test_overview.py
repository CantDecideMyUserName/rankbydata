import json
import time
from datetime import UTC, date, datetime, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.http import QueryDict
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from tracker.analytics import context as gcontext, overview as ov, sections as gsec
from tracker.analytics.bing import context as bctx, sections as bsec
from tracker.analytics.ga4 import context as gactx, sections as gasec
from tracker.models import (
    PORTFOLIO_COLORS, BingPageWeek, BingSiteDay, Ga4SiteDay, GscSiteDay, GscTypeSiteDay, Portfolio, SavedFilter,
    Site, SiteMigration, SyncRun, UserSitePref,
)
from tracker.sources import gsc, gsc_live

THROUGH = date(2026, 11, 13)
A, B, C, D = "alpha.example", "bravo.example", "charlie.example", "delta.example"


def gsc_days(site, n=120, through=THROUGH, clicks=10, impressions=400, position=8.0, step=1):
    rows = []
    for k in range(n):
        d = through - timedelta(days=k)
        rows.append(GscSiteDay(site=site, date=d, clicks=clicks + (k * step) % 17, impressions=impressions + k * 3,
                               position=position + (k % 5) / 10))
    GscSiteDay.objects.bulk_create(rows)


def q(text):
    return QueryDict(text)


def filled(vals):
    return None if vals is None else [0 if v is None else v for v in vals]


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("owner", password="pw-test-123", is_staff=True)
        self.other = User.objects.create_user("other", password="pw-test-123")
        self.a = Site.objects.create(name="Alpha", domain=A, gsc_property=f"sc-domain:{A}", brand_keywords="alpha")
        self.b = Site.objects.create(name="Bravo", domain=B, gsc_property=f"sc-domain:{B}")
        self.c = Site.objects.create(name="Charlie", domain=C, gsc_property=f"sc-domain:{C}")
        self.d = Site.objects.create(name="Delta", domain=D)
        gsc_days(self.a, clicks=50, impressions=2000, position=6.0)
        gsc_days(self.b, clicks=5, impressions=300, position=12.0, step=3)
        self.client.force_login(self.user)

    def cards(self, query="", user=None):
        user = user or self.user
        return ov.overview(user, ov.parse_overview(q(query), user))

    def card(self, out, domain):
        return next(c for c in out["cards"] if c["domain"] == domain)


class ParseTests(Base):
    def test_defaults_and_canonical_order(self):
        st = ov.parse_overview(q("hidden=1&sort=growth&m=impressions&range=7d&source=bing"), self.user)
        self.assertEqual((st.source, st.sort, st.hidden, st.view.metrics), ("bing", "growth", True, ("impressions",)))
        self.assertEqual(ov.overview_query(st), "source=bing&range=7d&m=impressions&sort=growth&hidden=1")
        st = ov.parse_overview(q(""), self.user)
        self.assertEqual(ov.overview_query(st), "")

    def test_one_metric_on_overview_many_on_groups(self):
        st = ov.parse_overview(q("m=clicks,ctr,position"), self.user)
        self.assertEqual(st.view.metrics, ("clicks",))
        st = ov.parse_overview(q("m=clicks,ctr,position&view=ctr"), self.user, multi_metric=True)
        self.assertEqual((st.view.metrics, st.split), (("clicks", "ctr", "position"), "ctr"))
        self.assertEqual(ov.overview_query(st), "m=clicks%2Cctr%2Cposition&view=ctr")
        st = ov.parse_overview(q("source=ga4&m=views,revenue"), self.user)
        self.assertEqual(st.view.metrics, ("revenue",))

    def test_site_only_filters_dropped(self):
        st = ov.parse_overview(q("f=group:1&f=cluster:2&f=priority&f=query:contains:calc"), self.user)
        self.assertEqual([f.raw for f in st.view.filters], ["query:contains:calc"])
        self.assertEqual(st.warnings, (ov.SITE_ONLY,))

    def test_saved_filters_all_sites_only(self):
        mine = SavedFilter.objects.create(user=self.user, site=None, name="Calc", params="f=query%3Acontains%3Acalc")
        one = SavedFilter.objects.create(user=self.user, site=self.a, name="One", params="f=query%3Acontains%3Ax")
        st = ov.parse_overview(q(f"f=saved:{mine.pk}&f=saved:{one.pk}"), self.user)
        self.assertEqual([f.raw for f in st.view.filters], [f"saved:{mine.pk}"])
        self.assertIn(ov.SAVED_SITE_ONLY, st.warnings)

    def test_bad_values_warn(self):
        st = ov.parse_overview(q("sort=best&source=yahoo"), self.user)
        self.assertEqual((st.sort, st.source), ("az", "google"))
        self.assertEqual(len(st.warnings), 2)


class SortTests(TestCase):
    def mk(self, domain, cur, prev):
        change = None
        if prev is not None:
            change = {m: gsec.change(cur.get(m), prev.get(m), m) for m in cur}
        return {"domain": domain, "totals": {"cur": cur, "prev": prev, "change": change}}

    def setUp(self):
        self.cards = [
            self.mk("e.com", {"clicks": 0, "position": None}, {"clicks": 0, "position": None}),
            self.mk("d.com", {"clicks": 30, "position": 4.0}, {"clicks": 0, "position": None}),
            self.mk("c.com", {"clicks": 100, "position": 9.0}, {"clicks": 50, "position": 12.0}),
            self.mk("b.com", {"clicks": 120, "position": 3.0}, {"clicks": 200, "position": 2.0}),
            self.mk("a.com", {"clicks": 100, "position": 9.0}, {"clicks": 80, "position": 9.5}),
            {"domain": "z.com", "totals": None},
        ]

    def order(self, sort, metric="clicks"):
        return [c["domain"] for c in ov.sort_cards(self.cards, sort, metric)]

    def test_az(self):
        self.assertEqual(self.order("az"), ["a.com", "b.com", "c.com", "d.com", "e.com", "z.com"])

    def test_total(self):
        self.assertEqual(self.order("total"), ["b.com", "a.com", "c.com", "d.com", "e.com", "z.com"])
        # lowest position first, nulls last
        self.assertEqual(self.order("total", "position"), ["b.com", "d.com", "a.com", "c.com", "e.com", "z.com"])

    def test_growth(self):
        self.assertEqual(self.order("growth"), ["c.com", "d.com", "a.com", "e.com", "b.com", "z.com"])
        # most negative position change first
        self.assertEqual(self.order("growth", "position"), ["c.com", "a.com", "b.com", "d.com", "e.com", "z.com"])

    def test_growth_pct(self):
        # d is new first
        self.assertEqual(self.order("growth_pct"), ["d.com", "c.com", "a.com", "b.com", "e.com", "z.com"])
        self.assertEqual(self.order("growth_pct", "position"), ["d.com", "c.com", "a.com", "b.com", "e.com", "z.com"])

    def test_no_data_sorts_last_on_growth(self):
        empty = {"domain": "a0.com", "has_data": False,
                 "totals": {"cur": {"clicks": 0}, "prev": {"clicks": 0},
                            "change": {"clicks": gsec.change(0, 0, "clicks")}}}
        got = [c["domain"] for c in ov.sort_cards(self.cards + [empty], "growth", "clicks")]
        self.assertEqual(got, ["c.com", "d.com", "a.com", "e.com", "b.com", "a0.com", "z.com"])
        got = [c["domain"] for c in ov.sort_cards(self.cards + [empty], "growth_pct", "clicks")]
        self.assertEqual(got, ["d.com", "c.com", "a.com", "b.com", "a0.com", "e.com", "z.com"])

    def test_growth_maths_on_card(self):
        c = self.cards[2]["totals"]["change"]["clicks"]
        self.assertEqual((c["abs"], c["pct"], c["better"], c["new"]), (50, 100.0, True, False))
        p = self.cards[2]["totals"]["change"]["position"]
        self.assertEqual((p["abs"], p["pct"], p["better"]), (-3.0, -25.0, True))
        n = self.cards[1]["totals"]["change"]["clicks"]
        self.assertEqual((n["pct"], n["new"]), (None, True))


class CardsTests(Base):
    def test_numbers_match_engine(self):
        for query in ("range=7d", "range=28d&cmp=yoy", "range=3m", "range=6m&g=month&cmp=pm", "range=lm&cmp=off"):
            out = self.cards(query)
            st = ov.parse_overview(q(query), self.user)
            for site in (self.a, self.b):
                ctx = gcontext.build_context(site, st.view, self.user)
                eng = gsec.chart(ctx)
                card = self.card(out, site.domain)
                self.assertEqual(card["totals"], eng["totals"], query)
                self.assertEqual(card["series"]["cur"], filled(eng["series"]["cur"]["clicks"]), query)
                self.assertEqual(card["series"]["prev"], filled(eng["series"]["prev"]["clicks"]) if eng["series"]["prev"] else None)
                self.assertEqual(out["buckets"], eng["buckets"])

    def test_search_type_matches_engine(self):
        GscTypeSiteDay.objects.bulk_create([GscTypeSiteDay(site=self.a, date=THROUGH - timedelta(days=k), search_type="discover",
                                                           clicks=k, impressions=10 + k, position=None) for k in range(40)])
        out = self.cards("type=discover&range=28d")
        ctx = gcontext.build_context(self.a, ov.parse_overview(q("type=discover&range=28d"), self.user).view)
        eng = gsec.chart(ctx)
        self.assertEqual(self.card(out, A)["totals"], eng["totals"])
        self.assertIsNone(self.card(out, A)["totals"]["cur"]["position"])
        self.assertFalse(self.card(out, B)["has_data"])

    def test_filtered_numbers_match_engine(self):
        from tracker.models import GscQueryDay

        GscQueryDay.objects.bulk_create([GscQueryDay(site=self.a, date=THROUGH - timedelta(days=k), query=f"calc {k % 3}",
                                                     clicks=k, impressions=20 + k, position=5.0) for k in range(60)])
        query = "range=28d&f=query%3Acontains%3Acalc"
        out = self.cards(query)
        ctx = gcontext.build_context(self.a, ov.parse_overview(q(query), self.user).view, self.user)
        eng = gsec.chart(ctx)
        self.assertEqual(self.card(out, A)["totals"], eng["totals"])
        self.assertEqual(self.card(out, A)["series"]["cur"], filled(eng["series"]["cur"]["clicks"]))

    def test_no_data_and_not_connected(self):
        out = self.cards("range=7d")
        c = self.card(out, C)
        self.assertFalse(c["has_data"])
        self.assertEqual(c["series"]["cur"], [0] * 7)
        self.assertEqual(c["totals"]["cur"], {"clicks": 0, "impressions": 0, "ctr": None, "position": None})
        d = self.card(out, D)
        self.assertFalse(d["connected"])
        self.assertIsNone(d["totals"])
        self.assertEqual(d["unavailable"]["code"], "not_connected")
        self.assertEqual(d["unavailable"]["message"], "Google is not connected for this site.")

    def test_lagging_site_ends_on_its_own_last_day(self):
        GscSiteDay.objects.filter(site=self.b, date__gt=THROUGH - timedelta(days=15)).delete()
        out = self.cards("range=28d")
        self.assertEqual(out["through"], THROUGH.isoformat())
        a, b = self.card(out, A), self.card(out, B)
        self.assertEqual((b["range"]["start"], b["range"]["end"]), ("2026-10-02", "2026-10-29"))
        self.assertEqual((b["compare"]["start"], b["compare"]["end"]), ("2026-09-04", "2026-10-01"))
        eng = gsec.chart(gcontext.build_context(self.b, ov.parse_overview(q("range=28d"), self.user).view, self.user))
        self.assertEqual(b["totals"], eng["totals"])
        self.assertEqual((b["buckets"], len(b["series"]["cur"])), (eng["buckets"], 28))
        self.assertEqual((b["through"], b["comparable"]), ("2026-10-29", True))
        self.assertIn("Data ends on 29 Oct 2026.", b["warnings"])
        self.assertEqual((a["range"], a["buckets"], a["warnings"]), (out["range"], None, []))

    def test_calendar_ranges_compare_equal_days(self):
        GscSiteDay.objects.filter(site=self.b, date__gt=date(2026, 11, 5)).delete()
        for query in ("range=tm", "range=custom&start=2026-11-01&end=2026-11-13", "range=tm&f=query%3Acontains%3Acalc"):
            b = self.card(self.cards(query), B)
            self.assertEqual((b["range"]["start"], b["range"]["end"], b["range"]["days"]), ("2026-11-01", "2026-11-05", 5))
            self.assertEqual((b["compare"]["start"], b["compare"]["end"], b["compare"]["days"]),
                             ("2026-10-19", "2026-10-23", 5))
        b = self.card(self.cards("range=tm"), B)
        days = {d: c for d, c in GscSiteDay.objects.filter(site=self.b).values_list("date", "clicks")}
        want = sum(days[date(2026, 10, 19) + timedelta(days=k)] for k in range(5))
        self.assertEqual(b["totals"]["prev"]["clicks"], want)
        self.assertEqual(b["series"]["prev"][4:7], [days[date(2026, 10, 23)], None, None])

    def test_month_the_site_never_reached(self):
        GscSiteDay.objects.filter(site=self.b, date__gt=date(2026, 10, 20)).delete()
        b = self.card(self.cards("range=tm&sort=growth"), B)
        self.assertEqual((b["has_data"], b["range"], b["totals"]["change"]["clicks"]["pct"]), (False, None, None))

    def test_unfinished_day_is_left_out(self):
        day = THROUGH + timedelta(days=1)
        GscSiteDay.objects.create(site=self.b, date=day, clicks=1, impressions=9, position=5)
        run = SyncRun.objects.create(site=self.b, source="gsc", ok=True)
        # 18:02 on the 14th in California
        SyncRun.objects.filter(pk=run.pk).update(started=datetime(2026, 11, 15, 2, 2, tzinfo=UTC))
        out = self.cards("range=7d")
        b = self.card(out, B)
        self.assertEqual((out["through"], b["through"], b["unfinished"]), ("2026-11-13", "2026-11-13", "2026-11-14"))
        self.assertIsNone(self.card(out, A)["unfinished"])
        meta = self.client.get(reverse("rt:api:meta", args=[B])).json()
        self.assertEqual((meta["through"], meta["unfinished"]), ("2026-11-13", "2026-11-14"))
        SyncRun.objects.filter(pk=run.pk).update(started=datetime(2026, 11, 15, 21, 0, tzinfo=UTC))
        cache.clear()
        b = self.card(self.cards("range=7d"), B)
        self.assertEqual((b["through"], b["unfinished"]), ("2026-11-14", None))

    def test_not_comparable_when_data_starts_later(self):
        GscSiteDay.objects.filter(site=self.b, date__lt=THROUGH - timedelta(days=39)).delete()
        out = self.cards("range=28d")
        self.assertEqual((self.card(out, A)["comparable"], self.card(out, B)["comparable"]), (True, False))
        self.assertIsNone(self.card(self.cards("range=28d&cmp=off"), A)["comparable"])
        r = self.client.get(reverse("rt:api:chart", args=[B]) + "?range=28d").json()
        self.assertIs(r["comparable"], False)

    def test_gaps_fill_with_zero(self):
        GscSiteDay.objects.filter(site=self.b, date=THROUGH - timedelta(days=3)).delete()
        b = self.card(self.cards("range=7d"), B)
        self.assertEqual(b["series"]["cur"][3], 0)

    def test_url_and_query(self):
        out = self.cards("range=7d&m=impressions&sort=total")
        self.assertEqual(out["query"], "range=7d&m=impressions&sort=total")
        self.assertEqual(self.card(out, A)["url"], f"/s/{A}/?range=7d&m=impressions")
        self.assertEqual(out["metric"], "impressions")

    def test_brand_filter_per_site(self):
        out = self.cards("range=7d&f=brand%3Aonly")
        self.assertIsNone(self.card(out, A)["unavailable"])
        self.assertEqual(self.card(out, B)["unavailable"]["code"], "no_brand")
        self.assertEqual(self.card(out, C)["unavailable"]["code"], "no_brand")

    def test_live_needed_is_unavailable(self):
        with mock.patch.object(gsc, "fetch") as fetch:
            out = self.cards("range=7d&f=query%3Acontains%3Acalc&f=country%3Ainclude%3Agbr")
        fetch.assert_not_called()
        a = self.card(out, A)
        self.assertEqual(a["unavailable"]["code"], "live_error")
        self.assertEqual(a["unavailable"]["message"], "Open the site to see live data for these filters.")

    def test_query_count_flat_and_cache(self):
        for n in range(20):
            Site.objects.create(name=f"S{n}", domain=f"s{n}.example", gsc_property=f"sc-domain:s{n}.example")
        with CaptureQueriesContext(connection) as cold:
            self.cards("range=28d")
        self.assertLessEqual(len(cold), 12)
        with CaptureQueriesContext(connection) as warm:
            self.cards("range=28d")
        self.assertLess(len(warm), len(cold))
        t = time.time()
        self.cards("range=3m")
        self.assertLess(time.time() - t, 3)


class SourceFastPathTests(Base):
    def test_bing_matches_engine(self):
        for site, mult in ((self.a, 3), (self.b, 1)):
            site.bing_site_url = f"https://{site.domain}/"
            site.save()
            BingSiteDay.objects.bulk_create([BingSiteDay(site=site, date=THROUGH - timedelta(days=k), clicks=k * mult % 11,
                                                         impressions=100 + k) for k in range(120)])
            BingPageWeek.objects.bulk_create([BingPageWeek(site=site, week=THROUGH - timedelta(days=7 * k), page=f"https://{site.domain}/p",
                                                           clicks=3, impressions=50 + k, position=4 + k % 3) for k in range(17)])
        for query in ("source=bing&range=28d", "source=bing&range=3m&cmp=yoy", "source=bing&range=lm"):
            out = self.cards(query)
            st = ov.parse_overview(q(query), self.user)
            for site in (self.a, self.b):
                eng = bsec.chart(bctx.build_context(site, st.view))
                self.assertEqual(self.card(out, site.domain)["totals"], eng["totals"], query)
                self.assertEqual(self.card(out, site.domain)["series"]["cur"], filled(eng["series"]["cur"]["clicks"]), query)

    def test_ga4_matches_engine(self):
        for site in (self.a, self.b):
            site.ga4_property = "properties/1"
            site.save()
            Ga4SiteDay.objects.bulk_create([Ga4SiteDay(site=site, date=THROUGH - timedelta(days=k), sessions=40 + k, engaged=20 + k % 7,
                                                       key_events=k % 3, revenue=1.5 * (k % 2), users=30 + k, views=60)
                                            for k in range(90)])
        for query in ("source=ga4&range=28d", "source=ga4&range=7d&m=users", "source=ga4&range=3m&cmp=off"):
            out = self.cards(query)
            st = ov.parse_overview(q(query), self.user)
            for site in (self.a, self.b):
                with mock.patch("tracker.sources.google.post") as post:
                    from tracker.sources import offline

                    with offline.no_live():
                        eng = gasec.chart(gactx.build_context(site, st.view))
                    post.assert_not_called()
                card = self.card(out, site.domain)
                self.assertEqual(card["totals"], eng["totals"], query)
                m = st.view.metrics[0]
                want = eng["series"]["cur"][m]
                self.assertEqual(card["series"]["cur"], filled(want) if m in ov.ADDITIVE else want, query)
        self.assertEqual(out["through"], (THROUGH - timedelta(days=1)).isoformat())


class LaggingSiteTests(Base):
    def tab(self, source, site, out, extra=""):
        from tracker.api import engine
        from tracker.sources import offline

        card = self.card(out, site.domain)
        r, c = card["range"], card["compare"]
        qs = f"range=custom&start={r['start']}&end={r['end']}"
        qs += f"&cmp=custom&cstart={c['start']}&cend={c['end']}" if c else "&cmp=off"
        eng = engine.load(source)
        with mock.patch("tracker.sources.google.post") as post, offline.no_live():
            res = eng.sections.chart(eng.context.build_context(site, eng.state.parse_state(q(qs + extra)), self.user))
        post.assert_not_called()
        return res

    def check(self, source, site, query, extra, metric):
        out = self.cards(query)
        card = self.card(out, site.domain)
        eng = self.tab(source, site, out, extra)
        for k in ("cur", "prev"):
            self.assertEqual(card["totals"][k], eng["totals"][k], query)
        self.assertEqual(sum(v or 0 for v in card["series"]["cur"]), sum(v or 0 for v in eng["series"]["cur"][metric]))
        return out, card

    def test_ga4_stops_at_each_sites_own_day(self):
        Ga4DeviceDay = __import__("tracker.models", fromlist=["Ga4DeviceDay"]).Ga4DeviceDay
        for site, last in ((self.a, THROUGH), (self.b, THROUGH - timedelta(days=1))):
            site.ga4_property = "properties/1"
            site.save()
            days = [last - timedelta(days=k) for k in range(60)]
            Ga4SiteDay.objects.bulk_create([Ga4SiteDay(site=site, date=d, sessions=40 + k, engaged=20, key_events=1,
                                                       revenue=0, users=30, views=60) for k, d in enumerate(days)])
            Ga4DeviceDay.objects.bulk_create([Ga4DeviceDay(site=site, date=d, device="mobile", sessions=10 + k, engaged=5,
                                                           key_events=0, revenue=0, users=8)
                                              for k, d in enumerate(days)])
        for query, extra in (("source=ga4&range=7d", ""), ("source=ga4&range=28d", ""),
                             ("source=ga4&range=7d&f=device%3Ainclude%3Amobile", "&f=device%3Ainclude%3Amobile")):
            out, card = self.check("ga4", self.b, query, extra, "sessions")
            self.assertEqual(out["through"], (THROUGH - timedelta(days=1)).isoformat())
            self.assertEqual(card["through"], (THROUGH - timedelta(days=2)).isoformat())
            self.assertIsNotNone(card["series"]["cur"][-1])
            self.assertIn("Data ends on 11 Nov 2026.", card["warnings"])
            self.check("ga4", self.a, query, extra, "sessions")

    def test_bing_uses_common_dates(self):
        for site, last in ((self.a, THROUGH), (self.b, THROUGH - timedelta(days=7))):
            site.bing_site_url = f"https://{site.domain}/"
            site.save()
            BingSiteDay.objects.bulk_create([BingSiteDay(site=site, date=THROUGH - timedelta(days=k), clicks=k % 11 + 1,
                                                         impressions=100 + k) for k in range(120)])
            BingPageWeek.objects.bulk_create([BingPageWeek(site=site, week=last - timedelta(days=7 * k),
                                                           page=f"https://{site.domain}/p", clicks=3 + k,
                                                           impressions=50 + k, position=4 + k % 3) for k in range(16)])
        for query, extra in (("source=bing&range=28d", ""), ("source=bing&range=3m&cmp=yoy", ""),
                             ("source=bing&range=28d&f=page%3Acontains%3A%2Fp", "&f=page%3Acontains%3A%2Fp")):
            out, card = self.check("bing", self.b, query, extra, "clicks")
            self.assertEqual(out["through"], THROUGH.isoformat())
            self.assertIsNotNone(card["series"]["cur"][-1])
            self.assertIn("Data ends on 6 Nov 2026.", card["warnings"])
        p = Portfolio.objects.create(owner=self.user, name="Bing")
        p.sites.add(self.a, self.b)
        d = self.client.get(reverse("rt:api:portfolio_view", args=[p.pk]) + "?source=bing&range=28d").json()
        self.assertEqual(d["totals"]["cur"]["clicks"], sum(s["totals"]["cur"]["clicks"] for s in d["sites"]))
        self.assertEqual(d["totals"]["cur"]["clicks"], sum(v or 0 for v in d["series"]["cur"]["clicks"]))
        self.assertEqual(d["totals"]["prev"]["clicks"], sum(v or 0 for v in d["series"]["prev"]["clicks"]))

    def test_portfolio_compares_equal_days(self):
        GscSiteDay.objects.filter(site=self.b, date__gt=THROUGH - timedelta(days=15)).delete()
        GscSiteDay.objects.filter(site=self.b).update(clicks=10)
        GscSiteDay.objects.filter(site=self.a).update(clicks=100)
        p = Portfolio.objects.create(owner=self.user, name="Both")
        p.sites.add(self.a, self.b)
        d = self.client.get(reverse("rt:api:portfolio_view", args=[p.pk]) + "?range=28d").json()
        self.assertEqual((d["totals"]["cur"]["clicks"], d["totals"]["prev"]["clicks"]), (2930, 2930))
        self.assertEqual((d["totals"]["change"]["clicks"]["pct"], d["comparable"]), (0.0, True))
        rows = self.client.get(reverse("rt:api:portfolio_view", args=[p.pk]) + "?range=7d").json()
        self.assertEqual((rows["totals"]["cur"]["clicks"], rows["totals"]["prev"]["clicks"]), (700, 700))

    def test_fast_path_warns_on_sites_own_first_day(self):
        GscSiteDay.objects.filter(site=self.b, date__lt=THROUGH - timedelta(days=39)).delete()
        out = self.cards("range=28d")
        self.assertEqual(self.card(out, B)["warnings"],
                         ["The comparison period starts before the first day of data (5 Oct 2026)."])
        self.assertEqual(self.card(out, A)["warnings"], [])
        out = self.cards("range=3m")
        self.assertEqual(self.card(out, B)["warnings"], ["Data starts on 5 Oct 2026. Earlier days have no data."])
        st = ov.parse_overview(q("range=3m"), self.user)
        eng = gsec.chart(gcontext.build_context(self.b, st.view, self.user))
        self.assertIn("Data starts on 5 Oct 2026. Earlier days have no data.", eng["warnings"])


class PrefTests(Base):
    def test_favourites_and_hidden_are_per_user(self):
        url = reverse("rt:api:prefs", args=[A])
        r = self.client.put(url, json.dumps({"favourite": True}), content_type="application/json")
        self.assertEqual(r.json(), {"ok": True, "domain": A, "favourite": True, "hidden": False})
        self.client.put(reverse("rt:api:prefs", args=[B]), json.dumps({"hidden": True}), content_type="application/json")
        mine = self.cards("range=7d")
        self.assertEqual(mine["cards"][0]["domain"], A)
        self.assertEqual(self.card(mine, A)["group"], "favourites")
        self.assertNotIn(B, [c["domain"] for c in mine["cards"]])
        self.assertEqual(mine["counts"], {"sites": 4, "favourites": 1, "others": 2, "hidden": 1})
        self.other.is_staff = True
        theirs = self.cards("range=7d", user=self.other)
        self.assertEqual({c["group"] for c in theirs["cards"]}, {"others"})
        self.assertEqual(len(theirs["cards"]), 4)

    def test_hidden_group_and_hidden_favourite(self):
        UserSitePref.objects.create(user=self.user, site=self.a, favourite=True, hidden=True)
        out = self.cards("range=7d&hidden=1")
        self.assertEqual([c["group"] for c in out["cards"]][-1], "hidden")
        self.assertEqual(self.card(out, A)["group"], "hidden")
        self.assertEqual(out["counts"]["favourites"], 0)

    def test_groups_sorted_on_their_own(self):
        UserSitePref.objects.create(user=self.user, site=self.b, favourite=True)
        out = self.cards("range=7d&sort=total")
        self.assertEqual([c["domain"] for c in out["cards"]][:2], [B, A])

    def test_pref_validation(self):
        url = reverse("rt:api:prefs", args=[A])
        self.assertEqual(self.client.put(url, json.dumps({"favourite": "yes"}), content_type="application/json").status_code, 400)
        self.assertEqual(self.client.put(url, "{}", content_type="application/json").status_code, 400)
        self.assertEqual(self.client.get(reverse("rt:api:prefs", args=["nope.example"])).status_code, 404)
        self.assertEqual(self.client.get(url).json()["favourite"], False)


class ApiTests(Base):
    def test_cards_and_meta(self):
        r = self.client.get(reverse("rt:api:overview_cards") + "?range=7d")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual((d["source"], d["metric"], d["sort"], d["query"]), ("google", "clicks", "az", "range=7d"))
        self.assertEqual(d["range"], {"start": "2026-11-07", "end": "2026-11-13", "days": 7, "granularity": "day"})
        m = self.client.get(reverse("rt:api:overview_meta") + "?range=7d").json()
        self.assertEqual(m["through"], "2026-11-13")
        self.assertEqual([s["id"] for s in m["sources"]], ["google", "bing", "ga4"])
        self.assertEqual(m["sources"][0]["sites"], 3)
        self.assertEqual(m["colors"], list(PORTFOLIO_COLORS))
        self.assertEqual([s["id"] for s in m["sorts"]], list(ov.SORTS))
        self.assertTrue(m["brand_configured"])
        self.assertNotIn("clusters", m)

    def test_bad_regex(self):
        m = self.client.get(reverse("rt:api:overview_meta") + "?f=query%3Aregex%3A(abc")
        self.assertEqual(m.status_code, 200)
        self.assertTrue(m.json()["chips"][0]["error"].startswith("Query matches regex:"))
        r = self.client.get(reverse("rt:api:overview_cards") + "?f=query%3Aregex%3A(abc")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"]["code"], "bad_state")
        self.assertEqual(r.json()["error"]["filter"], "query:regex:(abc")


class PortfolioTests(Base):
    def post(self, url, body, method="post"):
        return getattr(self.client, method)(url, json.dumps(body), content_type="application/json")

    def test_crud_and_validation(self):
        url = reverse("rt:api:portfolios")
        self.assertEqual(self.post(url, {"name": "", "sites": [A]}).json()["error"]["message"], "Name is required.")
        self.assertEqual(self.post(url, {"name": "x" * 61, "sites": [A]}).json()["error"]["message"],
                         "Name must be 60 characters or fewer.")
        self.assertEqual(self.post(url, {"name": "Calc", "sites": []}).json()["error"]["message"], "Pick at least one site.")
        self.assertEqual(self.post(url, {"name": "Calc", "sites": [A], "color": "blue"}).json()["error"]["message"],
                         "Pick a colour like #3b6fe8.")
        self.assertEqual(self.post(url, {"name": "Calc", "sites": ["no.example"]}).json()["error"]["message"],
                         "Unknown site: no.example.")
        r = self.post(url, {"name": "Calculators", "color": "#0F9D76", "sites": [B, A]})
        self.assertEqual(r.status_code, 201)
        item = r.json()["item"]
        self.assertEqual(item, {"id": item["id"], "name": "Calculators", "color": "#0f9d76", "shared": False, "mine": True,
                                "owner": "owner", "sites": [A, B], "can_edit": True, "shared_with": []})
        self.assertEqual(self.post(url, {"name": "Calculators", "sites": [A]}).json()["error"]["code"], "duplicate")
        one = reverse("rt:api:portfolio", args=[item["id"]])
        r = self.post(one, {"name": "Calcs", "sites": [C]}, "patch")
        self.assertEqual((r.json()["item"]["name"], r.json()["item"]["sites"]), ("Calcs", [C]))
        site = reverse("rt:api:portfolio_site", args=[item["id"], A])
        self.assertEqual(self.client.put(site).json()["item"]["sites"], [A, C])
        self.assertEqual(self.client.delete(site).json()["item"]["sites"], [C])
        self.assertEqual(self.client.delete(one).json(), {"ok": True})
        self.assertFalse(Portfolio.objects.exists())

    def test_visibility_and_owner_rules(self):
        p = Portfolio.objects.create(owner=self.other, name="Theirs")
        p.sites.add(self.a)
        one = reverse("rt:api:portfolio", args=[p.pk])
        self.assertEqual(self.client.get(one).status_code, 404)
        p.shared = True
        p.save()
        self.assertEqual(self.client.get(one).json()["item"]["mine"], False)
        self.other.is_staff = True
        self.other.save()
        member = User.objects.create_user("member", password="pw-test-123")
        p.shared_with.add(member)
        self.client.force_login(member)
        r = self.post(one, {"name": "Mine now"}, "patch")
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (403, "forbidden"))
        self.assertEqual(self.client.delete(one).status_code, 403)
        self.assertEqual(self.client.put(reverse("rt:api:portfolio_site", args=[p.pk, A])).status_code, 403)
        self.assertEqual(len(self.client.get(reverse("rt:api:portfolios")).json()["items"]), 1)
        self.client.force_login(self.user)
        self.assertEqual(self.post(one, {"name": "Admin edit"}, "patch").status_code, 200)

    def test_totals_combine_sites(self):
        p = Portfolio.objects.create(owner=self.user, name="Both")
        p.sites.add(self.a, self.b, self.d)
        d = self.client.get(reverse("rt:api:portfolio_view", args=[p.pk]) + "?range=7d&m=clicks,impressions,ctr,position").json()
        self.assertEqual([s["domain"] for s in d["sites"]], [A, B, D])
        self.assertEqual([s["color"] for s in d["sites"]], list(PORTFOLIO_COLORS[:3]))
        self.assertIn("1 site has no Google data and is left out.", d["warnings"])
        sa, sb = d["sites"][0]["totals"]["cur"], d["sites"][1]["totals"]["cur"]
        cur = d["totals"]["cur"]
        self.assertEqual(cur["clicks"], sa["clicks"] + sb["clicks"])
        self.assertEqual(cur["impressions"], sa["impressions"] + sb["impressions"])
        self.assertEqual(cur["ctr"], round(cur["clicks"] / cur["impressions"], 4))
        pos = (sa["position"] * sa["impressions"] + sb["position"] * sb["impressions"]) / (sa["impressions"] + sb["impressions"])
        self.assertEqual(cur["position"], round(pos, 1))
        for k in range(7):
            self.assertEqual(d["series"]["cur"]["clicks"][k],
                             d["sites"][0]["series"]["cur"]["clicks"][k] + d["sites"][1]["series"]["cur"]["clicks"][k])
        self.assertEqual(d["totals"]["change"]["clicks"], gsec.change(cur["clicks"], d["totals"]["prev"]["clicks"]))
        self.assertEqual(d["view"], "all")

    def test_per_site_view_and_empty(self):
        p = Portfolio.objects.create(owner=self.user, name="One")
        p.sites.add(self.a)
        d = self.client.get(reverse("rt:api:portfolio_view", args=[p.pk]) + "?range=7d&view=position").json()
        self.assertEqual(d["view"], "position")
        self.assertEqual(set(d["sites"][0]["series"]["cur"]), {"clicks", "position"})
        self.assertEqual(set(d["series"]["cur"]), {"clicks", "position"})
        p.sites.clear()
        d = self.client.get(reverse("rt:api:portfolio_view", args=[p.pk])).json()
        self.assertEqual((d["sites"], d["totals"], d["unavailable"]["code"]), ([], None, "empty"))
        self.assertEqual(d["unavailable"]["message"], "Add sites to this portfolio.")

    def test_ga4_users_and_currency(self):
        for site in (self.a, self.b):
            site.ga4_property = "properties/1"
            site.save()
            Ga4SiteDay.objects.bulk_create([Ga4SiteDay(site=site, date=THROUGH - timedelta(days=k), sessions=10, engaged=5,
                                                       key_events=1, revenue=2.5, users=8, views=20) for k in range(30)])
        p = Portfolio.objects.create(owner=self.user, name="GA")
        p.sites.add(self.a, self.b)
        d = self.client.get(reverse("rt:api:portfolio_view", args=[p.pk]) + "?source=ga4&range=7d&m=sessions,users").json()
        self.assertIn(ov.CURRENCY, d["warnings"])
        self.assertEqual(d["series"]["cur"]["users"][0], 16)
        self.assertEqual(d["totals"]["cur"]["sessions"], 140)
        self.assertEqual(d["totals"]["cur"]["revenue"], 35)
        self.assertEqual(d["totals"]["cur"]["eng_rate"], 0.5)
        self.assertIsNone(d["totals"]["cur"]["users"])

    def test_meta_scoped_to_portfolio(self):
        GscSiteDay.objects.filter(site=self.a, date__gt=THROUGH - timedelta(days=5)).delete()
        p = Portfolio.objects.create(owner=self.user, name="A only")
        p.sites.add(self.a)
        m = self.client.get(reverse("rt:api:overview_meta") + f"?portfolio={p.pk}&m=clicks,ctr").json()
        self.assertEqual(m["through"], (THROUGH - timedelta(days=5)).isoformat())
        self.assertEqual(m["state"]["m"], ["clicks", "ctr"])
        self.assertEqual(m["portfolios"][0]["name"], "A only")


class MigrationTests(Base):
    def post(self, url, body, method="post"):
        return getattr(self.client, method)(url, json.dumps(body), content_type="application/json")

    def test_crud(self):
        url = reverse("rt:api:migrations")
        self.assertEqual(self.post(url, {"name": "Move", "from": A, "to": A}).json()["error"]["message"],
                         "Pick two different sites.")
        self.assertEqual(self.post(url, {"name": "Move", "from": A}).json()["error"]["message"], "Pick two different sites.")
        r = self.post(url, {"name": "Move", "from": B, "to": A})
        self.assertEqual(r.status_code, 201)
        item = r.json()["item"]
        self.assertEqual((item["from"], item["to"], item["mine"]), (B, A, True))
        one = reverse("rt:api:migration", args=[item["id"]])
        self.assertEqual(self.post(one, {"to": B}, "patch").json()["error"]["message"], "Pick two different sites.")
        self.assertEqual(self.post(one, {"shared": True}, "patch").json()["item"]["shared"], True)
        self.other.is_staff = True
        self.other.save()
        self.client.force_login(self.other)
        self.assertEqual(self.post(one, {"name": "X"}, "patch").status_code, 403)
        self.assertEqual(self.client.get(one).status_code, 200)

    def test_view_both_sites_with_roles(self):
        m = SiteMigration.objects.create(owner=self.user, name="Move", from_site=self.b, to_site=self.a)
        d = self.client.get(reverse("rt:api:migration_view", args=[m.pk]) + "?range=3m&f=page%3Acontains%3A%2Fx&view=clicks").json()
        self.assertEqual((d["kind"], d["from"], d["to"]), ("migration", B, A))
        self.assertEqual([(s["domain"], s["role"]) for s in d["sites"]], [(B, "from"), (A, "to")])
        self.assertEqual(d["range"]["granularity"], "week")
        d = self.client.get(reverse("rt:api:migration_view", args=[m.pk]) + "?range=28d").json()
        self.assertEqual(d["totals"]["cur"]["clicks"], sum(s["totals"]["cur"]["clicks"] for s in d["sites"]))

    def test_migration_may_go_live(self):
        m = SiteMigration.objects.create(owner=self.user, name="Move", from_site=self.b, to_site=self.a)
        rows = [{"keys": [d.isoformat(), "gbr"], "clicks": 1, "impressions": 2, "ctr": 0.5, "position": 3.0}
                for d in (THROUGH - timedelta(days=k) for k in range(14))]
        with mock.patch.object(gsc_live, "live_query", return_value=rows) as live:
            d = self.client.get(reverse("rt:api:migration_view", args=[m.pk])
                                + "?range=7d&f=query%3Acontains%3Ax&f=country%3Ainclude%3Agbr").json()
        self.assertTrue(live.called)
        self.assertTrue(all(s["live"] for s in d["sites"]))

    def test_interval_rules(self):
        m = SiteMigration.objects.create(owner=self.user, name="Move", from_site=self.b, to_site=self.a)
        meta = self.client.get(reverse("rt:api:overview_meta") + f"?migration={m.pk}&range=14d").json()
        self.assertEqual(meta["granularities"], ["day"])
        meta = self.client.get(reverse("rt:api:overview_meta") + f"?migration={m.pk}&range=3m").json()
        self.assertEqual(meta["granularities"], ["day", "week", "month"])


class GroupSectionTests(Base):
    def setUp(self):
        super().setUp()
        from tracker.models import GscCountryDay, GscQueryDay

        rows = []
        for k in range(40):
            d = THROUGH - timedelta(days=k)
            rows += [GscQueryDay(site=self.a, date=d, query="trail pass", clicks=5, impressions=50, position=2.0),
                     GscQueryDay(site=self.b, date=d, query="trail pass", clicks=1, impressions=30, position=6.0),
                     GscQueryDay(site=self.b, date=d, query="tents", clicks=2, impressions=20, position=4.0)]
        GscQueryDay.objects.bulk_create(rows)
        GscCountryDay.objects.bulk_create([GscCountryDay(site=s, date=THROUGH - timedelta(days=k), country="gbr", clicks=3,
                                                         impressions=9, position=5.0)
                                           for s in (self.a, self.b) for k in range(40)])
        self.p = Portfolio.objects.create(owner=self.user, name="Both")
        self.p.sites.add(self.a, self.b, self.d)

    def get(self, extra):
        return self.client.get(reverse("rt:api:portfolio_view", args=[self.p.pk]) + "?range=7d&" + extra).json()

    def test_queries_add_up_across_sites(self):
        d = self.get("section=queries")
        self.assertEqual(d["total_rows"], 2)
        top = d["rows"][0]
        self.assertEqual((top["key"], top["filter"]), ("trail pass", "query:equals:trail pass"))
        self.assertEqual(top["cur"], {"clicks": 42, "impressions": 560, "ctr": 0.075, "position": 3.5})
        self.assertEqual(top["change"]["pct"], 0.0)

    def test_countries_and_counting(self):
        d = self.get("section=countries")
        self.assertEqual(d["rows"][0]["cur"]["clicks"], 42)
        self.assertEqual(d["rows"][0]["label"], "United Kingdom")
        c = self.get("section=counting")
        self.assertEqual(c["series"]["cur"]["total"], [3] * 7)
        self.assertEqual(c["avg"]["cur"]["total"], 3.0)

    def test_unknown_section_and_ga4(self):
        self.assertEqual(self.client.get(reverse("rt:api:portfolio_view", args=[self.p.pk]) + "?section=nope").status_code, 404)
        r = self.client.get(reverse("rt:api:portfolio_view", args=[self.p.pk]) + "?source=ga4&section=queries")
        self.assertEqual(r.status_code, 404)

    def test_pages_keep_sites_apart(self):
        from tracker.models import GscPageDay

        GscPageDay.objects.bulk_create([GscPageDay(site=s, date=THROUGH - timedelta(days=k), page=f"https://{s.domain}/",
                                                   clicks=2, impressions=10, position=3.0)
                                        for s in (self.a, self.b) for k in range(20)])
        d = self.get("section=pages&sm=impressions")
        self.assertEqual({r["site"] for r in d["rows"]}, {A, B})
        self.assertEqual(d["rows"][0]["label"], f"{A}/")

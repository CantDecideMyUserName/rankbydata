import csv
import io
from datetime import date
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.http import QueryDict
from django.test import TestCase
from django.urls import reverse

from tracker.analytics.context import build_context
from tracker.analytics.opps import cannibal as CN
from tracker.analytics.opps import rules
from tracker.analytics.opps import striking as ST
from tracker.analytics.state import parse_state
from tracker.models import ContentGroup, GscQueryDay, GscQueryPageDay, GscSiteDay, Keyword, Site, TopicCluster

DOMAIN = "ex.com"
D1 = date(2026, 11, 10)
D2 = date(2026, 11, 13)
RANGE = "range=custom&start=2026-11-10&end=2026-11-13&cmp=off"


def u(path):
    return f"https://{DOMAIN}{path}"


def no_network(*args, **kwargs):
    raise AssertionError("tests must not call Google")


class Base(TestCase):
    def setUp(self):
        cache.clear()
        # one word names are fine here
        clean = mock.patch.object(rules, "clean", side_effect=lambda ctx, qs, *a, **k: ({}, rules.reasons(())))
        clean.start()
        self.addCleanup(clean.stop)
        patcher = mock.patch("tracker.sources.gsc_live.live_query", side_effect=no_network)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.site = Site.objects.create(name="Ex", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}")
        self.user = User.objects.create_user("tester", password="pw-test-123", is_staff=True)
        self.client.force_login(self.user)
        for d in (D1, D2):
            GscSiteDay.objects.create(site=self.site, date=d, clicks=1, impressions=10, position=5)
            # keeps query+page coverage whole
            GscQueryPageDay.objects.create(site=self.site, date=d, query="zz edge", page=u("/edge"), clicks=0,
                                           impressions=1, position=80)

    def q(self, query, clicks, impressions, position, d=D2):
        GscQueryDay.objects.create(site=self.site, date=d, query=query, clicks=clicks, impressions=impressions,
                                   position=position)

    def qp(self, query, path, clicks, impressions, position=5.0, d=D2):
        GscQueryPageDay.objects.create(site=self.site, date=d, query=query, page=u(path), clicks=clicks,
                                       impressions=impressions, position=position)

    def ctx(self, qs=RANGE):
        return build_context(self.site, parse_state(QueryDict(qs)), user=self.user)


class StrikingRangeTests(Base):
    def test_position_edges(self):
        for name, pos in (("at three", 3.0), ("at ten", 10.0), ("rounds up in", 2.96), ("rounds down out", 2.94),
                          ("rounds to ten", 10.04), ("past ten", 10.06), ("middle", 6.5), ("top", 1.2)):
            self.q(name, 1, 100, pos)
        out = ST.striking(self.ctx())
        self.assertIsNone(out["unavailable"])
        self.assertEqual(out["source"], "query_day")
        self.assertEqual({r["key"] for r in out["rows"]}, {"at three", "at ten", "rounds up in", "rounds to ten",
                                                           "middle"})
        self.assertEqual(out["params"], {"pmin": 3, "pmax": 10})
        self.assertEqual(out["totals"], {"queries": 5, "clicks": 5, "impressions": 500})

    def test_impression_weighted_position(self):
        self.q("even", 0, 100, 2.0, D1)
        self.q("even", 0, 100, 12.0, D2)
        self.q("mostly top", 0, 900, 1.0, D1)
        self.q("mostly top", 0, 100, 12.0, D2)
        rows = ST.striking(self.ctx())["rows"]
        self.assertEqual([(r["key"], r["cur"]["position"]) for r in rows], [("even", 7.0)])

    def test_custom_and_swapped_range(self):
        self.q("eleven", 0, 50, 11.0)
        self.q("five", 0, 50, 5.0)
        out = ST.striking(self.ctx(), pmin=20, pmax=10.5)
        self.assertEqual(out["params"], {"pmin": 10.5, "pmax": 20})
        self.assertEqual([r["key"] for r in out["rows"]], ["eleven"])
        self.assertEqual(ST.bounds(10, 3), (3.0, 10.0))

    def test_sort_search_and_paging(self):
        self.q("alpha", 5, 100, 4.0)
        self.q("beta", 1, 300, 9.0)
        self.q("gamma", 9, 200, 3.5)
        ctx = self.ctx()
        self.assertEqual([r["key"] for r in ST.striking(ctx)["rows"]], ["beta", "gamma", "alpha"])
        out = ST.striking(ctx, sort="position")
        self.assertEqual((out["sort"], out["dir"]), ("position", "asc"))
        self.assertEqual([r["key"] for r in out["rows"]], ["gamma", "alpha", "beta"])
        self.assertEqual([r["key"] for r in ST.striking(ctx, sort="clicks", desc=False)["rows"]],
                         ["beta", "alpha", "gamma"])
        self.assertEqual([r["key"] for r in ST.striking(ctx, sort="label", desc=True)["rows"]],
                         ["gamma", "beta", "alpha"])
        self.assertEqual([r["key"] for r in ST.striking(ctx, search="MM")["rows"]], ["gamma"])
        out = ST.striking(ctx, page=2, per=2)
        self.assertEqual([r["key"] for r in out["rows"]], ["alpha"])
        self.assertEqual(out["pagination"], {"page": 2, "per": 2, "pages": 2, "total": 3})

    def test_change_on_clicks(self):
        self.q("up", 2, 100, 5.0, D1)
        self.q("up", 6, 100, 5.0, D2)
        self.q("new", 3, 100, 5.0, D2)
        ctx = self.ctx("range=custom&start=2026-11-12&end=2026-11-13&cmp=prev")
        self.assertEqual((ctx.compare.start, ctx.compare.end), (date(2026, 11, 10), date(2026, 11, 11)))
        rows = {r["key"]: r for r in ST.striking(ctx)["rows"]}
        self.assertEqual(rows["up"]["change"], {"abs": 4, "pct": 200.0, "better": True, "new": False})
        self.assertEqual(rows["up"]["prev"]["clicks"], 2)
        self.assertTrue(rows["new"]["change"]["new"])
        self.assertEqual(ST.striking(ctx, sort="change")["rows"][0]["key"], "up")
        self.assertIsNone(ST.striking(self.ctx())["rows"][0]["change"])

    def test_non_web(self):
        out = ST.striking(self.ctx(RANGE + "&type=image"))
        self.assertEqual(out["unavailable"]["code"], "non_web")
        self.assertNotIn("rows", out)


class StrikingPagesTests(Base):
    def setUp(self):
        super().setUp()
        self.q("trail pass", 6, 400, 6.0)
        self.qp("trail pass", "/", 5, 300, 6.0)
        self.qp("trail pass", "/rates", 1, 60, 8.0)
        self.qp("trail pass", "/news", 0, 40, 9.0)
        self.qp("trail pass rates", "/rates", 9, 100, 2.0)
        self.qp("acme rates", "/rates", 30, 100, 1.0)
        self.qp("acme news", "/news", 4, 10, 1.0)

    def test_pages_and_top_query(self):
        row = ST.striking(self.ctx())["rows"][0]
        self.assertEqual(row["page_count"], 3)
        self.assertEqual(row["more_pages"], 0)
        pages = [(p["label"], p["cur"]["clicks"], p["top_query"], p["top_is_this"]) for p in row["pages"]]
        self.assertEqual(pages, [("/", 5, "trail pass", True), ("/rates", 1, "acme rates", False),
                                 ("/news", 0, "acme news", False)])

    def test_top_query_leaves_brand_out(self):
        self.site.brand_keywords = "acme"
        self.site.save()
        out = ST.striking(self.ctx())
        self.assertTrue(out["brand_set"])
        tops = {p["label"]: p["top_query"] for p in out["rows"][0]["pages"]}
        self.assertEqual(tops, {"/": "trail pass", "/rates": "trail pass rates", "/news": "trail pass"})

    def test_branded_rows_stay_unless_filtered(self):
        self.site.brand_keywords = "acme"
        self.site.save()
        self.q("acme pass", 1, 50, 4.0)
        rows = {r["key"]: r for r in ST.striking(self.ctx())["rows"]}
        self.assertTrue(rows["acme pass"]["branded"])
        self.assertFalse(rows["trail pass"]["branded"])
        rows = ST.striking(self.ctx(RANGE + "&f=brand%3Aexclude"))["rows"]
        self.assertEqual([r["key"] for r in rows], ["trail pass"])

    def test_no_brand_counts_everything(self):
        out = ST.striking(self.ctx())
        self.assertFalse(out["brand_set"])
        self.assertFalse(out["rows"][0]["branded"])

    def test_top_queries_tie_break(self):
        store = {("b", "p1"): [3, 10, 0.0, 10], ("a", "p1"): [3, 10, 0.0, 10], ("c", "p1"): [3, 5, 0.0, 5],
                 ("d", "p2"): [0, 9, 0.0, 9]}
        self.assertEqual(ST.top_queries(self.ctx(), store), {"p1": "a", "p2": "d"})

    def test_top_query_ignores_query_filters(self):
        out = ST.striking(self.ctx(RANGE + "&f=query%3Acontains%3Apass"))
        tops = {p["label"]: p["top_query"] for p in out["rows"][0]["pages"]}
        self.assertEqual(tops, {"/": "trail pass", "/rates": "acme rates", "/news": "acme news"})

    def test_more_pages(self):
        for n in range(12):
            self.qp("wide", f"/w{n}", n, 20 + n, 5.0)
        self.q("wide", 66, 400, 5.0)
        row = next(r for r in ST.striking(self.ctx())["rows"] if r["key"] == "wide")
        self.assertEqual((row["page_count"], len(row["pages"]), row["more_pages"]), (12, 10, 2))
        self.assertEqual(row["pages"][0]["label"], "/w11")
        rows = ST.striking(self.ctx(), sort="pages")["rows"]
        self.assertEqual(rows[0]["key"], "wide")

    def test_priority_and_tracked(self):
        TopicCluster.objects.create(site=self.site, name="Pass", priority=True,
                                    rules=[{"field": "query", "op": "contains", "value": "pass"}])
        ContentGroup.objects.create(site=self.site, name="Rates", priority=True,
                                    rules=[{"field": "page", "op": "contains", "value": "/rates"}])
        Keyword.objects.create(site=self.site, text="trail pass")
        row = ST.striking(self.ctx())["rows"][0]
        self.assertTrue(row["priority"])
        self.assertTrue(row["tracked"])
        prio = {p["label"]: p["priority"] for p in row["pages"]}
        # topic pages count too
        self.assertEqual(prio, {"/": True, "/rates": True, "/news": True})

    def test_page_filter_narrows_pages(self):
        out = ST.striking(self.ctx(RANGE + "&f=page%3Acontains%3A%2Frates"))
        self.assertEqual(out["source"], "query_page_day")
        row = next(r for r in out["rows"] if r["key"] == "trail pass")
        self.assertEqual([p["label"] for p in row["pages"]], ["/rates"])
        self.assertEqual(row["cur"]["impressions"], 60)

    def test_export_rows(self):
        header, rows = ST.export_rows(self.ctx())
        rows = list(rows)
        self.assertEqual(header, ["Query", "Clicks", "Impressions", "CTR", "Position", "Clicks change %", "Pages",
                                  "Top page", "Top page's top query"])
        self.assertEqual(rows[0], ["trail pass", 6, 400, 0.015, 6.0, None, 3, u("/"), "trail pass"])


class CannibalRuleTests(Base):
    def conflict(self, query, pages, d=D2):
        for path, clicks, impressions in pages:
            self.qp(query, path, clicks, impressions, 5.0, d)

    def test_share_threshold(self):
        self.conflict("q", [("/a", 10, 85), ("/b", 0, 10), ("/c", 0, 5)])
        out = CN.cannibal(self.ctx())
        self.assertEqual(out["source"], "query_page_day")
        row = out["rows"][0]
        self.assertEqual(row["key"], "q")
        self.assertEqual([(p["label"], p["share"]) for p in row["pages"]], [("/a", 0.85), ("/b", 0.1)])
        self.assertEqual(row["split"], 0.1)
        self.assertEqual(row["cur"]["impressions"], 100)
        self.assertEqual(CN.cannibal(self.ctx(), share=11)["rows"], [])
        self.assertEqual(len(CN.cannibal(self.ctx(), share=5)["rows"][0]["pages"]), 3)

    def test_totals_from_query_level(self):
        # sitelinks: one search, three pages
        self.q("brand", 39, 63, 1.2)
        self.conflict("brand", [("/", 30, 60), ("/shop", 5, 60), ("/contact", 4, 60)])
        row = CN.cannibal(self.ctx())["rows"][0]
        self.assertEqual((row["cur"]["clicks"], row["cur"]["impressions"], row["cur"]["position"]), (39, 63, 1.2))
        # 0.5 x 63 - 39 is below 0
        self.assertEqual(row["impact"], 0)
        self.assertEqual([p["share"] for p in row["pages"]], [0.3333, 0.3333, 0.3333])

    def test_min_impressions(self):
        self.conflict("small", [("/a", 1, 5), ("/b", 0, 4)])
        self.assertEqual(CN.cannibal(self.ctx())["counts"]["all"], 0)
        self.assertEqual(CN.cannibal(self.ctx(), mi=9)["rows"][0]["key"], "small")

    def test_impact_uses_best_ctr_with_enough_impressions(self):
        self.conflict("q", [("/a", 10, 100), ("/b", 1, 50), ("/tiny", 5, 9)])
        row = CN.cannibal(self.ctx(), share=5)["rows"][0]
        # best CTR 10%: 0.1 x 159 - 16
        self.assertEqual(row["impact"], 0)
        self.conflict("r", [("/a", 30, 100), ("/b", 0, 100)])
        rows = {r["key"]: r for r in CN.cannibal(self.ctx())["rows"]}
        self.assertEqual(rows["r"]["impact"], 30)

    def test_levels(self):
        # sizes 1000, 400, 300, 200: top quarter is 1000
        self.conflict("big wide", [("/a", 0, 600), ("/b", 0, 400)])
        self.conflict("mid wide", [("/a", 0, 250), ("/b", 0, 150)])
        self.conflict("mid narrow", [("/a", 0, 240), ("/b", 0, 60)])
        self.conflict("small narrow", [("/a", 0, 160), ("/b", 0, 40)])
        out = CN.cannibal(self.ctx())
        levels = {r["key"]: r["level"] for r in out["rows"]}
        self.assertEqual(levels, {"big wide": "high", "mid wide": "medium", "mid narrow": "low",
                                  "small narrow": "low"})
        self.assertEqual(out["counts"], {"all": 4, "high": 1, "medium": 1, "low": 2})
        self.assertEqual([r["key"] for r in CN.cannibal(self.ctx(), level="low")["rows"]],
                         ["mid narrow", "small narrow"])
        self.assertEqual(CN.cannibal(self.ctx(), level="low")["counts"]["all"], 4)
        self.assertEqual([r["key"] for r in CN.cannibal(self.ctx(), sort="level")["rows"]][:2],
                         ["big wide", "mid wide"])

    def test_priority_makes_high(self):
        self.conflict("big wide", [("/a", 0, 600), ("/b", 0, 400)])
        self.conflict("small narrow", [("/c", 0, 160), ("/d", 0, 40)])
        self.conflict("other small", [("/e", 0, 160), ("/f", 0, 40)])
        TopicCluster.objects.create(site=self.site, name="Small", priority=True,
                                    rules=[{"field": "query", "op": "equals", "value": "small narrow"}])
        ContentGroup.objects.create(site=self.site, name="F", priority=True,
                                    rules=[{"field": "page", "op": "contains", "value": "/f"}])
        rows = {r["key"]: r for r in CN.cannibal(self.ctx())["rows"]}
        self.assertEqual(rows["small narrow"]["level"], "high")
        self.assertTrue(rows["small narrow"]["priority"])
        self.assertEqual(rows["other small"]["level"], "high")
        self.assertFalse(rows["other small"]["priority"])

    def test_top_query_per_page_and_brand(self):
        self.site.brand_keywords = "acme"
        self.site.save()
        self.conflict("pass", [("/a", 1, 60), ("/b", 0, 40)])
        self.qp("acme pass", "/b", 50, 60)
        self.qp("pass rates", "/b", 3, 30)
        self.qp("acme pass", "/a", 1, 20)
        out = CN.cannibal(self.ctx())
        row = next(r for r in out["rows"] if r["key"] == "pass")
        self.assertEqual({p["label"]: p["top_query"] for p in row["pages"]}, {"/a": "pass", "/b": "pass rates"})
        acme = next(r for r in out["rows"] if r["key"] == "acme pass")
        self.assertTrue(acme["branded"])
        keys = [r["key"] for r in CN.cannibal(self.ctx(RANGE + "&f=brand%3Aexclude"))["rows"]]
        self.assertNotIn("acme pass", keys)

    def test_sort_default_impact(self):
        self.conflict("one", [("/a", 30, 100), ("/b", 0, 100)])
        self.conflict("two", [("/a", 50, 100), ("/b", 0, 100)])
        out = CN.cannibal(self.ctx())
        self.assertEqual((out["sort"], out["dir"]), ("impact", "desc"))
        self.assertEqual([r["key"] for r in out["rows"]], ["two", "one"])
        self.assertEqual([r["key"] for r in CN.cannibal(self.ctx(), search="ON")["rows"]], ["one"])

    def test_compare_totals(self):
        self.conflict("q", [("/a", 2, 50), ("/b", 1, 50)], D1)
        self.conflict("q", [("/a", 6, 50), ("/b", 0, 50)], D2)
        ctx = self.ctx("range=custom&start=2026-11-12&end=2026-11-13&cmp=prev")
        row = CN.cannibal(ctx)["rows"][0]
        self.assertEqual(row["prev"]["clicks"], 3)
        self.assertEqual(row["change"]["abs"], 3)

    def test_trend(self):
        self.conflict("q", [("/a", 2, 60), ("/b", 0, 30)], D1)
        self.conflict("q", [("/a", 4, 40), ("/b", 1, 60), ("/c", 0, 5)], D2)
        self.qp("q", "/a", 0, 0, 0.0, date(2026, 11, 11))
        out = CN.trend(self.ctx(), "q")
        self.assertEqual(out["g"], "day")
        self.assertEqual([b["start"] for b in out["buckets"]], ["2026-11-10", "2026-11-11", "2026-11-12",
                                                              "2026-11-13"])
        self.assertEqual([p["label"] for p in out["pages"]], ["/a", "/b"])
        a, b = out["series"]
        self.assertEqual(a["clicks"], [2, 0, 0, 4])
        self.assertEqual(b["impressions"], [30, 0, 0, 60])
        self.assertEqual(a["position"], [5.0, None, None, 5.0])
        self.assertEqual(out["pages"][0]["cur"]["impressions"], 100)
        empty = CN.trend(self.ctx(RANGE + "&f=query%3Acontains%3Azzz"), "q")
        self.assertEqual((empty["pages"], empty["series"]), ([], []))

    def test_export_rows(self):
        self.conflict("q", [("/a", 10, 85), ("/b", 0, 15)])
        header, rows = CN.export_rows(self.ctx())
        rows = list(rows)
        self.assertEqual(header, ["Query", "Level", "Possible extra clicks", "Page", "Clicks", "Impressions", "CTR",
                                  "Position", "Share of impressions", "Page's top query"])
        # one conflict: top quarter, narrow split
        self.assertEqual(rows, [["q", "Medium", 2, u("/a"), 10, 85, 0.1176, 5.0, "85.0%", "q"],
                                ["q", "Medium", 2, u("/b"), 0, 15, 0.0, 5.0, "15.0%", "q"]])


class ApiTests(Base):
    def setUp(self):
        super().setUp()
        self.q("trail pass", 6, 400, 6.0)
        self.qp("trail pass", "/", 5, 300, 6.0)
        self.qp("trail pass", "/rates", 1, 100, 8.0)

    def url(self, name, qs=RANGE):
        return reverse(f"rt:api:{name}", args=[DOMAIN]) + "?" + qs

    def test_logged_out(self):
        self.client.logout()
        for name in ("opps_striking", "opps_striking_export", "opps_cannibal", "opps_cannibal_export"):
            self.assertEqual(self.client.get(self.url(name)).status_code, 401)

    def test_striking_json(self):
        body = self.client.get(self.url("opps_striking", RANGE + "&pmin=4&pmax=8")).json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["report"], "striking")
        self.assertEqual(body["params"], {"pmin": 4, "pmax": 8})
        self.assertEqual(body["rows"][0]["key"], "trail pass")
        self.assertEqual(body["rows"][0]["pages"][0]["top_query"], "trail pass")
        for key in ("live", "source", "range", "compare", "notice", "unavailable", "warnings", "totals", "sort",
                    "dir", "pagination"):
            self.assertIn(key, body)

    def test_striking_bad_input(self):
        for qs, msg in (("pmin=abc", "pmin must be a number."), ("sort=nope", "Unknown sort: nope."),
                        ("page=x", "page must be a whole number.")):
            resp = self.client.get(self.url("opps_striking", f"{RANGE}&{qs}"))
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.json()["error"], {"code": "bad_input", "message": msg})
        resp = self.client.get(self.url("opps_striking", "f=cluster%3A999"))
        self.assertEqual(resp.json()["error"]["code"], "bad_state")

    def test_cannibal_json_and_trend(self):
        body = self.client.get(self.url("opps_cannibal", RANGE + "&share=0&mi=0")).json()
        self.assertEqual(body["params"], {"share": 1, "mi": 0, "level": "all"})
        self.assertEqual(body["rows"][0]["key"], "trail pass")
        self.assertEqual(body["counts"]["all"], 1)
        trend = self.client.get(self.url("opps_cannibal", RANGE + "&trend=trail%20pass")).json()
        self.assertEqual(trend["query"], "trail pass")
        self.assertEqual(len(trend["series"]), 2)
        resp = self.client.get(self.url("opps_cannibal", RANGE + "&trend="))
        self.assertEqual(resp.status_code, 400)
        resp = self.client.get(self.url("opps_cannibal", RANGE + "&level=urgent"))
        self.assertEqual(resp.json()["error"]["message"], "Unknown level: urgent.")

    def read_csv(self, resp):
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "text/csv; charset=utf-8")
        return list(csv.reader(io.StringIO(resp.content.decode())))

    def test_striking_csv(self):
        resp = self.client.get(self.url("opps_striking_export"))
        self.assertIn(f'filename="{DOMAIN}-striking-2026-11-10-2026-11-13.csv"', resp["Content-Disposition"])
        rows = self.read_csv(resp)
        self.assertEqual(rows[0][:5], ["Query", "Clicks", "Impressions", "CTR", "Position"])
        self.assertEqual(rows[1], ["trail pass", "6", "400", "1.50%", "6.0", "", "2", u("/"), "trail pass"])

    def test_cannibal_csv(self):
        rows = self.read_csv(self.client.get(self.url("opps_cannibal_export")))
        self.assertEqual(rows[0][0], "Query")
        self.assertEqual(rows[1], ["trail pass", "Medium", "1", u("/"), "5", "300", "1.67%", "6.0", "75.0%",
                                   "trail pass"])
        self.assertEqual(len(rows), 3)

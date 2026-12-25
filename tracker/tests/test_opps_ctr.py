import csv
import io
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.http import QueryDict
from django.test import TestCase
from django.urls import reverse

from tracker.analytics.context import build_context
from tracker.analytics.opps import benchmark as B
from tracker.analytics.opps import ctr as R
from tracker.analytics.opps import rules
from tracker.analytics.state import parse_state
from tracker.models import GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay, Site, TopicCluster

DOMAIN = "ctr-test.example"
U = f"https://{DOMAIN}"
END = date(2026, 11, 13)
DAY = date(2026, 11, 10)

QUERIES = [
    ("alpha", 10, 1000, 3.0),
    ("beta", 300, 1000, 1.2),
    ("gamma", 60, 1000, 2.0),
    ("delta", 11, 1000, 7.0),
    ("edge in", 0, 500, 10.0),
    ("edge out", 0, 500, 10.1),
    ("few", 1, 19, 2.0),
    ("brandco calculator", 5, 100, 1.0),
    ("deep", 0, 400, 25.0),
]


class Base(TestCase):
    def setUp(self):
        # one word names are fine here
        clean = mock.patch.object(rules, "clean", side_effect=lambda ctx, qs, *a, **k: ({}, rules.reasons(())))
        clean.start()
        self.addCleanup(clean.stop)
        self.site = Site.objects.create(name="CTR", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}")
        self.user = User.objects.create_user("ctr-tester", password="pw-test-123", is_staff=True)
        self.client.force_login(self.user)
        for n in range(56):
            GscSiteDay.objects.create(site=self.site, date=END - timedelta(days=n), clicks=50, impressions=900,
                                      position=5)
        for q, c, i, p in QUERIES:
            GscQueryDay.objects.create(site=self.site, date=DAY, query=q, clicks=c, impressions=i, position=p)
        for q, page, c, i, p in (("alpha", "/a", 8, 600, 3.0), ("alpha", "/b", 2, 400, 3.0),
                                 ("brandco calculator", "/a", 5, 100, 1.0), ("gamma", "/b", 60, 1000, 2.0)):
            GscQueryPageDay.objects.create(site=self.site, date=DAY, query=q, page=U + page, clicks=c,
                                           impressions=i, position=p)
        # stored coverage, never live
        for d in (END - timedelta(days=55), END):
            GscQueryPageDay.objects.create(site=self.site, date=d, query="zzz", page=U + "/z", clicks=0,
                                           impressions=0, position=50)
        for page, c, i, p in (("/a", 20, 1000, 4.0), ("/b", 50, 500, 2.0)):
            GscPageDay.objects.create(site=self.site, date=DAY, page=U + page, clicks=c, impressions=i, position=p)
        patcher = mock.patch("tracker.sources.gsc_live.live_query", side_effect=AssertionError("network"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def ctx(self, qs="cmp=off"):
        return build_context(self.site, parse_state(QueryDict(qs)), user=self.user)

    def brand(self):
        self.site.brand_keywords = "brandco"
        self.site.save()

    def rows(self, out):
        return {r["key"]: r for r in out["rows"]}


class BenchmarkTests(TestCase):
    def test_source_and_curve(self):
        self.assertTrue(B.SOURCE["url"].startswith("https://www.advancedwebranking.com/"))
        self.assertTrue(B.SOURCE["published"] and B.SOURCE["accessed"] and B.SOURCE["name"])
        self.assertEqual(B.MAX_POSITION, 20)
        self.assertEqual(sorted(B.CTR), list(range(1, 21)))
        self.assertEqual(sorted(B.CTR_BRANDED), list(range(1, 21)))
        for curve in (B.CTR, B.CTR_BRANDED):
            self.assertTrue(all(0 < v < 1 for v in curve.values()))
        self.assertEqual((B.CTR[1], B.CTR[10], B.CTR_BRANDED[1]), (0.2158, 0.0062, 0.2637))

    def test_expected_lookup(self):
        e = B.expected_ctr
        self.assertIsNone(e(None))
        self.assertEqual(e(1), B.CTR[1])
        self.assertEqual(e(0.4), B.CTR[1])
        self.assertEqual(e(1.49), B.CTR[1])
        self.assertEqual(e(1.5), B.CTR[2])
        self.assertEqual(e(2.5), B.CTR[3])
        self.assertEqual(e(7.2), B.CTR[7])
        self.assertEqual(e(20.4), B.CTR[20])
        self.assertIsNone(e(20.5))
        self.assertIsNone(e(48))
        self.assertEqual(e(3, branded=True), B.CTR_BRANDED[3])
        self.assertEqual(e(3.4, True), B.CTR_BRANDED[3])


class MathTests(TestCase):
    def test_missed_clicks(self):
        self.assertEqual(R.missed_clicks(10, 1000, 0.0578), 48)
        self.assertEqual(R.missed_clicks(60, 1000, 0.1041), 44)
        self.assertEqual(R.missed_clicks(0, 500, 0.0062), 3)
        self.assertEqual(R.missed_clicks(0, 250, 0.0062), 2)
        self.assertEqual(R.missed_clicks(300, 1000, 0.2158), 0)
        self.assertEqual(R.missed_clicks(11, 1000, 0.011), 0)

    def test_status_edges(self):
        self.assertEqual(R.status_of(0.12, 0.1), "in_line")
        self.assertEqual(R.status_of(0.1201, 0.1), "above")
        self.assertEqual(R.status_of(0.08, 0.1), "in_line")
        self.assertEqual(R.status_of(0.0799, 0.1), "below")
        self.assertEqual(R.status_of(0.0, 0.1), "below")

    def test_hints(self):
        self.assertIn("title and meta description", R.hint("below", 3.4))
        self.assertIn("clearer title", R.hint("below", 3.5))
        self.assertIn("ranking higher", R.hint("below", 14))
        self.assertIn("Rank higher", R.hint("above", 6))
        self.assertIn("Keep the title", R.hint("above", 1))
        self.assertIn("Rank higher", R.hint("in_line", 8))


class ReportTests(Base):
    def test_rows_and_maths(self):
        out = R.ctr_report(self.ctx())
        self.assertIsNone(out["unavailable"])
        self.assertEqual(out["report"], "ctr")
        self.assertEqual(out["source"], "query_day")
        rows = self.rows(out)
        self.assertEqual(set(rows), {"alpha", "beta", "gamma", "delta", "edge in", "brandco calculator"})
        a = rows["alpha"]
        self.assertEqual(a["cur"], {"clicks": 10, "impressions": 1000, "ctr": 0.01, "position": 3.0})
        self.assertEqual((a["expected"], a["diff"], a["ratio"], a["status"], a["missed"]),
                         (0.0578, -0.0478, 0.17, "below", 48))
        self.assertEqual(a["page"], {"key": U + "/a", "label": "/a"})
        self.assertIsNone(a["prev"])
        self.assertIn("meta description", a["hint"])
        self.assertEqual((rows["beta"]["status"], rows["beta"]["missed"]), ("above", 0))
        self.assertEqual((rows["delta"]["status"], rows["delta"]["missed"]), ("in_line", 0))
        self.assertEqual(rows["edge in"]["expected"], B.CTR[10])
        self.assertEqual(rows["gamma"]["page"]["label"], "/b")
        self.assertEqual(out["sort"], "missed")
        self.assertEqual(out["dir"], "desc")
        self.assertEqual([r["key"] for r in out["rows"]][:4], ["alpha", "gamma", "brandco calculator", "edge in"])
        self.assertEqual(out["counts"], {"all": 6, "below": 4, "above": 1})
        self.assertEqual(out["summary"]["missed"], 48 + 44 + 17 + 3)
        self.assertEqual(out["basis"], "all")
        self.assertEqual(out["benchmark"]["url"], B.SOURCE["url"])
        self.assertEqual(out["benchmark"]["max_position"], 20)

    def test_position_range_and_min_impressions(self):
        keys = set(self.rows(R.ctr_report(self.ctx(), pmax=20)))
        self.assertIn("edge out", keys)
        self.assertNotIn("deep", keys)
        keys = set(self.rows(R.ctr_report(self.ctx(), pmin=2, pmax=3)))
        self.assertEqual(keys, {"alpha", "gamma"})
        keys = set(self.rows(R.ctr_report(self.ctx(), pmin=3, pmax=2)))
        self.assertEqual(keys, {"alpha", "gamma"})
        keys = set(self.rows(R.ctr_report(self.ctx(), mi=0)))
        self.assertIn("few", keys)
        keys = set(self.rows(R.ctr_report(self.ctx(), mi=1000)))
        self.assertEqual(keys, {"alpha", "beta", "gamma", "delta"})

    def test_curve(self):
        out = R.ctr_report(self.ctx())
        curve = {c["position"]: c for c in out["curve"]}
        self.assertEqual(sorted(curve), list(range(1, 11)))
        self.assertEqual(curve[3], {"position": 3, "expected": B.CTR[3], "expected_branded": B.CTR_BRANDED[3],
                                    "ctr": 0.01, "queries": 1, "clicks": 10, "impressions": 1000})
        self.assertEqual(curve[1]["queries"], 2)
        self.assertEqual(curve[1]["ctr"], round(305 / 1100, 4))
        self.assertIsNone(curve[5]["ctr"])
        self.assertEqual(len(out["points"]), 6)
        self.assertEqual(out["points"][0][3:5], ["below", "alpha"])

    def test_curve_last_point_covers_its_band(self):
        out = R.ctr_report(self.ctx())
        last = {c["position"]: c for c in out["curve"]}[10]
        # edge out is 10.1, rounds to 10
        self.assertEqual((last["queries"], last["impressions"]), (2, 1000))
        self.assertNotIn("edge out", self.rows(out))
        self.assertEqual(out["summary"]["rows"], 6)

    def test_tabs_sort_search_paging(self):
        out = R.ctr_report(self.ctx(), tab="above")
        self.assertEqual([r["key"] for r in out["rows"]], ["beta"])
        self.assertEqual(out["sort"], "diff")
        out = R.ctr_report(self.ctx(), tab="below", sort="impressions", desc=False)
        self.assertEqual([r["key"] for r in out["rows"]], ["brandco calculator", "edge in", "alpha", "gamma"])
        out = R.ctr_report(self.ctx(), search="ALP")
        self.assertEqual([r["key"] for r in out["rows"]], ["alpha"])
        self.assertEqual(out["counts"], {"all": 1, "below": 1, "above": 0})
        self.assertEqual(out["summary"]["rows"], 6)
        out = R.ctr_report(self.ctx(), page=2, per=4)
        self.assertEqual(out["pagination"], {"page": 2, "per": 4, "pages": 2, "total": 6})

    def test_branded_excluded_by_default(self):
        self.brand()
        out = R.ctr_report(self.ctx())
        self.assertNotIn("brandco calculator", self.rows(out))
        self.assertEqual(out["brand"], {"set": True, "exclude": True, "filter": False})
        self.assertEqual(out["basis"], "non_branded")
        out = R.ctr_report(self.ctx(), include_branded=True)
        b = self.rows(out)["brandco calculator"]
        self.assertTrue(b["branded"])
        self.assertEqual((b["expected"], b["missed"]), (B.CTR_BRANDED[1], 21))
        self.assertEqual(out["basis"], "non_branded")
        self.assertEqual({c["position"]: c["queries"] for c in out["curve"]}[1], 1)
        out = R.ctr_report(self.ctx("cmp=off&f=brand:only"))
        self.assertEqual(set(self.rows(out)), {"brandco calculator"})
        self.assertEqual(out["brand"]["filter"], True)

    def test_pages(self):
        out = R.ctr_report(self.ctx(), dim="pages")
        self.assertEqual(out["source"], "page_day")
        rows = self.rows(out)
        a, b = rows[U + "/a"], rows[U + "/b"]
        self.assertEqual((a["label"], a["expected"], a["status"], a["missed"]), ("/a", B.CTR[4], "below", 15))
        self.assertEqual((b["status"], b["missed"]), ("in_line", 2))
        self.assertEqual(a["query"], {"key": "alpha", "label": "alpha"})
        self.assertEqual(b["query"]["key"], "gamma")
        self.assertFalse(a["branded"])

    def test_pages_without_branded_queries(self):
        self.brand()
        out = R.ctr_report(self.ctx(), dim="pages")
        self.assertEqual(out["source"], "query_page_day")
        self.assertEqual(out["basis"], "non_branded")
        a = self.rows(out)[U + "/a"]
        self.assertEqual(a["cur"]["clicks"], 8)
        self.assertEqual(a["cur"]["impressions"], 600)
        self.assertEqual(a["query"]["key"], "alpha")
        GscQueryPageDay.objects.create(site=self.site, date=DAY, query="brandco login", page=U + "/b", clicks=90,
                                       impressions=100, position=1.0)
        out = R.ctr_report(self.ctx(), dim="pages", include_branded=True)
        self.assertEqual(out["source"], "page_day")
        rows = self.rows(out)
        self.assertEqual(rows[U + "/a"]["cur"]["clicks"], 20)
        self.assertEqual(rows[U + "/b"]["query"]["key"], "gamma")

    def test_comparison_change_on_ctr(self):
        GscQueryDay.objects.create(site=self.site, date=date(2026, 10, 1), query="alpha", clicks=20,
                                   impressions=1000, position=3.0)
        out = R.ctr_report(self.ctx("range=28d"))
        a = self.rows(out)["alpha"]
        self.assertEqual(a["prev"]["ctr"], 0.02)
        self.assertEqual(a["change"]["abs"], -0.01)
        self.assertEqual(a["change"]["pct"], -50.0)

    def test_priority_and_non_web(self):
        TopicCluster.objects.create(site=self.site, name="Alpha", priority=True,
                                    rules=[{"field": "query", "op": "contains", "value": "alpha"}])
        rows = self.rows(R.ctr_report(self.ctx()))
        self.assertTrue(rows["alpha"]["priority"])
        self.assertFalse(rows["gamma"]["priority"])
        out = R.ctr_report(self.ctx("cmp=off&type=image"))
        self.assertEqual(out["unavailable"]["code"], "non_web")
        self.assertNotIn("rows", out)

    def test_export_rows(self):
        header, rows = R.export_rows(self.ctx())
        rows = list(rows)
        self.assertEqual(header, ["Query", "Clicks", "Impressions", "CTR", "Position", "Expected CTR",
                                  "Difference (points)", "Status", "Missed clicks", "Top page", "Hint"])
        self.assertEqual(rows[0][:10], ["alpha", 10, 1000, 0.01, 3.0, 0.0578, "-4.78", "Below", 48, U + "/a"])
        header, _ = R.export_rows(self.ctx(), dim="pages")
        self.assertEqual((header[0], header[9]), ("Page", "Top query"))


class ApiTests(Base):
    def url(self, name="opps_ctr"):
        return reverse(f"rt:api:{name}", args=[DOMAIN])

    def test_report(self):
        resp = self.client.get(self.url(), {"cmp": "off", "pmax": "20", "mi": "0", "tab": "below", "dim": "queries"})
        self.assertEqual(resp.status_code, 200)
        d = resp.json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["params"], {"pmin": 1, "pmax": 20, "mi": 0, "tab": "below", "dim": "queries",
                                       "brand": "exclude"})
        self.assertIn("edge out", [r["key"] for r in d["rows"]])
        self.assertTrue(all(r["status"] == "below" for r in d["rows"]))
        d = self.client.get(self.url(), {"cmp": "off", "brand": "include", "dim": "pages"}).json()
        self.assertEqual(d["params"]["brand"], "include")
        self.assertEqual(d["params"]["dim"], "pages")

    def test_bad_input(self):
        for qs, msg in (({"pmax": "abc"}, "pmax must be a whole number."), ({"tab": "nope"}, "Unknown tab: nope."),
                        ({"dim": "x"}, "Unknown dim: x."), ({"brand": "maybe"}, "Unknown brand: maybe."),
                        ({"sort": "zzz"}, "Unknown sort: zzz.")):
            resp = self.client.get(self.url(), qs)
            self.assertEqual(resp.status_code, 400, qs)
            self.assertEqual(resp.json()["error"], {"code": "bad_input", "message": msg})

    def test_logged_out(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url()).status_code, 401)
        self.assertEqual(self.client.get(self.url("opps_ctr_export")).status_code, 401)

    def test_csv(self):
        resp = self.client.get(self.url("opps_ctr_export"), {"cmp": "off"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn(f"{DOMAIN}-ctr-", resp["Content-Disposition"])
        lines = list(csv.reader(io.StringIO(resp.content.decode())))
        self.assertEqual(lines[0][:3], ["Query", "Clicks", "Impressions"])
        self.assertEqual(lines[1][:10], ["alpha", "10", "1000", "1.00%", "3.0", "5.78%", "-4.78", "Below", "48",
                                         U + "/a"])

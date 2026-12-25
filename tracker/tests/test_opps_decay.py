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
from tracker.analytics.opps import decay as R
from tracker.analytics.state import parse_state
from tracker.models import ContentGroup, GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay, Site

DOMAIN = "ex.com"
THROUGH = date(2026, 11, 13)
BEFORE = date(2026, 8, 1)
LAST = date(2026, 10, 1)
YOY = date(2025, 10, 1)
FIRST = date(2025, 7, 1)


def u(path):
    return f"https://{DOMAIN}{path}"


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.site = Site.objects.create(name="Ex", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}")
        self.user = User.objects.create_user("tester", password="pw-test-123", is_staff=True)
        self.client.force_login(self.user)
        for d in (FIRST, THROUGH):
            GscSiteDay.objects.create(site=self.site, date=d, clicks=1, impressions=10, position=5)

    def pd(self, path, d, clicks, impressions=100, position=5.0):
        GscPageDay.objects.create(site=self.site, date=d, page=u(path), clicks=clicks, impressions=impressions,
                                  position=position)

    def qp(self, path, query, d, clicks, impressions=50, position=4.0):
        GscQueryPageDay.objects.create(site=self.site, date=d, query=query, page=u(path), clicks=clicks,
                                       impressions=impressions, position=position)

    def ctx(self, qs=""):
        return build_context(self.site, parse_state(QueryDict(qs)), user=self.user)


class RuleTests(TestCase):
    def test_windows(self):
        last, before, yoy = R.windows(THROUGH)
        self.assertEqual((last.start, last.end), (date(2026, 9, 14), THROUGH))
        self.assertEqual((before.start, before.end), (date(2026, 7, 15), date(2026, 9, 13)))
        self.assertEqual(before.days, last.days)
        self.assertEqual((yoy.start, yoy.end), (date(2025, 9, 15), date(2025, 11, 14)))

    def test_windows_month_end(self):
        last, before, yoy = R.windows(date(2026, 4, 30))
        self.assertEqual((last.start, last.end), (date(2026, 3, 1), date(2026, 4, 30)))
        self.assertEqual((before.start, before.end), (date(2025, 12, 30), date(2026, 2, 28)))
        self.assertEqual((yoy.days, before.days), (last.days, last.days))

    def test_status_rules(self):
        cases = [
            ((-50.0, None), "critical"), ((-49.9, None), "warning"), ((-30.0, -30.0), "critical"),
            ((-30.0, -29.9), "warning"), ((-29.9, -40.0), "warning"), ((-20.0, None), "warning"),
            ((-19.9, None), None), ((-10.0, -30.0), "warning"), ((-10.0, -29.9), None),
            ((-60.0, 0.0), "warning"), ((-90.0, 25.0), "warning"), ((-25.0, 10.0), "warning"),
            ((-10.0, 10.0), None), ((0.0, -50.0), None), ((5.0, -80.0), None), ((None, -50.0), None),
        ]
        for (d2, yoy), want in cases:
            with self.subTest(d2=d2, yoy=yoy):
                self.assertEqual(R.status_of(d2, yoy), want)

    def test_pct(self):
        self.assertEqual(R.pct(40, 100), -60.0)
        self.assertEqual(R.pct(1, 3), -66.7)
        self.assertIsNone(R.pct(5, 0))
        self.assertIsNone(R.pct(5, None))

    def test_month_buckets(self):
        b = R.heat_buckets(THROUGH, 16, "month")
        self.assertEqual(len(b), 16)
        self.assertEqual((b[0].start, b[0].end, b[0].partial), (date(2025, 8, 1), date(2025, 8, 31), False))
        self.assertEqual((b[-1].start, b[-1].end, b[-1].partial), (date(2026, 11, 1), THROUGH, True))
        self.assertEqual(R.bucket_label(b[0], "month"), "Aug 25")
        self.assertEqual(R.bucket_label(b[-1], "month", True), "Nov 2026 (partial)")
        self.assertEqual(len(R.heat_buckets(THROUGH, 3, "month")), 3)

    def test_month_buckets_clip_to_first_day(self):
        b = R.heat_buckets(THROUGH, 16, "month", date(2026, 2, 8))
        self.assertEqual(len(b), 10)
        self.assertEqual((b[0].start, b[0].end, b[0].partial), (date(2026, 2, 8), date(2026, 2, 28), True))

    def test_week_buckets(self):
        b = R.heat_buckets(THROUGH, 3, "week")
        self.assertEqual(b[0].start, date(2026, 8, 10))
        self.assertTrue(all(x.start.weekday() == 0 and (x.end - x.start).days == 6 for x in b[:-1]))
        self.assertEqual((b[-1].start, b[-1].end, b[-1].partial), (date(2026, 11, 9), THROUGH, True))
        self.assertEqual(R.bucket_label(b[0], "week"), "10 Aug")
        self.assertEqual(R.bucket_label(b[0], "week", True), "Week of 10 Aug 2026")

    def test_auto_threshold(self):
        self.assertEqual(R.auto_threshold([0, 0, *range(1, 11)]), 9)
        self.assertEqual(R.auto_threshold([5]), 5)
        self.assertEqual(R.auto_threshold([0, 0]), 0)

    def test_top_queries(self):
        items = [(f"q{n:02d}", 13 - n, 0, 10) for n in range(1, 13)] + [("new", 0, 9, 10)]
        top = R.top_queries(items)
        self.assertEqual([x["query"] for x in top], [f"q{n:02d}" for n in range(1, 11)])
        self.assertEqual(top[0], {"query": "q01", "before": 12, "clicks": 0, "change": -100.0})


class TableTests(Base):
    def setUp(self):
        super().setUp()
        # (path, before, last, yoy)
        self.spec = [("/a", 100, 40, 100), ("/b", 100, 75, 80), ("/c", 100, 90, 200), ("/d", 100, 30, 20),
                     ("/e", 8, 0, 8), ("/g", 50, 60, 50), ("/h", 100, 65, 100), ("/i", 100, 85, 90)]
        for path, b, last, y in self.spec:
            self.pd(path, BEFORE, b)
            self.pd(path, LAST, last)
            self.pd(path, YOY, y)
        self.pd("/i", FIRST, 1)
        for n in range(1, 13):
            self.qp("/a", f"q{n:02d}", BEFORE, 13 - n)
        self.qp("/a", "q01", LAST, 6)
        self.qp("/a", "q11", LAST, 5)
        self.qp("/z", "zzz", FIRST, 0, impressions=1)

    def test_rows_and_status(self):
        out = R.decaying_pages(self.ctx())
        self.assertIsNone(out["unavailable"])
        self.assertEqual(out["source"], "page_day")
        self.assertEqual(out["counts"], {"all": 5, "critical": 2, "warning": 3})
        self.assertEqual([r["label"] for r in out["rows"]], ["/d", "/a", "/h", "/b", "/c"])
        self.assertEqual((out["sort"], out["dir"]), ("lost", "desc"))
        rows = {r["label"]: r for r in out["rows"]}
        a = rows["/a"]
        self.assertEqual((a["clicks"], a["before"], a["yoy_clicks"], a["lost"]), (40, 100, 100, 60))
        self.assertEqual((a["d2"], a["yoy"], a["status"]), (-60.0, -60.0, "critical"))
        self.assertEqual(rows["/h"]["status"], "critical")
        self.assertEqual((rows["/b"]["d2"], rows["/b"]["status"]), (-25.0, "warning"))
        self.assertEqual((rows["/c"]["yoy"], rows["/c"]["status"]), (-55.0, "warning"))
        self.assertEqual((rows["/d"]["d2"], rows["/d"]["yoy"], rows["/d"]["status"]), (-70.0, 50.0, "warning"))
        self.assertTrue(out["has_yoy"])
        self.assertEqual(out["windows"]["last"], {"start": "2026-09-14", "end": "2026-11-13"})
        self.assertEqual(out["windows"]["yoy"], {"start": "2025-09-15", "end": "2025-11-14"})
        self.assertEqual(a["filter"], f"page:equals:{u('/a')}")

    def test_top10(self):
        a = next(r for r in R.decaying_pages(self.ctx())["rows"] if r["label"] == "/a")
        self.assertEqual(len(a["top_queries"]), 10)
        self.assertEqual(a["top_queries"][0], {"query": "q01", "before": 12, "clicks": 6, "change": -50.0})
        self.assertNotIn("q11", [x["query"] for x in a["top_queries"]])
        self.assertEqual(a["top10"], -92.0)
        b = next(r for r in R.decaying_pages(self.ctx())["rows"] if r["label"] == "/b")
        self.assertIsNone(b["top10"])

    def test_mc_status_sort_search_paging(self):
        self.assertEqual(R.decaying_pages(self.ctx(), mc=5)["counts"]["all"], 6)
        self.assertEqual(R.decaying_pages(self.ctx(), mc=101)["counts"]["all"], 0)
        out = R.decaying_pages(self.ctx(), status="critical")
        self.assertEqual([r["label"] for r in out["rows"]], ["/a", "/h"])
        self.assertEqual(out["counts"]["all"], 5)
        out = R.decaying_pages(self.ctx(), sort="d2")
        self.assertEqual([r["label"] for r in out["rows"]], ["/d", "/a", "/h", "/b", "/c"])
        self.assertEqual(out["dir"], "asc")
        out = R.decaying_pages(self.ctx(), sort="top10", desc=True)
        self.assertEqual(out["rows"][0]["label"], "/a")
        out = R.decaying_pages(self.ctx(), sort="status", desc=True)
        self.assertEqual({r["label"] for r in out["rows"][:2]}, {"/a", "/h"})
        out = R.decaying_pages(self.ctx(), search="/B")
        self.assertEqual([r["label"] for r in out["rows"]], ["/b"])
        out = R.decaying_pages(self.ctx(), per=2, page=3)
        self.assertEqual(out["pagination"], {"page": 3, "per": 2, "pages": 3, "total": 5})
        self.assertEqual([r["label"] for r in out["rows"]], ["/c"])

    def test_no_yoy_data(self):
        GscPageDay.objects.filter(date__lt=date(2026, 1, 1)).delete()
        out = R.decaying_pages(self.ctx())
        self.assertFalse(out["has_yoy"])
        rows = {r["label"]: r for r in out["rows"]}
        self.assertIsNone(rows["/a"]["yoy"])
        self.assertIsNone(rows["/a"]["yoy_clicks"])
        self.assertNotIn("/c", rows)
        self.assertEqual(rows["/d"]["status"], "critical")

    def test_no_history(self):
        GscPageDay.objects.filter(date__lt=date(2026, 10, 1)).delete()
        out = R.decaying_pages(self.ctx())
        self.assertEqual(out["unavailable"]["code"], "no_history")
        self.assertEqual(out["unavailable"]["message"], "This report needs at least 2 months of data.")
        self.assertNotIn("rows", out)
        self.assertEqual(R.heatmap(self.ctx())["unavailable"]["code"], "no_history")

    def test_not_synced(self):
        GscPageDay.objects.all().delete()
        self.assertEqual(R.decaying_pages(self.ctx())["unavailable"]["code"], "not_synced")

    def test_country_and_type(self):
        out = R.decaying_pages(self.ctx("f=country:include:gbr"))
        self.assertEqual(out["unavailable"]["code"], "country_device")
        out = R.decaying_pages(self.ctx("type=image"))
        self.assertEqual(out["unavailable"]["code"], "non_web")

    def test_query_filter_uses_query_rows(self):
        for d, c in ((BEFORE, 30), (LAST, 10), (YOY, 30)):
            self.qp("/j", "how to j", d, c)
        out = R.decaying_pages(self.ctx("f=preset:paa"))
        self.assertEqual(out["source"], "query_page_day")
        self.assertEqual([r["label"] for r in out["rows"]], ["/j"])
        j = out["rows"][0]
        self.assertEqual((j["before"], j["clicks"], j["yoy"], j["status"]), (30, 10, -66.7, "critical"))
        self.assertEqual(j["top_queries"][0]["query"], "how to j")
        self.assertIn("query filters", out["notice"])

    def test_position_filter(self):
        for d, c in ((BEFORE, 30), (LAST, 10), (YOY, 30)):
            self.qp("/j", "how to j", d, c)
        for d, p in ((BEFORE, 3.0), (LAST, 15.0), (YOY, 4.0)):
            GscQueryDay.objects.create(site=self.site, date=d, query="how to j", clicks=1, impressions=10, position=p)
        out = R.decaying_pages(self.ctx("f=pos:top10"))
        self.assertEqual(out["source"], "query_page_day")
        j = next(r for r in out["rows"] if r["label"] == "/j")
        self.assertEqual((j["before"], j["clicks"], j["lost"], j["status"]), (30, 0, 30, "critical"))

    def test_priority_pages(self):
        ContentGroup.objects.create(site=self.site, name="Key", priority=True,
                                    rules=[{"field": "page", "op": "contains", "value": "/a"}])
        rows = R.decaying_pages(self.ctx())["rows"]
        self.assertTrue(next(r for r in rows if r["label"] == "/a")["priority"])
        self.assertFalse(next(r for r in rows if r["label"] == "/b")["priority"])
        out = R.decaying_pages(self.ctx("f=priority"))
        self.assertEqual([r["label"] for r in out["rows"]], ["/a"])

    def test_export_table(self):
        head, rows = R.export_rows(self.ctx(), "table")
        self.assertEqual(head, R.TABLE_HEADER)
        self.assertEqual(rows[0], [u("/d"), "Warning", 30, 100, -70.0, 50.0, None, 70])
        self.assertEqual(len(rows), 5)
        GscPageDay.objects.all().delete()
        self.assertEqual(R.export_rows(self.ctx(), "table")[1], [])


class HeatmapTests(Base):
    def setUp(self):
        super().setUp()
        self.pd("/a", FIRST, 1)
        for path, b, last, y in (("/a", 100, 40, 100), ("/g", 50, 60, 50)):
            self.pd(path, BEFORE, b, impressions=1000)
            self.pd(path, LAST, last, impressions=1000)
            self.pd(path, YOY, y, impressions=1000)
        for d, c in ((date(2026, 1, 31), 5), (date(2026, 2, 1), 7), (date(2026, 2, 28), 11), (date(2026, 3, 1), 13)):
            self.pd("/m", d, c, impressions=c * 10)

    def test_month_cells(self):
        out = R.heatmap(self.ctx())
        self.assertIsNone(out["unavailable"])
        starts = [b["start"] for b in out["buckets"]]
        self.assertEqual(len(starts), 16)
        rows = {r["label"]: r for r in out["rows"]}
        self.assertEqual([r["label"] for r in out["rows"]], ["/a", "/g", "/m"])
        a = rows["/a"]["values"]
        self.assertEqual((a[starts.index("2025-10-01")], a[starts.index("2026-08-01")],
                          a[starts.index("2026-10-01")]), (100, 100, 40))
        self.assertEqual(rows["/a"]["total"], 240)
        m = rows["/m"]["values"]
        self.assertEqual([m[starts.index(s)] for s in ("2026-01-01", "2026-02-01", "2026-03-01")], [5, 18, 13])
        self.assertTrue(rows["/a"]["decaying"])
        self.assertEqual(rows["/a"]["status"], "critical")
        self.assertFalse(rows["/g"]["decaying"])
        self.assertTrue(out["buckets"][-1]["partial"])
        self.assertEqual(out["max"], 100)
        self.assertTrue(out["params"]["ht_auto"])

    def test_week_cells(self):
        out = R.heatmap(self.ctx(), grain="week")
        starts = [b["start"] for b in out["buckets"]]
        m = next(r for r in out["rows"] if r["label"] == "/m")["values"]
        self.assertEqual(m[starts.index("2026-01-26")], 12)
        self.assertEqual(m[starts.index("2026-02-23")], 24)
        self.assertEqual(sum(m), 36)

    def test_metric_threshold_search(self):
        out = R.heatmap(self.ctx(), metric="impressions", threshold=500.0, search="/m")
        self.assertEqual(out["params"]["ht"], 500)
        self.assertFalse(out["params"]["ht_auto"])
        self.assertEqual(out["params"]["auto_ht"], R.heatmap(self.ctx(), metric="impressions")["params"]["ht"])
        self.assertEqual([r["label"] for r in out["rows"]], ["/m"])
        self.assertEqual(out["rows"][0]["total"], 360)
        self.assertEqual(out["max"], 1000)

    def test_clip_to_data_start(self):
        GscPageDay.objects.filter(date__lt=date(2026, 1, 1)).delete()
        out = R.heatmap(self.ctx(), months=16)
        self.assertEqual(out["buckets"][0]["start"], "2026-01-31")
        self.assertTrue(out["buckets"][0]["partial"])
        self.assertIn("Data starts on 31 Jan 2026.", out["warnings"])

    def test_months_param(self):
        out = R.heatmap(self.ctx(), months=3)
        self.assertEqual([b["label"] for b in out["buckets"]], ["Sep 26", "Oct 26", "Nov 26"])
        self.assertEqual([r["label"] for r in out["rows"]], ["/g", "/a"])

    def test_export_heatmap(self):
        head, rows = R.export_rows(self.ctx(), "heatmap", months=3)
        self.assertEqual(head, ["Page", "Sep 2026", "Oct 2026", "Nov 2026 (partial)", "Total"])
        self.assertEqual(rows[0], [u("/g"), 0, 60, 0, 60])


class QueryTests(Base):
    def setUp(self):
        super().setUp()
        self.pd("/a", FIRST, 1)
        self.pd("/a", LAST, 10)
        self.qp("/a", "old", FIRST, 0, impressions=1)
        for q, b, last in (("lost big", 20, 2), ("lost small", 5, 4), ("gained", 1, 9)):
            self.qp("/a", q, BEFORE, b)
            self.qp("/a", q, LAST, last)
        self.qp("/a", "lost big", YOY, 40)

    def test_two_months(self):
        out = R.page_queries(self.ctx(), u("/a"))
        self.assertEqual(out["vs"], "2mo")
        self.assertEqual([r["label"] for r in out["rows"]], ["lost big", "lost small", "gained"])
        big = out["rows"][0]
        self.assertEqual((big["prev"]["clicks"], big["cur"]["clicks"]), (20, 2))
        self.assertEqual(big["change"]["pct"], -90.0)
        self.assertEqual(out["totals"]["prev"]["clicks"], 26)
        self.assertEqual(out["page"]["label"], "/a")
        self.assertEqual(out["windows"]["prev"], {"start": "2026-07-15", "end": "2026-09-13"})

    def test_yoy_and_cell(self):
        out = R.page_queries(self.ctx(), u("/a"), vs="yoy")
        self.assertEqual(out["rows"][0]["prev"]["clicks"], 40)
        out = R.page_queries(self.ctx(), u("/a"), vs="cell", cell=(date(2026, 8, 1), date(2026, 8, 31)))
        self.assertEqual(out["vs"], "cell")
        self.assertEqual(out["windows"]["cur"], {"start": "2026-10-14", "end": "2026-11-13"})
        self.assertEqual(out["rows"][0]["prev"]["clicks"], 20)
        self.assertEqual(out["rows"][0]["cur"]["clicks"], 0)
        out = R.page_queries(self.ctx(), u("/a"), vs="cell", cell=(date(2026, 11, 1), THROUGH))
        self.assertEqual(out["vs"], "2mo")

    def test_no_yoy(self):
        GscQueryPageDay.objects.filter(date__lt=date(2026, 1, 1)).delete()
        out = R.page_queries(self.ctx(), u("/a"), vs="yoy")
        self.assertEqual(out["unavailable"]["code"], "no_yoy")

    def test_query_filter_and_limit(self):
        out = R.page_queries(self.ctx("f=query:contains:lost"), u("/a"), limit=1)
        self.assertEqual([r["label"] for r in out["rows"]], ["lost big"])
        self.assertEqual((out["total"], out["more"]), (2, 1))


class ApiTests(Base):
    def setUp(self):
        super().setUp()
        self.pd("/a", FIRST, 1)
        for d, c in ((BEFORE, 100), (LAST, 40), (YOY, 100)):
            self.pd("/a", d, c)
        self.qp("/a", "q", BEFORE, 30)

    def get(self, name, qs=""):
        return self.client.get(reverse(f"rt:api:{name}", args=[DOMAIN]) + qs)

    def test_logged_out(self):
        self.client.logout()
        for name in ("opps_decay", "opps_decay_heatmap", "opps_decay_queries", "opps_decay_export"):
            self.assertEqual(self.get(name).status_code, 401)

    def test_table(self):
        resp = self.get("opps_decay", "?status=critical&sort=lost&dir=desc")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["report"], "decay")
        self.assertEqual(body["rows"][0]["label"], "/a")
        self.assertEqual(body["params"], {"mc": 10, "status": "critical"})
        self.assertEqual(body["pagination"]["per"], 50)

    def test_bad_inputs(self):
        cases = [("opps_decay", "?status=bad"), ("opps_decay", "?mc=x"), ("opps_decay", "?sort=nope"),
                 ("opps_decay_heatmap", "?hn=5"), ("opps_decay_heatmap", "?hm=ctr"),
                 ("opps_decay_heatmap", "?ht=abc"), ("opps_decay_heatmap", "?hg=day"),
                 ("opps_decay_queries", ""), ("opps_decay_queries", f"?url={u('/a')}&vs=cell&cs=x&ce=2026-01-01"),
                 ("opps_decay_queries", f"?url={u('/a')}&vs=cell&cs=2026-02-01&ce=2026-01-01"),
                 ("opps_decay_export", "?part=chart")]
        for name, qs in cases:
            with self.subTest(name=name, qs=qs):
                resp = self.get(name, qs)
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.json()["error"]["code"], "bad_input")
        self.assertEqual(self.get("opps_decay_heatmap", "?ht=abc").json()["error"]["message"], "ht must be a number.")

    def test_bad_state(self):
        resp = self.get("opps_decay", "?f=cluster:999")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"]["code"], "bad_state")

    def test_heatmap_and_queries(self):
        body = self.get("opps_decay_heatmap", "?hm=impressions&hn=6&hg=week&ht=50&hs=/a&hp=1").json()
        self.assertEqual(body["params"]["hm"], "impressions")
        self.assertEqual(body["params"]["ht"], 50)
        self.assertEqual(body["rows"][0]["label"], "/a")
        body = self.get("opps_decay_queries", f"?url={u('/a')}&vs=cell&cs=2026-08-01&ce=2026-08-31").json()
        self.assertEqual(body["vs"], "cell")
        self.assertEqual(body["rows"][0]["label"], "q")

    def test_csv(self):
        resp = self.get("opps_decay_export")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(f'filename="{DOMAIN}-decay-table-{THROUGH}.csv"', resp["Content-Disposition"])
        rows = list(csv.reader(io.StringIO(resp.content.decode())))
        self.assertEqual(rows[0], R.TABLE_HEADER)
        self.assertEqual(rows[1], [u("/a"), "Critical", "40", "100", "-60", "-60", "-100", "60"])
        resp = self.get("opps_decay_export", "?part=heatmap&hn=3")
        rows = list(csv.reader(io.StringIO(resp.content.decode())))
        self.assertEqual(rows[0], ["Page", "Sep 2026", "Oct 2026", "Nov 2026 (partial)", "Total"])
        self.assertEqual(rows[1], [u("/a"), "0", "40", "0", "40"])

    def test_never_live(self):
        with mock.patch("tracker.sources.gsc_live.live_query", side_effect=AssertionError("live")):
            self.assertEqual(self.get("opps_decay", "?f=preset:paa").status_code, 200)
            self.assertEqual(self.get("opps_decay_heatmap", "?f=pos:top10").status_code, 200)

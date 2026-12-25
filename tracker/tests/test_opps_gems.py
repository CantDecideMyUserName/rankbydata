import csv
import io
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.cache import cache

from accounts.tests.fake import LoginMixin
from tracker.analytics.opps import gems as R
from tracker.analytics.opps import plan
from tracker.models import BingConnection, GscQueryDay, GscSiteDay, Site
from tracker.tests.test_mcp import DOMAIN, END
from tracker.tests.test_mcp_reports import P, Reports
from tracker.tests.test_opps_plan import HOST, THROUGH, Base

BEFORE = THROUGH - timedelta(days=31)
URL = "/api/s/trailpass.example/opps/gems/"
CSV = f"{URL}export.csv"


class Gems(Base):
    def setUp(self):
        super().setUp()
        # what the site has pages for
        self.seen("trail pass on snow", 5, 300, 4, "/trail-pass-on-snow")
        self.seen("trail pass on snow", 5, 200, 4, "/trail-pass-on-snow", day=BEFORE)

    # impressions now and before
    def rise(self, q, now, before=0, position=30, clicks=0, path="/trail-pass-on-snow"):
        self.seen(q, clicks, now, position, path)
        if before:
            self.seen(q, 0, before, position + 5, path, day=BEFORE)

    def gems(self, qs="range=28d", **kw):
        return R.gems(self.ctx(qs), **kw)

    def labels(self, qs="range=28d", **kw):
        return [r["label"] for r in self.gems(qs, **kw)["rows"]]


class RuleTests(Gems):
    def test_numbers_of_a_row(self):
        self.rise("tent repair fees", 90, 30, 24, clicks=2)
        out = self.gems()
        row = out["rows"][0]
        self.assertEqual((row["label"], row["cur"]["impressions"], row["prev"]["impressions"], row["gained"]),
                         ("tent repair fees", 90, 30, 60))
        self.assertEqual((row["cur"]["clicks"], row["cur"]["position"], row["query_count"]), (2, 24, 1))
        self.assertEqual(row["closest"], {"key": f"{HOST}/trail-pass-on-snow", "label": "/trail-pass-on-snow"})
        self.assertEqual(out["totals"], {"queries": 1, "new": 0, "clicks": 2, "impressions": 90, "before": 30,
                                         "gained": 60})

    def test_sorted_by_impressions_gained(self):
        self.rise("tent repair fees", 500, 480)
        self.rise("wild camping spots", 90, 30)
        self.rise("hiking boots cost", 70)
        self.assertEqual(self.labels(), ["hiking boots cost", "wild camping spots", "tent repair fees"])

    def test_new_queries_count_as_gaining(self):
        self.rise("hiking boots cost", 70)
        out = self.gems()
        self.assertEqual((out["totals"]["new"], out["rows"][0]["prev"]["impressions"], out["rows"][0]["gained"]),
                         (1, 0, 70))

    def test_no_rise_is_left_out(self):
        self.rise("tent repair fees", 60, 60)
        self.rise("wild camping spots", 60, 90)
        self.assertEqual(self.labels(), [])

    def test_small_numbers_are_left_out(self):
        self.rise("tent repair fees", 3, 1)
        self.rise("wild camping spots", 19)
        self.rise("hiking boots cost", 20)
        self.assertEqual(self.labels(), ["hiking boots cost"])
        self.assertEqual(len(self.labels(mi=10)), 2)

    def test_a_page_that_answers_it_leaves_it_out(self):
        # in an address, then in a ranking query
        self.rise("snow trail pass", 90, 30, 25)
        self.seen("wild camping spots", 3, 60, 5, "/guide")
        self.rise("wild spots", 90, 30, 25)
        self.assertEqual(self.labels(), [])

    def test_first_page_is_left_out(self):
        self.rise("tent repair fees", 90, 30, 9)
        self.assertEqual(self.labels(pmin=1), [])

    def test_same_queries_as_the_to_do_list(self):
        for q in ("tent repair fees", "wild camping spots", "hiking boots cost", "snow trail pass"):
            self.rise(q, 150, 30)
        gaps = {r["query"] for g in plan.find(self.ctx())["gaps"] for r in g}
        listed = {q["label"] for r in self.gems()["rows"] for q in r["queries"]}
        self.assertEqual(len(listed), 3)
        self.assertEqual(listed, gaps)

    def test_no_closest_page(self):
        self.seen("hiking boots cost", 0, 70, 30)
        self.assertIsNone(self.gems()["rows"][0]["closest"])

    def test_noise_and_brand_words(self):
        self.site.brand_keywords = "deskco"
        self.site.save()
        for q in ("deskco login", "tent fees 2019", "site:example.org tent", "hiking boots reddit",
                  "hiking boots cost"):
            self.rise(q, 90, 30)
        out = self.gems()
        self.assertEqual([r["label"] for r in out["rows"]], ["hiking boots cost"])
        self.assertEqual(out["hidden"]["total"], 4)
        self.assertEqual(self.gems(noise=True)["totals"]["queries"], 5)

    def test_the_same_topic_shares_a_row(self):
        self.rise("tent repair fees", 90, 30, 20)
        self.rise("fees of tent repair", 40, 10, 40)
        self.rise("hiking boots cost", 70)
        out = self.gems()
        row = next(r for r in out["rows"] if r["query_count"] == 2)
        self.assertEqual((row["label"], row["cur"]["impressions"], row["prev"]["impressions"], row["gained"]),
                         ("tent repair fees", 130, 40, 90))
        self.assertAlmostEqual(row["cur"]["position"], (90 * 20 + 40 * 40) / 130, 1)
        self.assertEqual([q["cur"]["impressions"] for q in row["queries"]], [90, 40])
        self.assertEqual((len(out["rows"]), out["totals"]["queries"]), (2, 3))


class ViewTests(Gems):
    def setUp(self):
        super().setUp()
        self.rise("tent repair fees", 90, 30, 14, clicks=1)
        self.rise("wild camping spots", 200, 190, 45)
        self.rise("hiking boots cost", 70, 0, 28)

    def test_position_range(self):
        self.assertEqual(self.labels(pmax=20), ["tent repair fees"])
        self.assertEqual(self.labels(pmin=20, pmax=50), ["hiking boots cost", "wild camping spots"])

    def test_sort_search_and_pages(self):
        self.assertEqual(self.labels(sort="impressions", desc=True)[0], "wild camping spots")
        self.assertEqual(self.labels(sort="position", desc=False)[0], "tent repair fees")
        self.assertEqual(self.labels(sort="label", desc=False)[0], "hiking boots cost")
        self.assertEqual(self.labels(search="BOOTS"), ["hiking boots cost"])
        out = self.gems(per=2, page=2)
        self.assertEqual(([r["label"] for r in out["rows"]], out["pagination"]["total"]), (["wild camping spots"], 3))
        self.assertEqual(out["totals"]["queries"], 3)

    def test_filters_only_make_the_list_shorter(self):
        self.assertEqual(self.labels("range=28d&f=query:contains:camping"), ["wild camping spots"])
        self.rise("snow trail pass", 90, 30, 25, path="/other")
        # the page for it is filtered out
        self.assertEqual(self.labels("range=28d&f=page:contains:other"), [])

    def test_comparison_off(self):
        out = self.gems("range=28d&cmp=off")
        self.assertEqual((out["unavailable"]["code"], out["unavailable"]["message"]),
                         ("no_comparison", "This report is only available when a comparison period is selected."))
        self.assertFalse(out.get("rows"))

    def test_no_earlier_data(self):
        GscSiteDay.objects.filter(date__lt=THROUGH - timedelta(days=40)).delete()
        cache.clear()
        out = self.gems()
        self.assertEqual(out["unavailable"]["code"], "no_comparison")
        self.assertIn("before the first day of data", out["unavailable"]["message"])
        self.assertEqual(R.export_rows(self.ctx())[1], [])

    def test_other_search_types(self):
        self.assertTrue(self.gems("range=28d&type=image")["unavailable"])


class AccessTests(LoginMixin, Gems):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.log_in_as("walker@example.com")
        self.me = User.objects.get(username="walker@example.com")
        Site.objects.update(bing_conn=BingConnection.objects.create(owner=self.me, secret="x"))
        self.rise("tent repair fees", 90, 30, 24, clicks=2)
        self.rise("fees of tent repair", 40, 10, 40)
        self.rise("hiking boots cost", 70)

    def test_api(self):
        got = self.client.get(URL, {"range": "28d"}).json()
        self.assertEqual([r["label"] for r in got["rows"]], ["tent repair fees", "hiking boots cost"])
        self.assertEqual(got["params"], {"pmin": 10, "pmax": 100, "mi": 20})
        self.assertEqual(len(self.client.get(URL, {"range": "28d", "mi": 80}).json()["rows"]), 1)
        self.assertEqual(self.client.get(URL, {"mi": "x"}).status_code, 400)

    def test_csv(self):
        r = self.client.get(CSV, {"range": "28d"})
        self.assertIn("hidden-gems", r["Content-Disposition"])
        body = b"".join(r.streaming_content) if r.streaming else r.content
        rows = list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))
        page = f"{HOST}/trail-pass-on-snow"
        self.assertEqual(rows, [
            R.EXPORT_HEADER,
            ["tent repair fees", "90", "30", "60", "2", "24.0", page, ""],
            ["fees of tent repair", "40", "10", "30", "0", "40.0", page, "tent repair fees"],
            ["hiking boots cost", "70", "0", "70", "0", "30.0", page, ""],
        ])

    def test_page_opens(self):
        self.assertEqual(self.client.get("/trailpass.example/opportunities/gems/").status_code, 200)

    def test_other_people_get_nothing(self):
        self.client.logout()
        for url in (URL, CSV):
            self.assertEqual(self.client.get(url).status_code, 401)
        self.log_in_as("other@example.com")
        for url in (URL, CSV):
            self.assertEqual(self.client.get(url).status_code, 404)


class McpTests(Reports):
    def setUp(self):
        super().setUp()
        for q, now, before in (("tent repair fees", 90, 30), ("hiking boots cost", 70, 0)):
            for days, n in ((3, now), (31, before)):
                if n:
                    GscQueryDay.objects.create(site=self.site, date=END - timedelta(days=days), query=q, clicks=0,
                                               impressions=n, position=30)

    def test_report_matches_the_api(self):
        got = self.ok("get_opportunity_report", domain=DOMAIN, report="hidden_gems", **P)
        api = self.api("opps_gems", DOMAIN, **{"range": "custom", **P, "per": 500})
        self.assertEqual([(r["label"], r["gained"]) for r in got["rows"]],
                         [("hiking boots cost", 70), ("tent repair fees", 60)])
        self.assertEqual([r["label"] for r in got["rows"]], [r["label"] for r in api["rows"]])
        self.assertEqual((got["total"], got["totals"]), (2, api["totals"]))
        part = self.ok("get_opportunity_report", domain=DOMAIN, report="hidden_gems", limit=1, offset=1, **P)
        self.assertEqual([r["label"] for r in part["rows"]], ["tent repair fees"])

    def test_summary(self):
        got = self.ok("get_opportunities", domain=DOMAIN, reports=["hidden_gems"], **P)["hidden_gems"]
        row = got["rows"][1]
        self.assertEqual((row["query"], row["impressions"], row["impressions_before"], row["gained"], row["queries"]),
                         ("tent repair fees", 90, 30, 60, ["tent repair fees"]))
        self.assertIsNone(got["unavailable"])

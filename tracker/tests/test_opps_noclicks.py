import csv
import io
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.http import QueryDict

from accounts.tests.fake import LoginMixin
from tracker.analytics.context import build_context
from tracker.analytics.opps import benchmark as B
from tracker.analytics.opps import ctr, plan
from tracker.analytics.opps import noclicks as N
from tracker.analytics.state import parse_state
from tracker.models import BingConnection, GscQueryDay, GscQueryPageDay, GscSiteDay, Site
from tracker.tests import test_mcp
from tracker.tests.test_opps_plan import DOMAIN, HOST, THROUGH, Base

URL = f"/api/s/{DOMAIN}/opps/noclicks/"
BEFORE = THROUGH - timedelta(days=30)


class RuleTests(Base):
    def report(self, qs="range=28d&cmp=off", **kwargs):
        return N.no_clicks(self.ctx(qs), **kwargs)

    def keys(self, qs="range=28d&cmp=off", **kwargs):
        return [r["key"] for r in self.report(qs, **kwargs)["rows"]]

    def row(self, query, **kwargs):
        return next(r for r in self.report(**kwargs)["rows"] if r["key"] == query)

    def test_one_click_takes_a_query_out(self):
        self.seen("trail pass on boats", 0, 500, 5, "/boats")
        self.seen("trail pass on farms", 1, 500, 5, "/farms")
        self.seen("trail pass on barns", 0, 500, 5, "/barns", day=THROUGH)
        self.seen("trail pass on barns", 1, 5, 5, "/barns", day=THROUGH - timedelta(days=9))
        self.assertEqual(self.keys(), ["trail pass on boats"])
        self.assertEqual(self.keys(tab="normal"), [])

    def test_few_impressions_are_set_apart(self):
        # usual rate there 2.25%
        self.seen("trail pass on boats", 0, 156, 5, "/boats")
        self.seen("trail pass on farms", 0, 155, 5, "/farms")
        self.seen("trail pass on barns", 0, 19, 1, "/barns")
        out = self.report()
        self.assertEqual([(r["key"], r["missed"], r["status"]) for r in out["rows"]],
                         [("trail pass on boats", 4, "improve")])
        self.assertEqual((out["counts"], out["params"]["least"]), ({"improve": 1, "normal": 1}, plan.MIN_EXPECTED))
        self.assertEqual([(r["key"], r["missed"]) for r in self.report(tab="normal")["rows"]],
                         [("trail pass on farms", 3)])
        self.assertEqual(self.keys(mi=10), ["trail pass on boats", "trail pass on barns"])

    def test_missed_clicks_match_the_click_rate_report(self):
        for n, pos in enumerate((1.2, 3.4, 6.5, 9.9)):
            self.seen(f"trail pass on boats {n}", 0, 900, pos, "/boats")
        ctx = self.ctx("range=28d&cmp=off")
        other = {r["key"]: (r["expected"], r["missed"]) for r in ctr.ctr_report(ctx)["rows"]}
        mine = {r["key"]: (r["expected"], r["missed"]) for r in N.no_clicks(ctx)["rows"]}
        self.assertEqual(len(mine), 4)
        self.assertEqual({k: other[k] for k in mine}, mine)

    def test_sorted_by_impressions_with_totals(self):
        self.seen("trail pass on boats", 0, 400, 5, "/boats")
        self.seen("trail pass on farms", 0, 900, 11, "/farms")
        self.seen("trail pass on barns", 0, 600, 2, "/barns")
        out = self.report()
        self.assertEqual([r["key"] for r in out["rows"]], [f"trail pass on {x}" for x in ("farms", "barns", "boats")])
        want = sum(ctr.whole(i * B.CTR[p]) for i, p in ((400, 5), (900, 11), (600, 2)))
        self.assertEqual(out["summary"], {"queries": 3, "impressions": 1900, "page_one": 2, "missed": want})
        self.assertEqual(self.keys(sort="position"), [f"trail pass on {x}" for x in ("barns", "boats", "farms")])
        self.assertEqual(self.keys(search="FARM"), ["trail pass on farms"])
        self.assertEqual(self.keys(pmin=1, pmax=10), ["trail pass on barns", "trail pass on boats"])
        self.assertEqual(self.report(page=2, per=2)["pagination"], {"page": 2, "per": 2, "pages": 2, "total": 3})

    def test_past_position_20_is_never_a_problem(self):
        self.seen("trail pass on boats", 0, 9000, 34, "/boats")
        self.assertEqual(self.report()["counts"], {"improve": 0, "normal": 0})
        out = self.report(pmax=100, tab="normal")
        row = out["rows"][0]
        self.assertEqual((row["key"], row["expected"], row["missed"]), ("trail pass on boats", None, None))
        self.assertEqual(out["summary"], {"queries": 0, "impressions": 0, "page_one": 0, "missed": 0})

    def test_the_page_seen_most(self):
        self.seen("trail pass on boats", 0, 500, 5)
        for path, i in (("/a", 200), ("/boats#tax", 150), ("/boats", 100)):
            self.seen("trail pass on boats", 0, i, 5, path, total=False)
        self.assertEqual(self.row("trail pass on boats")["page"], {"key": f"{HOST}/boats", "label": "/boats"})

    def test_what_to_do(self):
        self.seen("snow refund", 0, 500, 2, "/snow")
        self.seen("trail pass on boats", 0, 900, 5, "/fees")
        self.seen("trail pass on farms", 0, 900, 8, "/fees")
        self.seen("trail pass on barns", 0, 900, 8, "/trail-pass-barns")
        self.seen("trail pass on castles", 0, 900, 15, "/fees")
        got = {r["key"]: r["todo"] for r in self.report()["rows"]}
        self.assertEqual({k: v["kind"] for k, v in got.items()}, {
            "snow refund": "ctr", "trail pass on boats": "ctr", "trail pass on farms": "striking",
            "trail pass on barns": "striking", "trail pass on castles": "new"})
        self.assertIn(N.ON_TOP, got["snow refund"]["text"])
        self.assertEqual(got["trail pass on boats"]["text"],
                         'Use the words of "trail pass on boats", and say what the page gives.')
        self.assertEqual(got["trail pass on farms"]["text"],
                         'Add a heading and a direct answer for "trail pass on farms".')
        self.assertEqual(got["trail pass on barns"]["text"], N.NAMED)
        self.assertTrue(got["trail pass on castles"]["text"].startswith('Cover "trail pass on castles" on one page'))
        self.seen("river level form", 0, 30, 2, "/snow")
        self.seen("river level map", 0, 30, 9, "/snow")
        few = {r["key"]: r["todo"] for r in self.report(tab="normal")["rows"]}
        self.assertEqual({k: v["label"] for k, v in few.items()},
                         {"river level form": "Keep title", "river level map": "Rank higher"})
        self.assertEqual(few["river level map"]["text"], ctr.HINTS[("in_line", "first")])

    def test_a_filter_does_not_hide_the_page_that_answers(self):
        self.seen("buy castles", 2, 90, 3, "/fees")
        self.seen("trail pass on castles", 0, 900, 15, "/fees")
        for qs in ("range=28d&cmp=off", "range=28d&cmp=off&f=query:contains:pass"):
            self.assertEqual(self.report(qs)["rows"][0]["todo"]["kind"], "striking", qs)

    def test_noise_is_left_out_and_can_be_shown(self):
        self.seen("trail pass rates 2019", 0, 900, 5, "/rates")
        out = self.report()
        self.assertEqual((out["rows"], out["hidden"]["total"]), ([], 1))
        self.assertEqual(out["hidden"]["reasons"][0]["key"], "year")
        self.assertEqual(self.keys(noise=True), ["trail pass rates 2019"])

    def test_change_against_the_compared_dates(self):
        self.seen("trail pass on boats", 0, 500, 5, "/boats")
        self.seen("trail pass on boats", 3, 400, 6, "/boats", day=BEFORE)
        self.seen("trail pass on farms", 0, 300, 5, "/farms")
        rows = {r["key"]: r for r in self.report("range=28d&cmp=prev")["rows"]}
        self.assertEqual(rows["trail pass on boats"]["prev"]["impressions"], 400)
        self.assertEqual(rows["trail pass on boats"]["change"], {"abs": 100, "pct": 25.0, "better": True, "new": False})
        self.assertTrue(rows["trail pass on farms"]["change"]["new"])

    def test_no_comparison(self):
        self.seen("trail pass on boats", 0, 500, 5, "/boats")
        row = self.row("trail pass on boats")
        self.assertEqual((row["prev"], row["change"], row["cur"]["impressions"]), (None, None, 500))
        site = Site.objects.create(name="New", domain="new.example", gsc_property="sc-domain:new.example")
        GscSiteDay.objects.create(site=site, date=THROUGH, clicks=0, impressions=900, position=5)
        GscQueryDay.objects.create(site=site, date=THROUGH, query="blue paint", clicks=0, impressions=900, position=5)
        GscQueryPageDay.objects.create(site=site, date=THROUGH, query="blue paint", page="https://new.example/",
                                       clicks=0, impressions=900, position=5)
        ctx = build_context(site, parse_state(QueryDict("range=28d&cmp=prev")), user=self.user)
        row = N.no_clicks(ctx)["rows"][0]
        self.assertEqual((row["prev"]["impressions"], row["change"]["pct"], row["change"]["new"]), (0, None, True))
        self.assertEqual(list(N.export_rows(ctx)[1])[0][3], None)

    def test_a_site_without_data(self):
        site = Site.objects.create(name="Empty", domain="empty.example", gsc_property="sc-domain:empty.example")
        out = N.no_clicks(build_context(site, parse_state(QueryDict("range=28d")), user=self.user))
        self.assertEqual((out["rows"], out["counts"]), ([], {"improve": 0, "normal": 0}))

    def test_only_web_search(self):
        self.assertEqual(self.report("range=28d&type=image")["unavailable"]["code"], "non_web")


class ApiTests(LoginMixin, Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.log_in_as("walker@example.com")
        me = User.objects.get(username="walker@example.com")
        Site.objects.update(bing_conn=BingConnection.objects.create(owner=me, secret="x"))
        self.seen("trail pass on boats", 0, 500, 5, "/boats")
        self.seen("trail pass on farms", 0, 900, 8, "/farms")
        self.seen("trail pass on barns", 0, 30, 8, "/barns")

    def test_page_and_report(self):
        self.assertEqual(self.client.get(f"/{DOMAIN}/opportunities/noclicks/").status_code, 200)
        got = self.client.get(URL).json()
        self.assertEqual([r["key"] for r in got["rows"]], ["trail pass on farms", "trail pass on boats"])
        self.assertEqual(self.client.get(URL, {"tab": "normal"}).json()["rows"][0]["key"], "trail pass on barns")
        for bad in ({"tab": "x"}, {"sort": "clicks"}, {"pmin": "x"}, {"mi": "x"}):
            self.assertEqual(self.client.get(URL, bad).status_code, 400, bad)

    def test_csv_has_the_rows_on_screen(self):
        res = self.client.get(f"{URL}export.csv", {"sort": "position", "range": "28d"})
        self.assertEqual(res["Content-Type"], "text/csv; charset=utf-8")
        head, *rows = csv.reader(io.StringIO(res.content.decode()))
        self.assertEqual(head, N.EXPORT_HEADER)
        screen = self.client.get(URL, {"sort": "position"}).json()["rows"]
        self.assertEqual([(r[0], r[1], int(r[2]), float(r[4]), int(r[6]), r[7], r[8]) for r in rows],
                         [(r["key"], r["page"]["key"], r["cur"]["impressions"], r["cur"]["position"], r["missed"],
                           r["todo"]["label"], r["todo"]["text"]) for r in screen])
        few = self.client.get(f"{URL}export.csv", {"tab": "normal", "search": "barn"}).content.decode()
        self.assertEqual(len(few.strip().splitlines()), 2)

    def test_other_people_get_nothing(self):
        self.client.logout()
        self.assertEqual(self.client.get(URL).status_code, 401)
        self.log_in_as("other@example.com")
        for url in (URL, f"{URL}export.csv", f"/{DOMAIN}/opportunities/noclicks/"):
            self.assertEqual(self.client.get(url).status_code, 404, url)


class McpTests(test_mcp.Base):
    def test_report_for_ai_apps(self):
        for n, i in enumerate((900, 700, 500)):
            GscQueryDay.objects.create(site=self.site, date=test_mcp.END, query=f"trail pass on boats {n}", clicks=0,
                                       impressions=i, position=5)
        GscQueryPageDay.objects.bulk_create(GscQueryPageDay(
            site=self.site, date=test_mcp.END - timedelta(days=n), query="trail pass on boats 0", clicks=0,
            page=f"https://{test_mcp.DOMAIN}/boats", impressions=900 if not n else 0, position=5) for n in (0, 59))
        args = {"domain": test_mcp.DOMAIN, "report": "no_clicks", "start": "2026-10-17", "end": "2026-11-13"}
        res = self.ok("get_opportunity_report", **args)
        self.assertEqual((res["report"], res["total"]), ("no_clicks", 3))
        first = res["rows"][0]
        self.assertEqual((first["key"], first["page"]["label"], first["todo"]["label"]),
                         ("trail pass on boats 0", "/boats", "Rewrite title"))
        self.assertNotIn("serp", first)
        part = self.ok("get_opportunity_report", limit=1, offset=1, **args)["rows"]
        self.assertEqual(part, res["rows"][1:2])

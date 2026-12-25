import itertools
import json
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from tracker.mcp import tools
from tracker.models import (
    AiSetupRun, AlertEvent, BingConnection, BingPageWeek, BingQueryWeek, BingSiteDay, GoogleConnection,
    GoogleUpdate, IndexPage, IndexSitemap, SavedFilter, Site, SyncRun,
)
from tracker.tests.test_ga4 import TOTALS, FakeGA4
from tracker.tests.test_ga4 import seed as seed_ga4
from tracker.tests.test_mcp import DOMAIN, END, Base, seed

P = {"start": "2026-10-17", "end": "2026-11-13"}
MULTI = "multi.example"
LONG = "long.example"
NOPE = "nope.example"
GONE = f"Site not found: {NOPE}. Call get_sites for domains."
G_SECRET, B_SECRET, D_SECRET = "SECRET-GOOGLE-8841", "SECRET-BING-5527", "sk-deepseek-SECRET-3390"
REPORT_TOOLS = {
    "get_report", "get_comparison", "get_sites_overview", "get_opportunity_report", "get_indexing_report",
    "list_sitemaps", "list_google_updates", "get_site_settings", "preview_rules", "list_saved_filters",
    "list_alert_events", "get_email_prefs", "list_ai_runs", "get_ai_run", "list_setup_sites",
}


def fake_live_fetch(prop, start, end, dims, **kw):
    # no network: every query on every page
    host = prop.split(":", 1)[-1].strip("/").split("//")[-1]
    values = {"date": [start.isoformat()], "page": [f"https://{host}/p{n}" for n in range(8)]}
    for combo in itertools.product(*(values.get(d, [f"{d} {n}" for n in range(8)]) for d in dims)):
        n = sum(int(k[-1]) for k in combo if k[-1].isdigit())
        yield {"keys": list(combo), "clicks": 40 - n, "impressions": 400 + 10 * n, "position": 3.0 + n / 4}


class Reports(Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        live = mock.patch("tracker.sources.gsc.fetch", fake_live_fetch)
        live.start()
        self.addCleanup(live.stop)
        self.multi = Site.objects.create(name="Multi", domain=MULTI, gsc_property=f"sc-domain:{MULTI}",
                                         bing_site_url=f"https://{MULTI}/", ga4_property="properties/1")
        seed_ga4(self.multi)
        weeks = [END - timedelta(weeks=n) for n in range(8, -1, -1)]
        d = weeks[0] - timedelta(days=7)
        while d <= END:
            BingSiteDay.objects.create(site=self.multi, date=d, clicks=20, impressions=400)
            d += timedelta(days=1)
        for k, w in enumerate(weeks):
            BingQueryWeek.objects.create(site=self.multi, week=w, query="trail pass", clicks=10 + k,
                                         impressions=100, position=2)
            BingPageWeek.objects.create(site=self.multi, week=w, page=f"https://{MULTI}/a", clicks=10 + k,
                                        impressions=100, position=2)
        fake = FakeGA4()
        fake.replies[()] = lambda name, r, body: [((), TOTALS[name])]
        patch = mock.patch("tracker.sources.google.post", fake)
        patch.start()
        self.addCleanup(patch.stop)
        self.web = Client()
        self.web.force_login(self.user)

    def api(self, name, *args, **params):
        r = self.web.get(reverse(f"rt:api:{name}", args=args), params)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def long_site(self):
        site = Site.objects.create(name="Long", domain=LONG, gsc_property=f"sc-domain:{LONG}")
        seed(site, days=200)
        return site


class ListingTests(Reports):
    def test_listed_for_read_key(self):
        names = {t["name"] for t in self.rpc("tools/list")["result"]["tools"]}
        self.assertLessEqual(REPORT_TOOLS, names)
        for name in REPORT_TOOLS:
            self.assertEqual(tools.TOOLS[name]["level"], "read")
            self.assertFalse(tools.TOOLS[name]["write"])

    def test_unknown_argument_is_one_line(self):
        for name in REPORT_TOOLS:
            text = self.err(name, bogus=1, **({"domain": DOMAIN} if "domain" in
                                              tools.TOOLS[name]["inputSchema"]["properties"] else {}))
            self.assertEqual(text, "Unknown argument bogus.", name)

    def test_unknown_domain(self):
        calls = {"get_report": {"report": "queries"}, "get_comparison": {}, "get_opportunity_report":
                 {"report": "striking"}, "get_indexing_report": {"report": "summary"}, "list_sitemaps": {},
                 "list_google_updates": {}, "get_site_settings": {}, "list_saved_filters": {},
                 "preview_rules": {"kind": "groups", "rules": [{"field": "page", "op": "contains", "value": "/"}]},
                 "list_alert_events": {}, "list_ai_runs": {}, "get_ai_run": {"run_id": 1}}
        for name, extra in calls.items():
            self.assertEqual(self.err(name, domain=NOPE, **extra), GONE, name)


class ReportTests(Reports):
    def test_google_tables_match_api(self):
        for section in ("queries", "pages", "groups", "devices", "countries"):
            res = self.ok("get_report", domain=DOMAIN, report=section, **P)
            api = self.api("expand", DOMAIN, section, **{"range": "custom", **P, "per": 500})
            rows = api["rows"][:100]
            self.assertEqual([r["label"] for r in res["rows"]], [r["label"] for r in rows], section)
            self.assertEqual([r["clicks"] for r in res["rows"]], [r["cur"]["clicks"] for r in rows])
            self.assertEqual(res["total_rows"], api["total_rows"])

    def test_paging_and_sort(self):
        full = self.ok("get_report", domain=DOMAIN, report="queries", **P)["rows"]
        one = self.ok("get_report", domain=DOMAIN, report="queries", limit=1, offset=1, **P)
        self.assertEqual(one["rows"], full[1:2])
        asc = self.ok("get_report", domain=DOMAIN, report="queries", sort="label", **P)["rows"]
        self.assertEqual({r["label"] for r in asc}, {r["label"] for r in full})
        past = self.ok("get_report", domain=DOMAIN, report="queries", offset=50, **P)
        self.assertEqual(past["rows"], [])

    def test_chart_matches_api(self):
        res = self.ok("get_report", domain=DOMAIN, report="chart", **P)
        api = self.api("chart", DOMAIN, **{"range": "custom", **P})
        self.assertEqual(res["totals"]["clicks"], api["totals"]["cur"]["clicks"])
        self.assertEqual(len(res["rows"]), len(api["buckets"]))
        self.assertEqual(res["rows"][0]["date"], api["buckets"][0]["start"])

    def test_counting_and_new(self):
        res = self.ok("get_report", domain=DOMAIN, report="counting", **P)
        api = self.api("counting", DOMAIN, **{"range": "custom", **P})
        self.assertEqual(res["series"], api["series"])
        new = self.ok("get_report", domain=DOMAIN, report="new", kind="pages", **P)
        self.assertEqual(new["report"], "new")
        self.assertIn("rows", new)

    def test_filters_apply(self):
        res = self.ok("get_report", domain=DOMAIN, report="queries", filters=["query:contains:walking"], **P)
        self.assertEqual([r["label"] for r in res["rows"]], ["dog walking group trail pass"])

    def test_bing_matches_api(self):
        for section in ("queries", "pages"):
            res = self.ok("get_report", domain=MULTI, source="bing", report=section, **P)
            r = self.web.get(f"/api/s/{MULTI}/bing/expand/{section}/", {"range": "custom", **P, "per": 500})
            api = r.json()
            self.assertEqual([x["label"] for x in res["rows"]], [x["label"] for x in api["rows"]])
            self.assertEqual(res["rows"][0]["clicks"], api["rows"][0]["cur"]["clicks"])
        chart = self.ok("get_report", domain=MULTI, source="bing", report="chart", **P)
        self.assertEqual(chart["totals"]["clicks"], 560)

    def test_ga4_matches_api(self):
        for section in ("pages", "sources", "events", "notfound", "devices"):
            res = self.ok("get_report", domain=MULTI, source="ga4", report=section, **P)
            r = self.web.get(f"/api/s/{MULTI}/ga4/expand/{section}/", {"range": "custom", **P, "per": 500})
            api = r.json()
            self.assertEqual([x["label"] for x in res["rows"]], [x["label"] for x in api["rows"]], section)
        res = self.ok("get_report", domain=MULTI, source="ga4", report="pages", sort="sessions", **P)
        self.assertEqual(res["rows"][0]["sessions"], 1470)
        chart = self.ok("get_report", domain=MULTI, source="ga4", report="chart", **P)
        self.assertEqual(chart["totals"]["sessions"], 690)
        ai = self.ok("get_report", domain=MULTI, source="ga4", report="ai", **P)
        self.assertEqual(ai["assistants"], [{"id": "chatgpt", "label": "ChatGPT"}])

    def test_refuses_report_source_lacks(self):
        self.assertEqual(self.err("get_report", domain=MULTI, source="bing", report="sources"),
                         "bing has no report sources. Pick one of: chart, clusters, groups, queries, pages, "
                         "branded, counting, new, tracked.")
        self.assertTrue(self.err("get_report", domain=MULTI, source="google", report="events").startswith(
            "google has no report events. Pick one of:"))
        self.assertTrue(self.err("get_report", domain=MULTI, source="ga4", report="queries").startswith(
            "ga4 has no report queries."))

    def test_bad_input(self):
        self.assertIn("report must be one of", self.err("get_report", domain=DOMAIN, report="bogus"))
        self.assertEqual(self.err("get_report", domain=DOMAIN, report="queries", start="2026-10-17"),
                         "Send both start and end, or neither.")
        self.assertEqual(self.err("get_report", domain=DOMAIN, report="queries", sort="nope", **P),
                         "Unknown sort: nope.")
        ignored = self.ok("get_report", domain=DOMAIN, report="queries", filters=["bad"], **P)
        self.assertEqual(ignored["notes"], ["Filter ignored: bad"])
        self.assertEqual(self.err("get_report", domain=DOMAIN), "report is required.")

    def test_not_connected_is_one_line(self):
        text = self.err("get_report", domain=DOMAIN, source="ga4", report="chart", **P)
        self.assertNotIn("\n", text)


class CompareTests(Reports):
    SIDES = {"filters_a": ["query:contains:trail"], "filters_b": ["query:contains:walking"]}

    def test_summary_and_split_match_api(self):
        res = self.ok("get_comparison", domain=DOMAIN, **self.SIDES, **P)
        api = self.api("compare", DOMAIN, **{"range": "custom", **P, "f1": self.SIDES["filters_a"],
                                             "f2": self.SIDES["filters_b"]})
        self.assertEqual(res["labels"], api["labels"])
        self.assertNotIn("chips", res)
        split = self.ok("get_comparison", domain=DOMAIN, split="queries", **self.SIDES, **P)
        api = self.api("compare_split", DOMAIN, "queries", **{"range": "custom", **P, "f1": self.SIDES["filters_a"],
                                                              "f2": self.SIDES["filters_b"]})
        self.assertEqual([r["key"] for r in split["rows"]], [r["key"] for r in api["rows"]])

    def test_other_sources(self):
        res = self.ok("get_comparison", domain=MULTI, source="ga4", filters_a=["page:contains:/blog"],
                      filters_b=["page:contains:/calculators"], **P)
        self.assertEqual(res["source"], "ga4")

    def test_bad_input(self):
        self.assertEqual(self.err("get_comparison", domain=DOMAIN, **P), "Pick two filters to compare.")
        self.assertTrue(self.err("get_comparison", domain=DOMAIN, split="bogus", **self.SIDES, **P))


class OverviewTests(Reports):
    def test_matches_api(self):
        res = self.ok("get_sites_overview", **P)
        r = self.web.get(reverse("rt:api:overview_cards"), {"range": "custom", **P})
        api = {k: v for k, v in r.json().items() if k not in ("ok", "query")}
        self.assertEqual({k: v for k, v in res.items() if k != "meta"}, api)
        self.assertEqual(res["meta"]["through"], api["through"])

    def test_source_and_bad_input(self):
        self.assertEqual(self.ok("get_sites_overview", source="ga4", **P)["meta"]["source"], "ga4")
        self.assertEqual(self.err("get_sites_overview", start="2026-10-17"), "Send both start and end, or neither.")


class OpportunityTests(Reports):
    def test_striking_and_cannibal_match_api(self):
        res = self.ok("get_opportunity_report", domain=DOMAIN, report="striking", **P)
        api = self.api("opps_striking", DOMAIN, **{"range": "custom", **P, "per": 500})
        self.assertEqual([r["label"] for r in res["rows"]], [r["label"] for r in api["rows"]])
        self.assertEqual(res["total"], api["pagination"]["total"])
        self.assertEqual(res["report"], "striking")
        self.assertNotIn("serp", res["rows"][0])
        can = self.ok("get_opportunity_report", domain=DOMAIN, report="cannibalization", **P)
        api = self.api("opps_cannibal", DOMAIN, **{"range": "custom", **P, "per": 500})
        self.assertEqual(can["report"], "cannibalization")
        self.assertEqual([r["label"] for r in can["rows"]], [r["label"] for r in api["rows"]][:100])

    def test_paging(self):
        full = self.ok("get_opportunity_report", domain=DOMAIN, report="cannibalization", limit=1000, **P)["rows"]
        self.assertGreater(len(full), 5)
        part = self.ok("get_opportunity_report", domain=DOMAIN, report="cannibalization", limit=3, offset=2,
                       **P)["rows"]
        self.assertEqual(part, full[2:5])
        past = self.ok("get_opportunity_report", domain=DOMAIN, report="cannibalization", offset=99999, **P)
        self.assertEqual(past["rows"], [])

    def test_ctr_and_action(self):
        ctr = self.ok("get_opportunity_report", domain=DOMAIN, report="ctr", **P)
        api = self.api("opps_ctr", DOMAIN, **{"range": "custom", **P, "per": 500})
        self.assertEqual(len(ctr["rows"]), len(api["rows"]))
        act = self.ok("get_opportunity_report", domain=DOMAIN, report="action", **P)
        api = self.api("opps_action", DOMAIN, **{"range": "custom", **P, "per": 500})
        self.assertEqual([i["title"] for i in act["items"]], [i["title"] for i in api["items"]])
        low = self.ok("get_opportunity_report", domain=DOMAIN, report="action_lowvalue", **P)
        self.assertIn("groups", low)

    def test_decay_reports(self):
        site = self.long_site()
        p = {"start": "2026-10-17", "end": "2026-11-13"}
        table = self.ok("get_opportunity_report", domain=site.domain, report="decay", **p)
        api = self.api("opps_decay", site.domain, **{"range": "custom", **p, "per": 500})
        self.assertEqual([r["label"] for r in table["rows"]], [r["label"] for r in api["rows"]])
        heat = self.ok("get_opportunity_report", domain=site.domain, report="decay_heatmap", **p)
        api = self.api("opps_decay_heatmap", site.domain, **{"range": "custom", **p, "per": 500})
        self.assertEqual(len(heat["rows"]), len(api["rows"]))

    def test_decay_queries_passes_through(self):
        url = f"https://{DOMAIN}/"
        body = {"page": {"url": url}, "total": 3, "rows": [{"label": "a"}, {"label": "b", "serp": "x"}, {"label": "c"}]}
        with mock.patch("tracker.mcp.tools_reports.call", return_value=body) as m:
            res = self.ok("get_opportunity_report", domain=DOMAIN, report="decay_queries", url=url, limit=2,
                          offset=1, **P)
        params = m.call_args.kwargs["params"]
        self.assertEqual((params["url"], params["limit"]), (url, 3))
        self.assertEqual(res["rows"], [{"label": "b"}, {"label": "c"}])
        self.assertEqual(res["report"], "decay_queries")

    def test_bad_input(self):
        self.assertEqual(self.err("get_opportunity_report", domain=DOMAIN, report="decay_queries", **P),
                         "decay_queries needs url, a full page URL.")
        self.assertIn("report must be one of", self.err("get_opportunity_report", domain=DOMAIN, report="x"))
        self.assertTrue(self.err("get_opportunity_report", domain=DOMAIN, report="decay", **P))


class IndexingTests(Reports):
    def setUp(self):
        super().setUp()
        sm = IndexSitemap.objects.create(site=self.site, url=f"https://{DOMAIN}/sitemap.xml", origin="custom",
                                         url_count=2)
        for path in ("/", "/calculators/a"):
            IndexPage.objects.create(site=self.site, url=f"https://{DOMAIN}{path}", sitemap=sm,
                                     first_seen=timezone.now())

    def test_reports_match_api(self):
        self.assertEqual(self.ok("get_indexing_report", domain=DOMAIN, report="summary")["pages"],
                         self.api("indexing_summary", DOMAIN)["pages"])
        res = self.ok("get_indexing_report", domain=DOMAIN, report="pages")
        api = self.api("indexing_pages", DOMAIN, per=500)
        self.assertEqual([r["url"] for r in res["rows"]], [r["url"] for r in api["rows"]])
        self.assertEqual(res["total"], 2)
        one = self.ok("get_indexing_report", domain=DOMAIN, report="pages", limit=1, offset=1)
        self.assertEqual(one["rows"], res["rows"][1:2])
        found = self.ok("get_indexing_report", domain=DOMAIN, report="pages", url="calculators")
        self.assertEqual(len(found["rows"]), 1)
        pend = self.ok("get_indexing_report", domain=DOMAIN, report="pages", status="pending")
        self.assertEqual(pend["total"], 2)
        chart = self.ok("get_indexing_report", domain=DOMAIN, report="chart", range="7d")
        self.assertEqual(chart["range"], self.api("indexing_chart", DOMAIN, range="7d")["range"])
        mv = self.ok("get_indexing_report", domain=DOMAIN, report="movements")
        self.assertEqual(mv["total"], self.api("indexing_movements", DOMAIN)["pagination"]["total"])

    def test_history(self):
        url = f"https://{DOMAIN}/"
        res = self.ok("get_indexing_report", domain=DOMAIN, report="history", url=url)
        self.assertEqual(res["rows"], self.api("indexing_history", DOMAIN, url=url)["rows"])
        self.assertEqual(self.err("get_indexing_report", domain=DOMAIN, report="history"),
                         "history needs url, a full page URL.")
        self.assertEqual(self.err("get_indexing_report", domain=DOMAIN, report="history", url="https://x.test/"),
                         "This page is not tracked.")

    def test_bad_input(self):
        self.assertEqual(self.err("get_indexing_report", domain=DOMAIN, report="pages", status="bogus"),
                         "Unknown status.")
        self.assertIn("range must be one of", self.err("get_indexing_report", domain=DOMAIN, report="chart",
                                                       range="1y"))

    def test_sitemaps_match_api(self):
        res = self.ok("list_sitemaps", domain=DOMAIN)
        api = self.api("indexing_sitemaps", DOMAIN)
        self.assertEqual(res["items"], api["items"])
        self.assertEqual(res["mode"], "custom")


class SmallReportTests(Reports):
    def test_google_updates(self):
        GoogleUpdate.objects.create(external_id="u1", name="Core update", kind="core", start=date(2026, 11, 1),
                                    end=date(2026, 11, 10))
        res = self.ok("list_google_updates", **P)
        api = self.web.get(reverse("rt:api:google_updates"), P).json()
        self.assertEqual(res["updates"], api["items"])
        self.assertEqual(len(res["updates"]), 1)
        self.assertNotIn("markers", res)
        with_site = self.ok("list_google_updates", domain=DOMAIN, **P)
        api = self.api("markers", DOMAIN, **{"range": "custom", **P})
        self.assertEqual(with_site["markers"], {k: v for k, v in api.items() if k != "ok"})
        self.assertEqual(self.err("list_google_updates", start="2026-10-17"), "Send both start and end, or neither.")
        self.assertEqual(self.err("list_google_updates", domain=NOPE), GONE)

    def test_site_settings(self):
        for n in range(25):
            SyncRun.objects.create(site=self.site, source="gsc", dataset="core", rows=n, ok=True,
                                   start_date=date(2026, 11, 1), end_date=date(2026, 11, 2))
        res = self.ok("get_site_settings", domain=DOMAIN)
        self.assertEqual(set(res), {"domain", "brand", "tracking", "indexing", "alerts", "sharing", "data"})
        self.assertEqual(res["brand"], {k: v for k, v in self.api("settings_brand", DOMAIN).items() if k != "ok"})
        self.assertEqual(res["tracking"]["window_days"], self.api("tracking_settings", DOMAIN)["window_days"])
        self.assertEqual(res["indexing"], {k: v for k, v in self.api("indexing_settings", DOMAIN).items()
                                           if k != "ok"})
        self.assertEqual(res["alerts"]["setting"], self.api("alert_settings", DOMAIN)["setting"])
        self.assertIsNone(res["sharing"]["link"])
        data = res["data"]
        self.assertEqual((data["name"], data["gsc_property"], data["bing_site_url"], data["ga4_property"],
                          data["active"]), ("Trail Pass", f"sc-domain:{DOMAIN}", "", "", True))
        self.assertEqual(len(data["sync_runs"]), 20)
        self.assertEqual(set(data["sync_runs"][0]), {"source", "dataset", "started", "finished", "start_date",
                                                     "end_date", "rows", "ok", "error"})
        self.assertEqual(data["sync_runs"][0]["rows"], 24)
        only = self.ok("get_site_settings", domain=DOMAIN, sections=["brand", "data"])
        self.assertEqual(set(only), {"domain", "brand", "data"})
        self.assertIn("section items must be", self.err("get_site_settings", domain=DOMAIN, sections=["x"]).replace(
            "sections items must be", "section items must be"))

    def test_preview_rules(self):
        rules = [{"field": "page", "op": "contains", "value": "/calc"}]
        res = self.ok("preview_rules", domain=DOMAIN, kind="groups", rules=rules)
        r = self.web.post(reverse("rt:api:settings_preview", args=[DOMAIN]),
                          json.dumps({"kind": "group", "rules": rules}), content_type="application/json")
        api = {k: v for k, v in r.json().items() if k != "ok"}
        self.assertEqual({k: v for k, v in res.items() if k != "domain"}, api)
        self.assertEqual(res["matches"], 1)
        q = self.ok("preview_rules", domain=DOMAIN, kind="clusters",
                    rules=[{"field": "query", "op": "contains", "value": "trail"}])
        self.assertEqual(q["unit"], "queries")
        self.assertTrue(self.err("preview_rules", domain=DOMAIN, kind="groups",
                                 rules=[{"field": "page", "op": "regex", "value": "("}]))

    def test_saved_filters(self):
        SavedFilter.objects.create(user=self.user, site=self.site, name="Trail", params="f=query:contains:trail")
        SavedFilter.objects.create(user=self.user, site=None, name="All", params="f=priority")
        res = self.ok("list_saved_filters")
        api = self.web.get(reverse("rt:api:saved_filters")).json()
        self.assertEqual(res["items"], api["items"])
        self.assertEqual(len(res["items"]), 2)
        one = self.ok("list_saved_filters", domain=DOMAIN)
        self.assertEqual(one["items"], self.web.get(reverse("rt:api:saved_filters"), {"site": DOMAIN}).json()["items"])
        self.assertEqual(self.err("list_saved_filters", domain=NOPE), GONE)

    def test_alert_events(self):
        AlertEvent.objects.create(user=self.user, site=self.site, kind="site", key_hash="k", label="Site",
                                  metric="clicks", before=100, after=50, change_pct=-50,
                                  window_start=date(2026, 11, 1), window_end=date(2026, 11, 7))
        res = self.ok("list_alert_events", domain=DOMAIN)
        api = self.api("alert_events", DOMAIN)
        self.assertEqual(res["items"], api["items"])
        self.assertEqual(res["pagination"]["total"], 1)
        self.assertEqual(self.err("list_alert_events", domain=DOMAIN, page="x"), "page must be integer.")

    def test_email_prefs(self):
        res = self.ok("get_email_prefs")
        self.assertEqual(res, {k: v for k, v in self.web.get(reverse("rt:api:email_prefs")).json().items()
                               if k != "ok"})
        self.assertEqual(res["user"]["username"], "owner")

    def test_ai_runs(self):
        run = AiSetupRun.objects.create(site=self.site, user=self.user, kind="brand", status="done",
                                        output={"brand_keywords": ["trail"]})
        res = self.ok("list_ai_runs", domain=DOMAIN)
        api = self.api("ai_runs", DOMAIN)
        self.assertEqual((res["busy"], res["runs"]), (api["busy"], api["runs"]))
        self.assertEqual(res["runs"][0]["id"], run.pk)
        one = self.ok("get_ai_run", domain=DOMAIN, run_id=run.pk)
        self.assertEqual(one["run"], self.api("ai_run", DOMAIN, run.pk)["run"])
        self.assertEqual(one["run"]["output"], {"brand_keywords": ["trail"]})
        text = self.err("get_ai_run", domain=DOMAIN, run_id=9999)
        self.assertNotIn("\n", text)
        self.assertEqual(self.err("get_ai_run", domain=DOMAIN), "run_id is required.")

    def test_setup_sites(self):
        res = self.ok("list_setup_sites")
        api = self.web.get(reverse("rt:api:setup_sites")).json()
        self.assertEqual([s["domain"] for s in res["sites"]], [s["domain"] for s in api["sites"]])
        self.assertEqual(res["empty"], api["empty"])
        self.assertIn(DOMAIN, [s["domain"] for s in res["sites"]])
        self.assertEqual(set(res["sites"][0]), {"domain", "name"})


class SecretTests(Reports):
    def test_no_secret_in_any_result(self):
        owner = self.user
        GoogleConnection.objects.create(owner=owner, client_email="bot@x.iam.gserviceaccount.com", secret=G_SECRET)
        BingConnection.objects.create(owner=owner, name="Bing key", secret=B_SECRET)
        run = AiSetupRun.objects.create(site=self.site, user=owner, kind="brand", status="done")
        calls = [
            ("get_report", {"domain": DOMAIN, "report": "queries"}),
            ("get_report", {"domain": MULTI, "source": "bing", "report": "chart"}),
            ("get_report", {"domain": MULTI, "source": "ga4", "report": "pages"}),
            ("get_comparison", {"domain": DOMAIN, "filters_a": ["query:contains:a"], "filters_b": ["query:contains:b"]}),
            ("get_sites_overview", {}), ("get_opportunity_report", {"domain": DOMAIN, "report": "striking"}),
            ("get_indexing_report", {"domain": DOMAIN, "report": "summary"}), ("list_sitemaps", {"domain": DOMAIN}),
            ("list_google_updates", {"domain": DOMAIN}), ("get_site_settings", {"domain": DOMAIN}),
            ("get_site_settings", {"domain": MULTI}),
            ("preview_rules", {"domain": DOMAIN, "kind": "groups",
                               "rules": [{"field": "page", "op": "contains", "value": "/"}]}),
            ("list_saved_filters", {}), ("list_alert_events", {"domain": DOMAIN}), ("get_email_prefs", {}),
            ("list_ai_runs", {"domain": DOMAIN}), ("get_ai_run", {"domain": DOMAIN, "run_id": run.pk}),
            ("list_setup_sites", {}),
            ("get_report", {"domain": DOMAIN, "report": "bogus"}), ("get_ai_run", {"domain": DOMAIN, "run_id": 0}),
        ]
        with override_settings(DEEPSEEK_API_KEY=D_SECRET):
            texts = [json.dumps(self.tool(name, **args)) for name, args in calls]
            texts.append(json.dumps(self.tool("list_setup_sites")))
        for text in texts:
            for secret in (G_SECRET, B_SECRET, D_SECRET, self.raw, self.key.key_hash):
                self.assertNotIn(secret, text)
        self.assertEqual(len(texts), len(calls) + 1)

    def test_every_report_tool_is_exercised(self):
        used = {"get_report", "get_comparison", "get_sites_overview", "get_opportunity_report",
                "get_indexing_report", "list_sitemaps", "list_google_updates", "get_site_settings", "preview_rules",
                "list_saved_filters", "list_alert_events", "get_email_prefs", "list_ai_runs", "get_ai_run",
                "list_setup_sites"}
        self.assertEqual(used, REPORT_TOOLS)


class EdgeTests(Reports):
    def test_report_offset_past_end_is_empty(self):
        rows = [{"label": str(n)} for n in range(130)]

        def fake(request, view, method="GET", params=None, data=None, **kw):
            page = min(int(params.get("page", 1)), 1)
            return {"page": page, "pages": 1, "total_rows": 130, "rows": rows}

        with mock.patch("tracker.mcp.tools_reports.call", side_effect=fake):
            past = self.ok("get_report", domain=DOMAIN, report="queries", offset=600, **P)
            tail = self.ok("get_report", domain=DOMAIN, report="queries", offset=100, **P)
        self.assertEqual(past["rows"], [])
        self.assertEqual([r["label"] for r in tail["rows"]], [str(n) for n in range(100, 130)])

    def test_low_value_groups_merge_across_pages(self):
        pages = {
            1: {"pagination": {"page": 1, "pages": 2}, "groups": [
                {"id": 1, "name": "A", "count": 3, "pages": [{"u": 1}, {"u": 2}]}]},
            2: {"pagination": {"page": 2, "pages": 2}, "groups": [
                {"id": 1, "name": "A", "count": 3, "pages": [{"u": 3}]},
                {"id": 2, "name": "B", "count": 1, "pages": [{"u": 4}]}]},
        }
        with mock.patch("tracker.mcp.tools_reports.call", side_effect=lambda r, v, params=None, **kw:
                        dict(pages[params["lp"]])):
            out = self.ok("get_opportunity_report", domain=DOMAIN, report="action_lowvalue", **P)
            part = self.ok("get_opportunity_report", domain=DOMAIN, report="action_lowvalue", offset=1, limit=1,
                           **P)
        self.assertEqual(out["total"], 2)
        self.assertEqual([len(g["pages"]) for g in out["groups"]], [3, 1])
        self.assertEqual([g["name"] for g in part["groups"]], ["B"])

    def test_decay_queries_cap(self):
        text = self.err("get_opportunity_report", domain=DOMAIN, report="decay_queries", url=f"https://{DOMAIN}/",
                        limit=300, offset=400, **P)
        self.assertIn("up to 500 rows", text)

    def test_email_prefs_hide_other_users(self):
        from tracker.mcp import auth

        boss = User.objects.create_user("boss", password="pw-test-123", is_staff=True, is_superuser=True,
                                        email="boss@example.com")
        User.objects.create_user("other", email="other@example.com")
        _, raw = auth.new_key(boss, "Boss")
        self.assertIn("users", self.web_as(boss).get(reverse("rt:api:email_prefs")).json())
        res = self.ok("get_email_prefs", raw=raw)
        self.assertNotIn("users", res)
        self.assertNotIn("other@example.com", json.dumps(res))

    def web_as(self, user):
        c = Client()
        c.force_login(user)
        return c

import json
from datetime import date, datetime, time, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from competitors.models import Change, CheckRun, Competitor, MonitoredPage
from tracker.analytics import impact
from tracker.mcp import auth, server, tools
from tracker.models import (
    ApiKey, ContentGroup, GscPageDay, GscQueryDay, GscSiteDay, IndexSetting, Note, Portfolio, SiteMigration, Site,
    TopicCluster, UserSitePref,
)

DOMAIN = "mypassdesk.example"
OTHER = "tentdesk.example"
END = date(2026, 11, 13)
CONTRACT_TOOLS = {
    "get_sites", "get_search_traffic", "list_queries", "list_pages", "get_discover_traffic",
    "get_site_timeline", "create_note", "update_note", "delete_note",
    "get_index_totals", "list_index_status", "get_site_setup", "start_ai_setup", "list_sections",
    "list_topics", "create_section", "create_topic", "update_section",
    "update_topic", "delete_section", "delete_topic", "rank_groups_with_ai",
    "get_portfolios", "get_portfolio_report", "add_portfolio", "add_to_portfolio",
    "take_from_portfolio", "remove_portfolio",
}


def seed(site, days=60):
    s, q, p = [], [], []
    for n in range(days):
        d = END - timedelta(days=n)
        s.append(GscSiteDay(site=site, date=d, clicks=40, impressions=900, position=8.0))
        for text, c in (("trail pass calculator", 20), ("dog walking group trail pass", 10), ("mypassdesk", 5)):
            q.append(GscQueryDay(site=site, date=d, query=text, clicks=c, impressions=300, position=5.0))
        for path, c in (("/", 25), ("/calculators/a", 15)):
            p.append(GscPageDay(site=site, date=d, page=f"https://{site.domain}{path}", clicks=c, impressions=400,
                                position=6.0))
    GscSiteDay.objects.bulk_create(s)
    GscQueryDay.objects.bulk_create(q)
    GscPageDay.objects.bulk_create(p)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.site = Site.objects.create(name="Trail Pass", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}",
                                        brand_keywords="mypassdesk")
        self.other = Site.objects.create(name="Tents", domain=OTHER, gsc_property=f"sc-domain:{OTHER}")
        seed(self.site)
        self.user = User.objects.create_user("owner", password="pw-test-123", email="o@example.com", is_staff=True)
        self.key, self.raw = auth.new_key(self.user, "Reader")
        self.wkey, self.wraw = auth.new_key(self.user, "Writer", can_write=True)
        self.c = Client()

    def post(self, msg, raw=None, **headers):
        raw = self.raw if raw is None else raw
        if raw:
            headers["HTTP_AUTHORIZATION"] = f"Bearer {raw}"
        data = msg if isinstance(msg, str) else json.dumps(msg)
        return self.c.post("/mcp/", data=data, content_type="application/json", **headers)

    def rpc(self, method, params=None, raw=None, mid=1):
        r = self.post({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}}, raw=raw)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def tool(self, tool, /, raw=None, **args):
        body = self.rpc("tools/call", {"name": tool, "arguments": args}, raw=raw)
        self.assertIn("result", body, body)
        return body["result"]

    def ok(self, tool, /, raw=None, **args):
        res = self.tool(tool, raw=raw, **args)
        self.assertFalse(res["isError"], res)
        self.assertEqual(json.loads(res["content"][0]["text"]), res["structuredContent"])
        return res["structuredContent"]

    def err(self, tool, /, raw=None, **args):
        res = self.tool(tool, raw=raw, **args)
        self.assertTrue(res["isError"], res)
        self.assertNotIn("structuredContent", res)
        return res["content"][0]["text"]


class AuthTests(Base):
    def test_missing_bad_revoked_keys(self):
        for raw in ("", "rtk_nope", "Basic abc", self.raw + "x"):
            r = self.post({"jsonrpc": "2.0", "id": 1, "method": "ping"}, raw=raw)
            self.assertEqual(r.status_code, 401, raw)
            self.assertEqual(r.json(), {"error": "invalid_token"})
            self.assertTrue(r["WWW-Authenticate"].startswith("Bearer"))
        self.key.revoked = timezone.now()
        self.key.save()
        self.assertEqual(self.post({"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code, 401)

    def test_inactive_user(self):
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.post({"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code, 401)

    def test_cookies_ignored(self):
        self.c.force_login(self.user)
        r = self.post({"jsonrpc": "2.0", "id": 1, "method": "ping"}, raw="")
        self.assertEqual(r.status_code, 401)

    def test_get_not_allowed(self):
        r = self.c.get("/mcp/", HTTP_AUTHORIZATION=f"Bearer {self.raw}")
        self.assertEqual(r.status_code, 405)
        self.assertEqual(r["Allow"], "POST")

    def test_key_hashing(self):
        key, raw = auth.new_key(self.user, "Test")
        self.assertTrue(raw.startswith("rtk_"))
        self.assertGreater(len(raw), 40)
        self.assertEqual(key.prefix, raw[:12])
        self.assertEqual(key.key_hash, ApiKey.hash_key(raw))
        row = json.dumps(ApiKey.objects.filter(pk=key.pk).values().get(), default=str)
        self.assertNotIn(raw, row)

    def test_last_used_once_a_minute(self):
        self.rpc("ping")
        first = ApiKey.objects.get(pk=self.key.pk).last_used
        self.assertIsNotNone(first)
        self.rpc("ping")
        self.assertEqual(ApiKey.objects.get(pk=self.key.pk).last_used, first)
        old = timezone.now() - timedelta(minutes=2)
        ApiKey.objects.filter(pk=self.key.pk).update(last_used=old)
        self.rpc("ping")
        self.assertGreater(ApiKey.objects.get(pk=self.key.pk).last_used, old)

    def test_csrf_exempt(self):
        c = Client(enforce_csrf_checks=True)
        r = c.post("/mcp/", data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}),
                   content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {self.raw}")
        self.assertEqual(r.json()["result"], {})


class ProtocolTests(Base):
    def test_initialize(self):
        r = self.post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                       "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                                  "clientInfo": {"name": "t", "version": "1"}}})
        self.assertNotIn("Mcp-Session-Id", r)
        self.assertEqual(r["Content-Type"], "application/json")
        res = r.json()["result"]
        self.assertEqual(res["protocolVersion"], "2025-03-26")
        self.assertEqual(res["capabilities"], {"tools": {"listChanged": False}})
        self.assertEqual(res["serverInfo"], {"name": "rank-by-data", "version": "1.0"})
        self.assertTrue(res["instructions"])
        res = self.rpc("initialize", {"protocolVersion": "2099-01-01"})["result"]
        self.assertEqual(res["protocolVersion"], server.PROTOCOL_VERSIONS[0])

    def test_notifications_and_replies(self):
        for msg in ({"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 5, "result": {}}):
            r = self.post(msg)
            self.assertEqual(r.status_code, 202)
            self.assertEqual(r.content, b"")

    def test_errors(self):
        self.assertEqual(self.post("[{}]").json()["error"]["code"], -32600)
        self.assertEqual(self.post("{nope").json()["error"]["code"], -32700)
        self.assertEqual(self.post({"id": 1, "method": "ping"}).json()["error"]["code"], -32600)
        self.assertEqual(self.rpc("resources/list")["error"]["code"], -32601)
        self.assertEqual(self.rpc("tools/call", {"name": "nope"})["error"]["code"], -32602)
        self.assertEqual(self.rpc("tools/call", {"arguments": {}})["error"]["code"], -32602)
        self.assertEqual(self.rpc("tools/call", {"name": "get_sites", "arguments": []})["error"]["code"], -32602)
        r = self.post({"jsonrpc": "2.0", "id": 1, "method": "ping"}, HTTP_MCP_PROTOCOL_VERSION="1999-01-01")
        self.assertEqual(r.status_code, 400)
        r = self.post({"jsonrpc": "2.0", "id": 1, "method": "ping"}, HTTP_MCP_PROTOCOL_VERSION="2025-06-18")
        self.assertEqual(r.json()["result"], {})

    def test_internal_error_hides_details(self):
        with mock.patch.dict(tools.TOOLS["get_sites"], fn=mock.Mock(side_effect=RuntimeError("secret detail"))):
            with self.assertLogs("tracker.mcp.server", level="ERROR"):
                body = self.rpc("tools/call", {"name": "get_sites", "arguments": {}})
        self.assertEqual(body["error"], {"code": -32603, "message": "Internal error."})

    def test_tools_list(self):
        listed = self.rpc("tools/list", raw=self.wraw)["result"]["tools"]
        names = {t["name"] for t in listed}
        self.assertTrue(CONTRACT_TOOLS <= names)
        self.assertIn("get_opportunities", names)
        for t in listed:
            self.assertEqual(t["inputSchema"]["type"], "object")
            self.assertTrue(t["description"])
            write = tools.TOOLS[t["name"]]["write"]
            self.assertEqual(t["annotations"]["readOnlyHint"], not write)

    def test_argument_checks(self):
        self.assertIn("Unknown argument", self.err("get_sites", bogus=1))
        self.assertIn("domain is required", self.err("get_search_traffic"))
        self.assertIn("must be one of", self.err("get_search_traffic", domain=DOMAIN, group_by="weekday"))
        self.assertIn("must be integer", self.err("list_queries", domain=DOMAIN, limit="many"))
        self.assertIn("both start and end", self.err("get_search_traffic", domain=DOMAIN, start="2026-11-01"))
        self.assertIn("2026-11-23", self.err("get_search_traffic", domain=DOMAIN, start="1 Nov", end="2 Nov"))
        self.assertIn("Site not found", self.err("get_search_traffic", domain="nope.example"))
        self.assertIn("must be array", self.err("get_search_traffic", domain=DOMAIN, filters="query:contains:x"))


class ReadToolTests(Base):
    def test_list_sites(self):
        UserSitePref.objects.create(user=self.user, site=self.site, favourite=True)
        IndexSetting.objects.create(site=self.site, enabled=True)
        Site.objects.create(name="Off", domain="off.example", active=False)
        out = self.ok("get_sites")
        self.assertEqual([s["domain"] for s in out["sites"]], [DOMAIN, OTHER])
        first = out["sites"][0]
        self.assertEqual(first["sources"], {"google": True, "bing": False, "ga4": False})
        self.assertTrue(first["favourite"] and first["index_enabled"])
        self.assertEqual([s["domain"] for s in self.ok("get_sites", priority_only=True)["sites"]], [DOMAIN])

    def test_performance_totals(self):
        out = self.ok("get_search_traffic", domain=DOMAIN, range="7d")
        self.assertEqual(out["range"], {"start": "2026-11-07", "end": "2026-11-13", "granularity": "day"})
        self.assertEqual(out["compare"], {"start": "2026-10-31", "end": "2026-11-06"})
        self.assertEqual(out["totals"]["clicks"], 280)
        self.assertEqual(out["totals"]["clicks_prev"], 280)
        self.assertEqual(out["change_pct"]["clicks"], 0.0)
        self.assertNotIn("rows", out)
        out = self.ok("get_search_traffic", domain=DOMAIN, start="2026-11-12", end="2026-11-13", compare="off")
        self.assertEqual(out["totals"]["clicks"], 80)
        self.assertIsNone(out["compare"])
        self.assertNotIn("clicks_prev", out["totals"])

    def test_performance_groupings(self):
        rows = self.ok("get_search_traffic", domain=DOMAIN, range="7d", group_by="date")["rows"]
        self.assertEqual(len(rows), 7)
        self.assertEqual(rows[0], {"date": "2026-11-07", "clicks": 40, "impressions": 900, "ctr": 0.0444,
                                   "position": 8.0, "clicks_prev": 40, "impressions_prev": 900, "ctr_prev": 0.0444,
                                   "position_prev": 8.0})
        out = self.ok("get_search_traffic", domain=DOMAIN, range="7d", group_by="query", limit=2)
        self.assertEqual(out["total_rows"], 3)
        self.assertEqual([r["label"] for r in out["rows"]], ["trail pass calculator", "dog walking group trail pass"])
        self.assertEqual(out["rows"][0]["clicks"], 140)
        out = self.ok("get_search_traffic", domain=DOMAIN, range="7d", group_by="page")
        self.assertEqual(out["rows"][0]["url"], f"https://{DOMAIN}/")
        out = self.ok("get_search_traffic", domain=DOMAIN, range="7d", group_by="query",
                      filters=["query:contains:walking"])
        self.assertEqual([r["label"] for r in out["rows"]], ["dog walking group trail pass"])
        self.assertEqual(out["totals"]["clicks"], 70)

    def test_performance_groups_clusters_branded(self):
        g = ContentGroup.objects.create(site=self.site, name="Calcs", priority=True,
                                        rules=[{"field": "page", "op": "contains", "value": "/calculators/"}])
        TopicCluster.objects.create(site=self.site, name="DWG",
                                    rules=[{"field": "query", "op": "contains", "value": "dog walking"}])
        out = self.ok("get_search_traffic", domain=DOMAIN, range="7d", group_by="content_group")
        self.assertEqual(out["rows"][0]["label"], "Calcs")
        self.assertEqual(out["rows"][0]["id"], g.pk)
        self.assertEqual(out["rows"][0]["clicks"], 105)
        out = self.ok("get_search_traffic", domain=DOMAIN, range="7d", group_by="topic_cluster")
        self.assertEqual(out["rows"][0]["label"], "DWG")
        out = self.ok("get_search_traffic", domain=DOMAIN, range="7d", group_by="query", branded="branded")
        self.assertEqual([r["label"] for r in out["rows"]], ["mypassdesk"])
        out = self.ok("get_search_traffic", domain=DOMAIN, range="7d", group_by="query", branded="non_branded")
        self.assertNotIn("mypassdesk", [r["label"] for r in out["rows"]])
        split = self.ok("get_search_traffic", domain=DOMAIN, range="7d", branded="split")["branded_split"]
        self.assertEqual(split["clicks"]["current"]["branded"], 35)
        self.assertEqual(split["clicks"]["current"]["non_branded"], 210)

    def test_bad_filter_is_tool_error(self):
        self.assertIn("not found", self.err("get_search_traffic", domain=DOMAIN, filters=["cluster:999"]))

    def test_ga4_join_needs_property(self):
        out = self.ok("get_search_traffic", domain=DOMAIN, range="7d", include_ga4=True)
        self.assertIn("GA4 is not connected for this site.", out["notes"])

    def test_ga4_join_pages_past_first_page(self):
        self.site.ga4_property = "properties/1"
        self.site.save()
        total = 520

        def fake(request, view, method="GET", params=None, data=None, **kw):
            n = params["page"]
            rows = [{"key": f"/p{i}", "cur": {"sessions": i, "engaged": 0, "key_events": 0}}
                    for i in range((n - 1) * 500, min(n * 500, total))]
            return {"rows": rows, "pages": 2, "capped": False}

        chart = {"range": {"start": "2026-11-01", "end": "2026-11-13", "granularity": "day"}, "compare": None}
        req = mock.Mock(user=self.user, META={})
        rows = [{"url": f"https://{DOMAIN}/p510"}, {"url": f"https://{DOMAIN}/p3"}, {"url": f"https://{DOMAIN}/gone"}]
        with mock.patch("tracker.mcp.tools.call", side_effect=fake) as m:
            self.assertIsNone(tools._ga4(req, self.site, chart, [], "page", rows))
        self.assertEqual(m.call_count, 2)
        self.assertEqual([r["ga4_sessions"] for r in rows], [510, 3, 0])
        rows = [{"url": f"https://{DOMAIN}/p3"}]
        with mock.patch("tracker.mcp.tools.call", side_effect=fake) as m:
            tools._ga4(req, self.site, chart, [], "page", rows)
        self.assertEqual(m.call_count, 1)
        rows = [{"url": f"https://{DOMAIN}/p510"}, {"url": f"https://{DOMAIN}/gone"}]
        with mock.patch("tracker.mcp.tools.call", side_effect=fake), mock.patch.object(tools, "GA4_MAX_PAGES", 1):
            tools._ga4(req, self.site, chart, [], "page", rows)
        self.assertEqual([r["ga4_sessions"] for r in rows], [None, None])

    def test_queries_and_pages(self):
        out = self.ok("list_queries", domain=DOMAIN, range="7d", limit=1, offset=1)
        self.assertEqual(out["offset"], 1)
        self.assertEqual(out["total_rows"], 3)
        self.assertEqual([r["label"] for r in out["rows"]], ["dog walking group trail pass"])
        out = self.ok("list_queries", domain=DOMAIN, range="7d", search="calculator")
        self.assertEqual([r["label"] for r in out["rows"]], ["trail pass calculator"])
        out = self.ok("list_pages", domain=DOMAIN, range="7d", sort="position")
        self.assertEqual(len(out["rows"]), 2)
        self.assertEqual(self.ok("list_pages", domain=DOMAIN, limit=5000)["rows"][0]["label"], "/")

    def test_discover(self):
        out = self.ok("get_discover_traffic", domain=DOMAIN, group_by="page")
        self.assertEqual(out["rows"], [])
        self.assertEqual(self.ok("get_discover_traffic", domain=DOMAIN)["group_by"], "date")

    def test_content_changes(self):
        Note.objects.create(site=self.site, date=END, title="New title tags", author=self.user)
        out = self.ok("get_site_timeline", domain=DOMAIN, start="2026-11-01", end="2026-11-20", kinds=["notes"])
        self.assertEqual([i["title"] for i in out["items"]], ["New title tags"])
        self.assertEqual(out["items"][0]["type"], "note")
        self.assertIn("test", out["items"][0])
        self.assertNotIn("series", json.dumps(out["items"][0]["test"]))
        self.assertEqual(out["items"][0]["test"]["compares"], "56 days before with 56 days after")

    def test_the_monthly_answer_is_the_one_on_the_page(self):
        own = Competitor.objects.create(site=self.site, is_own_site=True, name="Own", domain=DOMAIN)
        run = CheckRun.objects.create(competitor=own, started=timezone.now())
        old = END - timedelta(days=200)
        GscSiteDay.objects.filter(site=self.site).delete()
        GscSiteDay.objects.bulk_create([GscSiteDay(site=self.site, date=old + timedelta(days=n), clicks=9, impressions=99,
                                                   position=4) for n in range(201)])
        ids = []
        for n in range(3):
            page = MonitoredPage.objects.create(competitor=own, url=f"https://{DOMAIN}/calculators/{n}",
                                                first_seen=timezone.now())
            GscPageDay.objects.bulk_create([
                GscPageDay(site=self.site, date=old + timedelta(days=d), page=page.url, clicks=9 if d < 120 else 2,
                           impressions=99, position=4) for d in range(201)])
            # two are one edit
            ids.append(Change.objects.create(competitor=own, page=page, check_run=run, kind="updated",
                                             sitewide_group="g" * 64 if n else "",
                                             detected_at=timezone.make_aware(datetime.combine(
                                                 old + timedelta(days=120), time(12)))).pk)
        note = Note.objects.create(site=self.site, date=old + timedelta(days=120), title="x", scope="pages",
                                   pages=f"https://{DOMAIN}/calculators/0",
                                   read={f"{DOMAIN}/calculators/0": {"at": timezone.now().isoformat(), "not_by": None}})
        day = (old + timedelta(days=120)).isoformat()
        with CaptureQueriesContext(connection) as seen:
            items = self.ok("get_site_timeline", domain=DOMAIN, start=day, end=day)["items"]
        self.assertNotIn("not_by", json.dumps(items))
        self.assertEqual({i["id"] for i in items}, {f"change:{ids[0]}", f"change:{ids[1]}", f"note:{note.pk}"})
        self.assertLess(len(seen), 80)
        for i in items:
            kind, pk = i["id"].split(":")
            item = impact.change_item(self.site, pk) if kind == "change" else impact.note_item(self.site, pk)
            page, got = impact.impact(self.site, item), i["by_month"]
            self.assertEqual((got["verdict"], got["confidence"], got["reasons"], got["start"], got["state"]),
                             (page["verdict"]["label"], page["verdict"]["confidence"], page["verdict"]["reasons"],
                              page["start"], page["state"]))
            self.assertEqual([p["clicks"] for p in got["periods"]], [p["clicks"] for p in page["periods"] if p["days"]])
            self.assertIn("28 days before", got["compares"])
        text = tools.TOOLS["get_site_timeline"]["description"]
        self.assertIn("28 days before", text)
        self.assertIn("same number of days before and after", text)
        for label in impact.RANK:
            self.assertIn(label, text)

    def test_groups_and_clusters(self):
        ContentGroup.objects.create(site=self.site, name="Calcs",
                                    rules=[{"field": "page", "op": "contains", "value": "/calculators/"}])
        items = self.ok("list_sections", domain=DOMAIN)["items"]
        self.assertEqual(items[0]["name"], "Calcs")
        self.assertEqual(items[0]["matches"], 1)
        self.assertEqual(self.ok("list_topics", domain=DOMAIN)["items"], [])

    def test_indexing_tools(self):
        overview = {"enabled": True, "total": 4, "index_pct": 75.0, "counts": {"indexed": 3}, "states": [],
                    "at_risk_total": 0, "at_risk": [], "last_run": timezone.now()}
        with mock.patch("tracker.analytics.indexing.mcp_overview", return_value=overview) as m:
            out = self.ok("get_index_totals", domain=DOMAIN)
        m.assert_called_once_with(self.site)
        self.assertEqual(out["index_pct"], 75.0)
        self.assertTrue(isinstance(out["last_run"], str))
        with mock.patch("tracker.analytics.indexing.mcp_status", return_value=[{"url": "u"}]) as m:
            out = self.ok("list_index_status", domain=DOMAIN, status="crawled", limit=5)
        m.assert_called_once_with(self.site, url=None, status="crawled", limit=5)
        self.assertEqual(out["pages"], [{"url": "u"}])
        with mock.patch("tracker.analytics.indexing.mcp_status", return_value=[]) as m:
            self.ok("list_index_status", domain=DOMAIN, status="not_indexed")
        self.assertEqual(m.call_args.kwargs["status"], "not_indexed")
        with mock.patch("tracker.analytics.indexing.mcp_overview", side_effect=NotImplementedError):
            self.assertIn("not available", self.err("get_index_totals", domain=DOMAIN))

    def test_property_setup(self):
        data = {"brand_summary": "Calc site", "branded_keywords": ["mypassdesk"], "brand_regex": "",
                "content_groups": [], "topic_clusters": [], "priorities_present": False}
        with mock.patch("tracker.ai.setup.property_setup", return_value=data):
            out = self.ok("get_site_setup", domain=DOMAIN)
        self.assertEqual(out["brand_summary"], "Calc site")

    def test_opportunities(self):
        out = self.ok("get_opportunities", domain=DOMAIN, limit=3, reports=["striking", "decay"])
        self.assertEqual(set(out) - {"notes"}, {"domain", "striking", "decay"})
        self.assertIn("rows", out["striking"])
        out = self.ok("get_opportunities", domain=DOMAIN, limit=2)
        for key in ("striking", "cannibalization", "decay", "ctr", "action_plan", "hidden_gems"):
            self.assertIn(key, out)

    def test_portfolios(self):
        p = Portfolio.objects.create(owner=self.user, name="Mine", color="#3b6fe8")
        p.sites.set([self.site, self.other])
        m = SiteMigration.objects.create(owner=self.user, name="Move", from_site=self.other, to_site=self.site)
        out = self.ok("get_portfolios")
        self.assertEqual([x["name"] for x in out["portfolios"]], ["Mine"])
        self.assertEqual([x["name"] for x in out["migrations"]], ["Move"])
        out = self.ok("get_portfolio_report", portfolio_id=p.pk, range="7d")
        self.assertEqual(out["totals"]["clicks"], 280)
        out = self.ok("get_portfolio_report", portfolio_id=p.pk, range="7d", combined=False)
        self.assertEqual({r["domain"] for r in out["rows"]}, {DOMAIN, OTHER})
        out = self.ok("get_portfolio_report", portfolio_id=m.pk, kind="migration", range="7d")
        self.assertEqual(out["kind"], "migration")
        self.assertIn("not found", self.err("get_portfolio_report", portfolio_id=999))

    def test_others_portfolio_hidden(self):
        someone = User.objects.create_user("someone")
        p = Portfolio.objects.create(owner=someone, name="Theirs", color="#3b6fe8")
        self.assertEqual(self.ok("get_portfolios")["portfolios"], [])
        self.assertIn("not found", self.err("get_portfolio_report", portfolio_id=p.pk))

    def test_reads_use_api_cache(self):
        self.ok("get_search_traffic", domain=DOMAIN, range="7d")
        with mock.patch("tracker.analytics.sections.chart") as chart:
            self.ok("get_search_traffic", domain=DOMAIN, range="7d")
        chart.assert_not_called()


class WriteToolTests(Base):
    def test_read_only_key_refused(self):
        calls = [("create_note", {"domain": DOMAIN, "date": "2026-11-10", "title": "x"}),
                 ("create_section", {"domain": DOMAIN, "name": "x",
                                           "rules": [{"field": "page", "op": "contains", "value": "/"}]}),
                 ("delete_topic", {"domain": DOMAIN, "id": 1}),
                 ("add_portfolio", {"name": "x", "domains": [DOMAIN]}),
                 ("start_ai_setup", {"domain": DOMAIN})]
        for tool, args in calls:
            self.assertEqual(self.err(tool, **args), tools.READ_ONLY, tool)
        self.assertFalse(Note.objects.exists() or ContentGroup.objects.exists() or Portfolio.objects.exists())

    def test_notes(self):
        out = self.ok("create_note", raw=self.wraw, domain=DOMAIN, date="2026-11-10",
                      title="Rewrote titles", description="All calculator pages", scope="pages",
                      pages=["/calculators/a"])
        note = Note.objects.get(pk=out["note"]["id"])
        self.assertEqual(note.author, self.user)
        self.assertEqual(note.scope, "pages")
        read = {f"{DOMAIN}/calculators/a": {"at": "2026-11-12T00:00:00+00:00", "not_by": None}}
        Note.objects.filter(pk=note.pk).update(read=read)
        out = self.ok("update_note", raw=self.wraw, domain=DOMAIN, id=note.pk, title="Rewrote H1s")
        self.assertEqual(out["note"]["title"], "Rewrote H1s")
        listed = self.ok("get_site_timeline", domain=DOMAIN, kinds=["notes"])
        self.assertIn("Rewrote H1s", json.dumps(listed))
        self.assertNotIn("not_by", json.dumps([out, listed]))
        self.assertNotIn('"read"', json.dumps([out, listed]))
        self.assertEqual(Note.objects.get(pk=note.pk).read, read)
        self.assertIn("on or before today", self.err("create_note", raw=self.wraw, domain=DOMAIN,
                                                     date="2099-01-01", title="x"))
        self.assertIn("on or before today", self.err("update_note", raw=self.wraw, domain=DOMAIN,
                                                     id=note.pk, date="2099-01-01"))
        self.assertIn("Send at least one", self.err("update_note", raw=self.wraw, domain=DOMAIN,
                                                    id=note.pk))
        self.assertIn("not found", self.err("delete_note", raw=self.wraw, domain=OTHER, id=note.pk))
        self.assertEqual(self.ok("delete_note", raw=self.wraw, domain=DOMAIN, id=note.pk),
                         {"deleted": True})
        self.assertFalse(Note.objects.exists())

    def test_note_group_scope(self):
        g = ContentGroup.objects.create(site=self.site, name="Calcs",
                                        rules=[{"field": "page", "op": "contains", "value": "/calculators/"}])
        out = self.ok("create_note", raw=self.wraw, domain=DOMAIN, date="2026-11-10", title="x",
                      scope="group", group_id=g.pk)
        self.assertEqual(Note.objects.get(pk=out["note"]["id"]).content_group, g)

    def test_groups_crud(self):
        rules = [{"field": "page", "op": "contains", "value": "/calculators/"}]
        item = self.ok("create_section", raw=self.wraw, domain=DOMAIN, name="Calcs", rules=rules,
                       priority=True)["item"]
        self.assertTrue(ContentGroup.objects.get(pk=item["id"]).priority)
        self.assertIn("already", self.err("create_section", raw=self.wraw, domain=DOMAIN, name="calcs",
                                          rules=rules))
        self.assertIn("Rule 1", self.err("create_section", raw=self.wraw, domain=DOMAIN, name="Bad",
                                         rules=[{"field": "page", "op": "regex", "value": "(("}]))
        out = self.ok("update_section", raw=self.wraw, domain=DOMAIN, id=item["id"], name="Calculators")
        self.assertEqual(out["item"]["name"], "Calculators")
        self.assertEqual(self.ok("delete_section", raw=self.wraw, domain=DOMAIN, id=item["id"]),
                         {"deleted": True})
        self.assertFalse(ContentGroup.objects.exists())

    def test_clusters_crud(self):
        item = self.ok("create_topic", raw=self.wraw, domain=DOMAIN, name="DWG",
                       rules=[{"op": "any", "value": ["dog walking", "dwg"]}])["item"]
        self.assertEqual(item["rules"][0]["field"], "query")
        out = self.ok("update_topic", raw=self.wraw, domain=DOMAIN, id=item["id"], priority=True)
        self.assertTrue(out["item"]["priority"])
        self.assertIn("not found", self.err("update_topic", raw=self.wraw, domain=OTHER, id=item["id"],
                                            priority=False).lower())
        self.ok("delete_topic", raw=self.wraw, domain=DOMAIN, id=item["id"])
        self.assertFalse(TopicCluster.objects.exists())

    def test_portfolios_crud(self):
        item = self.ok("add_portfolio", raw=self.wraw, name="Calcs", domains=[DOMAIN])["item"]
        self.assertEqual(item["sites"], [DOMAIN])
        item = self.ok("add_to_portfolio", raw=self.wraw, portfolio_id=item["id"], domains=[OTHER])["item"]
        self.assertEqual(sorted(item["sites"]), sorted([DOMAIN, OTHER]))
        item = self.ok("take_from_portfolio", raw=self.wraw, portfolio_id=item["id"], domains=[DOMAIN])["item"]
        self.assertEqual(item["sites"], [OTHER])
        self.assertIn("Unknown site", self.err("add_to_portfolio", raw=self.wraw, portfolio_id=item["id"],
                                               domains=["nope.example"]))
        self.ok("remove_portfolio", raw=self.wraw, portfolio_id=item["id"])
        self.assertFalse(Portfolio.objects.exists())
        mig = self.ok("add_portfolio", raw=self.wraw, name="Move", kind="migration", from_domain=OTHER,
                      to_domain=DOMAIN)["item"]
        self.assertEqual((mig["from"], mig["to"]), (OTHER, DOMAIN))
        self.assertIn("from_domain", self.err("add_portfolio", raw=self.wraw, name="x", kind="migration"))
        self.ok("remove_portfolio", raw=self.wraw, portfolio_id=mig["id"], kind="migration")
        self.assertFalse(SiteMigration.objects.exists())

    def test_member_key_cannot_change_portfolios(self):
        someone = User.objects.create_user("someone", is_staff=True)
        member = User.objects.create_user("member")
        _, mraw = auth.new_key(member, "Writer", can_write=True)
        p = Portfolio.objects.create(owner=someone, name="Theirs", color="#3b6fe8")
        p.shared_with.add(member)
        msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "remove_portfolio", "arguments": {"portfolio_id": p.pk}}}
        self.assertTrue(self.post(msg, raw=mraw).json()["result"]["isError"])
        self.assertTrue(Portfolio.objects.filter(pk=p.pk).exists())

    @override_settings(DEEPSEEK_API_KEY="")
    def test_ai_off(self):
        with mock.patch("tracker.ai.setup.start") as start:
            text = self.err("start_ai_setup", raw=self.wraw, domain=DOMAIN)
            self.assertIn("AI is not set up", text)
            self.assertIn("AI is not set up", self.err("rank_groups_with_ai", raw=self.wraw, domain=DOMAIN))
        start.assert_not_called()

    @override_settings(DEEPSEEK_API_KEY="sk-test")
    def test_ai_on(self):
        run = mock.Mock(pk=7, kind="clusters", status="queued")
        with mock.patch("tracker.ai.setup.start", return_value=run) as start:
            out = self.ok("start_ai_setup", raw=self.wraw, domain=DOMAIN, kind="clusters")
        start.assert_called_once_with(self.site, self.user, "clusters")
        self.assertEqual((out["run_id"], out["status"]), (7, "queued"))
        with mock.patch("tracker.ai.setup.start", return_value=run) as start:
            self.ok("rank_groups_with_ai", raw=self.wraw, domain=DOMAIN)
        self.assertEqual(start.call_args.args[2], "priorities")
        from tracker.api.common import BadInput
        with mock.patch("tracker.ai.setup.start", side_effect=BadInput("Setup is already running.", code="busy",
                                                                       status=409)):
            self.assertIn("already running", self.err("start_ai_setup", raw=self.wraw, domain=DOMAIN))


class KeysApiTests(Base):
    def setUp(self):
        super().setUp()
        self.c.force_login(self.user)
        self.url = reverse("rt:api:api_keys")

    def send(self, method, url, data=None):
        return getattr(self.c, method)(url, data=json.dumps(data or {}), content_type="application/json")

    @override_settings(SITE_URL="https://rank.example.com")
    def test_list_own_keys(self):
        someone = User.objects.create_user("someone")
        auth.new_key(someone, "Theirs")
        body = self.c.get(self.url).json()
        self.assertEqual({i["name"] for i in body["items"]}, {"Reader", "Writer"})
        self.assertEqual(body["mcp_url"], "https://rank.example.com/mcp/")
        self.assertNotIn(self.raw, json.dumps(body))
        self.assertEqual(set(body["items"][0]), {"id", "name", "prefix", "level", "can_write", "limited", "sites",
                                                 "via", "app_name", "app_host", "created", "last_used", "revoked"})
        self.assertEqual(body["app_levels"], ["read", "change"])
        self.assertIs(body["sign_in"], True)

    @override_settings(SITE_URL="", DEBUG=False)
    def test_no_mcp_url_without_site_url(self):
        body = self.c.get(self.url).json()
        self.assertIs(body["sign_in"], False)
        self.assertEqual(body["mcp_url"], "")
        self.assertFalse(body["setup"]["ready"])

    def test_create(self):
        r = self.send("post", self.url, {"name": "  Claude   laptop ", "can_write": True})
        self.assertEqual(r.status_code, 201)
        body = r.json()
        raw = body["key"]
        self.assertTrue(raw.startswith("rtk_"))
        self.assertEqual(body["item"]["name"], "Claude laptop")
        self.assertTrue(body["item"]["can_write"])
        key = ApiKey.objects.get(pk=body["item"]["id"])
        self.assertEqual(key.key_hash, ApiKey.hash_key(raw))
        res = self.rpc("tools/call", {"name": "get_sites", "arguments": {}}, raw=raw)
        self.assertFalse(res["result"]["isError"])
        self.assertNotIn(raw, json.dumps(self.c.get(self.url).json()))

    def test_create_checks(self):
        self.assertEqual(self.send("post", self.url, {"name": ""}).status_code, 400)
        self.assertEqual(self.send("post", self.url, {"name": "x" * 81}).status_code, 400)
        self.assertEqual(self.send("post", self.url, {"name": "x", "can_write": "yes"}).status_code, 400)
        for n in range(18):
            auth.new_key(self.user, f"k{n}")
        r = self.send("post", self.url, {"name": "one too many"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"]["code"], "limit")

    def test_patch_and_revoke(self):
        url = reverse("rt:api:api_key", args=[self.key.pk])
        body = self.send("patch", url, {"name": "Renamed", "can_write": True}).json()
        self.assertEqual((body["item"]["name"], body["item"]["can_write"]), ("Renamed", True))
        self.assertEqual(self.send("patch", url, {}).status_code, 400)
        body = self.c.delete(url).json()
        self.assertIsNotNone(body["item"]["revoked"])
        self.assertTrue(ApiKey.objects.filter(pk=self.key.pk, revoked__isnull=False).exists())
        self.assertEqual(self.send("patch", url, {"name": "again"}).status_code, 400)
        self.assertEqual(self.post({"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code, 401)

    def test_other_users_key(self):
        someone = User.objects.create_user("someone")
        theirs, _ = auth.new_key(someone, "Theirs")
        url = reverse("rt:api:api_key", args=[theirs.pk])
        self.assertEqual(self.send("patch", url, {"name": "x"}).status_code, 404)
        self.assertEqual(self.c.delete(url).status_code, 404)
        self.assertIsNone(ApiKey.objects.get(pk=theirs.pk).revoked)

    def test_members_have_their_own(self):
        member = User.objects.create_user("member")
        self.c.force_login(member)
        self.assertEqual(self.send("post", self.url, {"name": "x"}).status_code, 201)
        r = self.send("post", self.url, {"name": "x", "level": "full"})
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (400, "bad_input"))
        r = self.send("patch", reverse("rt:api:api_key", args=[self.key.pk]), {"name": "x"})
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (404, "not_found"))
        self.assertEqual([i["name"] for i in self.c.get(self.url).json()["items"]], ["x"])

    def test_logged_out(self):
        self.c.logout()
        self.assertEqual(self.c.get(self.url).status_code, 401)
        self.assertEqual(self.c.post(self.url).status_code, 401)
        self.assertEqual(self.c.delete(reverse("rt:api:api_key", args=[self.key.pk])).status_code, 401)

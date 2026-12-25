import json
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase
from django.utils import timezone

from competitors.models import Change, CheckRun, Competitor, ExclusionRule, MonitoredPage
from tracker.mcp import auth, tools
from tracker.models import DismissedSuggestion, GscQueryDay, GscSiteDay, Keyword, KeywordGroup, Site, UserSitePref

DOMAIN = "kw-one.example"
TWIN = "kw-two.example"
END = date(2026, 11, 13)

READ_TOOLS = ("get_keyword_detail", "list_tracked_keywords", "list_keyword_suggestions", "list_competitors",
              "get_competitor", "list_competitor_changes", "get_competitor_change", "get_competitor_check")
CHANGE_TOOLS = ("add_tracked_keywords", "move_tracked_keywords", "delete_tracked_keywords", "set_keyword_volume",
                "create_keyword_group", "update_keyword_group", "delete_keyword_group", "accept_keyword_suggestions",
                "dismiss_keyword_suggestions", "choose_sites", "add_competitor", "update_competitor",
                "delete_competitor", "start_competitor_check", "monitor_own_site", "set_change_reviewed",
                "add_competitor_exclusion", "delete_competitor_exclusion")


def seed_queries(site):
    rows = []
    for n in range(100):
        d = END - timedelta(days=n)
        for text, c in (("trail pass calculator", 20), ("dog walking group", 10), ("rare thing", 0)):
            rows.append(GscQueryDay(site=site, date=d, query=text, clicks=c, impressions=300 if c else 0,
                                    position=5.0))
    GscQueryDay.objects.bulk_create(rows)
    GscSiteDay.objects.bulk_create(GscSiteDay(site=site, date=END - timedelta(days=n), clicks=30, impressions=600,
                                              position=5.0) for n in range(100))


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.site = Site.objects.create(name="One", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}")
        self.twin = Site.objects.create(name="Two", domain=TWIN, gsc_property=f"sc-domain:{TWIN}")
        self.user = User.objects.create_user("owner", password="pw-test-123", is_staff=True)
        self.rkey, self.read = auth.new_key(self.user, "Reader")
        self.ckey, self.change = auth.new_key(self.user, "Changer", level="change")
        self.page = Client()
        self.page.force_login(self.user)
        self.mcp = Client()
        patcher = mock.patch("competitors.favicon.fetch_icon", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tool(self, name, /, raw=None, **args):
        r = self.mcp.post("/mcp/", data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                    "params": {"name": name, "arguments": args}}),
                          content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {raw or self.change}")
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["result"]

    def ok(self, name, /, raw=None, **args):
        res = self.tool(name, raw=raw, **args)
        self.assertFalse(res["isError"], res)
        return res["structuredContent"]

    def err(self, name, /, raw=None, **args):
        res = self.tool(name, raw=raw, **args)
        self.assertTrue(res["isError"], res)
        text = res["content"][0]["text"]
        self.assertNotIn("\n", text)
        return text

    def kw_state(self, site):
        return sorted((k.text, k.volume, k.group.name if k.group else None) for k in
                      Keyword.objects.filter(site=site).select_related("group"))


class LevelTests(Base):
    def test_levels(self):
        for name in READ_TOOLS:
            self.assertEqual(tools.TOOLS[name]["level"], "read", name)
        for name in CHANGE_TOOLS:
            self.assertEqual(tools.TOOLS[name]["level"], "change", name)
        for name in ("delete_tracked_keywords", "delete_keyword_group", "delete_competitor",
                     "delete_competitor_exclusion"):
            self.assertTrue(tools.TOOLS[name]["destructive"], name)

    def test_read_key_cannot_change(self):
        KeywordGroup.objects.create(site=self.site, name="g")
        Keyword.objects.create(site=self.site, text="a")
        comp = Competitor.objects.create(site=self.site, name="R", domain="rival.com")
        args = {
            "add_tracked_keywords": {"keywords": ["x"]}, "move_tracked_keywords": {"ids": [1]},
            "delete_tracked_keywords": {"ids": [1]}, "set_keyword_volume": {"id": 1, "volume": 4},
            "create_keyword_group": {"name": "n"}, "update_keyword_group": {"id": 1, "name": "z"},
            "delete_keyword_group": {"id": 1}, "accept_keyword_suggestions": {"queries": ["q"]},
            "dismiss_keyword_suggestions": {"queries": ["q"]}, "add_competitor": {"competitor_domain": "a.com"},
            "update_competitor": {"competitor_id": comp.pk, "name": "z"},
            "delete_competitor": {"competitor_id": comp.pk}, "start_competitor_check": {}, "monitor_own_site": {},
            "set_change_reviewed": {"change_id": 1, "reviewed": True},
            "add_competitor_exclusion": {"kind": "url", "value": "/x/"}, "delete_competitor_exclusion": {"id": 1},
        }
        for name, extra in args.items():
            with mock.patch("competitors.jobs.spawn") as spawn:
                self.assertEqual(self.err(name, raw=self.read, domain=DOMAIN, **extra), tools.READ_ONLY, name)
                spawn.assert_not_called()
        self.assertEqual(self.err("choose_sites", raw=self.read, domains=[DOMAIN]), tools.READ_ONLY)
        self.assertEqual(self.kw_state(self.site), [("a", None, None)])
        self.assertEqual(Keyword.objects.count(), 1)
        self.assertEqual(KeywordGroup.objects.get().name, "g")
        self.assertEqual(Competitor.objects.get().name, "R")
        self.assertFalse(UserSitePref.objects.exists())
        listed = {t["name"] for t in self.mcp.post(
            "/mcp/", data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}),
            content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {self.read}").json()["result"]["tools"]}
        self.assertTrue(set(READ_TOOLS) <= listed)
        self.assertFalse(set(CHANGE_TOOLS) & listed)


class KeywordTests(Base):
    def setUp(self):
        super().setUp()
        seed_queries(self.site)

    def test_add_moves_existing_into_group(self):
        g = KeywordGroup.objects.create(site=self.site, name="Core")
        Keyword.objects.create(site=self.site, text="trail pass")
        self.ok("add_tracked_keywords", domain=DOMAIN, keywords=["trail pass"], group_id=g.pk)
        self.assertEqual(Keyword.objects.get().group, g)

    def test_other_sites_keywords_untouched(self):
        other = Keyword.objects.create(site=self.twin, text="x")
        self.assertEqual(self.ok("delete_tracked_keywords", domain=DOMAIN, ids=[other.pk])["removed"], 0)
        self.assertEqual(self.ok("move_tracked_keywords", domain=DOMAIN, ids=[other.pk])["moved"], 0)
        self.assertEqual(Keyword.objects.count(), 1)

    def test_delete_group_keeps_keywords(self):
        g = KeywordGroup.objects.create(site=self.site, name="Core")
        Keyword.objects.create(site=self.site, text="a", group=g)
        out = self.ok("delete_keyword_group", domain=DOMAIN, id=g.pk)
        self.assertTrue(out["deleted"])
        self.assertEqual(self.kw_state(self.site), [("a", None, None)])
        self.assertFalse(KeywordGroup.objects.exists())

    def test_group_errors(self):
        self.assertEqual(self.err("delete_keyword_group", domain=DOMAIN, id=99), "Keyword group not found.")
        self.assertEqual(self.err("create_keyword_group", domain=DOMAIN, name="  "), "Give the group a name.")
        self.assertEqual(self.err("update_keyword_group", domain=DOMAIN, id=1), "Send a name, a priority, or both.")
        self.assertEqual(self.err("add_tracked_keywords", domain=DOMAIN, keywords=["a"], group_id=99),
                         "Keyword group not found.")
        self.assertEqual(self.err("set_keyword_volume", domain=DOMAIN, id=99, volume=1), "Keyword not found.")
        self.assertEqual(self.err("add_tracked_keywords", domain=DOMAIN, keywords=[]), "Send at least one keyword.")
        mine = KeywordGroup.objects.create(site=self.twin, name="Theirs")
        self.assertEqual(self.err("add_tracked_keywords", domain=DOMAIN, keywords=["a"], group_id=mine.pk),
                         "Keyword group not found.")

    def test_suggestions(self):
        out = self.ok("list_keyword_suggestions", domain=DOMAIN, raw=self.read)["suggestions"]
        self.assertEqual([r["query"] for r in out], ["trail pass calculator", "dog walking group"])
        self.assertEqual(set(out[0]), {"query", "clicks", "impressions", "position"})
        self.assertEqual(len(self.ok("list_keyword_suggestions", domain=DOMAIN, limit=1)["suggestions"]), 1)
        Keyword.objects.create(site=self.site, text="dog walking group")
        out = self.ok("list_keyword_suggestions", domain=DOMAIN)["suggestions"]
        self.assertEqual([r["query"] for r in out], ["trail pass calculator"])

    def test_keyword_detail_no_data(self):
        out = self.ok("get_keyword_detail", domain=TWIN, query="x", source="bing")
        self.assertEqual((out["weeks"], out["tracked"], out["note"]), ([], None, "No data yet for this source."))
        self.assertTrue(self.err("get_keyword_detail", domain=DOMAIN, query="x", source="yahoo"))

    def test_unknown_domain(self):
        for name, extra in (("list_tracked_keywords", {}), ("list_keyword_suggestions", {}),
                            ("get_keyword_detail", {"query": "x"}), ("add_tracked_keywords", {"keywords": ["a"]}),
                            ("create_keyword_group", {"name": "a"}), ("list_competitors", {}),
                            ("start_competitor_check", {})):
            self.assertEqual(self.err(name, domain="nope.example", **extra),
                             "Site not found: nope.example. Call get_sites for domains.", name)


class ChooseSitesTests(Base):
    def test_hides_the_rest(self):
        Site.objects.create(name="Off", domain="off.example", active=False)
        out = self.ok("choose_sites", domains=[DOMAIN])
        self.assertEqual(out, {"shown": 1, "total": 2})
        self.assertEqual(list(UserSitePref.objects.filter(hidden=True).values_list("site_id", flat=True)), [self.twin.pk])
        self.assertEqual(self.ok("choose_sites", domains=[DOMAIN, TWIN])["shown"], 2)
        self.assertFalse(UserSitePref.objects.filter(hidden=True).exists())

    def test_errors(self):
        self.assertEqual(self.err("choose_sites", domains=["nope.example"]),
                         "Site not found: nope.example. Call get_sites for domains.")
        Site.objects.create(name="Off", domain="off.example", active=False)
        self.assertTrue(self.err("choose_sites", domains=["off.example"]))


class CompetitorBase(Base):
    def setUp(self):
        super().setUp()
        self.comp = Competitor.objects.create(site=self.site, name="Rival", domain="rival.com")
        now = timezone.now()
        self.run = CheckRun.objects.create(competitor=self.comp, started=now - timedelta(minutes=2), finished=now,
                                           source="sitemap", pages_found=5, pages_checked=4, pages_failed=1,
                                           failures=[{"url": "https://rival.com/x", "reason": "timeout"}])
        self.pg = MonitoredPage.objects.create(competitor=self.comp, url="https://rival.com/a",
                                               first_seen=now, last_checked=now, last_status=200)
        self.chg = Change.objects.create(
            competitor=self.comp, page=self.pg, check_run=self.run, kind=Change.UPDATED, detected_at=now,
            diff={"title": [["-", 1, None, "Old title"], ["+", None, 1, "New title"]]},
            field_stats={"title": [-1, 1]}, triage_label=Change.MEANINGFUL, triage_summary="Title changed")


class CompetitorReadTests(CompetitorBase):
    def test_list(self):
        ExclusionRule.objects.create(site=self.site, competitor=self.comp, kind="url", value="/tag/")
        out = self.ok("list_competitors", domain=DOMAIN, raw=self.read)
        self.assertFalse(out["monitoring_own_site"])
        row = out["competitors"][0]
        self.assertEqual((row["name"], row["check_status"], row["pages_checked"], row["unreviewed_changes"]),
                         ("Rival", "complete", 1, 1))
        self.assertEqual(row["last_check"]["id"], self.run.pk)
        self.assertEqual(row["scope"], "all")
        self.assertEqual(out["exclusions"][0]["value"], "/tag/")
        self.assertEqual(self.ok("list_competitors", domain=TWIN)["competitors"], [])

    def test_get_competitor(self):
        out = self.ok("get_competitor", domain=DOMAIN, competitor_id=self.comp.pk, raw=self.read)
        self.assertEqual(out["domain"], "rival.com")
        self.assertEqual(out["recent_checks"][0]["id"], self.run.pk)
        self.assertEqual(self.err("get_competitor", domain=TWIN, competitor_id=self.comp.pk), "Competitor not found.")
        self.assertEqual(self.err("get_competitor", domain=DOMAIN, competitor_id=999), "Competitor not found.")

    def test_change_detail(self):
        out = self.ok("get_competitor_change", domain=DOMAIN, change_id=self.chg.pk, raw=self.read)
        self.assertEqual(out["fields"][0]["name"], "title")
        kinds = {r["t"] for r in out["fields"][0]["rows"]}
        self.assertEqual(kinds, {"del", "add"})
        self.assertIsNone(out["sitewide"])
        self.assertEqual(self.err("get_competitor_change", domain=TWIN, change_id=self.chg.pk), "Change not found.")


class CompetitorWriteTests(CompetitorBase):
    def comp_state(self, site):
        return sorted((c.domain, c.name, c.scope, tuple(c.scope_prefixes), c.max_pages, c.active, c.is_own_site)
                      for c in Competitor.objects.filter(site=site))

    def test_update_partial_keeps_rest(self):
        self.comp.scope, self.comp.scope_prefixes, self.comp.max_pages = "prefixes", ["/blog/"], 20
        self.comp.save()
        out = self.ok("update_competitor", domain=DOMAIN, competitor_id=self.comp.pk, active=False)["competitor"]
        self.assertEqual((out["name"], out["scope"], out["sections"], out["max_pages"], out["active"]),
                         ("Rival", "prefixes", ["/blog/"], 20, False))
        out = self.ok("update_competitor", domain=DOMAIN, competitor_id=self.comp.pk, active=True, max_pages=0)
        self.assertEqual((out["competitor"]["active"], out["competitor"]["max_pages"]), (True, None))

    def test_delete(self):
        twin = Competitor.objects.create(site=self.twin, name="Rival", domain="rival.com")
        self.ok("delete_competitor", domain=DOMAIN, competitor_id=self.comp.pk)
        out = self.ok("delete_competitor", domain=TWIN, competitor_id=twin.pk)
        self.assertEqual(out["deleted"], "Rival")
        self.assertEqual(self.comp_state(self.site), self.comp_state(self.twin))
        self.assertFalse(Change.objects.exists())
        self.assertEqual(self.err("delete_competitor", domain=DOMAIN, competitor_id=self.comp.pk),
                         "Competitor not found.")

    def test_monitor_own(self):
        self.ok("monitor_own_site", domain=DOMAIN)
        out = self.ok("monitor_own_site", domain=TWIN)["competitor"]
        self.assertTrue(out["own_site"])
        self.assertEqual(Competitor.objects.filter(is_own_site=True).count(), 2)
        self.assertTrue(self.ok("list_competitors", domain=TWIN)["monitoring_own_site"])
        self.ok("monitor_own_site", domain=TWIN)
        Competitor.objects.filter(site=self.twin).delete()
        Competitor.objects.create(site=self.twin, name="Self", domain=TWIN)
        self.assertEqual(self.err("monitor_own_site", domain=TWIN),
                         "Your domain is already in the competitor list. Remove it first.")

    def test_reviewed(self):
        out = self.ok("set_change_reviewed", domain=DOMAIN, change_id=self.chg.pk, reviewed=True)
        self.assertEqual(out["updated"], 1)
        self.chg.refresh_from_db()
        self.assertIsNotNone(self.chg.reviewed_at)
        self.assertEqual(self.ok("set_change_reviewed", domain=DOMAIN, change_id=self.chg.pk, reviewed=True)["updated"], 0)
        self.ok("set_change_reviewed", domain=DOMAIN, change_id=self.chg.pk, reviewed=False)
        self.chg.refresh_from_db()
        self.assertIsNone(self.chg.reviewed_at)
        self.assertEqual(self.err("set_change_reviewed", domain=TWIN, change_id=self.chg.pk, reviewed=True),
                         "Change not found.")

    def test_reviewed_group_scope(self):
        a = Change.objects.create(competitor=self.comp, page=self.pg, check_run=self.run, kind=Change.UPDATED,
                                  detected_at=timezone.now(), sitewide_group="g1")
        b = Change.objects.create(competitor=self.comp, page=self.pg, check_run=self.run, kind=Change.UPDATED,
                                  detected_at=timezone.now(), sitewide_group="g1")
        self.assertEqual(self.ok("set_change_reviewed", domain=DOMAIN, change_id=a.pk, reviewed=True)["updated"], 1)
        self.assertEqual(self.ok("set_change_reviewed", domain=DOMAIN, change_id=b.pk, reviewed=True,
                                 scope="group")["updated"], 1)
        self.assertEqual(Change.objects.filter(sitewide_group="g1", reviewed_at__isnull=False).count(), 2)
        detail = self.ok("get_competitor_change", domain=DOMAIN, change_id=a.pk)
        self.assertEqual(detail["sitewide"]["count"], 2)

    @mock.patch("competitors.jobs.spawn", return_value=1)
    def test_start_check(self, spawn):
        out = self.ok("start_competitor_check", domain=DOMAIN)
        self.assertTrue(out["started"])
        spawn.assert_called_once_with(["--site", DOMAIN], mock.ANY)
        again = self.ok("start_competitor_check", domain=DOMAIN)
        self.assertEqual(again, {"started": False, "message": "A check is already running."})
        self.assertEqual(spawn.call_count, 1)

    @mock.patch("competitors.jobs.spawn", return_value=1)
    def test_start_check_one_and_none(self, spawn):
        out = self.ok("start_competitor_check", domain=DOMAIN, competitor_id=self.comp.pk)
        self.assertTrue(out["started"])
        spawn.assert_called_once_with(["--competitor", str(self.comp.pk)], mock.ANY)
        self.assertEqual(self.ok("start_competitor_check", domain=DOMAIN)["message"], "A check is already running.")
        none = self.ok("start_competitor_check", domain=TWIN)
        self.assertEqual(none["message"], "Nothing to check yet. Add a competitor or monitor your site first.")
        self.assertEqual(self.err("start_competitor_check", domain=DOMAIN, competitor_id=99), "Competitor not found.")
        self.assertEqual(spawn.call_count, 1)


class SuggestionCleanTests(Base):
    def test_accept_and_dismiss_normalise(self):
        out = self.ok("accept_keyword_suggestions", domain=DOMAIN, queries=["Trail  Pass", "", "trail pass"])
        self.assertEqual(out["tracking"], 1)
        self.assertEqual(list(Keyword.objects.filter(site=self.site).values_list("text", flat=True)),
                         ["trail pass"])
        self.assertEqual(self.ok("dismiss_keyword_suggestions", domain=DOMAIN, queries=[" First Time ", ""])
                         ["hidden"], 1)
        self.assertEqual(list(DismissedSuggestion.objects.filter(site=self.site).values_list("query", flat=True)),
                         ["first time"])

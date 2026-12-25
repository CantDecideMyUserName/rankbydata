import json
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from tracker.mcp import auth, tools, tools_site
from tracker.models import (
    AiSetupRun, AlertSetting, ContentGroup, EmailPref, GscPageDay, GscQueryDay, IndexPage, IndexSetting,
    IndexSitemap, Note, OppAction, Portfolio, SavedFilter, ShareLink, Site, SiteMigration, TopicCluster,
    UserSitePref,
)
from tracker.notify import page_alerts

DOMAIN = "mypassdesk.example"
TWIN = "twin.example"
OTHER = "tentdesk.example"
MISSING = "nope.example"
DAY = (timezone.localdate() - timedelta(days=3)).isoformat()
SKIP = {"id", "created", "updated", "fired_at", "last_used", "token_hash", "prefix", "last_viewed", "revoked", "finished", "applied"}
RULE = [{"field": "page", "op": "contains", "value": "/a/"}]

ARGS = {
    "create_notes": {"domain": DOMAIN, "notes": [{"date": DAY, "title": "x"}]},
    "reorder_sections": {"domain": DOMAIN, "ids": []},
    "reorder_topics": {"domain": DOMAIN, "ids": []},
    "update_brand": {"domain": DOMAIN, "brand_keywords": ["x"]},
    "create_saved_filter": {"name": "n", "filters": ["query:contains:x"], "domain": DOMAIN},
    "update_saved_filter": {"id": 1, "name": "n", "domain": DOMAIN},
    "delete_saved_filter": {"id": 1},
    "update_tracking_settings": {"domain": DOMAIN, "window_days": 28},
    "inspect_urls": {"domain": DOMAIN, "urls": ["https://x/"]},
    "update_indexing_settings": {"domain": DOMAIN, "max_pages": 10},
    "add_sitemap": {"domain": DOMAIN, "urls": ["https://x/s.xml"]},
    "update_sitemap": {"domain": DOMAIN, "id": 1, "selected": True},
    "delete_sitemap": {"domain": DOMAIN, "id": 1},
    "validate_sitemap": {"domain": DOMAIN, "urls": ["https://x/s.xml"]},
    "refresh_sitemaps": {"domain": DOMAIN},
    "add_action_item": {"domain": DOMAIN, "kind": "striking", "key": "q", "status": "done"},
    "update_action_item": {"domain": DOMAIN, "id": 1, "status": "done"},
    "delete_action_item": {"domain": DOMAIN, "id": 1},
    "update_alert_settings": {"domain": DOMAIN, "enabled": True},
    "run_alert_check": {"domain": DOMAIN},
    "update_email_prefs": {"mode": "all"},
    "send_test_email": {},
    "create_share_link": {"domain": DOMAIN},
    "delete_share_link": {"domain": DOMAIN},
    "apply_ai_run": {"domain": DOMAIN, "run_id": 1, "brand": True},
    "run_quick_setup": {"domain": DOMAIN},
    "set_up_all_sites": {"action": "ai", "domains": [DOMAIN]},
    "update_portfolio": {"portfolio_id": 1, "name": "n"},
    "update_migration": {"migration_id": 1, "name": "n"},
    "set_site_preferences": {"domain": DOMAIN, "favourite": True},
}
BAD = {
    "create_notes": ({"domain": DOMAIN, "notes": [{"title": "x"}]}, "Pick a date."),
    "reorder_sections": ({"domain": DOMAIN, "ids": [99999]}, "Some ids do not belong to this site."),
    "reorder_topics": ({"domain": DOMAIN, "ids": [99999]}, "Some ids do not belong to this site."),
    "update_brand": ({"domain": DOMAIN, "brand_regex": "("}, "not a valid regular expression"),
    "create_saved_filter": ({"name": "n", "filters": ["bogus:x"]}, "Add at least one filter to save."),
    "update_saved_filter": ({"id": 99999, "name": "n"}, "Not found."),
    "delete_saved_filter": ({"id": 99999}, "Not found."),
    "update_tracking_settings": ({"domain": DOMAIN, "window_days": 5}, "Pick one of 7, 14"),
    "inspect_urls": ({"domain": DOMAIN, "urls": ["https://x/"]}, "Turn on index checks first."),
    "update_indexing_settings": ({"domain": DOMAIN, "daily_limit": 0}, "must be a number from 1"),
    "add_sitemap": ({"domain": DOMAIN, "urls": ["https://evil.example/s.xml"]},
                    "Fix or remove the sitemaps that failed."),
    "update_sitemap": ({"domain": DOMAIN, "id": 99999, "selected": True}, "Sitemap not found."),
    "delete_sitemap": ({"domain": DOMAIN, "id": 99999}, "Sitemap not found."),
    "validate_sitemap": ({"domain": DOMAIN, "urls": []}, "Paste at least one sitemap address."),
    "add_action_item": ({"domain": DOMAIN, "kind": "striking", "key": " ", "status": "done"}, "Key is missing."),
    "update_action_item": ({"domain": DOMAIN, "id": 99999, "status": "done"}, "Item not found."),
    "delete_action_item": ({"domain": DOMAIN, "id": 99999}, "Item not found."),
    "update_alert_settings": ({"domain": DOMAIN, "drop_pct": 1}, "Pick a drop between"),
    "run_alert_check": ({"domain": DOMAIN}, "Turn alerts on first."),
    "update_email_prefs": ({"email": "nope"}, "does not look right"),
    "send_test_email": ({}, "Email is not set up"),
    "create_share_link": ({"domain": DOMAIN}, "Public address is not set"),
    "apply_ai_run": ({"domain": DOMAIN, "run_id": 99999}, "Not found."),
    "run_quick_setup": ({"domain": TWIN}, "There is no Google data"),
    "set_up_all_sites": ({"action": "ai"}, "Send domains to set up with AI."),
    "update_portfolio": ({"portfolio_id": 99999, "name": "n"}, "Portfolio not found."),
    "update_migration": ({"migration_id": 99999, "name": "n"}, "Site migration not found."),
    "set_site_preferences": ({"domain": DOMAIN}, "Send at least one field to change."),
}
NO_DOMAIN = {"delete_saved_filter", "update_email_prefs", "send_test_email", "set_up_all_sites", "update_portfolio",
             "update_migration"}


def seed(site):
    GscQueryDay.objects.bulk_create([
        GscQueryDay(site=site, date=date(2026, 11, 13) - timedelta(days=n), query=q, clicks=10, impressions=100,
                    position=5.0)
        for n in range(30) for q in ("trail pass calculator", "dog walking group trail pass", site.domain)])
    GscPageDay.objects.bulk_create([
        GscPageDay(site=site, date=date(2026, 11, 13) - timedelta(days=n), page=f"https://{site.domain}{p}",
                   clicks=10, impressions=100, position=5.0)
        for n in range(30) for p in ("/", "/calculators/a")])


def dump(qs):
    out = []
    for r in qs.values():
        r = {k: v for k, v in r.items() if k not in SKIP and not k.endswith("_id")}
        out.append(json.dumps(r, default=str, sort_keys=True).replace(TWIN, DOMAIN))
    return sorted(out)


def norm(data):
    return json.loads(json.dumps(data, default=str).replace(TWIN, DOMAIN))


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.site = Site.objects.create(name="Trail Pass", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}")
        self.twin = Site.objects.create(name="Twin", domain=TWIN, gsc_property=f"sc-domain:{TWIN}")
        self.other = Site.objects.create(name="Tents", domain=OTHER, gsc_property=f"sc-domain:{OTHER}")
        self.user = User.objects.create_user("owner", password="pw-test-123", email="o@example.com", is_staff=True)
        self.webuser = User.objects.create_user("web", password="pw-test-123", email="w@example.com", is_staff=True)
        self.rkey, self.read = auth.new_key(self.user, "Reader")
        self.ckey, self.change = auth.new_key(self.user, "Changer", level="change")
        self.web = Client()
        self.web.force_login(self.webuser)
        self.c = Client()

    def rpc(self, method, params=None, raw=None):
        r = self.c.post("/mcp/", data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                                                  "params": params or {}}),
                        content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {raw or self.change}")
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["result"]

    def tool(self, name, /, raw=None, **args):
        return self.rpc("tools/call", {"name": name, "arguments": args}, raw=raw)

    def ok(self, name, /, **args):
        res = self.tool(name, **args)
        self.assertFalse(res["isError"], res)
        return res["structuredContent"]

    def err(self, name, /, raw=None, **args):
        res = self.tool(name, raw=raw, **args)
        self.assertTrue(res["isError"], res)
        text = res["content"][0]["text"]
        self.assertNotIn("\n", text)
        return text

    def url(self, name, *args):
        return reverse(f"rt:api:{name}", args=args)

    def hit(self, method, name, *args, data=None):
        fn = getattr(self.web, method)
        if method in ("get", "delete"):
            r = fn(self.url(name, *args))
        else:
            r = fn(self.url(name, *args), data=json.dumps(data if data is not None else {}),
                   content_type="application/json")
        body = r.json()
        self.assertTrue(body.get("ok"), body)
        body.pop("ok")
        return body

    def state(self):
        return [m.objects.count() for m in (Note, SavedFilter, IndexSitemap, OppAction, AlertSetting, EmailPref,
                                            ShareLink, AiSetupRun, UserSitePref, ContentGroup, TopicCluster,
                                            Portfolio, SiteMigration)] + list(
            Site.objects.order_by("pk").values_list("brand_keywords", "brand_regex", "tracking_window"))

    def both(self, model, **kw):
        return model.objects.create(site=self.site, **kw), model.objects.create(site=self.twin, **kw)


class GeneralTests(Base):
    def test_every_tool_has_a_case(self):
        names = set(tools_site.TOOLS)
        self.assertEqual(len(names), 30)
        self.assertEqual(names, set(ARGS))
        for name, t in tools_site.TOOLS.items():
            self.assertEqual(t["level"], "change", name)
            self.assertEqual(t["destructive"], name.startswith("delete_"), name)
            self.assertTrue(t["description"], name)
            self.assertNotIn(chr(0x2014), t["description"])
            self.assertNotIn(chr(0x2013), t["description"])

    def test_listing_by_level(self):
        read = {t["name"] for t in self.rpc("tools/list", raw=self.read)["tools"]}
        change = {t["name"] for t in self.rpc("tools/list")["tools"]}
        self.assertFalse(set(tools_site.TOOLS) & read)
        self.assertTrue(set(tools_site.TOOLS) <= change)

    def test_read_key_gets_read_only_and_nothing_changes(self):
        before = self.state()
        for name, args in ARGS.items():
            with self.subTest(name):
                self.assertEqual(self.err(name, raw=self.read, **args), tools.READ_ONLY)
        self.assertEqual(self.state(), before)

    def test_unknown_domain(self):
        before = self.state()
        for name, args in ARGS.items():
            if name in NO_DOMAIN:
                continue
            with self.subTest(name):
                self.assertEqual(self.err(name, **{**args, "domain": MISSING}),
                                 f"Site not found: {MISSING}. Call get_sites for domains.")
        self.assertEqual(self.state(), before)

    def test_bad_input_is_one_line(self):
        Site.objects.filter(pk=self.twin.pk).update(gsc_property="")
        with override_settings(EMAIL_HOST="", SITE_URL="", DEBUG=False):
            for name, (args, text) in BAD.items():
                with self.subTest(name):
                    self.assertIn(text, self.err(name, **args))

    def test_schema_errors(self):
        self.assertIn("domain is required", self.err("update_brand"))
        self.assertIn("Unknown argument", self.err("update_brand", domain=DOMAIN, bogus=1))
        self.assertIn("must be one of", self.err("add_action_item", domain=DOMAIN, kind="x", key="q", status="done"))
        self.assertIn("must be one of", self.err("add_action_item", domain=DOMAIN, kind="striking", key="q",
                                                 status="open"))
        self.assertIn("Send at least one field", self.err("update_brand", domain=DOMAIN))


class NoteTests(Base):
    def test_batch_parity(self):
        notes = [{"date": DAY, "title": "One", "description": "d"},
                 {"date": DAY, "title": "Two", "scope": "pages", "pages": ["/a", "/b"]}]
        out = self.ok("create_notes", domain=DOMAIN, notes=notes)
        self.assertEqual([n["title"] for n in out["notes"]], ["One", "Two"])
        self.hit("post", "notes_batch", TWIN, data={"items": notes})
        self.assertEqual(dump(Note.objects.filter(site=self.site)), dump(Note.objects.filter(site=self.twin)))
        self.assertEqual(Note.objects.filter(site=self.site, author=self.user).count(), 2)

    def test_group_scope_and_all_or_none(self):
        g = ContentGroup.objects.create(site=self.site, name="G", rules=RULE)
        out = self.ok("create_notes", domain=DOMAIN,
                      notes=[{"date": DAY, "title": "G note", "scope": "group", "group_id": g.pk}])
        self.assertEqual(out["notes"][0]["group"], g.pk)
        self.assertIn("Pick a date.", self.err("create_notes", domain=DOMAIN,
                                               notes=[{"date": DAY, "title": "ok"}, {"title": "bad"}]))
        self.assertEqual(Note.objects.filter(site=self.site).count(), 1)

    def test_bad_batches(self):
        self.assertIn("Add at least one note.", self.err("create_notes", domain=DOMAIN, notes=[]))
        self.assertIn("Unknown note field shape", self.err("create_notes", domain=DOMAIN,
                                                           notes=[{"date": DAY, "title": "x", "shape": 1}]))
        self.assertIn("Add 100 notes or fewer.", self.err("create_notes", domain=DOMAIN,
                                                          notes=[{"date": DAY, "title": "x"}] * 101))


class RuleOrderTests(Base):
    def test_reorder_parity(self):
        for model, name, kind in ((ContentGroup, "reorder_sections", "groups"),
                                  (TopicCluster, "reorder_topics", "clusters")):
            a = [model.objects.create(site=self.site, name=n, rules=RULE, order=i) for i, n in enumerate("abc")]
            b = [model.objects.create(site=self.twin, name=n, rules=RULE, order=i) for i, n in enumerate("abc")]
            self.assertEqual(self.ok(name, domain=DOMAIN, ids=[a[2].pk, a[0].pk]), {"reordered": True})
            self.hit("post", f"settings_{kind}_order", TWIN, data={"ids": [b[2].pk, b[0].pk]})
            self.assertEqual(dump(model.objects.filter(site=self.site)), dump(model.objects.filter(site=self.twin)))
            self.assertEqual(list(model.objects.filter(site=self.site).order_by("order").values_list("name", flat=True)),
                             ["c", "a", "b"])

    def test_other_sites_ids_rejected(self):
        g = ContentGroup.objects.create(site=self.twin, name="x", rules=RULE)
        self.assertIn("do not belong", self.err("reorder_sections", domain=DOMAIN, ids=[g.pk]))


class BrandAndSettingsTests(Base):
    def fields(self, site):
        return Site.objects.filter(pk=site.pk).values("brand_keywords", "brand_regex", "tracking_window").get()

    def test_brand_parity(self):
        data = {"brand_keywords": ["Trail Pass", "trail pass", "calc"], "brand_regex": "trail.*"}
        out = self.ok("update_brand", domain=DOMAIN, **data)
        self.assertEqual(out["brand_keywords"], ["trail pass", "calc"])
        self.hit("put", "settings_brand", TWIN, data=data)
        self.assertEqual(self.fields(self.site), self.fields(self.twin))

    def test_brand_partial(self):
        self.ok("update_brand", domain=DOMAIN, brand_keywords=["a"])
        self.ok("update_brand", domain=DOMAIN, brand_regex="x")
        self.assertEqual(self.fields(self.site)["brand_keywords"], "a")

    def test_tracking_parity(self):
        out = self.ok("update_tracking_settings", domain=DOMAIN, window_days=28)
        self.assertEqual(out["window_days"], 28)
        self.hit("put", "tracking_settings", TWIN, data={"window_days": 28})
        self.assertEqual(self.fields(self.site), self.fields(self.twin))
        self.assertEqual(self.fields(self.site)["tracking_window"], 28)

    def test_indexing_settings_parity(self):
        data = {"enabled": True, "daily_limit": 50, "max_pages": 300}
        out = self.ok("update_indexing_settings", domain=DOMAIN, **data)
        self.assertEqual((out["enabled"], out["daily_limit"], out["max_pages"]), (True, 50, 300))
        self.hit("put", "indexing_settings", TWIN, data=data)
        self.assertEqual(dump(IndexSetting.objects.filter(site=self.site)),
                         dump(IndexSetting.objects.filter(site=self.twin)))

    def test_indexing_enable_needs_google(self):
        Site.objects.filter(pk=self.site.pk).update(gsc_property="")
        self.assertIn("Search Console", self.err("update_indexing_settings", domain=DOMAIN, enabled=True))


class SavedFilterTests(Base):
    def test_create_update_delete_parity(self):
        data = {"name": "Trail", "filters": ["query:contains:trail"], "source": "google"}
        out = self.ok("create_saved_filter", domain=DOMAIN, **data)["item"]
        self.assertEqual(out["site"], DOMAIN)
        self.hit("post", "saved_filters", data={**data, "site": TWIN})
        self.assertEqual(dump(SavedFilter.objects.filter(user=self.user)),
                         dump(SavedFilter.objects.filter(user=self.webuser)))
        sf = SavedFilter.objects.get(user=self.user)
        wf = SavedFilter.objects.get(user=self.webuser)
        patch = {"name": "Renamed", "filters": ["query:contains:new"]}
        self.ok("update_saved_filter", id=sf.pk, **patch)
        self.hit("patch", "saved_filter", wf.pk, data=patch)
        self.assertEqual(dump(SavedFilter.objects.filter(user=self.user)),
                         dump(SavedFilter.objects.filter(user=self.webuser)))
        self.assertEqual(self.ok("update_saved_filter", id=sf.pk, all_sites=True)["item"]["site"], None)
        self.assertEqual(self.ok("update_saved_filter", id=sf.pk, domain=OTHER)["item"]["site"], OTHER)
        self.assertEqual(self.ok("delete_saved_filter", id=sf.pk), {"deleted": True})
        self.hit("delete", "saved_filter", wf.pk)
        self.assertFalse(SavedFilter.objects.exists())

    def test_all_sites_when_domain_left_out(self):
        item = self.ok("create_saved_filter", name="Any", filters=["query:contains:x"])["item"]
        self.assertIsNone(item["site"])

    def test_duplicate_and_conflicts(self):
        self.ok("create_saved_filter", name="Same", filters=["query:contains:x"])
        self.assertIn("already a saved filter", self.err("create_saved_filter", name="same",
                                                         filters=["query:contains:y"]))
        sf = SavedFilter.objects.get()
        self.assertIn("not both", self.err("update_saved_filter", id=sf.pk, domain=DOMAIN, all_sites=True))
        self.assertIn("Send at least one field", self.err("update_saved_filter", id=sf.pk))

    def test_other_users_filter_not_found(self):
        sf = SavedFilter.objects.create(user=self.webuser, name="theirs", params="f=query%3Acontains%3Ax")
        self.assertEqual(self.err("delete_saved_filter", id=sf.pk), "Not found.")
        self.assertTrue(SavedFilter.objects.filter(pk=sf.pk).exists())


class IndexingTests(Base):
    def pages(self):
        for s in (self.site, self.twin):
            IndexSetting.objects.create(site=s, enabled=True)
            IndexPage.objects.create(site=s, url=f"https://{s.domain}/a", first_seen=timezone.now())

    def test_inspect_parity(self):
        self.pages()
        with mock.patch("tracker.indexing.rotation.inspect_one") as one, \
                mock.patch("tracker.indexing.rotation.snapshot_day") as snap:
            out = self.ok("inspect_urls", domain=DOMAIN, urls=[f"https://{DOMAIN}/a"])
            self.hit("post", "indexing_inspect", TWIN, data={"url": f"https://{TWIN}/a"})
        self.assertEqual(one.call_count, 2)
        self.assertEqual(snap.call_count, 2)
        self.assertEqual([r["url"] for r in out["results"]], [f"https://{DOMAIN}/a"])
        self.assertEqual(one.call_args_list[0].args[2].url, f"https://{DOMAIN}/a")

    def test_inspect_mixed_and_all_failed(self):
        self.pages()
        with mock.patch("tracker.indexing.rotation.inspect_one"), mock.patch("tracker.indexing.rotation.snapshot_day"):
            out = self.ok("inspect_urls", domain=DOMAIN, urls=[f"https://{DOMAIN}/a", f"https://{DOMAIN}/gone"])
            self.assertEqual(out["results"][1]["error"], "This page is not tracked.")
            self.assertIn("row", out["results"][0])
            self.assertEqual(self.err("inspect_urls", domain=DOMAIN, urls=[f"https://{DOMAIN}/gone"]),
                             "This page is not tracked.")
            self.assertIn("20 urls or fewer", self.err("inspect_urls", domain=DOMAIN, urls=["x"] * 21))
            self.assertIn("at least one url", self.err("inspect_urls", domain=DOMAIN, urls=[]))

    def test_inspect_quota(self):
        from tracker.indexing import rotation

        self.pages()
        with mock.patch("tracker.indexing.rotation.inspect_one", side_effect=rotation.NoQuota()):
            self.assertIn("used up", self.err("inspect_urls", domain=DOMAIN, urls=[f"https://{DOMAIN}/a"]))

    def sm(self, site, name):
        return f"https://{site.domain}/{name}.xml"

    def valid(self, urls):
        return [{"url": u, "ok": True, "status": 200, "count": 3, "is_index": False, "error": ""} for u in urls]

    def test_sitemap_parity(self):
        with mock.patch("tracker.indexing.discovery.validate", side_effect=self.valid):
            out = self.ok("add_sitemap", domain=DOMAIN, urls=[self.sm(self.site, "mine")])
            self.hit("post", "indexing_sitemaps", TWIN, data={"urls": [self.sm(self.twin, "mine")]})
        self.assertEqual(out["mode"], "custom")
        self.assertEqual(dump(IndexSitemap.objects.filter(site=self.site)),
                         dump(IndexSitemap.objects.filter(site=self.twin)))
        a, b = (IndexSitemap.objects.get(site=s) for s in (self.site, self.twin))
        self.ok("update_sitemap", domain=DOMAIN, id=a.pk, selected=False)
        self.hit("patch", "indexing_sitemap", TWIN, b.pk, data={"selected": False})
        self.assertEqual(dump(IndexSitemap.objects.filter(site=self.site)),
                         dump(IndexSitemap.objects.filter(site=self.twin)))
        self.ok("delete_sitemap", domain=DOMAIN, id=a.pk)
        self.hit("delete", "indexing_sitemap", TWIN, b.pk)
        self.assertFalse(IndexSitemap.objects.exists())

    def test_found_sitemap_cannot_be_deleted(self):
        s = IndexSitemap.objects.create(site=self.site, url=self.sm(self.site, "auto"), origin="gsc")
        self.assertIn("Only sitemaps you added", self.err("delete_sitemap", domain=DOMAIN, id=s.pk))
        self.assertTrue(IndexSitemap.objects.filter(pk=s.pk).exists())

    def test_failed_sitemap_adds_nothing(self):
        bad = [{"url": self.sm(self.site, "x"), "ok": False, "status": 403, "count": 0, "is_index": False,
                "error": "Failed with status 403."}]
        with mock.patch("tracker.indexing.discovery.validate", return_value=bad):
            self.assertIn("Fix or remove", self.err("add_sitemap", domain=DOMAIN, urls=[self.sm(self.site, "x")]))
        self.assertFalse(IndexSitemap.objects.exists())

    def test_validate_saves_nothing(self):
        with mock.patch("tracker.indexing.discovery.validate", side_effect=self.valid) as m:
            out = self.ok("validate_sitemap", domain=DOMAIN, urls=[self.sm(self.site, "v")])
        m.assert_called_once()
        self.assertTrue(out["results"][0]["ok"])
        self.assertFalse(IndexSitemap.objects.exists())

    def test_sitemap_checks_are_limited(self):
        with mock.patch("tracker.api.indexing.SITEMAP_LIMITS", ((1, 10 ** 10, "a minute"),)), \
                mock.patch("tracker.indexing.discovery.validate", side_effect=self.valid) as m:
            self.ok("validate_sitemap", domain=DOMAIN, urls=[self.sm(self.site, "v")])
            for tool, extra in (("validate_sitemap", {"urls": [self.sm(self.site, "v")]}),
                                ("add_sitemap", {"urls": [self.sm(self.site, "v")]}), ("refresh_sitemaps", {})):
                self.assertIn("Try again in a minute", self.err(tool, domain=DOMAIN, **extra))
        m.assert_called_once()

    def test_refresh_parity(self):
        found = {"sitemaps": 1, "pages": 0, "new": 0, "dropped": 0, "errors": []}
        with mock.patch("tracker.indexing.discovery.refresh", return_value=found) as m:
            out = self.ok("refresh_sitemaps", domain=DOMAIN)
            web = self.hit("post", "indexing_sitemaps_refresh", TWIN)
        self.assertEqual(m.call_count, 2)
        self.assertEqual(m.call_args_list[0].args[0], self.site)
        self.assertEqual(norm(out), norm(web))


class ActionItemTests(Base):
    def test_parity(self):
        data = {"kind": "striking", "key": "trail pass", "status": "done", "note": "Fixed"}
        out = self.ok("add_action_item", domain=DOMAIN, **data)["item"]
        self.assertEqual(out["status"], "done")
        self.hit("post", "opps_action_items", TWIN, data=data)
        self.assertEqual(dump(OppAction.objects.filter(site=self.site)), dump(OppAction.objects.filter(site=self.twin)))
        a, b = (OppAction.objects.get(site=s) for s in (self.site, self.twin))
        self.ok("update_action_item", domain=DOMAIN, id=a.pk, status="dismissed", note="")
        self.hit("patch", "opps_action_item", TWIN, b.pk, data={"status": "dismissed", "note": ""})
        self.assertEqual(dump(OppAction.objects.filter(site=self.site)), dump(OppAction.objects.filter(site=self.twin)))
        self.ok("delete_action_item", domain=DOMAIN, id=a.pk)
        self.hit("delete", "opps_action_item", TWIN, b.pk)
        self.assertFalse(OppAction.objects.exists())

    def test_marking_again_updates(self):
        self.ok("add_action_item", domain=DOMAIN, kind="ctr", key="q", status="done")
        self.ok("add_action_item", domain=DOMAIN, kind="ctr", key="q", status="dismissed", note="n")
        row = OppAction.objects.get()
        self.assertEqual((row.status, row.note), ("dismissed", "n"))

    def test_other_sites_item_not_found(self):
        row = OppAction.objects.create(site=self.twin, kind="ctr", key="q", key_hash=OppAction.hash_key("q"),
                                       status="done")
        self.assertEqual(self.err("delete_action_item", domain=DOMAIN, id=row.pk), "Item not found.")


class NotifyTests(Base):
    def test_alert_settings_parity(self):
        data = {"enabled": True, "drop_pct": 40, "min_clicks": 5, "position_drop": 4, "tracked_keywords": False}
        out = self.ok("update_alert_settings", domain=DOMAIN, **data)
        self.assertEqual(out["setting"]["drop_pct"], 40)
        self.hit("put", "alert_settings", TWIN, data=data)
        self.assertEqual(dump(AlertSetting.objects.filter(user=self.user)),
                         dump(AlertSetting.objects.filter(user=self.webuser)))

    def test_alert_check_parity(self):
        AlertSetting.objects.create(site=self.site, user=self.user, enabled=True)
        AlertSetting.objects.create(site=self.twin, user=self.webuser, enabled=True)
        self.assertEqual(norm(self.ok("run_alert_check", domain=DOMAIN)),
                         norm(self.hit("post", "alert_check", TWIN)))

    def test_email_prefs_parity(self):
        data = {"mode": "custom", "weekly_indexing": False, "drop_alerts": True, "page_changes": False,
                "email": "new@example.com"}
        out = self.ok("update_email_prefs", **data)
        self.assertEqual((out["mode"], out["weekly_indexing"]), ("custom", False))
        self.assertFalse(page_alerts.wanted(self.user))
        self.hit("put", "email_prefs", data=data)
        self.assertEqual(dump(EmailPref.objects.filter(user=self.user)), dump(EmailPref.objects.filter(user=self.webuser)))
        self.user.refresh_from_db()
        self.webuser.refresh_from_db()
        self.assertEqual(self.user.email, self.webuser.email)

    def test_email_prefs_never_list_users(self):
        self.user.is_superuser = True
        self.user.save()
        self.assertNotIn("users", self.ok("update_email_prefs", mode="all"))

    def test_test_email(self):
        with override_settings(EMAIL_HOST="smtp.example.test", DEFAULT_FROM_EMAIL="rt@example.test"):
            out = self.ok("send_test_email")
        self.assertEqual(out, {"sent": True, "to": "o@example.com"})
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["o@example.com"])

    def test_test_email_needs_address(self):
        self.user.email = ""
        self.user.save()
        with override_settings(EMAIL_HOST="smtp.example.test", DEFAULT_FROM_EMAIL="rt@example.test"):
            self.assertEqual(self.err("send_test_email"), "Add your email address first.")
        self.assertEqual(len(mail.outbox), 0)


@override_settings(SITE_URL="https://rank.example.com")
class ShareTests(Base):
    def test_parity(self):
        out = self.ok("create_share_link", domain=DOMAIN, params="range=3m&cmp=prev")
        self.assertTrue(out["url"].startswith("https://rank.example.com/"))
        self.hit("post", "share_link", TWIN, data={"params": "range=3m&cmp=prev"})
        self.assertEqual(dump(ShareLink.objects.filter(site=self.site)), dump(ShareLink.objects.filter(site=self.twin)))
        self.assertEqual(ShareLink.objects.get(site=self.site).created_by, self.user)
        self.assertEqual(self.ok("delete_share_link", domain=DOMAIN), {"link": None})
        self.hit("delete", "share_link", TWIN)
        self.assertEqual(dump(ShareLink.objects.filter(site=self.site)), dump(ShareLink.objects.filter(site=self.twin)))
        self.assertTrue(ShareLink.objects.get(site=self.site).revoked)

    def test_default_params_and_ignored_filter(self):
        self.assertIn("url", self.ok("create_share_link", domain=DOMAIN))
        out = self.ok("create_share_link", domain=DOMAIN, params="f=bogus%3Ax%3Ay")
        self.assertEqual(out["warnings"], ["Filter ignored: bogus:x:y"])


@override_settings(DEEPSEEK_API_KEY="test-key")
class AiTests(Base):
    OUTPUT = {"brand": {"keywords": ["alpha", "beta"], "regex": ""}, "summary": "",
              "clusters": [{"name": "Calcs", "priority": False,
                            "rules": [{"field": "query", "op": "contains", "value": "calc"}]}],
              "groups": [{"name": "Blog", "priority": False, "rules": RULE}]}

    def runs(self):
        return [AiSetupRun.objects.create(site=s, user=self.user, kind="full", status="done", output=self.OUTPUT)
                for s in (self.site, self.twin)]

    def snap(self, site):
        return (list(ContentGroup.objects.filter(site=site).values_list("name", "rules")),
                list(TopicCluster.objects.filter(site=site).values_list("name", "rules")),
                Site.objects.get(pk=site.pk).brand_keywords)

    def test_apply_parity(self):
        a, b = self.runs()
        picks = {"brand": [1], "clusters": True, "groups": False}
        out = self.ok("apply_ai_run", domain=DOMAIN, run_id=a.pk, **picks)
        self.hit("post", "ai_apply", TWIN, b.pk, data=picks)
        self.assertEqual(self.snap(self.site), self.snap(self.twin))
        self.assertEqual(self.snap(self.site)[2], "beta")
        self.assertEqual(out["applied"]["brand_added"], ["beta"])
        self.assertEqual(out["run"]["id"], a.pk)
        self.assertNotIn("output", out["run"])
        a.refresh_from_db()
        self.assertIsNotNone(a.applied)

    def test_apply_twice_and_bad_picks(self):
        a, _ = self.runs()
        self.assertIn("Tick at least one", self.err("apply_ai_run", domain=DOMAIN, run_id=a.pk))
        self.assertIn("no suggestion 5", self.err("apply_ai_run", domain=DOMAIN, run_id=a.pk, clusters=[5]))
        self.ok("apply_ai_run", domain=DOMAIN, run_id=a.pk, groups=True)
        self.assertIn("applied already", self.err("apply_ai_run", domain=DOMAIN, run_id=a.pk, groups=True))

    def test_other_sites_run_not_found(self):
        _, b = self.runs()
        self.assertEqual(self.err("apply_ai_run", domain=DOMAIN, run_id=b.pk, brand=True), "Not found.")

    def test_quick_setup_parity(self):
        seed(self.site)
        seed(self.twin)
        out = self.ok("run_quick_setup", domain=DOMAIN)
        self.hit("post", "ai_quick", TWIN)
        self.assertEqual(out["run"]["status"], "done")
        names = [[(c["name"], g["name"]) for c, g in zip(r.output["clusters"], r.output["groups"])]
                 for r in (AiSetupRun.objects.get(site=s) for s in (self.site, self.twin))]
        self.assertEqual(names[0], names[1])
        self.assertEqual(AiSetupRun.objects.filter(site=self.site).values_list("kind", "status", "model").get(),
                         AiSetupRun.objects.filter(site=self.twin).values_list("kind", "status", "model").get())

    def test_set_up_all_sites_ai(self):
        seed(self.site)
        seed(self.twin)
        with mock.patch("tracker.ai.setup.start_many") as many:
            with self.captureOnCommitCallbacks(execute=True):
                out = self.ok("set_up_all_sites", action="ai", domains=[DOMAIN])
            with self.captureOnCommitCallbacks(execute=True):
                web = self.hit("post", "setup_ai", data={"domains": [TWIN]})
        self.assertEqual(many.call_count, 2)
        self.assertEqual(many.call_args_list[0].args[1], self.user)
        self.assertEqual(norm(out)["results"][DOMAIN]["queued"], True)
        self.assertEqual(norm(out)["results"][DOMAIN]["ok"], norm(web)["results"][DOMAIN]["ok"])

    def test_set_up_all_sites_ai_unknown_and_unset(self):
        seed(self.site)
        self.assertEqual(self.err("set_up_all_sites", action="ai", domains=[MISSING]),
                         f"Site not found: {MISSING}.")
        with override_settings(DEEPSEEK_API_KEY=""):
            self.assertEqual(self.err("set_up_all_sites", action="ai", domains=[DOMAIN]), "AI is not set up")

    def test_set_up_all_sites_apply_parity(self):
        seed(self.site)
        seed(self.twin)
        picks = {}
        for s in (self.site, self.twin):
            names = self.suggested(s)
            picks[s.domain] = {"brand": names["brand"][:1], "clusters": names["clusters"][:1],
                               "groups": names["groups"][:1]}
        out = self.ok("set_up_all_sites", action="apply", sites={DOMAIN: picks[DOMAIN]})
        web = self.hit("post", "setup_apply", data={"sites": {TWIN: picks[TWIN]}})
        self.assertTrue(out["results"][DOMAIN]["applied"]["brand_added"])
        a, b = out["results"][DOMAIN]["applied"], web["results"][TWIN]["applied"]
        for key in ("regex", "summary", "skipped"):
            self.assertEqual(a[key], b[key])
        for key in ("clusters", "groups"):
            self.assertEqual([x["name"] for x in a[key]], [x["name"] for x in b[key]])
        self.assertEqual(len(a["brand_added"]), len(b["brand_added"]))
        self.assertEqual(self.snap(self.site)[:2], self.snap(self.twin)[:2])

    def suggested(self, site):
        from tracker.ai import quick

        out = quick.suggest(site)
        return {"brand": out["brand"]["keywords"], "clusters": [c["name"] for c in out["clusters"]],
                "groups": [g["name"] for g in out["groups"]]}

    def test_set_up_all_sites_apply_unknown_and_empty(self):
        self.assertEqual(self.err("set_up_all_sites", action="apply", sites={MISSING: {"brand": ["x"]}}),
                         f"Site not found: {MISSING}.")
        self.assertIn("Send sites", self.err("set_up_all_sites", action="apply"))
        self.assertIn("Send sites", self.err("set_up_all_sites", action="apply", sites={}))


class OverviewTests(Base):
    def test_portfolio_parity(self):
        a = Portfolio.objects.create(owner=self.user, name="P", color="#3b6fe8")
        b = Portfolio.objects.create(owner=self.webuser, name="P", color="#3b6fe8")
        data = {"name": "Renamed", "color": "#AABBCC", "shared": True}
        out = self.ok("update_portfolio", portfolio_id=a.pk, **data)["item"]
        self.assertEqual((out["name"], out["color"], out["shared"]), ("Renamed", "#aabbcc", True))
        self.hit("patch", "portfolio", b.pk, data=data)
        self.assertEqual(dump(Portfolio.objects.filter(owner=self.user)),
                         dump(Portfolio.objects.filter(owner=self.webuser)))

    def test_portfolio_rejects_shared_with(self):
        p = Portfolio.objects.create(owner=self.user, name="P")
        self.assertEqual(self.err("update_portfolio", portfolio_id=p.pk, shared_with=[self.webuser.pk]),
                         "Unknown argument shared_with.")
        self.assertNotIn("shared_with", tools.TOOLS["update_portfolio"]["inputSchema"]["properties"])
        self.assertEqual(p.shared_with.count(), 0)

    def test_portfolio_keeps_sites_and_bad_values(self):
        p = Portfolio.objects.create(owner=self.user, name="P")
        p.sites.add(self.site)
        self.ok("update_portfolio", portfolio_id=p.pk, name="Q")
        self.assertEqual(list(p.sites.all()), [self.site])
        self.assertIn("Pick a colour", self.err("update_portfolio", portfolio_id=p.pk, color="red"))
        self.assertIn("Send at least one", self.err("update_portfolio", portfolio_id=p.pk))

    def test_portfolio_duplicate_name(self):
        Portfolio.objects.create(owner=self.user, name="Taken")
        p = Portfolio.objects.create(owner=self.user, name="Mine")
        self.assertIn("already have a portfolio called Taken", self.err("update_portfolio", portfolio_id=p.pk,
                                                                        name="Taken"))

    def test_migration_parity(self):
        a = SiteMigration.objects.create(owner=self.user, name="M", from_site=self.site, to_site=self.twin)
        b = SiteMigration.objects.create(owner=self.webuser, name="M", from_site=self.site, to_site=self.twin)
        out = self.ok("update_migration", migration_id=a.pk, name="Moved", to_domain=OTHER, shared=True)["item"]
        self.hit("patch", "migration", b.pk, data={"name": "Moved", "to": OTHER, "shared": True})
        self.assertEqual(dump(SiteMigration.objects.filter(owner=self.user)),
                         dump(SiteMigration.objects.filter(owner=self.webuser)))
        a.refresh_from_db()
        self.assertEqual((a.name, a.to_site, a.from_site, a.shared), ("Moved", self.other, self.site, True))
        self.assertEqual(out["name"], "Moved")

    def test_migration_bad_values(self):
        m = SiteMigration.objects.create(owner=self.user, name="M", from_site=self.site, to_site=self.twin)
        self.assertIn("two different sites", self.err("update_migration", migration_id=m.pk, to_domain=DOMAIN))
        self.assertIn("Unknown site", self.err("update_migration", migration_id=m.pk, from_domain=MISSING))
        self.assertIn("Send at least one", self.err("update_migration", migration_id=m.pk))

    def test_migration_other_owner_cannot_be_seen(self):
        m = SiteMigration.objects.create(owner=self.webuser, name="M", from_site=self.site, to_site=self.twin)
        self.assertIn("not found", self.err("update_migration", migration_id=m.pk, name="X"))
        m.refresh_from_db()
        self.assertEqual(m.name, "M")

    def test_preferences_parity(self):
        out = self.ok("set_site_preferences", domain=DOMAIN, favourite=True, hidden=False)
        self.assertEqual((out["favourite"], out["hidden"]), (True, False))
        self.hit("put", "prefs", TWIN, data={"favourite": True, "hidden": False})
        self.assertEqual(dump(UserSitePref.objects.filter(user=self.user)),
                         dump(UserSitePref.objects.filter(user=self.webuser)))
        self.ok("set_site_preferences", domain=DOMAIN, hidden=True)
        pref = UserSitePref.objects.get(user=self.user)
        self.assertEqual((pref.favourite, pref.hidden), (True, True))

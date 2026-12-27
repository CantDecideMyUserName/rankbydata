import json
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase

from accounts.tests.fake import LoginMixin
from dash import shell
from dash.pages import SITE
from hooks import formats, messages, sender
from hooks.models import Channel, Delivery
from tracker import profiles
from tracker.mcp import auth
from tracker.models import AlertEvent, GoogleConnection, GscPageDay, GscQueryDay, GscSiteDay, Portfolio, Site
from tracker.notify import alerts
from tracker.share import links

User = get_user_model()
KEY, NAME = "ann.bakes.tiktok-profile", "@Ann.Bakes on TikTok"
END = date(2026, 12, 20)
VIDEO = "https://www.tiktok.com/@ann.bakes/video/1"


class Base(LoginMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.ann, conn = self.person("ann")
        self.bob, _ = self.person("bob")
        self.site = Site.objects.create(name=NAME, domain=KEY, platform="tiktok", google_conn=conn, brand_regex="ann\\.bakes",
                                        gsc_property="sc-creator-profile:tiktok.com/user/Ann.Bakes")
        self.web = Site.objects.create(name="Ann", domain="ann.example", gsc_property="sc-domain:ann.example", google_conn=conn)
        for site, page in ((self.site, VIDEO), (self.web, "https://ann.example/a")):
            for n in range(40):
                row = {"site": site, "date": END - timedelta(days=n), "clicks": 9, "impressions": 90, "position": 4.0}
                GscSiteDay.objects.create(**row)
                GscQueryDay.objects.create(**row, query="rye bread")
                GscPageDay.objects.create(**row, page=page)
        self.client.force_login(self.ann)

    def person(self, name):
        user = User.objects.create_user(name, f"{name}@example.com")
        return user, GoogleConnection.objects.create(owner=user, kind=GoogleConnection.OAUTH, client_email=user.email, secret="x")

    def html(self, path, code=200):
        r = self.client.get(path)
        self.assertEqual(r.status_code, code, path)
        return r.content.decode()

    # what a person can read
    def shown(self, html):
        return html.partition("<body")[2].partition('id="boot"')[0].replace(f"/{KEY}/", "/")


class PageTests(Base):
    def test_every_page_opens(self):
        for key, page in SITE.items():
            for section in ("", *(f"{s}/" for s in page.sections)):
                with self.subTest(f"{key}/{section}"):
                    html = self.html(f"/{KEY}/{page.path}{section}")
                    refused = f"{NAME} is a social profile." in html
                    self.assertEqual(refused, profiles.no_page(self.site, key, section.strip("/")))
                    self.assertNotIn("is a social profile.", self.html(f"/ann.example/{page.path}{section}"))

    def test_menu_and_tabs(self):
        request = RequestFactory().get("/")
        request.user = self.ann
        labels = lambda site: [i["label"] for g in shell.menu(request, "today", "", site)["groups"] for i in g]
        self.assertEqual(labels(self.site), [
            "Today", "Performance", "AI traffic", "Forecast", "Opportunities", "Topics", "Tracked keywords", "Tasks", "Alerts",
            "Updates and effects", "Share with client", "Settings"])
        self.assertIn("Site audit", labels(self.web))
        self.assertEqual(shell.tabs("performance", KEY), [])
        self.assertEqual(len(shell.tabs("performance", "ann.example")), 4)

    def test_the_name_is_the_handle(self):
        for path in ("today/", "google/", "settings/", "settings/data/", "alerts/", "opportunities/", "audit/"):
            shown = self.shown(self.html(f"/{KEY}/{path}"))
            self.assertIn(NAME, shown, path)
            self.assertNotIn(KEY, shown, path)

    def test_drawn_icon(self):
        with mock.patch("competitors.favicon.get_icon") as look:
            r = self.client.get(f"/{KEY}/favicon/")
        self.assertEqual((r.status_code, r["Content-Type"]), (200, "image/svg+xml"))
        look.assert_not_called()

    def test_no_profile_no_difference(self):
        self.site.delete()
        self.assertNotIn("social", self.html("/sites/").lower().partition("<body")[2])


class ApiTests(Base):
    ONLY_WEBSITES = ("audit/", "links/", "uptime/", "speed/", "competitors/", "bots/", "indexnow/", "live-positions/", "ai-mentions/")

    def test_plain_answer_not_an_error(self):
        for path in self.ONLY_WEBSITES:
            with self.subTest(path):
                r = self.client.get(f"/api/s/{KEY}/{path}")
                if r.status_code == 404:
                    # address of another shape
                    self.assertEqual(self.client.get(f"/api/s/ann.example/{path}").status_code, 404)
                    continue
                self.assertEqual((r.status_code, r.json()["error"]["message"]), (409, profiles.WEBSITES_ONLY))

    def test_nobody_else_learns_of_it(self):
        self.client.force_login(self.bob)
        for path in (*self.ONLY_WEBSITES, "google/overview/", "today/", "notes/"):
            with self.subTest(path):
                there, nowhere = (self.client.get(f"/api/s/{d}/{path}") for d in (KEY, "nobody.tiktok-profile"))
                self.assertEqual((there.status_code, there.content.replace(KEY.encode(), b"")),
                                 (nowhere.status_code, nowhere.content.replace(b"nobody.tiktok-profile", b"")))
                self.assertEqual(there.status_code, 404)
        for page in ("google/", "audit/", "favicon/"):
            self.assertEqual(self.client.get(f"/{KEY}/{page}").status_code, 404)

    def test_portfolio_with_both(self):
        folder = Portfolio.objects.create(owner=self.ann, name="All of it")
        folder.sites.set([self.site, self.web])
        self.assertIn(NAME, self.html(f"/portfolios/?p={folder.pk}"))


class ToolTests(Base):
    def call(self, tool, **args):
        _, raw = auth.new_key(self.ann, "Reader")
        r = self.client.post("/mcp/", data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": tool, "arguments": args}}), content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {raw}")
        out = r.json()["result"]
        return out, json.loads(out["content"][0]["text"]) if not out.get("isError") else out["content"][0]["text"]

    def test_list_and_get_say_what_it_is(self):
        _, body = self.call("get_sites")
        rows = {r["domain"]: r for r in body["sites"]}
        want = {"name": NAME, "platform": "tiktok", "social_profile": True}
        self.assertEqual({k: rows[KEY].get(k) for k in want}, want)
        self.assertNotIn("social_profile", rows["ann.example"])
        for tool in ("get_search_traffic", "list_queries", "list_pages", "get_site_setup"):
            with self.subTest(tool):
                _, body = self.call(tool, domain=KEY)
                self.assertEqual({k: body.get(k) for k in want}, want)
                self.assertNotIn("social_profile", self.call(tool, domain="ann.example")[1])

    def test_website_tools_say_so(self):
        for tool in ("get_index_totals", "list_competitors", "get_page_speed", "get_site_audit", "get_uptime", "list_sitemaps", "list_redirects"):
            out, said = self.call(tool, domain=KEY)
            self.assertEqual((out.get("isError"), said), (True, profiles.WEBSITES_ONLY), tool)

    def test_scores_name_the_profile(self):
        _, body = self.call("get_site_scores")
        self.assertEqual({r["domain"]: r.get("name") for r in body["sites"]}, {KEY: NAME, "ann.example": None})
        self.assertEqual(self.call("get_site_scores", domain=KEY)[1]["sites"][0]["platform"], "tiktok")

    def test_which_tools_read_a_website(self):
        for name in ("get_sites", "get_search_traffic", "list_queries", "get_report", "create_note", "get_opportunities",
                     "get_comparison", "update_tracking_settings", "move_tracked_keywords", "create_client_report", "list_topics", "get_site_scores"):
            self.assertFalse(profiles.no_tool(name, {"domain": KEY}), name)
        self.assertFalse(profiles.no_tool("get_site_audit", {"domain": "ann.example"}))
        self.assertFalse(profiles.no_tool("get_site_audit", {}))


class SentTests(Base):
    def setUp(self):
        super().setUp()
        self.event = AlertEvent.objects.create(user=self.ann, site=self.site, kind="site", label="All clicks", metric="clicks",
                                               before=90, after=20, window_start=END - timedelta(days=6), window_end=END)

    def test_drop_mail(self):
        said = json.dumps(alerts.build_digest(self.ann, [self.event]), default=str)
        self.assertIn(NAME, said)
        self.assertNotIn(f'"{KEY}"', said)

    def test_chat_message_arrives_with_the_name(self):
        channel = Channel.objects.create(user=self.ann, kind="slack", name="Team", secret="x", alerts=["drops"])
        message = messages.drops([self.event])
        row = Delivery.objects.create(channel=channel, alert="drops", title="Drops", message=message)
        row.sites.set([self.site])
        self.assertTrue(sender._allowed(row))
        self.assertEqual(len(row.message["sites"]), 1)
        self.assertEqual(formats._name(row.message["sites"][0]), NAME)

    def test_shared_link(self):
        link, token = links.create(self.site, self.ann, {})[:2]
        self.client.logout()
        html = self.html(f"/share/{token}/")
        self.assertIn(NAME, html)
        self.assertNotIn(KEY, self.shown(html))

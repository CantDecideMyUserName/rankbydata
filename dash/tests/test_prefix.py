import json
import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.tests.fake import PASSWORD, LoginMixin
from tracker.mcp import auth
from tracker.models import BingConnection, Site
from tracker.share import links

from .helpers import PREFIX, PrefixClient, PrefixMixin

User = get_user_model()
MINE, THEIRS = "mine.example", "theirs.example"


class PrefixTests(PrefixMixin, LoginMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.boss = User.objects.create_user("boss", password="pw-test-123", is_superuser=True, is_staff=True)
        self.theirs = Site.objects.create(name="Theirs", domain=THEIRS, gsc_property=f"sc-domain:{THEIRS}")

    def log_in(self, email, password=PASSWORD, client=None, **extra):
        return (client or self.client).post(f"{PREFIX}/login/", {"username": email, "password": password, **extra})

    def walker(self):
        self.log_in_as("walker@example.com")
        me = User.objects.get(username="walker@example.com")
        conn = BingConnection.objects.create(owner=me, secret="x")
        Site.objects.create(name="Mine", domain=MINE, bing_conn=conn, bing_site_url=f"https://{MINE}/")
        Site.objects.create(name="Mcp", domain=f"mcp.{MINE}", bing_conn=conn)
        return me

    def get(self, path, **kw):
        return self.client.get(PREFIX + path, **kw)

    def test_only_the_prefix_answers(self):
        for path in ("/", "/login/", "/today/", "/dashboardx/", "/static/dash/kit.css"):
            self.assertEqual(self.client.get(path).status_code, 404, path)
        self.assertEqual(self.get("/login/").status_code, 200)
        self.assertEqual(self.client.get(PREFIX).status_code, 302)

    def test_login_keeps_the_prefix_and_its_cookies(self):
        self.assertEqual(self.get("/today/")["Location"], f"{PREFIX}/login/?next={PREFIX}/today/")
        self.walker()
        self.client = PrefixClient()
        res = self.log_in("walker@example.com")
        self.assertEqual(res["Location"], f"{PREFIX}/")
        self.assertEqual(res.cookies["rbd_sessionid"]["path"], PREFIX)
        self.assertEqual(self.get("/login/").status_code, 302)
        self.assertEqual({c["path"] for c in self.client.cookies.values()}, {PREFIX})

    def test_person_cannot_open_another_persons_site(self):
        self.walker()
        for page in ("", "today/", "google/", "bing/", "keywords/", "settings/", "settings/data/", "favicon/"):
            self.assertEqual(self.get(f"/{THEIRS}/{page}").status_code, 404, page)
        for old in ("", "keywords/", "settings/brand/"):
            self.assertEqual(self.get(f"/s/{THEIRS}/{old}").status_code, 404, old)
        for name in ("meta/", "chart/", "queries/", "bing/chart/", "export/queries.csv"):
            res = self.get(f"/api/s/{THEIRS}/{name}")
            self.assertEqual((res.status_code, res.json()["error"]["code"]), (404, "not_found"), name)
        self.assertEqual(self.get(f"/{MINE}/today/").status_code, 200)
        self.assertEqual(self.get(f"/api/s/{MINE}/meta/").status_code, 200)

    def test_share_link_works_without_login(self):
        _, token = links.create(self.theirs, self.boss, "range=28d")
        page = self.get(f"/share/{token}/", follow=True)
        self.assertEqual(page.status_code, 200)
        self.assertNotIn("login", page.request["PATH_INFO"])
        meta = self.get(f"/share/{token}/api/s/{THEIRS}/meta/")
        self.assertEqual(meta.status_code, 200)
        self.assertEqual(self.get(f"/share/{token}/api/s/{MINE}/meta/").status_code, 404)
        # a login of another person changes nothing
        self.walker()
        self.assertEqual(self.get(f"/share/{token}/api/s/{THEIRS}/meta/").status_code, 200)

    def mcp(self, raw, method, params=None):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
        return PrefixClient().post(f"{PREFIX}/mcp/", body, content_type="application/json",
                                   HTTP_AUTHORIZATION=f"Bearer {raw}")

    def test_mcp_works(self):
        _, raw = auth.new_key(self.boss, "k", level="full")
        self.assertEqual(self.mcp(raw, "tools/list").status_code, 200)
        self.assertEqual(self.mcp("wrong", "tools/list").status_code, 401)
        # these look up API views by address
        for name, args in (("get_search_traffic", {"domain": THEIRS}),
                           ("get_report", {"domain": THEIRS, "source": "google", "report": "queries"})):
            res = self.mcp(raw, "tools/call", {"name": name, "arguments": args}).json()
            self.assertNotIn("Traceback", json.dumps(res))
            self.assertIn("result", res, name)

    def test_every_address_in_a_page_has_the_prefix(self):
        self.client.force_login(self.boss)
        self.assertEqual(reverse("dash:today", args=[THEIRS]), f"{PREFIX}/{THEIRS}/today/")
        for page in ("/", f"/{THEIRS}/google/", "/account/ai/", "/login/"):
            html = self.get(page, follow=True).content.decode()
            found = re.findall(r'(?:href|src|action)="(/[^"]*)"', html)
            self.assertTrue(found, page)
            self.assertEqual([a for a in found if not a.startswith(PREFIX + "/")], [], page)

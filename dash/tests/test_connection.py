import json
from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase

from tracker.connections import oauth
from tracker.models import (
    BingConnection, ClarityConnection, Ga4SiteDay, GoogleConnection, GscQueryDay, GscSiteDay, Site,
)
from tracker.tests.test_connections import PEM_BODY, key_json

User = get_user_model()
SHOP, OTHER = "shop.example.co.uk", "other.example"
WHOLE, WWW = f"sc-domain:{SHOP}", f"https://www.{SHOP}/"
GA = [{"id": "properties/11", "name": "Shop website", "account": "Shop"},
      {"id": "properties/22", "name": "Blog", "account": "Shop"}]


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.pat, self.sam = (User.objects.create_user(n, password="pw-test-123") for n in ("pat", "sam"))
        self.boss = User.objects.create_user("boss", is_staff=True, is_superuser=True)
        self.conn = self.google(self.pat, "pat@gmail.example")
        self.site = Site.objects.create(domain=SHOP, name="Shop", gsc_property=WHOLE, google_conn=self.conn)
        self.client.force_login(self.pat)
        spots = {"props": ("tracker.sources.gsc.list_properties", [WHOLE, WWW, f"sc-domain:{OTHER}"]),
                 "ga": ("tracker.sources.ga4.named_properties", GA),
                 "backfill": ("tracker.connections.service.start_backfill", []),
                 "bot": ("tracker.connections.service.server_bot_email", "reader@example.com")}
        for name, (spot, value) in spots.items():
            patch = mock.patch(spot, return_value=value)
            setattr(self, name, patch.start())
            self.addCleanup(patch.stop)

    def google(self, user, email, **extra):
        return GoogleConnection.objects.create(owner=user, client_email=email, secret="x", scopes=oauth.ANALYTICS,
                                               kind=GoogleConnection.OAUTH, account_id=email, **extra)

    def as_user(self, user):
        client = Client()
        client.force_login(user)
        return client

    def post(self, url, data=None, client=None):
        return (client or self.client).post(url, json.dumps(data or {}), content_type="application/json")


class PropertyTests(Base):
    def test_names_to_pick_from(self):
        found = self.client.get("/api/account/properties/").json()["accounts"]
        self.assertEqual([a["email"] for a in found], ["pat@gmail.example"])
        self.assertEqual({p["id"]: (p["name"], p["type"], p["domain"]) for p in found[0]["search_console"]}[WHOLE],
                         (SHOP, "domain", SHOP))
        self.assertEqual([p["name"] for p in found[0]["analytics"]], ["Blog", "Shop website"])

    def test_our_own_key_is_never_offered_to_a_person(self):
        text = self.as_user(self.sam).get("/api/account/properties/").content.decode()
        self.assertEqual(json.loads(text)["accounts"], [])
        self.assertNotIn("reader@example.com", text)
        self.props.assert_not_called()
        ids = [a["id"] for a in self.as_user(self.boss).get("/api/account/properties/").json()["accounts"]]
        self.assertEqual(ids, ["server"])

    def test_asks_google_once(self):
        for _ in range(3):
            self.client.get("/api/account/properties/")
        self.assertEqual(self.props.call_count, 1)
        self.client.get("/api/account/properties/?fresh=1")
        self.assertEqual(self.props.call_count, 2)

    def test_google_errors_are_plain(self):
        self.ga.side_effect = RuntimeError("INTERNAL projects/123")
        found = self.client.get("/api/account/properties/").json()["accounts"][0]
        self.assertEqual((len(found["search_console"]), found["analytics"], len(found["errors"])), (3, [], 1))
        self.assertNotIn("INTERNAL", json.dumps(found))


class OurKeyTests(Base):
    def setUp(self):
        super().setUp()
        self.ours = Site.objects.create(domain=OTHER, name="Other", gsc_property=f"sc-domain:{OTHER}",
                                        ga4_property="properties/22")
        found = {"site": self.ours, "date": date(2026, 11, 1)}
        GscSiteDay.objects.create(**found, clicks=1, impressions=2, position=3)
        GscQueryDay.objects.create(**found, query="tea", clicks=1, impressions=2, position=3)
        Ga4SiteDay.objects.create(**found, sessions=1, engaged=1, key_events=0, revenue=0, users=1, views=1)

    def patch(self, client, domain=OTHER, **data):
        with self.captureOnCommitCallbacks(execute=True):
            return client.patch(f"/api/s/{domain}/our-key/", json.dumps(data), content_type="application/json")

    def test_admins_only(self):
        for user, domain in ((self.pat, SHOP), (self.sam, SHOP), (self.sam, OTHER)):
            self.assertEqual(self.patch(self.as_user(user), domain, search_console=WHOLE).status_code, 404)

    def test_new_property_replaces_its_own_numbers_only(self):
        r = self.patch(self.as_user(self.boss), analytics_property="properties/11")
        self.assertTrue(r.json()["changed"])
        self.ours.refresh_from_db()
        self.assertEqual((self.ours.ga4_property, self.ours.gsc_property), ("properties/11", f"sc-domain:{OTHER}"))
        self.assertFalse(Ga4SiteDay.objects.exists())
        self.assertTrue(GscSiteDay.objects.exists() and GscQueryDay.objects.exists())
        self.backfill.assert_called_once_with([OTHER])

    def test_refused(self):
        boss = self.as_user(self.boss)
        for data, status in (({"search_console": WHOLE}, 400), ({"search_console": ""}, 400),
                             ({"analytics_property": "properties/99"}, 400), ({"search_console": 5}, 400)):
            self.assertEqual(self.patch(boss, **data).status_code, status, data)
        self.assertEqual(self.patch(boss, SHOP, search_console=WWW).status_code, 403)
        self.assertEqual(self.patch(boss, search_console=f"sc-domain:{OTHER}").json()["changed"], False)
        self.assertTrue(Ga4SiteDay.objects.exists() and GscSiteDay.objects.exists())
        self.backfill.assert_not_called()


class ListTests(Base):
    def test_rows(self):
        BingConnection.objects.create(owner=self.pat, secret="x")
        ClarityConnection.objects.create(site=self.site, owner=self.pat, project_id="abc", secret="CLARITY-SECRET")
        r = self.client.get("/api/account/site-connections/")
        row = r.json()["sites"][0]
        self.assertEqual((row["domain"], row["google"], row["has_analytics"], row["bing"], row["clarity"]["project"]),
                         (SHOP, True, False, False, "abc"))
        self.assertNotContains(r, "CLARITY-SECRET")

    def test_no_text_boxes_for_property_codes(self):
        for path in ("/account/connections/", f"/{SHOP}/settings/", f"/{SHOP}/settings/data/"):
            r = self.client.get(path)
            for word in ("sc-domain:", "properties/", "service account"):
                self.assertNotContains(r, word)

    def test_sign_in_comes_back_here(self):
        with mock.patch.dict("os.environ", {"GOOGLE_OAUTH_CLIENT_ID": ""}):
            self.assertRedirects(self.client.get("/settings/connections/google/start/"), "/account/connections/")


class AdminTests(Base):
    URLS = ("google-key", "use-my-access", "find-sites")

    def test_hidden_from_people(self):
        for name in self.URLS:
            self.assertEqual(self.post(f"/api/account/{name}/").status_code, 404, name)
        self.assertEqual(self.client.get("/api/account/google-key/").status_code, 404)

    def test_key_is_stored_and_never_shown(self):
        boss = self.as_user(self.boss)
        with mock.patch("tracker.connections.service.test_google", return_value=(True, "Works.")):
            r = self.post("/api/account/google-key/", {"key": key_json("bot@shop.example")}, boss)
        self.assertEqual((r.status_code, r.json()["email"], r.json()["works"]), (201, "bot@shop.example", True))
        for text in (r.content.decode(), boss.get("/api/account/connections/").content.decode()):
            self.assertNotIn(PEM_BODY, text)
            self.assertNotIn("PRIVATE KEY", text)
        self.assertNotIn(PEM_BODY, GoogleConnection.objects.get(client_email="bot@shop.example").secret)
        self.assertEqual(self.post("/api/account/google-key/", {"key": "{}"}, boss).status_code, 400)

    def test_counts_sites_on_our_key(self):
        Site.objects.create(domain=OTHER, gsc_property=f"sc-domain:{OTHER}")
        r = self.as_user(self.boss).get("/api/account/google-key/").json()
        self.assertEqual((r["email"], r["sites"]), ("reader@example.com", 1))

import base64
import csv
import hashlib
import io
import json
import os
import tempfile
import zipfile
from datetime import timedelta
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import requests
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.test import override_settings
from django.urls import reverse

from accounts import exports
from accounts.models import DataExport
from accounts.tests.fake import LoginMixin
from bots import cloudflare, engine, signin
from bots.models import BotCloudflare
from tracker.crypto import decrypt
from tracker.models import BingConnection, Site

from .test_bots import NOW, TOKEN, YESTERDAY, Base, D

HOME = "https://dash.cloudflare.com"
ENV = {"CLOUDFLARE_OAUTH_CLIENT_ID": "cf-client", "CLOUDFLARE_OAUTH_CLIENT_SECRET": "CF-CLIENT-SECRET"}
SITE_URL = "https://app.test"


@override_settings(SITE_URL=SITE_URL)
class SigninTests(LoginMixin, Base):
    def setUp(self):
        super().setUp()
        self.log_in_as("me@example.com")
        self.me = User.objects.get(username="me@example.com")
        self.site.bing_conn = BingConnection.objects.create(owner=self.me, secret="x")
        self.site.save()
        self.posts, self.said_no, self.made = [], None, 0
        for patch in (mock.patch.dict(os.environ, ENV), mock.patch("bots.signin.requests.post", self.post)):
            patch.start()
            self.addCleanup(patch.stop)

    # their login server
    def post(self, url, data=None, **kw):
        self.posts.append((url, data, kw))
        r = requests.Response()
        r.status_code, body = 200, {}
        if url.endswith("/token"):
            if self.said_no:
                r.status_code, body = self.said_no
            else:
                self.made += 1
                body = {"access_token": f"ACCESS-{self.made}", "refresh_token": f"REFRESH-{self.made}", "expires_in": 3600}
        r.raw = io.BytesIO(json.dumps(body).encode())
        return r

    def begin(self, domain=D):
        r = self.client.get(reverse("rt:cloudflare_connect"), {"site": domain})
        self.assertEqual(r.status_code, 302)
        return r["Location"], {k: v[0] for k, v in parse_qs(urlsplit(r["Location"]).query).items()}

    def back(self, **query):
        r = self.client.get(reverse("rt:cloudflare_callback"), query)
        return r, ([""] + [str(m) for m in get_messages(r.wsgi_request)])[-1]

    def connect(self):
        r, said = self.back(code="CODE", state=self.begin()[1]["state"], iss=HOME)
        self.assertEqual((r["Location"], said), (reverse("dash:bots", args=[D]), "Connected. Reading the last 30 days"))
        return BotCloudflare.objects.get()

    def page(self):
        return self.client.get(f"/api/s/{D}/bots/").json()

    def both(self, row):
        return json.loads(decrypt(row.secret))

    def test_login(self):
        where, q = self.begin()
        self.assertTrue(where.startswith(HOME + "/oauth2/auth?"))
        self.assertEqual((q["client_id"], q["response_type"], q["code_challenge_method"]), ("cf-client", "code", "S256"))
        self.assertEqual(q["scope"].split(), ["zone.read", "analytics.read", "offline_access"])
        self.assertEqual(q["redirect_uri"], SITE_URL + reverse("rt:cloudflare_callback"))
        self.assertNotIn("CF-CLIENT-SECRET", where)
        _, said = self.back(code="CODE", state=q["state"])
        self.assertEqual(said, "Connected. Reading the last 30 days")
        url, sent, kw = self.posts[0]
        self.assertEqual((url, sent["grant_type"], sent["code"], sent["redirect_uri"]), (HOME + "/oauth2/token", "authorization_code", "CODE", q["redirect_uri"]))
        proof = base64.urlsafe_b64encode(hashlib.sha256(sent["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        self.assertEqual((proof, kw["allow_redirects"]), (q["code_challenge"], False))
        row = BotCloudflare.objects.get()
        self.assertEqual((row.login, row.until, row.zone_name), (True, NOW + timedelta(hours=1), D))
        self.assertEqual(self.both(row), {"access": "ACCESS-1", "refresh": "REFRESH-1"})
        self.assertEqual({a[3]["Authorization"] for a in self.asked}, {"Bearer ACCESS-1"})
        self.spawn.assert_called_once_with(["read_bots", "--site", D])

    def test_nothing_secret_leaves(self):
        row = self.connect()
        text = json.dumps(self.page())
        for word in ("ACCESS-1", "REFRESH-1", "CF-CLIENT-SECRET", row.secret):
            self.assertNotIn(word, text)
        self.assertNotIn("ACCESS-1", row.secret)
        with tempfile.TemporaryDirectory() as folder, override_settings(EXPORT_DIR=Path(folder)):
            name, _ = exports.build(DataExport(user=self.me))
            with zipfile.ZipFile(Path(folder) / name) as zf:
                sheet = zf.read(f"sites/{D}/bot_cloudflare.csv").decode()
        self.assertNotIn(row.secret, sheet)
        self.assertNotIn("secret", next(csv.reader(io.StringIO(sheet))))

    def test_the_page_offers_it_only_when_set_up(self):
        self.assertEqual(self.page()["login"], f"{reverse('rt:cloudflare_connect')}?site={D}")
        with mock.patch.dict(os.environ, {"CLOUDFLARE_OAUTH_CLIENT_SECRET": ""}):
            self.assertIsNone(self.page()["login"])
            self.assertEqual(self.client.get(reverse("rt:cloudflare_connect"), {"site": D}).status_code, 404)

    def test_renews_before_it_ends_and_keeps_the_new_one(self):
        row = self.connect()
        self.assertEqual((signin.fresh(row), self.made), ("ACCESS-1", 1))
        BotCloudflare.objects.update(until=NOW + timedelta(minutes=15), read_to=YESTERDAY - timedelta(days=1))
        self.asked.clear()
        self.assertEqual(engine.read(row), 1)
        self.assertEqual((self.posts[-1][1]["grant_type"], self.posts[-1][1]["refresh_token"]), ("refresh_token", "REFRESH-1"))
        self.assertEqual({a[3]["Authorization"] for a in self.asked}, {"Bearer ACCESS-2"})
        now = BotCloudflare.objects.get()
        self.assertEqual((self.both(now)["refresh"], now.until, now.last_error, now.read_to), ("REFRESH-2", NOW + timedelta(hours=1), "", YESTERDAY))

    def test_a_long_reading_renews_on_the_way(self):
        row, now = self.connect(), [NOW]
        self.asked.clear()

        def slow(*a):
            # five minutes for each day
            now[0] += timedelta(minutes=5)
            return self.zone({"totals": [], "pages": []})
        self.answers["day"] = slow
        with mock.patch("django.utils.timezone.now", side_effect=lambda: now[0]):
            self.assertEqual(engine.read(row), 30)
        used = [a[3]["Authorization"] for a in self.asked if a[2] and "totals:" in a[2]["query"]]
        self.assertEqual((len(used), used[0], used[-1]), (30, "Bearer ACCESS-1", "Bearer ACCESS-4"))
        self.assertEqual(self.both(BotCloudflare.objects.get())["refresh"], "REFRESH-4")

    def test_a_login_that_ended(self):
        row = self.connect()
        for answer, code, fix in (((400, {"error": "invalid_grant"}), "token", "token"), ((401, {"error": "invalid_client"}), "app", "again"),
                                  ((502, {}), "down", "again"), ((429, {}), "slow", "again")):
            self.said_no = answer
            BotCloudflare.objects.update(until=NOW, last_error="")
            with self.assertLogs("bots.signin", "WARNING") as logs:
                engine.read(row)
            self.assertNotIn("REFRESH", str(logs.output))
            problem = self.page()["cloudflare"]["problem"]
            self.assertEqual((problem["code"], problem["fix"], problem["text"]), (code, fix, cloudflare.say(code, D, saved=True, login=True)))
            self.assertEqual(self.both(BotCloudflare.objects.get())["refresh"], "REFRESH-1")
        self.said_no = None
        self.assertEqual(engine.read(row), 30)
        self.assertIsNone(self.page()["cloudflare"]["problem"])

    def test_connected_again_while_renewing(self):
        row = self.connect()
        BotCloudflare.objects.update(until=NOW)
        row.refresh_from_db()
        BotCloudflare.objects.update(secret="newer")
        self.assertIsNone(signin.fresh(row))
        self.assertEqual((self.posts[-1][0], self.posts[-1][1]["token"]), (HOME + "/oauth2/revoke", "REFRESH-2"))
        self.assertEqual(BotCloudflare.objects.get().secret, "newer")

    def test_the_wrong_account_is_let_go(self):
        self.answers["zones"] = (200, {"result": []})
        r, said = self.back(code="CODE", state=self.begin()[1]["state"])
        self.assertEqual((r["Location"], said), (reverse("dash:bots", args=[D]), cloudflare.say("zone", D, login=True)))
        self.assertEqual((self.posts[-1][0], self.posts[-1][1]["token"]), (HOME + "/oauth2/revoke", "REFRESH-1"))
        self.assertFalse(BotCloudflare.objects.exists())

    def test_disconnect_ends_the_access_there(self):
        for works in (True, False):
            self.connect()
            with mock.patch("bots.signin.requests.post", side_effect=None if works else requests.ConnectionError, return_value=mock.Mock(status_code=200)) as post:
                r = self.client.delete(f"/api/s/{D}/bots/cloudflare/").json()
            self.assertEqual((post.call_args[0][0], r["ended"], r["cloudflare"]), (HOME + "/oauth2/revoke", works, None))
        engine.connect(self.site, TOKEN)
        self.posts.clear()
        self.assertEqual((self.client.delete(f"/api/s/{D}/bots/cloudflare/").json()["ended"], self.posts), (True, []))

    def test_from_login_to_token_and_back(self):
        self.connect()
        row = engine.connect(self.site, TOKEN)
        self.assertEqual((row.login, row.until, signin.fresh(row)), (False, None, TOKEN))
        self.assertEqual(self.posts[-1][1]["token"], "REFRESH-1")
        self.assertTrue(self.connect().login)

    def test_cancelled_or_broken(self):
        for query, words in (({"error": "access_denied"}, "You cancelled"), ({"error": "invalid_scope"}, "does not work right now"), ({}, "does not work right now"),
                             ({"code": "CODE", "iss": "https://evil.test"}, "does not work right now")):
            r, said = self.back(state=self.begin()[1]["state"], **query)
            self.assertEqual(r["Location"], reverse("dash:bots", args=[D]))
            self.assertIn(words, said)
        self.assertEqual((self.posts, BotCloudflare.objects.count()), ([], 0))

    def test_a_link_from_someone_else(self):
        q = self.begin()[1]
        self.assertIn("expired", self.back(code="CODE", state="made-up")[1])
        self.connect()
        n = len(self.posts)
        # used once already
        self.assertIn("expired", self.back(code="CODE", state=q["state"])[1])
        self.assertEqual(len(self.posts), n)

    def test_only_the_owner(self):
        state = self.begin()[1]["state"]
        with mock.patch("tracker.access.owns_site", return_value=False):
            self.assertEqual(self.client.get(reverse("rt:cloudflare_connect"), {"site": D}).status_code, 404)
            self.assertEqual(self.back(code="CODE", state=state)[0].status_code, 404)
        Site.objects.create(name="Theirs", domain="theirs.com")
        for domain in ("theirs.com", "nobody.com", ""):
            self.assertEqual(self.client.get(reverse("rt:cloudflare_connect"), {"site": domain}).status_code, 404)
        self.client.logout()
        self.assertIn("login", self.client.get(reverse("rt:cloudflare_callback"), {"code": "CODE"})["Location"])
        self.assertEqual((self.posts, BotCloudflare.objects.count()), ([], 0))

    def test_words(self):
        for code in {**cloudflare.TEXTS, **cloudflare.LOGIN_TEXTS}:
            for saved in (False, True):
                text = cloudflare.say(code, D, saved=saved, login=True)
                self.assertNotRegex(text, r"[{}\u2013\u2014]|\b([Ww]e|[Uu]s|[Oo]ur)\b", code)
                self.assertTrue(text.endswith("."))
        for code in ("token", "rights", "zone", "app"):
            self.assertNotIn("this token", cloudflare.say(code, D, login=True).lower())

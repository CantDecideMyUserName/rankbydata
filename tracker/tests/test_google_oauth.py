import base64
import hashlib
import io
import json
import logging
import os
import time
from importlib import import_module
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import requests
from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core.management import call_command
from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.test.utils import override_script_prefix
from django.urls import reverse
from django.utils import timezone

from tracker import access, crypto, sync
from tracker.connections import actions, oauth, service
from tracker.models import AnalyticsPlace, BingConnection, GoogleConnection, GscSiteDay, Site, SyncRun
from tracker.sources import creds, google
from tracker.tests.test_turn import app_args

U = get_user_model()
PW = "pw-test-123-long"
CLIENT, SECRET = "client-id.apps.googleusercontent.com", "CLIENT-SECRET-XYZ"
ENV = {"GOOGLE_OAUTH_CLIENT_ID": CLIENT, "GOOGLE_OAUTH_CLIENT_SECRET": SECRET}
SITE_URL = "https://rank.example"
CONNECTIONS = "/account/connections/"
EMAIL_SCOPE = "https://www.googleapis.com/auth/userinfo.email"
ALL = f"openid {EMAIL_SCOPE} {oauth.SEARCH_CONSOLE} {oauth.ANALYTICS}"


def answer(status, data):
    r = requests.Response()
    r.status_code = status
    r._content = json.dumps(data).encode()
    return r


def id_token(sub="1001", email="ann@gmail.example", **extra):
    claims = {"iss": "https://accounts.google.com", "aud": CLIENT, "sub": sub, "email": email,
              "exp": time.time() + 3600, **extra}
    part = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"head.{part}.sig"


class FakeGoogle:
    def __init__(self):
        self.calls, self.made = [], 0
        self.scope, self.refresh, self.who = ALL, "1//REFRESH-SECRET-1", {}
        self.exchange_error = self.refresh_error = self.sites_error = self.analytics_error = None
        self.revoke, self.down = (200, {}), ()
        self.sites = [("sc-domain:ann.com", "siteOwner"), ("https://www.blog.com/", "siteFullUser")]
        self.streams = {"properties/7": "https://ann.com"}
        self.dead = set()

    def named(self, name):
        return [c for c in self.calls if c[0] == name]

    def request(self, method, url, data=None, json=None, headers=None, **kwargs):
        form = data if isinstance(data, dict) else {k: v[0] for k, v in parse_qs((data or b"").decode()).items()}
        name = {"/token": form.get("grant_type"), "/revoke": "revoke"}.get(urlsplit(url).path)
        if name is None:
            name = next((n for n in ("dataStreams", "accountSummaries", "searchAnalytics", "batchRunReports")
                         if n in url), "sites")
        self.calls.append((name, url, form))
        if name in self.down:
            raise requests.ConnectionError(f"boom {form}")
        token = (headers or {}).get("Authorization", "").removeprefix("Bearer ")
        if token in self.dead:
            return answer(401, {"error": {"code": 401}})
        return getattr(self, "on_" + name)(url, json or form)

    def on_authorization_code(self, url, form):
        if self.exchange_error:
            return answer(*self.exchange_error)
        out = {"access_token": "ya29.FIRST-ACCESS", "expires_in": 3599, "scope": self.scope,
               "token_type": "Bearer", "id_token": id_token(**self.who)}
        return answer(200, {**out, **({"refresh_token": self.refresh} if self.refresh else {})})

    def on_refresh_token(self, url, form):
        if self.refresh_error:
            return answer(*self.refresh_error)
        self.made += 1
        return answer(200, {"access_token": f"ya29.ACCESS-{self.made}", "expires_in": 3599, "token_type": "Bearer"})

    def on_revoke(self, url, form):
        return answer(*self.revoke)

    def on_sites(self, url, form):
        if self.sites_error:
            return answer(*self.sites_error)
        return answer(200, {"siteEntry": [{"siteUrl": u, "permissionLevel": p} for u, p in self.sites]})

    def on_accountSummaries(self, url, form):
        if self.analytics_error:
            return answer(*self.analytics_error)
        props = [{"property": p, "displayName": p} for p in self.streams]
        return answer(200, {"accountSummaries": [{"propertySummaries": props}]})

    def on_dataStreams(self, url, form):
        prop = next(p for p in self.streams if p + "/" in url)
        return answer(200, {"dataStreams": [{"webStreamData": {"defaultUri": self.streams[prop]}}]})

    def on_searchAnalytics(self, url, form):
        if form.get("type") != "web":
            return answer(200, {"rows": []})
        keys = [form["endDate"] if d == "date" else "word" for d in form["dimensions"]]
        return answer(200, {"rows": [{"keys": keys, "clicks": 2, "impressions": 30, "position": 4.5}]})

    def on_batchRunReports(self, url, form):
        return answer(200, {"reports": []})


class Keep(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines = []

    def emit(self, record):
        self.lines.append(self.format(record))


@override_settings(SITE_URL=SITE_URL)
class Base(TestCase):
    def setUp(self):
        self.g = FakeGoogle()
        fake = self.g
        for patcher in (
            mock.patch.dict(os.environ, ENV),
            mock.patch("requests.sessions.Session.request", lambda self_, *a, headers=None, **kw: fake.request(
                *a, headers={**self_.headers, **(headers or {})}, **kw)),
            mock.patch("tracker.sources.google.time.sleep"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        popen = mock.patch("tracker.connections.service.subprocess.Popen")
        self.popen = popen.start()
        self.addCleanup(popen.stop)
        self.addCleanup(creds._google.clear)
        self.logs, root = Keep(), logging.getLogger()
        root.addHandler(self.logs)
        self.addCleanup(root.removeHandler, self.logs)
        level = root.level
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.setLevel, level)
        self.ann = U.objects.create_user("ann", password=PW)
        self.bob = U.objects.create_user("bob", password=PW)
        self.client.force_login(self.ann)

    def start(self, **params):
        r = self.client.get(reverse("rt:google_connect"), params)
        self.assertEqual(r.status_code, 302)
        return {k: v[0] for k, v in parse_qs(urlsplit(r["Location"]).query).items()}

    def back(self, sent, **params):
        return self.client.get(reverse("rt:google_callback"),
                               {"state": sent["state"], "code": "4/AUTH-CODE", **params})

    def connect(self, **who):
        self.g.who = who
        r = self.back(self.start())
        self.assertRegex(r["Location"], r"/account/connections/\?choose=\d+$")
        return GoogleConnection.objects.get(owner=int(self.client.session["_auth_user_id"]),
                                            account_id=who.get("sub", "1001"))

    def said(self, r):
        return " ".join(str(m) for m in get_messages(r.wsgi_request))

    def info(self):
        return self.client.get("/api/account/connections/").json()

    def account(self, conn):
        return next(c for c in self.info()["google"] if c["id"] == conn.pk)

    def listed(self, conn):
        return self.client.get(f"/api/account/connections/google/{conn.pk}/sites/")

    def add(self, conn, *domains):
        return self.client.post(f"/api/account/connections/google/{conn.pk}/sites/", {"sites": domains},
                                content_type="application/json")

    def drop(self, conn):
        return self.client.delete(f"/api/account/connections/google/{conn.pk}/")

    def assert_clean(self, *texts):
        text = "\n".join([*texts, *self.logs.lines])
        for needle in ("REFRESH-SECRET", "ya29.", SECRET, "4/AUTH-CODE"):
            self.assertNotIn(needle, text)


class StartTests(Base):
    def test_login_needed(self):
        self.client.logout()
        r = self.client.get(reverse("rt:google_connect"))
        self.assertIn(reverse("rt:login"), r["Location"])

    def test_request_to_google(self):
        r = self.client.get(reverse("rt:google_connect"))
        self.assertTrue(r["Location"].startswith("https://accounts.google.com/o/oauth2/v2/auth?"))
        sent = self.start()
        self.assertEqual(sent["redirect_uri"], SITE_URL + "/settings/connections/google/callback/")
        self.assertEqual(sent["scope"], "openid email https://www.googleapis.com/auth/webmasters.readonly "
                                        "https://www.googleapis.com/auth/analytics.readonly")
        self.assertEqual((sent["client_id"], sent["response_type"], sent["access_type"],
                          sent["include_granted_scopes"], sent["code_challenge_method"], sent["prompt"]),
                         (CLIENT, "code", "offline", "true", "S256", "select_account"))
        verifier = self.client.session[oauth.SESSION_KEY]["verifier"]
        digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        self.assertEqual(sent["code_challenge"], digest)
        self.assertNotIn(verifier, r["Location"])
        self.assertNotIn(SECRET, r["Location"])

    def test_the_prefix_comes_once(self):
        with override_script_prefix("/dashboard/"):
            self.assertEqual(oauth.redirect_uri(None),
                             "https://rank.example/dashboard/settings/connections/google/callback/")
        env = (settings.REPO_DIR / "deploy/app.example.env").read_text().splitlines()
        self.assertIn("SITE_URL=https://@DOMAIN@", env)
        self.assertIn("APP_PREFIX=/dashboard", env)

    def test_not_available_without_client(self):
        for missing in ENV:
            with mock.patch.dict(os.environ, {missing: ""}):
                self.assertFalse(self.info()["can_connect_google"])
                r = self.client.get(reverse("rt:google_connect"))
                self.assertEqual(r["Location"], CONNECTIONS)

    @override_settings(SITE_URL="", DEBUG=False)
    def test_not_available_without_public_address(self):
        self.assertFalse(self.info()["can_connect_google"])

    @override_settings(SITE_URL="", DEBUG=True)
    def test_local_address(self):
        r = self.client.get(reverse("rt:google_connect"), headers={"host": "127.0.0.1:8031"})
        self.assertIn("redirect_uri=http%3A%2F%2F127.0.0.1%3A8031%2Fsettings%2Fconnections%2Fgoogle%2Fcallback%2F",
                      r["Location"])

    def test_key_file_is_for_admins(self):
        def save():
            return self.client.post("/api/account/google-key/", {"key": "{}"}, content_type="application/json").status_code
        self.assertIn(save(), (403, 404))
        self.client.force_login(U.objects.create_user("boss", password=PW, is_staff=True))
        self.assertEqual(save(), 400)


class CallbackTests(Base):
    def test_connects_and_keeps_tokens_private(self):
        sent = self.start()
        verifier = self.client.session[oauth.SESSION_KEY]["verifier"]
        r = self.back(sent)
        conn = GoogleConnection.objects.get()
        self.assertRedirects(r, f"{CONNECTIONS}?choose={conn.pk}", fetch_redirect_response=False)
        form = self.g.named("authorization_code")[0][2]
        self.assertEqual((form["code"], form["code_verifier"], form["redirect_uri"], form["client_secret"]),
                         ("4/AUTH-CODE", verifier, sent["redirect_uri"], SECRET))
        self.assertEqual((conn.owner, conn.kind, conn.client_email, conn.account_id),
                         (self.ann, "oauth", "ann@gmail.example", "1001"))
        self.assertIn(oauth.ANALYTICS, conn.scopes)
        self.assertNotIn("REFRESH-SECRET", conn.secret)
        self.assertEqual(crypto.decrypt(conn.secret), "1//REFRESH-SECRET-1")
        pick = self.client.get(r["Location"])
        self.assertContains(pick, "ann@gmail.example is connected.")
        session = json.dumps(dict(self.client.session.items()))
        self.assertNotIn(verifier, session)
        self.assert_clean(r["Location"], pick.content.decode(), json.dumps(self.info()), session,
                          *[c[1] for c in self.g.calls])

    def test_state_is_single_use(self):
        sent = self.start()
        self.back(sent)
        r = self.back(sent)
        self.assertIn("has expired", self.said(r))
        self.assertEqual(len(self.g.named("authorization_code")), 1)

    def test_bad_states_never_reach_google(self):
        sent = self.start()
        forged = oauth.signing.dumps("guess", salt=oauth.SALT)
        for state in ("", "junk", sent["state"][:-1], forged):
            r = self.back({"state": state})
            self.assertRedirects(r, CONNECTIONS, fetch_redirect_response=False)
        with mock.patch("django.core.signing.time.time", return_value=time.time() + oauth.STATE_AGE + 5):
            self.back(sent)
        self.assertEqual(self.g.calls, [])
        self.assertFalse(GoogleConnection.objects.exists())

    def test_state_from_another_browser_is_refused(self):
        sent = self.start()
        self.client.logout()
        self.client.force_login(self.bob)
        self.assertIn("has expired", self.said(self.back(sent)))
        self.start()
        self.assertIn("has expired", self.said(self.back(sent)))
        self.assertEqual(self.g.calls, [])

    def test_logged_out_callback_drops_the_code(self):
        sent = self.start()
        self.client.logout()
        r = self.back(sent)
        self.assertIn(reverse("rt:login"), r["Location"])
        self.assertNotIn("AUTH-CODE", r["Location"])

    def test_cancel(self):
        r = self.back(self.start(), error="access_denied", code="")
        self.assertIn("You cancelled at Google", self.said(r))
        self.assertEqual(self.g.calls, [])
        self.assertFalse(GoogleConnection.objects.exists())

    def test_other_google_error_is_not_echoed(self):
        r = self.back(self.start(), error="<b>server_error</b>", code="")
        self.assertIn("did not complete the sign-in", self.said(r))
        self.assertNotIn("server_error", self.said(r))

    def test_search_console_not_approved(self):
        self.g.scope = f"openid {EMAIL_SCOPE} {oauth.ANALYTICS}"
        r = self.back(self.start())
        self.assertIn("Search Console was not approved", self.said(r))
        self.assertFalse(GoogleConnection.objects.exists())
        self.assertTrue(self.info()["can_connect_google"])
        self.g.scope = f"openid {EMAIL_SCOPE}"
        self.assertIn("Search Console and Analytics were not approved", self.said(self.back(self.start())))
        self.g.scope = ALL
        self.connect()

    def test_analytics_not_approved(self):
        self.g.scope = f"openid {EMAIL_SCOPE} {oauth.SEARCH_CONSOLE}"
        conn = self.connect()
        self.assertFalse(self.listed(conn).json()["account"]["analytics"])
        self.assertEqual(self.g.named("accountSummaries"), [])
        sent = self.start(account=conn.pk)
        self.assertEqual((sent["prompt"], sent["login_hint"]), ("consent", "ann@gmail.example"))
        self.g.scope, self.g.refresh = ALL, "1//REFRESH-SECRET-2"
        self.back(sent)
        conn.refresh_from_db()
        self.assertTrue(conn.has_scope(oauth.ANALYTICS))
        self.assertEqual(crypto.decrypt(conn.secret), "1//REFRESH-SECRET-2")
        self.assertTrue(self.account(conn)["analytics"])

    def test_analytics_waits_for_google(self):
        with mock.patch.dict(os.environ, GOOGLE_ASK_ANALYTICS="0"):
            sent = self.start()
            self.assertEqual(sent["scope"], "openid email " + oauth.SEARCH_CONSOLE)
            self.g.scope = f"openid {EMAIL_SCOPE}"
            self.assertIn("so we cannot see your sites", self.said(r := self.back(sent)))
            self.assertNotIn("Analytics", self.said(r))
            self.g.scope = f"openid {EMAIL_SCOPE} {oauth.SEARCH_CONSOLE}"
            conn = self.connect()
            self.assertEqual(self.listed(conn).json()["errors"], [])
            self.assertFalse(self.info()["asks_analytics"])
            self.ann.is_superuser = True
            self.ann.save()
            self.assertIn(oauth.ANALYTICS, self.start()["scope"])
        self.ann.is_superuser = False
        self.ann.save()
        self.assertTrue(self.info()["asks_analytics"])

    def test_analytics_places(self):
        only = f"openid {EMAIL_SCOPE} {oauth.SEARCH_CONSOLE}"
        with mock.patch.dict(os.environ, GOOGLE_ANALYTICS_PLACES="1"):
            self.assertIn(oauth.ANALYTICS, self.start()["scope"])
            self.assertTrue(oauth.warns(self.ann))
            # not approved, not counted
            self.g.scope = only
            self.connect()
            self.assertEqual(AnalyticsPlace.objects.count(), 0)
            self.g.scope = ALL
            conn = self.connect()
            self.assertEqual(AnalyticsPlace.objects.count(), 1)
            self.connect()
            self.assertEqual(AnalyticsPlace.objects.count(), 1)
            # who has it keeps it
            self.assertIn(oauth.ANALYTICS, self.start()["scope"])
            self.client.force_login(self.bob)
            self.assertNotIn(oauth.ANALYTICS, self.start()["scope"])
            self.assertFalse(oauth.warns(self.bob))
            self.assertFalse(self.info()["asks_analytics"])
            # Google never gives one back
            conn.delete()
            self.assertNotIn(oauth.ANALYTICS, self.start()["scope"])
        self.assertIn(oauth.ANALYTICS, self.start()["scope"])
        self.assertFalse(oauth.warns(self.bob))

    def test_the_update_counts_people_who_have_analytics(self):
        self.g.scope = ALL
        self.connect()
        AnalyticsPlace.objects.all().delete()
        import_module("tracker.migrations.0021_analytics_places").count_old(apps, None)
        self.assertEqual(AnalyticsPlace.objects.count(), 1)

    def test_exchange_failures(self):
        for bad in ((400, {"error": "invalid_grant", "error_description": "Bad 4/AUTH-CODE"}), (500, ["oops"]),
                    (200, {"nothing": 1})):
            self.g.exchange_error = bad
            self.assertIn("did not complete the sign-in", self.said(self.back(self.start())))
        self.g.exchange_error, self.g.down = None, ("authorization_code",)
        self.assertIn("could not reach Google", self.said(self.back(self.start())))
        self.assertFalse(GoogleConnection.objects.exists())
        self.assert_clean()

    def test_id_token_for_someone_else(self):
        for who in ({"aud": "other-app"}, {"iss": "https://evil.example"}, {"exp": 1}):
            self.g.who = who
            self.assertIn("did not complete the sign-in", self.said(self.back(self.start())))
        self.assertFalse(GoogleConnection.objects.exists())

    def test_no_refresh_token_asks_for_consent_once(self):
        self.g.refresh = None
        r = self.back(self.start())
        sent = {k: v[0] for k, v in parse_qs(urlsplit(r["Location"]).query).items()}
        self.assertEqual((sent["prompt"], sent["login_hint"]), ("consent", "ann@gmail.example"))
        r = self.back(sent)
        self.assertRedirects(r, CONNECTIONS, fetch_redirect_response=False)
        self.assertFalse(GoogleConnection.objects.exists())
        r = self.back(self.start())
        self.g.refresh = "1//REFRESH-SECRET-9"
        self.back({k: v[0] for k, v in parse_qs(urlsplit(r["Location"]).query).items()})
        self.assertEqual(GoogleConnection.objects.count(), 1)

    def test_same_account_twice_updates(self):
        first = self.connect()
        self.g.refresh = "1//REFRESH-SECRET-2"
        again = self.connect(email="ann.new@gmail.example")
        self.assertEqual((again.pk, again.client_email, crypto.decrypt(again.secret)),
                         (first.pk, "ann.new@gmail.example", "1//REFRESH-SECRET-2"))
        self.g.refresh = None
        self.assertEqual(crypto.decrypt(self.connect().secret), "1//REFRESH-SECRET-2")
        self.assertEqual(GoogleConnection.objects.count(), 1)

    def test_two_accounts_and_two_people(self):
        self.connect()
        self.connect(sub="1002", email="work@agency.example")
        self.assertEqual(GoogleConnection.objects.filter(owner=self.ann).count(), 2)
        self.assertIn("work@agency.example", json.dumps(self.info()))
        self.client.force_login(self.bob)
        self.connect()
        self.assertEqual(GoogleConnection.objects.filter(account_id="1001").count(), 2)
        self.assertNotIn("work@agency.example", json.dumps(self.info()))

    def test_one_row_per_account_in_the_database(self):
        self.connect()
        with self.assertRaises(IntegrityError):
            GoogleConnection.objects.create(owner=self.ann, kind="oauth", account_id="1001", client_email="x")

    def test_other_people_account_is_ignored_on_start(self):
        conn = self.connect()
        self.client.force_login(self.bob)
        self.assertNotIn("login_hint", self.start(account=conn.pk))
        self.assertNotIn("login_hint", self.start(account="9" * 40))


class TokenTests(Base):
    def setUp(self):
        super().setUp()
        self.conn = self.connect()
        self.site = Site.objects.create(domain="ann.com", gsc_property="sc-domain:ann.com", google_conn=self.conn)

    def auth(self):
        with creds.use_site(self.site):
            return google.session().headers["Authorization"]

    def test_refreshed_then_cached(self):
        self.assertEqual([self.auth(), self.auth()], ["Bearer ya29.ACCESS-1"] * 2)
        form = self.g.named("refresh_token")[0][2]
        self.assertEqual((form["refresh_token"], form["client_id"]), ("1//REFRESH-SECRET-1", CLIENT))
        creds.forget(self.conn.pk)
        self.assertEqual(self.auth(), "Bearer ya29.ACCESS-2")
        self.g.refresh = "1//REFRESH-SECRET-2"
        self.connect()
        self.assertEqual(self.auth(), "Bearer ya29.ACCESS-3")
        self.assertEqual(self.g.named("refresh_token")[-1][2]["refresh_token"], "1//REFRESH-SECRET-2")

    def test_ended_access_asks_to_reconnect(self):
        self.g.refresh_error = (400, {"error": "invalid_grant", "error_description": "Token has been revoked."})
        run = sync.sync_gsc(self.site, log=lambda *_: None)
        self.assertTrue(run.ok is False)
        with creds.use_site(self.site):
            run = sync.sync_gsc(self.site, log=lambda *_: None)
        self.assertEqual(run.error, creds.RECONNECT)
        service.record_runs(self.site, "gsc", [run])
        self.conn.refresh_from_db()
        self.assertTrue(self.conn.needs_reconnect)
        n = len(self.g.named("refresh_token"))
        with self.assertRaises(creds.ReconnectNeeded):
            self.auth()
        self.assertEqual(len(self.g.named("refresh_token")), n)
        self.assertEqual(self.account(self.conn)["state"], "ended")
        self.assertEqual(self.listed(self.conn).json()["error"]["message"], creds.RECONNECT)
        self.g.refresh_error = None
        self.back(self.start(account=self.conn.pk))
        self.conn.refresh_from_db()
        self.assertTrue(self.conn.live)
        self.assertTrue(self.auth())
        self.assertEqual(self.account(self.conn)["state"], "connected")
        self.assert_clean(run.error, json.dumps(self.info()))

    def test_our_own_setup_error_does_not_blame_the_person(self):
        self.g.refresh_error = (401, {"error": "invalid_client", "error_description": SECRET})
        with self.assertRaises(creds.RefreshError) as ctx:
            self.auth()
        self.assertNotIn(SECRET, str(ctx.exception))
        self.conn.refresh_from_db()
        self.assertTrue(self.conn.live)
        self.assertIn("invalid_client", "\n".join(self.logs.lines))
        self.assert_clean()

    def test_old_access_token_is_renewed_once(self):
        self.auth()
        self.g.dead = {"ya29.ACCESS-1"}
        with creds.use_site(self.site):
            self.assertEqual(google.post("https://x/searchAnalytics/query", {"type": "x"}), {"rows": []})
        self.assertEqual(self.g.made, 2)
        self.g.dead = {f"ya29.ACCESS-{n}" for n in range(9)}
        with creds.use_site(self.site), self.assertRaisesRegex(RuntimeError, "^401"):
            google.post("https://x/searchAnalytics/query", {"type": "x"})

    def test_test_button(self):
        def said():
            return self.client.post(f"/api/account/connections/google/{self.conn.pk}/").json()["message"]
        self.assertIn("This account can see 2 Search Console properties and 1 Analytics property", said())
        self.g.analytics_error = (403, {"error": {"message": "API has not been used"}})
        self.assertIn("Analytics did not answer", said())


class DisconnectTests(Base):
    def test_revokes_and_deletes(self):
        conn = self.connect()
        self.assertTrue(self.drop(conn).json()["revoked"])
        name, url, form = self.g.named("revoke")[0]
        self.assertEqual((url, form), (oauth.REVOKE_URI, {"token": "1//REFRESH-SECRET-1"}))
        self.assertFalse(GoogleConnection.objects.exists())
        self.assert_clean(json.dumps(self.info()))

    def test_sites_stay_with_the_person(self):
        conn = self.connect()
        site = Site.objects.create(domain="ann.com", gsc_property="sc-domain:ann.com", google_conn=conn)
        with creds.use_site(site):
            google.session()
        self.drop(conn)
        conn.refresh_from_db()
        self.assertEqual((conn.secret, conn.scopes, conn.live), ("", "", False))
        self.assertTrue(access.can_access(self.ann, site))
        with creds.use_site(site), self.assertRaises(creds.ReconnectNeeded):
            google.session()
        self.assertEqual(self.account(conn)["state"], "off")
        self.back(self.start(account=conn.pk))
        with creds.use_site(site):
            self.assertTrue(google.session())

    def test_google_does_not_confirm(self):
        for down, reply in ((("revoke",), (200, {})), ((), (503, {}))):
            self.g.down, self.g.revoke = down, reply
            self.assertFalse(self.drop(self.connect()).json()["revoked"])
            self.assertFalse(GoogleConnection.objects.exists())
        self.g.revoke = (400, {"error": "invalid_token"})
        self.assertTrue(self.drop(self.connect()).json()["revoked"])

    def test_deleting_the_person_ends_access(self):
        self.connect()
        with self.captureOnCommitCallbacks(execute=True):
            self.ann.delete()
        self.assertEqual(self.g.named("revoke")[0][2], {"token": "1//REFRESH-SECRET-1"})

    def test_only_your_own(self):
        conn = self.connect()
        self.client.force_login(self.bob)
        self.assertEqual(self.drop(conn).status_code, 404)
        self.assertEqual(self.listed(conn).status_code, 404)
        self.assertEqual(self.add(conn, "ann.com").status_code, 404)
        self.assertEqual(self.g.named("revoke"), [])


class PickTests(Base):
    def setUp(self):
        super().setUp()
        self.conn = self.connect()

    def pick(self, *domains, look=True):
        if look:
            self.listed(self.conn)
        return self.add(self.conn, *domains)

    def states(self, conn):
        return {r["domain"]: r["state"] for r in self.listed(conn).json()["sites"]}

    def spawned(self):
        return [app_args(c.args[0]) for c in self.popen.call_args_list]

    def test_lists_and_adds_only_the_ticked(self):
        self.g.sites += [("sc-domain:victim.com", "siteUnverifiedUser"),
                         ("sc-creator-profile:tiktok.com/user/ann", "siteOwner")]
        self.assertEqual(sorted(self.states(self.conn)), ["ann.com", "ann.tiktok-profile", "blog.com"])
        r = self.pick("ann.com", "victim.com", "not-mine.com", look=False)
        site = Site.objects.get()
        self.assertEqual((site.domain, site.google_conn, site.gsc_property, site.ga4_property, site.backfill_pending),
                         ("ann.com", self.conn, "sc-domain:ann.com", "properties/7", True))
        self.assertEqual(self.spawned(), [["sync", "--pending", "--site", "ann.com"]])
        self.assertEqual((r.status_code, r.json()["added"]), (201, ["ann.com"]))
        self.assertTrue(access.can_access(self.ann, site))
        self.assertFalse(self.listed(self.conn).json()["sites"][0]["pickable"])

    def test_import_reads_with_this_account(self):
        self.pick("ann.com", "blog.com")
        call_command(*self.spawned()[0], stdout=io.StringIO())
        for site in Site.objects.all():
            self.assertFalse(site.backfill_pending, site.domain)
            self.assertTrue(GscSiteDay.objects.filter(site=site).exists(), site.domain)
        self.conn.refresh_from_db()
        self.assertIsNotNone(self.conn.last_ok)
        self.assertEqual(len(self.g.named("refresh_token")), 1)
        self.assertEqual(SyncRun.objects.filter(ok=False).count(), 0)
        self.assert_clean()

    def test_nothing_ticked(self):
        r = self.pick()
        self.assertContains(r, "Tick at least one site.", status_code=400)
        self.assertEqual(self.spawned(), [])

    def test_works_without_the_saved_list(self):
        self.pick("blog.com", look=False)
        self.assertEqual(Site.objects.get().gsc_property, "https://www.blog.com/")

    def test_site_of_another_person_is_refused(self):
        self.pick("ann.com")
        site = Site.objects.get()
        GscSiteDay.objects.create(site=site, date="2026-12-01", clicks=7, impressions=70, position=3)
        before = Site.objects.values().get()
        self.popen.reset_mock()
        self.client.force_login(self.bob)
        theirs = self.connect(sub="2002", email="bob@gmail.example")
        seen = self.listed(theirs)
        row = next(r for r in seen.json()["sites"] if r["domain"] == "ann.com")
        self.assertEqual((row["state"], row["pickable"]), ("taken", False))
        r = self.add(theirs, "ann.com")
        self.assertEqual((r.json().get("added", []), r.json().get("linked", [])), ([], []))
        for text in (seen.content.decode(), r.content.decode()):
            self.assertNotIn("ann@gmail.example", text)
        self.assertEqual(Site.objects.values().get(), before)
        self.assertFalse(access.can_access(self.bob, site))
        self.assertFalse(access.sites_for(self.bob).exists())
        self.assertEqual(self.client.get(reverse("rt:board", args=["ann.com"])).status_code, 404)
        self.popen.assert_not_called()
        self.assertNotIn("ann.com", json.dumps(dict(self.client.session.items())))
        theirs.refresh_from_db()
        self.assertEqual(theirs.last_error, "")

    def test_refused_after_the_first_person_disconnects(self):
        self.pick("ann.com")
        self.drop(self.conn)
        self.client.force_login(self.bob)
        theirs = self.connect(sub="2002", email="bob@gmail.example")
        self.add(theirs, "ann.com")
        self.assertEqual(Site.objects.get().google_conn, self.conn)
        self.assertFalse(access.sites_for(self.bob).exists())

    def test_two_people_at_the_same_moment(self):
        with mock.patch("tracker.connections.service._site", return_value=None):
            Site.objects.create(domain="ann.com", gsc_property="sc-domain:ann.com")
            r = self.pick("ann.com", "blog.com")
        self.assertEqual((r.json()["added"], r.json()["refused"]), (["blog.com"], ["ann.com"]))
        self.assertFalse(access.sites_for(self.ann).filter(domain="ann.com").exists())
        self.assertTrue(access.sites_for(self.ann).filter(domain="blog.com").exists())

    def test_admin_and_shared_sites_are_not_taken_over(self):
        Site.objects.create(domain="ann.com", gsc_property="sc-domain:ann.com")
        self.pick("ann.com")
        self.assertIsNone(Site.objects.get().google_conn)
        self.client.force_login(U.objects.create_user("boss", password=PW, is_staff=True))
        mine = self.connect(sub="3003", email="boss@gmail.example")
        self.add(mine, "ann.com")
        self.assertEqual(Site.objects.get().google_conn, mine)

    def test_moves_to_another_account_after_disconnect(self):
        self.pick("ann.com")
        other = self.connect(sub="1002", email="ann@work.example")
        self.assertFalse(self.listed(other).json()["sites"][0]["pickable"])
        self.add(other, "ann.com")
        self.assertEqual(Site.objects.get().google_conn, self.conn)
        self.drop(self.conn)
        self.assertTrue(self.listed(other).json()["sites"][0]["pickable"])
        self.add(other, "ann.com")
        self.assertEqual(Site.objects.get().google_conn, other)

    def test_analytics_added_later(self):
        self.g.streams = {}
        self.pick("ann.com")
        self.assertEqual(Site.objects.get().ga4_property, "")
        self.g.streams = {"properties/7": "https://ann.com"}
        self.popen.reset_mock()
        self.assertEqual(self.pick("ann.com").json()["analytics"], ["ann.com"])
        self.assertEqual(Site.objects.get().ga4_property, "properties/7")
        self.assertEqual(self.spawned(), [["sync", "--source", "ga4", "--site", "ann.com"]])

    def test_removed_site(self):
        self.pick("ann.com")
        Site.objects.update(trashed_at=timezone.now(), active=False)
        self.assertEqual(self.states(self.conn)["ann.com"], "removed")
        self.pick("ann.com")
        self.assertIsNotNone(Site.all_objects.get().trashed_at)

    def test_google_errors_on_the_list(self):
        self.g.analytics_error = (403, {"error": {"message": "INTERNAL-1"}})
        r = self.listed(self.conn)
        self.assertContains(r, "Analytics: Access was refused.")
        self.assertIn("ann.com", self.states(self.conn))
        self.g.sites_error = (403, {"error": {"message": "INTERNAL-2"}})
        r = self.listed(self.conn)
        self.assertContains(r, "Search Console: Access was refused.")
        self.assertNotContains(r, "INTERNAL")
        self.g.down = ("sites",)
        self.assertContains(self.listed(self.conn), "Could not reach Google")
        self.g.down, self.g.sites_error, self.g.sites = (), None, []
        self.assertEqual(self.listed(self.conn).json()["sites"], [])

    def test_access_ended_before_picking(self):
        self.g.refresh_error = (400, {"error": "invalid_grant"})
        self.assertContains(self.listed(self.conn), creds.RECONNECT, status_code=400)
        self.assertEqual(self.account(self.conn)["state"], "ended")

    def test_find_my_sites_leaves_google_accounts_alone(self):
        self.assertEqual(service.find_sites(self.ann)["errors"], ["Add a Google bot or a Bing key first."])
        BingConnection.objects.create(owner=self.ann, secret=crypto.encrypt("k"))
        with mock.patch("tracker.sources.bing.list_sites", return_value=[]):
            self.assertEqual(service.find_sites(self.ann)["created"], [])

    def test_agent_list_has_no_secret(self):
        row = actions.rows(self.ann)[0]
        self.assertEqual((row["type"], row["client_email"], row["needs_reconnect"]), ("oauth", "ann@gmail.example", False))
        self.assertNotIn("secret", row)

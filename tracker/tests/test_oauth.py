import base64
import hashlib
import json
from datetime import timedelta
from unittest import mock
from urllib.parse import parse_qs, urlencode, urlsplit

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import set_script_prefix
from django.utils import timezone

from accounts import exports, removal
from accounts.models import RateCounter
from competitors.fetch import UnsafeURL
from tracker.mcp import auth, clients, grants, tools
from tracker.models import ApiKey, BingConnection, OAuthClient, OAuthCode, OAuthToken, Site

U = get_user_model()
BASE = "https://rank.test"
MCP = f"{BASE}/mcp/"
BACK = "https://claude.ai/api/mcp/auth_callback"
LOCAL = "http://localhost:8787/callback"
VERIFIER = "v" * 20 + "0123456789-._~" + "Z" * 20
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
DOC_URL = "https://claude.ai/oauth/mcp-oauth-client-metadata"
DOC = {"client_id": DOC_URL, "client_name": "Claude", "redirect_uris": [BACK], "token_endpoint_auth_method": "none"}
# from the apps' own docs
SEEN = [BACK, "https://chatgpt.com/connector/oauth/abc123", "https://chatgpt.com/connector_platform_oauth_redirect",
        "https://www.cursor.com/agents/mcp/oauth/callback", LOCAL,
        "https://www.perplexity.ai/rest/connections/oauth_callback", "https://antigravity.google/oauth-callback",
        "https://www.make.com/oauth/cb/mcp", "https://teams.microsoft.com/api/platform/v1.0/oAuthRedirect",
        "http://localhost:62345/callback", "http://localhost:8976/oauth/callback",
        "http://127.0.0.1:18789/oauth/mcp/callback"]


@override_settings(SITE_URL=BASE)
class Base(TestCase):
    def setUp(self):
        self.me = U.objects.create_user("me", "me@example.com")
        self.other = U.objects.create_user("other", "other@example.com")
        self.a, self.b = self.site(self.me, "a.example"), self.site(self.me, "b.example")
        self.theirs = self.site(self.other, "theirs.example")
        self.c = Client()
        self.c.force_login(self.me)
        self.app = Client()

    def site(self, user, domain):
        conn = BingConnection.objects.create(owner=user, secret="x")
        return Site.objects.create(name=domain, domain=domain, bing_conn=conn, bing_site_url=f"https://{domain}/")

    def register(self, **data):
        r = self.app.post("/oauth/register/", json.dumps({"client_name": "Claude", "redirect_uris": [BACK], **data}),
                          content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        return r.json()["client_id"]

    def ask(self, client_id, /, **change):
        data = {"response_type": "code", "client_id": client_id, "redirect_uri": BACK, "state": "s-1",
                "code_challenge": CHALLENGE, "code_challenge_method": "S256", "resource": MCP, "scope": "read change",
                **change}
        return "/oauth/authorize/?" + urlencode({k: v for k, v in data.items() if v is not None})

    def agree(self, client_id, /, level="read", which="all", sites=(), **change):
        return self.c.post(self.ask(client_id, **change), {"level": level, "which": which, "sites": list(sites)})

    def code(self, client_id, **kwargs):
        r = self.agree(client_id, **kwargs)
        self.assertEqual(r.status_code, 303, r.content)
        return parse_qs(urlsplit(r["Location"]).query)["code"][0]

    def swap(self, client_id, code, **change):
        data = {"grant_type": "authorization_code", "client_id": client_id, "code": code, "redirect_uri": BACK,
                "code_verifier": VERIFIER, "resource": MCP, **change}
        return self.app.post("/oauth/token/", {k: v for k, v in data.items() if v is not None})

    def refresh(self, client_id, raw, **change):
        return self.app.post("/oauth/token/", {"grant_type": "refresh_token", "client_id": client_id,
                                               "refresh_token": raw, **change})

    def connect(self, **kwargs):
        client_id = self.register()
        r = self.swap(client_id, self.code(client_id, **kwargs))
        self.assertEqual(r.status_code, 200, r.content)
        return client_id, r.json()

    def rpc(self, raw, method="tools/list", params=None, **headers):
        return self.app.post("/mcp/", json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}),
                             content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {raw}", **headers)

    def tool(self, raw, name, **args):
        return self.rpc(raw, "tools/call", {"name": name, "arguments": args}).json()["result"]

    def refused(self, r, error="invalid_grant", status=400):
        self.assertEqual((r.status_code, r.json()["error"]), (status, error), r.content)
        self.assertFalse(ApiKey.objects.exists())


class DiscoveryTests(Base):
    def test_401_names_the_metadata(self):
        for path in ("/mcp/", "/mcp"):
            r = self.app.post(path, "{}", content_type="application/json")
            self.assertEqual(r.status_code, 401)
            self.assertEqual(r["WWW-Authenticate"], f'Bearer resource_metadata="{BASE}/.well-known/oauth-protected-'
                                                    f'resource{path}", scope="read change"')
            data = self.app.get(f"/.well-known/oauth-protected-resource{path}").json()
            self.assertEqual((data["resource"], data["authorization_servers"]), (BASE + path, [BASE]))
            self.assertNotIn("offline_access", data["scopes_supported"])
        self.assertIn('error="invalid_token"', self.rpc("rta_nope")["WWW-Authenticate"])
        self.assertEqual(self.app.get("/.well-known/oauth-protected-resource").json()["resource"], MCP)

    def test_server_metadata(self):
        data = self.app.get("/.well-known/oauth-authorization-server").json()
        self.assertEqual(data["issuer"], BASE)
        self.assertEqual(data["code_challenge_methods_supported"], ["S256"])
        self.assertEqual(data["token_endpoint_auth_methods_supported"], ["none"])
        self.assertIs(data["client_id_metadata_document_supported"], True)
        self.assertIs(data["authorization_response_iss_parameter_supported"], True)
        self.assertIn("offline_access", data["scopes_supported"])
        for name, path in (("authorization", "authorize"), ("token", "token"), ("registration", "register"),
                           ("revocation", "revoke")):
            self.assertEqual(data[f"{name}_endpoint"], f"{BASE}/oauth/{path}/")

    @override_settings(FORCE_SCRIPT_NAME="/dashboard")
    def test_addresses_under_a_path(self):
        # the test client leaves this out
        set_script_prefix("/dashboard/")
        self.addCleanup(set_script_prefix, "/")
        r = self.app.post("/mcp/", "{}", content_type="application/json")
        self.assertIn(f'"{BASE}/.well-known/oauth-protected-resource/dashboard/mcp/"', r["WWW-Authenticate"])
        data = self.app.get("/.well-known/oauth-protected-resource/mcp/").json()
        self.assertEqual((data["resource"], data["authorization_servers"]),
                         (f"{BASE}/dashboard/mcp/", [f"{BASE}/dashboard"]))
        data = self.app.get("/.well-known/oauth-authorization-server").json()
        self.assertEqual((data["issuer"], data["token_endpoint"]),
                         (f"{BASE}/dashboard", f"{BASE}/dashboard/oauth/token/"))

    @override_settings(SITE_URL="", DEBUG=False)
    def test_nothing_is_offered_without_a_public_address(self):
        self.assertEqual(self.app.get("/.well-known/oauth-authorization-server").status_code, 404)
        self.assertEqual(self.app.get("/.well-known/oauth-protected-resource/mcp/").status_code, 404)
        self.assertEqual(self.app.post("/mcp/", "{}", content_type="application/json")["WWW-Authenticate"], "Bearer")
        self.assertContains(self.c.get(self.ask("x")), "public address is not set", status_code=400)


class FlowTests(Base):
    def test_whole_flow(self):
        client_id = self.register()
        page = self.c.get(self.ask(client_id))
        self.assertContains(page, "Connect Claude to Rank by Data?")
        self.assertContains(page, "claude.ai")
        self.assertContains(page, "Not checked")
        self.assertContains(page, 'value="read" checked')
        self.assertNotContains(page, "Full admin")
        self.assertNotContains(page, "theirs.example")
        r = self.agree(client_id)
        self.assertEqual((r.status_code, r["Cache-Control"][:9]), (303, "max-age=0"))
        self.assertIn("no-store", r["Cache-Control"])
        self.assertTrue(r["Location"].startswith(BACK + "?"))
        back = parse_qs(urlsplit(r["Location"]).query)
        self.assertEqual((back["state"], back["iss"]), (["s-1"], [BASE]))
        self.assertFalse(ApiKey.objects.exists())

        r = self.swap(client_id, back["code"][0])
        self.assertEqual((r.status_code, r["Cache-Control"]), (200, "no-store"))
        got = r.json()
        self.assertEqual((got["token_type"], got["expires_in"], got["scope"]), ("Bearer", 3600, "read"))
        key = ApiKey.objects.get()
        self.assertEqual((key.user, key.via, key.level, key.limited, key.app_name, key.app_host, key.name),
                         (self.me, "app", "read", False, "Claude", "claude.ai", "Claude"))
        names = {t["name"] for t in self.rpc(got["access_token"]).json()["result"]["tools"]}
        self.assertIn("get_sites", names)
        self.assertNotIn("create_note", names)
        sites = self.tool(got["access_token"], "get_sites")["structuredContent"]["sites"]
        self.assertEqual({s["domain"] for s in sites}, {"a.example", "b.example"})
        self.assertIsNotNone(ApiKey.objects.get().last_used)

        r = self.refresh(client_id, got["refresh_token"], resource=MCP)
        self.assertEqual(r.status_code, 200, r.content)
        new = r.json()
        self.assertEqual(len({got["access_token"], got["refresh_token"], new["access_token"], new["refresh_token"]}), 4)
        self.assertEqual(self.rpc(new["access_token"]).status_code, 200)
        self.assertEqual(ApiKey.objects.count(), 1)

        r = self.app.post("/oauth/revoke/", {"token": new["refresh_token"], "client_id": client_id})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.rpc(new["access_token"]).status_code, 401)
        self.refused_after_end(self.refresh(client_id, new["refresh_token"]))

    def refused_after_end(self, r):
        self.assertEqual((r.status_code, r.json()["error"]), (400, "invalid_grant"))

    def test_only_hashes_are_stored(self):
        client_id = self.register()
        code = self.code(client_id)
        got = self.swap(client_id, code).json()
        rows = json.dumps([list(m.objects.values()) for m in (OAuthCode, OAuthToken, ApiKey, OAuthClient)], default=str)
        for raw in (code, got["access_token"], got["refresh_token"]):
            self.assertNotIn(raw, rows)
            self.assertNotIn(raw[4:], rows)

    def test_every_known_return_address_works(self):
        client_id = self.register(redirect_uris=SEEN[:clients.URIS])
        other = self.register(redirect_uris=SEEN[clients.URIS:])
        for n, url in enumerate(SEEN):
            app = client_id if n < clients.URIS else other
            RateCounter.objects.all().delete()
            code = self.code(app, redirect_uri=url)
            self.assertEqual(self.swap(app, code, redirect_uri=url).status_code, 200, url)

    def test_login_first_then_back(self):
        client_id = self.register()
        self.me.set_password("pw-test-123")
        self.me.save()
        url = self.ask(client_id)
        c = Client()
        r = c.get(url)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "/login/?" + urlencode({"next": url}, safe="/"))
        page = c.get(r["Location"])
        r = c.post("/login/", {"username": "me", "password": "pw-test-123", "next": page.context["next"]})
        self.assertEqual((r.status_code, r["Location"]), (302, url))
        self.assertEqual(c.get(url).status_code, 200)

    def test_change_level_and_the_scope_it_reports(self):
        client_id, got = self.connect(level="change", scope="read change offline_access")
        self.assertEqual(got["scope"], "read change offline_access")
        self.assertEqual(self.refresh(client_id, got["refresh_token"]).json()["scope"], "read change offline_access")
        note = self.tool(got["access_token"], "create_note", domain="a.example", title="x",
                         date="2026-12-01")
        self.assertFalse(note["isError"])

    def test_asking_for_more_never_gives_more(self):
        for scope in ("full", "change admin full openid offline_access", "read change"):
            _, got = self.connect(level="read", scope=scope)
            self.assertNotIn("change", got["scope"])
            res = self.tool(got["access_token"], "create_note", domain="a.example", title="x",
                            date="2026-12-01")
            self.assertEqual((res["isError"], res["content"][0]["text"]), (True, tools.APP_READ_ONLY))
        client_id, got = self.connect(level="read")
        self.assertEqual(self.refresh(client_id, got["refresh_token"], scope="change full").json()["scope"], "read")

    def test_the_two_forms_of_our_address(self):
        client_id = self.register()
        for resource in (BASE + "/mcp", "HTTPS://RANK.test/mcp/", None):
            code = self.code(client_id, resource=resource)
            self.assertEqual(self.swap(client_id, code, resource=resource).status_code, 200, resource)

    def test_cancel_link(self):
        page = self.c.get(self.ask(self.register()))
        self.assertEqual(page.context["cancel"],
                         BACK + "?" + urlencode({"error": "access_denied", "state": "s-1", "iss": BASE}))

    def test_manual_keys_still_work(self):
        _, raw = auth.new_key(self.me, "By hand", level="change")
        self.assertEqual(self.rpc(raw).status_code, 200)
        self.assertEqual(ApiKey.objects.get().via, "key")


class RegisterTests(Base):
    def post(self, data):
        return self.app.post("/oauth/register/", data if isinstance(data, str) else json.dumps(data),
                             content_type="application/json")

    def test_answer(self):
        r = self.post({"client_name": "Grok Build", "redirect_uris": [SEEN[3], LOCAL, "cursor://x/oauth/callback"],
                       "token_endpoint_auth_method": "client_secret_post", "grant_types": ["authorization_code"]})
        self.assertEqual((r.status_code, r["Cache-Control"]), (201, "no-store"))
        data = r.json()
        self.assertEqual(data["redirect_uris"], [SEEN[3], LOCAL])
        self.assertEqual(data["token_endpoint_auth_method"], "none")
        self.assertNotIn("client_secret", data)

    def test_bad_addresses(self):
        for uri in ("http://evil.example/cb", "javascript:alert(1)", "data:text/html,x", "https://a.example/cb#x",
                    "https://u:p@a.example/cb", "https://a.example\\@evil.example/", "http://localhost.evil.example/cb",
                    "http://127.0.0.1@evil.example/", "https:///cb", "https://a.example/ b", "//a.example/cb", "", 5,
                    "https://a.example/" + "x" * 500, "http://192.168.0.1/cb"):
            r = self.post({"redirect_uris": [uri]})
            self.assertEqual((r.status_code, r.json()["error"]), (400, "invalid_redirect_uri"), uri)
        for data in ("[]", "{nope", json.dumps({"redirect_uris": [BACK], "grant_types": ["implicit"]}),
                     json.dumps({"redirect_uris": [BACK], "response_types": ["token"]})):
            self.assertEqual(self.post(data).json()["error"], "invalid_client_metadata")
        self.assertEqual(self.post({"redirect_uris": [BACK], "x": "y" * 11000}).status_code, 413)
        self.assertFalse(OAuthClient.objects.exists())

    def test_name_cannot_hide_anything(self):
        client_id = self.register(client_name="Cl\u202eaude\x00\n <b>x</b>" + "y" * 200)
        name = OAuthClient.objects.get(client_id=client_id).name
        self.assertTrue(name.startswith("Cl aude <b>x</b>y"))
        self.assertLessEqual(len(name), 80)
        self.assertContains(self.c.get(self.ask(client_id)), "&lt;b&gt;x&lt;/b&gt;")
        self.assertEqual(OAuthClient.objects.get(client_id=self.register(client_name="")).name, "claude.ai")

    def test_too_many(self):
        for _ in range(30):
            self.register()
        r = self.post({"redirect_uris": [BACK]})
        self.assertEqual((r.status_code, r["Retry-After"]), (429, "600"))

    def test_too_many_token_calls(self):
        with mock.patch("tracker.mcp.oauth.too_many", return_value=True):
            for path in ("/oauth/token/", "/oauth/revoke/"):
                self.assertEqual(self.app.post(path, {}).status_code, 429)
        self.assertEqual(self.app.get("/oauth/token/").status_code, 405)


class ConsentTests(Base):
    def test_unknown_app_or_address_never_goes_back(self):
        client_id = self.register(redirect_uris=[BACK, LOCAL])
        for change in ({"redirect_uri": "https://evil.example/cb"}, {"redirect_uri": BACK + "/"},
                       {"redirect_uri": BACK + "?x=1"}, {"redirect_uri": BACK.upper()}, {"redirect_uri": None},
                       {"redirect_uri": "http://claude.ai/api/mcp/auth_callback"},
                       {"redirect_uri": "http://localhost:8787/other"}, {"redirect_uri": "http://127.0.0.1:8787/callback"},
                       {"redirect_uri": "http://localhost.evil.example:8787/callback"},
                       {"redirect_uri": "https://localhost:8787/callback"},
                       {"client_id": "rtapp_nope"}, {"client_id": None}):
            for r in (self.c.get(self.ask(client_id, **change)), self.agree(client_id, **change)):
                self.assertEqual(r.status_code, 400, change)
                self.assertNotIn("Location", r)
                self.assertNotContains(r, "evil.example", status_code=400)
        self.assertFalse(OAuthCode.objects.exists())

    def test_local_apps_pick_any_port(self):
        client_id = self.register(redirect_uris=["http://localhost/callback", "http://127.0.0.1/callback"])
        for url in ("http://localhost:3118/callback", "http://127.0.0.1:50000/callback"):
            page = self.c.get(self.ask(client_id, redirect_uri=url))
            self.assertContains(page, "An app on your computer")
            code = self.code(client_id, redirect_uri=url)
            self.assertEqual(self.swap(client_id, code, redirect_uri=url).status_code, 200)
        self.assertEqual({k.app_host for k in ApiKey.objects.all()}, {"localhost", "127.0.0.1"})

    def bad(self, error, **change):
        client_id = self.register()
        for r in (self.c.get(self.ask(client_id, **change)), self.agree(client_id, **change)):
            # shown with a link, not followed
            self.assertEqual(r.status_code, 400)
            back = parse_qs(urlsplit(r.context["back"]).query)
            self.assertEqual((back["error"], back["state"], back["iss"]), ([error], ["s-1"], [BASE]))
            self.assertTrue(r.context["back"].startswith(BACK + "?"))
        self.assertFalse(OAuthCode.objects.exists())

    def test_pkce_is_required(self):
        self.bad("invalid_request", code_challenge=None, code_challenge_method=None)
        self.bad("invalid_request", code_challenge="short")

    def test_plain_method_is_refused(self):
        self.bad("invalid_request", code_challenge=VERIFIER[:43], code_challenge_method="plain")
        self.bad("invalid_request", code_challenge_method=None)

    def test_wrong_resource(self):
        self.bad("invalid_target", resource="https://other.example/mcp/")
        self.bad("invalid_target", resource=BASE + "/other/")
        self.bad("invalid_target", resource="")

    def test_wrong_response_type(self):
        self.bad("unsupported_response_type", response_type="token")

    def test_repeated_values(self):
        client_id = self.register()
        r = self.c.get(self.ask(client_id) + "&redirect_uri=https%3A%2F%2Fevil.example%2F")
        self.assertContains(r, "same thing twice", status_code=400)

    def test_full_level_is_refused(self):
        self.me.is_staff = self.me.is_superuser = True
        self.me.save()
        client_id = self.register()
        self.assertNotContains(self.c.get(self.ask(client_id)), 'value="full"')
        for level in ("full", "", "admin"):
            r = self.agree(client_id, level=level)
            self.assertContains(r, "Choose what the app can do.", status_code=400)
        self.assertFalse(OAuthCode.objects.exists())
        # and never by a later change
        _, got = self.connect(level="change")
        key = ApiKey.objects.get()
        r = self.c.patch(f"/api/api-keys/{key.pk}/", json.dumps({"level": "full"}), content_type="application/json")
        self.assertEqual(r.status_code, 400)
        ApiKey.objects.update(level="full")
        self.assertEqual(self.rpc(got["access_token"]).status_code, 401)

    def test_other_peoples_sites(self):
        client_id = self.register()
        for picks in (["theirs.example"], ["a.example", "theirs.example"]):
            self.assertContains(self.agree(client_id, which="some", sites=picks), "Site not found.", status_code=400)
        self.assertContains(self.agree(client_id, which="some"), "Choose at least one site.", status_code=400)
        self.assertContains(self.agree(client_id, which=""), "Choose at least one site.", status_code=400)
        self.assertFalse(OAuthCode.objects.exists())

    def test_limited_sites(self):
        _, got = self.connect(level="change", which="some", sites=["a.example"])
        sites = self.tool(got["access_token"], "get_sites")["structuredContent"]["sites"]
        self.assertEqual([s["domain"] for s in sites], ["a.example"])
        self.assertTrue(self.tool(got["access_token"], "list_queries", domain="b.example")["isError"])
        self.assertTrue(self.tool(got["access_token"], "list_queries", domain="theirs.example")["isError"])
        self.assertNotIn("add_portfolio", {t["name"] for t in self.rpc(got["access_token"]).json()["result"]["tools"]})

    def test_site_lost_before_the_swap(self):
        client_id = self.register()
        code = self.code(client_id, which="some", sites=["a.example"])
        BingConnection.objects.filter(pk=self.a.bing_conn_id).update(owner=self.other)
        got = self.swap(client_id, code).json()
        self.assertEqual(self.tool(got["access_token"], "get_sites")["structuredContent"]["sites"], [])
        self.assertFalse(ApiKey.objects.get().sites.exists())

    def test_csrf_and_framing(self):
        client_id = self.register()
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.me)
        self.assertEqual(c.post(self.ask(client_id), {"level": "read", "which": "all"}).status_code, 403)
        self.assertFalse(OAuthCode.objects.exists())
        for r in (c.get(self.ask(client_id)), c.get(self.ask("nope"))):
            self.assertEqual(r["X-Frame-Options"], "DENY")
            self.assertIn("frame-ancestors 'none'", r["Content-Security-Policy"])
            self.assertIn("no-store", r["Cache-Control"])

    def test_key_limit_counts_apps(self):
        for n in range(auth.MAX_LIVE):
            auth.new_key(self.me, f"k{n}")
        self.assertContains(self.c.get(self.ask(self.register())), "Revoke one first", status_code=400)

    def test_key_limit_at_the_swap(self):
        client_id = self.register()
        code = self.code(client_id)
        for n in range(auth.MAX_LIVE):
            auth.new_key(self.me, f"k{n}")
        self.assertEqual(self.swap(client_id, code).json()["error"], "invalid_grant")
        self.assertFalse(ApiKey.objects.filter(via="app").exists())


class CodeTests(Base):
    def test_wrong_or_missing_verifier(self):
        client_id = self.register()
        code = self.code(client_id)
        self.refused(self.swap(client_id, code, code_verifier="w" * 50))
        self.refused(self.swap(client_id, code, code_verifier=CHALLENGE))
        self.refused(self.swap(client_id, code, code_verifier=None), "invalid_request")
        self.assertEqual(self.swap(client_id, code).status_code, 200)

    def test_reused_code_ends_the_connection(self):
        client_id = self.register()
        code = self.code(client_id)
        got = self.swap(client_id, code).json()
        self.assertEqual(self.swap(client_id, code).json()["error"], "invalid_grant")
        self.assertEqual(ApiKey.objects.count(), 1)
        self.assertEqual(self.rpc(got["access_token"]).status_code, 401)
        self.assertEqual(self.refresh(client_id, got["refresh_token"]).json()["error"], "invalid_grant")

    def test_two_swaps_at_once(self):
        client_id = self.register()
        code = self.code(client_id)
        real = grants.check_room

        def other_first(user):
            # the other request wins
            with mock.patch.object(grants, "check_room", real):
                self.assertEqual(self.swap(client_id, code).status_code, 200)

        with mock.patch.object(grants, "check_room", other_first):
            self.assertEqual(self.swap(client_id, code).json()["error"], "invalid_grant")
        self.assertIsNotNone(ApiKey.objects.get().revoked)

    def test_expired_code(self):
        client_id = self.register()
        code = self.code(client_id)
        OAuthCode.objects.update(expires=timezone.now() - timedelta(seconds=1))
        self.refused(self.swap(client_id, code))

    def test_code_life_is_short(self):
        self.code(self.register())
        self.assertLessEqual(OAuthCode.objects.get().expires - timezone.now(), timedelta(minutes=2))

    def test_another_apps_code(self):
        client_id, thief = self.register(), self.register()
        code = self.code(client_id)
        self.refused(self.swap(thief, code))
        self.refused(self.swap("rtapp_nope", code), "invalid_client", 401)
        self.assertEqual(self.swap(client_id, code).status_code, 200)

    def test_wrong_redirect(self):
        client_id = self.register(redirect_uris=[BACK, SEEN[1]])
        code = self.code(client_id)
        self.refused(self.swap(client_id, code, redirect_uri=SEEN[1]))
        self.refused(self.swap(client_id, code, redirect_uri=None), "invalid_request")

    def test_wrong_resource(self):
        client_id = self.register()
        self.refused(self.swap(client_id, self.code(client_id), resource="https://other.example/mcp/"),
                     "invalid_target")

    def test_other_grants(self):
        client_id = self.register()
        for kind in ("password", "client_credentials", ""):
            self.refused(self.swap(client_id, "x", grant_type=kind), "unsupported_grant_type")
        r = self.app.post("/oauth/token/", "grant_type=refresh_token&refresh_token=a&refresh_token=b&client_id=c",
                          content_type="application/x-www-form-urlencoded")
        self.refused(r, "invalid_request")

    def test_user_disabled_before_the_swap(self):
        client_id = self.register()
        code = self.code(client_id)
        U.objects.filter(pk=self.me.pk).update(is_active=False)
        self.refused(self.swap(client_id, code))


class TokenTests(Base):
    def test_access_token_ends(self):
        client_id, got = self.connect()
        OAuthToken.objects.update(access_until=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.rpc(got["access_token"]).status_code, 401)
        self.assertEqual(self.refresh(client_id, got["refresh_token"]).status_code, 200)

    def test_refresh_reuse_ends_the_connection(self):
        client_id, got = self.connect()
        new = self.refresh(client_id, got["refresh_token"]).json()
        OAuthToken.objects.filter(used__isnull=False).update(used=timezone.now() - timedelta(seconds=31))
        self.assertEqual(self.refresh(client_id, got["refresh_token"]).json()["error"], "invalid_grant")
        self.assertEqual(self.rpc(new["access_token"]).status_code, 401)
        self.assertEqual(self.refresh(client_id, new["refresh_token"]).json()["error"], "invalid_grant")

    def test_a_quick_retry_keeps_the_connection(self):
        client_id, got = self.connect()
        first = self.refresh(client_id, got["refresh_token"]).json()
        used = OAuthToken.objects.get(used__isnull=False).used
        again = self.refresh(client_id, got["refresh_token"]).json()
        self.assertEqual(self.rpc(first["access_token"]).status_code, 200)
        self.assertEqual(self.rpc(again["access_token"]).status_code, 200)
        # retries do not extend it
        self.assertEqual(OAuthToken.objects.get(used__isnull=False).used, used)

    def test_no_retry_after_disconnecting(self):
        client_id, got = self.connect()
        self.refresh(client_id, got["refresh_token"])
        self.c.delete(f"/api/api-keys/{ApiKey.objects.get().pk}/")
        self.assertEqual(self.refresh(client_id, got["refresh_token"]).json()["error"], "invalid_grant")

    def test_refresh_ends(self):
        client_id, got = self.connect()
        OAuthToken.objects.update(refresh_until=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.refresh(client_id, got["refresh_token"]).json()["error"], "invalid_grant")

    def test_refresh_belongs_to_the_app(self):
        client_id, got = self.connect()
        self.assertEqual(self.refresh(self.register(), got["refresh_token"]).json()["error"], "invalid_grant")
        self.assertEqual(self.refresh(client_id, got["refresh_token"], resource="https://x.example/").json()["error"],
                         "invalid_target")
        self.assertEqual(self.refresh(client_id, got["access_token"]).json()["error"], "invalid_grant")
        self.assertEqual(self.refresh(client_id, got["refresh_token"]).status_code, 200)

    def test_refresh_token_is_not_an_access_token(self):
        _, got = self.connect()
        self.assertEqual(self.rpc(got["refresh_token"]).status_code, 401)

    def test_revoked_from_the_keys_list(self):
        client_id, got = self.connect()
        self.assertEqual(self.c.delete(f"/api/api-keys/{ApiKey.objects.get().pk}/").status_code, 200)
        self.assertEqual(self.rpc(got["access_token"]).status_code, 401)
        self.assertEqual(self.refresh(client_id, got["refresh_token"]).json()["error"], "invalid_grant")

    def test_revoking_an_access_token_keeps_the_connection(self):
        client_id, got = self.connect()
        self.app.post("/oauth/revoke/", {"token": got["access_token"], "client_id": self.register()})
        self.assertEqual(self.rpc(got["access_token"]).status_code, 200)
        self.app.post("/oauth/revoke/", {"token": got["access_token"], "client_id": client_id})
        self.assertEqual(self.rpc(got["access_token"]).status_code, 401)
        self.assertEqual(self.refresh(client_id, got["refresh_token"]).status_code, 200)
        self.assertEqual(self.app.post("/oauth/revoke/", {"token": "nope"}).status_code, 200)

    def test_owner_disabled(self):
        client_id, got = self.connect()
        U.objects.filter(pk=self.me.pk).update(is_active=False)
        self.assertEqual(self.rpc(got["access_token"]).status_code, 401)
        self.assertEqual(self.refresh(client_id, got["refresh_token"]).json()["error"], "invalid_grant")

    def test_level_change_works_at_once(self):
        client_id, got = self.connect()
        self.c.patch(f"/api/api-keys/{ApiKey.objects.get().pk}/", json.dumps({"level": "change"}),
                     content_type="application/json")
        self.assertIn("create_note",
                      {t["name"] for t in self.rpc(got["access_token"]).json()["result"]["tools"]})
        self.assertEqual(self.refresh(client_id, got["refresh_token"]).json()["scope"], "read change")

    @override_settings(MCP_PER_MINUTE=2)
    def test_same_call_limit_as_keys(self):
        _, got = self.connect()
        self.assertEqual([self.rpc(got["access_token"]).status_code for _ in range(3)], [200, 200, 429])


class RecordTests(Base):
    def test_keys_list(self):
        self.connect(which="some", sites=["a.example"])
        item = self.c.get("/api/api-keys/").json()["items"][0]
        self.assertEqual((item["via"], item["app_name"], item["app_host"], item["level"], item["sites"]),
                         ("app", "Claude", "claude.ai", "read", ["a.example"]))
        self.assertRegex(item["prefix"], r"^app_[0-9a-f]{8}$")

    def test_calls_are_logged(self):
        _, got = self.connect()
        self.tool(got["access_token"], "get_sites")
        row = self.c.get("/api/api-keys/").json()["log"][0]
        self.assertEqual((row["tool"], row["key"]), ("get_sites", ApiKey.objects.get().prefix))

    def test_export(self):
        _, got = self.connect()
        row = exports.account_json(self.me)["api_keys"][0]
        self.assertEqual((row["via"], row["app_name"], row["app_host"]), ("app", "Claude", "claude.ai"))
        self.assertNotIn("key_hash", row)

    def test_closing_the_account(self):
        client_id, got = self.connect()
        code = self.code(client_id)
        with mock.patch("accounts.removal.start"):
            removal.close(mock.Mock(user=self.me))
        self.assertEqual(self.rpc(got["access_token"]).status_code, 401)
        self.assertFalse(OAuthToken.objects.exists())
        self.assertEqual(self.swap(client_id, code).json()["error"], "invalid_grant")
        removal.erase(self.me)
        self.assertFalse(OAuthCode.objects.exists())

    def test_clean_up(self):
        client_id, _ = self.connect()
        unused, old = self.register(), self.register()
        OAuthClient.objects.filter(client_id__in=[client_id, old]).update(created=timezone.now() - timedelta(days=31))
        self.code(client_id)
        grants.clean_up()
        self.assertEqual(set(OAuthClient.objects.values_list("client_id", flat=True)), {client_id, unused})
        self.assertIsNone(ApiKey.objects.get().revoked)
        OAuthCode.objects.update(expires=timezone.now() - timedelta(days=2))
        OAuthToken.objects.update(refresh_until=timezone.now() - timedelta(seconds=1))
        with mock.patch("tracker.connections.service.start_backfill", return_value=[]):
            call_command("account_cleanup", hourly=True, stdout=mock.Mock())
        self.assertIsNotNone(ApiKey.objects.get().revoked)
        self.assertFalse(OAuthToken.objects.exists() or OAuthCode.objects.exists())


class Reply:
    def __init__(self, body, status=200, headers=None):
        self.status_code, self.headers = status, headers or {}
        self.raw = mock.Mock(read=lambda n, decode_content: body[:n])

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


class DocumentTests(Base):
    def serve(self, data=DOC, **kwargs):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.got = mock.Mock(return_value=Reply(body, **kwargs))
        return mock.patch.multiple("tracker.mcp.clients", check_url=mock.DEFAULT, make_session=mock.Mock(
            return_value=mock.MagicMock(__enter__=lambda s: mock.Mock(get=self.got))))

    def test_whole_flow(self):
        with self.serve(headers={"Cache-Control": "public, max-age=600"}):
            self.assertContains(self.c.get(self.ask(DOC_URL)), "Connect Claude to Rank by Data?")
            code = self.code(DOC_URL)
        # read once, no redirects
        self.assertEqual(self.got.call_count, 1)
        self.assertIs(self.got.call_args.kwargs["allow_redirects"], False)
        self.assertEqual(self.swap(DOC_URL, code).status_code, 200)
        left = OAuthClient.objects.get().fresh_until - timezone.now()
        self.assertTrue(timedelta(seconds=590) < left <= timedelta(seconds=600))

    def test_read_again_when_old(self):
        with self.serve():
            self.c.get(self.ask(DOC_URL))
        OAuthClient.objects.update(fresh_until=timezone.now() - timedelta(seconds=1))
        with self.serve({**DOC, "redirect_uris": ["https://claude.ai/new"]}):
            self.assertEqual(self.c.get(self.ask(DOC_URL)).status_code, 400)
        with self.serve(status=500):
            OAuthClient.objects.update(fresh_until=timezone.now() - timedelta(seconds=1))
            self.assertEqual(self.c.get(self.ask(DOC_URL)).status_code, 400)

    def test_local_app_shows_where_its_details_are(self):
        with self.serve({**DOC, "redirect_uris": ["http://localhost/callback"]}):
            page = self.c.get(self.ask(DOC_URL, redirect_uri="http://localhost:3118/callback"))
        self.assertEqual((page.context["app_host"], page.context["host"]), ("claude.ai", "localhost:3118"))
        self.assertContains(page, "App address")

    def test_chatgpt_document(self):
        url = "https://chatgpt.com/oauth/client.json"
        data = {"client_id": url, "client_name": "ChatGPT", "redirect_uris": [SEEN[2]],
                "token_endpoint_auth_method": "private_key_jwt",
                "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"]}
        with self.serve(data):
            self.assertEqual(self.c.get(self.ask(url, redirect_uri=SEEN[2])).status_code, 200)

    def test_bad_documents(self):
        for data in ({**DOC, "client_id": DOC_URL + "x"}, {**DOC, "client_name": ""}, {**DOC, "redirect_uris": []},
                     {**DOC, "redirect_uris": ["http://evil.example/"]}, {**DOC, "client_secret": "x"},
                     {**DOC, "token_endpoint_auth_method": "private_key_jwt"}, [], b"{nope", b"[" * 9000,
                     {**DOC, "x": "y" * clients.DOC_MAX},
                     json.dumps(DOC).encode() + b" " * clients.DOC_MAX):
            with self.serve(data):
                self.assertEqual(self.c.get(self.ask(DOC_URL)).status_code, 400)
        for status in (301, 302, 404, 500):
            with self.serve(status=status, headers={"Location": "http://127.0.0.1/"}):
                self.assertEqual(self.c.get(self.ask(DOC_URL)).status_code, 400)
                self.assertEqual(self.got.call_count, 1)
        self.assertFalse(OAuthClient.objects.exists())

    def test_addresses_that_are_never_fetched(self):
        with self.serve():
            for url in ("http://claude.ai/client", "https://claude.ai", "https://claude.ai/", "https://claude.ai:8443/c",
                        "https://claude.ai/a/../c", "https://claude.ai/%2e%2e/c", "https://u:p@claude.ai/c",
                        "https://claude.ai/c#x", "file:///etc/passwd", "https://claude.ai/" + "x" * 300):
                self.assertEqual(self.c.get(self.ask(url)).status_code, 400, url)
            self.got.assert_not_called()

    def test_private_addresses(self):
        for ip in ("127.0.0.1", "10.0.0.5", "169.254.169.254", "192.168.1.1", "::1", "fd00::1", "0.0.0.0"):
            with mock.patch("competitors.fetch.resolve_host", return_value=["93.184.216.34", ip]), \
                    mock.patch("requests.Session.get") as get:
                r = self.c.get(self.ask("https://inside.example/client.json"))
                self.assertContains(r, "could not be read", status_code=400)
                get.assert_not_called()

    def test_address_that_changes_after_the_check(self):
        with mock.patch("tracker.mcp.clients.check_url"), \
                mock.patch("competitors.fetch.resolve_host", return_value=["93.184.215.14"]), \
                mock.patch("urllib3.util.connection.create_connection") as made:
            made.return_value.getpeername.return_value = ("127.0.0.1", 443)
            with self.assertRaises(clients.BadClient):
                clients._fetch("https://rebind.example/client.json")
            made.return_value.close.assert_called()

    def test_only_logged_in_people_cause_a_fetch(self):
        with self.serve():
            self.assertEqual(self.app.get(self.ask(DOC_URL)).status_code, 302)
            self.swap(DOC_URL, "x")
            self.got.assert_not_called()

    def test_too_many_fetches(self):
        with self.serve(status=500):
            for _ in range(25):
                self.c.get(self.ask(DOC_URL))
            self.assertEqual(self.got.call_count, 20)

    def test_unsafe_is_an_error_not_a_crash(self):
        with mock.patch("tracker.mcp.clients.check_url", side_effect=UnsafeURL("x")):
            self.assertEqual(self.c.get(self.ask(DOC_URL)).status_code, 400)

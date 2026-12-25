import json
import os
from unittest import mock

from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.test import Client, TestCase
from django.utils import timezone

from tracker import crypto
from tracker.mcp import auth, tools
from tracker.models import (
    ApiKey, BingConnection, ClarityConnection, GoogleConnection, McpCall, Portfolio, Site, SiteMigration, SyncRun,
)
from tracker.sources import clarity
from tracker.tests.test_connections import PEM_BODY, key_json
from tracker.tests.test_turn import app_args

DOMAIN = "mypassdesk.example"
G_SECRET = "google-secret-xyz-123456"
B_SECRET = "bing-secret-abc-654321"
FULL_TOOLS = [
    "list_users", "create_user", "reset_user_password", "set_user_active", "set_user_admin", "share_portfolio",
    "list_connections", "add_google_bot", "add_bing_key", "connect_clarity", "test_connection", "delete_connection",
    "find_my_sites",
    "attach_server_sites", "update_site", "start_sync", "run_job", "list_api_keys", "create_api_key",
    "update_api_key", "revoke_api_key",
]


class Base(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="Trail Pass", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}")
        self.user = User.objects.create_user("owner", password="pw-test-123", is_staff=True)
        self.root = User.objects.create_user("root", password="pw-test-123", is_staff=True, is_superuser=True)
        self.member = User.objects.create_user("member", password="pw-test-123")
        self.rkey, self.read = auth.new_key(self.user, "Reader")
        self.ckey, self.change = auth.new_key(self.user, "Changer", level="change")
        self.fkey, self.full = auth.new_key(self.user, "Admin", level="full")
        self.c = Client()

    def rpc(self, raw, tool, args):
        r = self.c.post("/mcp/", data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                  "params": {"name": tool, "arguments": args}}),
                        content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["result"]

    def call(self, tool, /, raw=None, **args):
        return self.rpc(raw or self.full, tool, args)

    def ok(self, tool, /, **args):
        res = self.call(tool, **args)
        self.assertFalse(res["isError"], res)
        return res["structuredContent"]

    def err(self, tool, /, **args):
        res = self.call(tool, **args)
        self.assertTrue(res["isError"], res)
        return res["content"][0]["text"]

    def seed_conns(self):
        g = GoogleConnection.objects.create(owner=self.user, client_email="bot@x.iam.gserviceaccount.com",
                                            secret=crypto.encrypt(G_SECRET))
        b = BingConnection.objects.create(owner=self.user, secret=crypto.encrypt(B_SECRET))
        return g, b

    def everything(self):
        rows = McpCall.objects.values_list("args", "error", "tool", "status")
        return json.dumps(list(rows), default=str)


class LevelTests(Base):
    def test_change_key_refused_on_full_tools(self):
        before = (User.objects.count(), ApiKey.objects.count(), Site.objects.get().name)
        for name in FULL_TOOLS:
            args = {"username": "x", "active": True, "admin": True, "portfolio_id": 1, "usernames": [],
                    "key_json": "{}", "api_key": "k", "kind": "google", "id": 1, "domain": DOMAIN, "job": "check_alerts",
                    "name": "n", "level": "read"}
            props = tools.TOOLS[name]["inputSchema"]["properties"]
            res = self.call(name, raw=self.change, **{k: v for k, v in args.items() if k in props})
            self.assertEqual((res["isError"], res["content"][0]["text"]), (True, tools.NOT_FULL), name)
        self.assertEqual(before, (User.objects.count(), ApiKey.objects.count(), Site.objects.get().name))

    def test_read_key_refused_on_rename(self):
        res = self.call("rename_site", raw=self.read, domain=DOMAIN, name="New")
        self.assertEqual(res["content"][0]["text"], tools.READ_ONLY)
        self.assertEqual(Site.objects.get().name, "Trail Pass")

    def test_levels(self):
        self.assertEqual(tools.TOOLS["rename_site"]["level"], "change")
        self.assertEqual(tools.TOOLS["list_sync_runs"]["level"], "read")
        for name in FULL_TOOLS:
            self.assertEqual(tools.TOOLS[name]["level"], "full", name)

    def test_list_sync_runs_for_read_key(self):
        SyncRun.objects.create(site=self.site, source="gsc", ok=True, rows=5)
        out = self.call("list_sync_runs", raw=self.read)["structuredContent"]
        self.assertEqual(out["runs"][0]["domain"], DOMAIN)


class UserTests(Base):
    def test_list_users_no_hashes(self):
        p = Portfolio.objects.create(owner=self.user, name="Shared")
        p.shared_with.add(self.member)
        out = self.ok("list_users")["users"]
        row = next(u for u in out if u["username"] == "member")
        self.assertEqual(row["shared_portfolios"], ["Shared"])
        self.assertNotIn("password", json.dumps(out))
        self.assertNotIn("pbkdf2", json.dumps(out))

    def test_create_user_password(self):
        out = self.ok("create_user", username="  sam.smith ", admin=True)
        pw = out["password"]
        self.assertEqual(out["user"]["username"], "sam.smith")
        self.assertTrue(out["user"]["admin"])
        user = User.objects.get(username="sam.smith")
        validate_password(pw, user)
        self.assertTrue(Client().login(username="sam.smith", password=pw))
        self.assertNotIn(pw, self.everything())
        self.assertNotIn(pw, json.dumps(self.ok("list_users")))
        self.assertNotIn(pw, json.dumps(self.ok("list_audit_log")))

    def test_create_user_rules(self):
        self.assertIn("taken", self.err("create_user", username="MEMBER"))
        self.assertIn("username", self.err("create_user", username="  ").lower())
        self.assertIn("too long", self.err("create_user", username="x" * 200))
        self.assertEqual(User.objects.count(), 3)

    def test_reset_password(self):
        old = self.member.password
        pw = self.ok("reset_user_password", username="member")["password"]
        self.member.refresh_from_db()
        self.assertNotEqual(old, self.member.password)
        self.assertTrue(Client().login(username="member", password=pw))
        self.assertNotIn(pw, self.everything())

    def test_superuser_guard(self):
        before = User.objects.get(username="root").password
        self.assertIn("not found", self.err("reset_user_password", username="root").lower())
        self.assertIn("not found", self.err("set_user_active", username="root", active=False, confirm=True).lower())
        self.assertIn("not found", self.err("set_user_admin", username="root", admin=False).lower())
        root = User.objects.get(username="root")
        self.assertEqual((root.password, root.is_active, root.is_staff), (before, True, True))

    def test_own_access(self):
        for tool, args in (("set_user_active", {"active": False}), ("set_user_admin", {"admin": False})):
            self.assertEqual(self.err(tool, username="owner", **args), "You can't change your own access.")
        self.assertTrue(User.objects.get(username="owner").is_staff)

    def test_unknown_user(self):
        for tool, args in (("reset_user_password", {}), ("set_user_active", {"active": True}),
                           ("set_user_admin", {"admin": True})):
            self.assertIn("User not found: nobody", self.err(tool, username="nobody", **args))

    def test_deactivate_confirm(self):
        out = self.ok("set_user_active", username="member", active=False)
        self.assertEqual(out["would"], "Would deactivate member. They can't log in until reactivated.")
        self.assertTrue(User.objects.get(username="member").is_active)
        out = self.ok("set_user_active", username="member", active=False, confirm=True)
        self.assertFalse(out["user"]["active"])
        self.assertFalse(User.objects.get(username="member").is_active)
        statuses = list(McpCall.objects.filter(tool="set_user_active").order_by("id").values_list("status", flat=True))
        self.assertEqual(statuses, ["preview", "done"])
        out = self.ok("set_user_active", username="member", active=True)
        self.assertTrue(out["user"]["active"])

    def test_demote_confirm_removes_shares(self):
        boss = User.objects.create_user("boss", password="pw-test-123", is_staff=True)
        p = Portfolio.objects.create(owner=boss, name="Boss list")
        p.shared_with.add(self.member)
        out = self.ok("set_user_admin", username="boss", admin=False)
        self.assertIn("shares on portfolios they own are removed", out["would"])
        self.assertTrue(User.objects.get(username="boss").is_staff)
        self.assertEqual(p.shared_with.count(), 1)
        self.ok("set_user_admin", username="boss", admin=False, confirm=True)
        self.assertFalse(User.objects.get(username="boss").is_staff)
        self.assertEqual(p.shared_with.count(), 0)
        self.assertEqual(McpCall.objects.filter(tool="set_user_admin").count(), 2)

    def test_promote_no_confirm(self):
        self.assertTrue(self.ok("set_user_admin", username="member", admin=True)["user"]["admin"])

    def test_share_portfolio(self):
        p = Portfolio.objects.create(owner=self.user, name="Mine")
        out = self.ok("share_portfolio", portfolio_id=p.pk, usernames=["member"])
        self.assertEqual(out["portfolio"]["shared_with"], ["member"])
        self.assertEqual(list(p.shared_with.all()), [self.member])
        self.assertIn("not found", self.err("share_portfolio", portfolio_id=p.pk, usernames=["nobody"]).lower())
        self.ok("share_portfolio", portfolio_id=p.pk, usernames=[])
        self.assertEqual(p.shared_with.count(), 0)
        self.assertTrue(self.err("share_portfolio", portfolio_id=9999, usernames=[]))


class ConnectionTests(Base):
    def test_list_connections_no_secret(self):
        g, _ = self.seed_conns()
        self.site.google_conn = g
        self.site.save()
        out = self.ok("list_connections")["connections"]
        self.assertEqual({c["kind"] for c in out}, {"google", "bing"})
        google = next(c for c in out if c["kind"] == "google")
        self.assertEqual((google["client_email"], google["sites"]), ("bot@x.iam.gserviceaccount.com", [DOMAIN]))
        text = json.dumps(out, default=str)
        for needle in (G_SECRET, B_SECRET):
            self.assertNotIn(needle, text)

    def test_other_users_not_listed(self):
        GoogleConnection.objects.create(owner=self.member, client_email="m@x", secret=crypto.encrypt("m"))
        self.assertEqual(self.ok("list_connections")["connections"], [])

    def test_add_google_bot(self):
        raw = key_json()
        out = self.ok("add_google_bot", key_json=raw, name="Main bot")
        conn = GoogleConnection.objects.get(owner=self.user)
        self.assertEqual((conn.name, conn.client_email), ("Main bot", "bot@proj.iam.gserviceaccount.com"))
        self.assertNotIn(PEM_BODY, json.dumps(out))
        self.assertNotIn(PEM_BODY, self.everything())
        self.assertEqual(McpCall.objects.get(tool="add_google_bot").args["key_json"], "[hidden]")
        self.ok("add_google_bot", key_json=key_json("new@proj.iam.gserviceaccount.com"))
        self.assertEqual(GoogleConnection.objects.filter(owner=self.user).count(), 1)

    def test_add_google_bad(self):
        text = self.err("add_google_bot", key_json="not json")
        self.assertIn("not valid JSON", text)
        self.assertNotIn("not json", self.everything() + text)
        self.assertFalse(GoogleConnection.objects.exists())

    def test_add_bing_key(self):
        out = self.ok("add_bing_key", api_key=B_SECRET, name="Bing")
        self.assertNotIn(B_SECRET, json.dumps(out))
        self.assertNotIn(B_SECRET, self.everything())
        self.assertEqual(crypto.decrypt(BingConnection.objects.get().secret), B_SECRET)
        self.assertIn("does not look", self.err("add_bing_key", api_key="has space"))
        self.assertNotIn("has space", self.everything())

    def test_connect_clarity(self):
        secret = "clarity-token-1234567890"
        args = {"domain": DOMAIN, "project_id": "abc123xyz", "token": secret}
        with mock.patch("tracker.sources.clarity.fetch", return_value=[]) as fetch, \
                mock.patch("tracker.clarity.api._launch"):
            out = self.ok("connect_clarity", **args)
        fetch.assert_called_once_with(secret, "site")
        self.assertEqual(out["connection"]["project_id"], "abc123xyz")
        conn = ClarityConnection.objects.get(site=self.site)
        self.assertEqual((crypto.decrypt(conn.secret), conn.owner), (secret, self.user))
        self.assertNotIn(secret, json.dumps(out) + self.everything())
        with mock.patch("tracker.sources.clarity.fetch", side_effect=clarity.ClarityError("Clarity refused the token.")):
            self.assertIn("refused", self.err("connect_clarity", **{**args, "token": "other-token-123"}))
        self.assertEqual(crypto.decrypt(ClarityConnection.objects.get().secret), secret)
        self.assertIn("Site not found", self.err("connect_clarity", **{**args, "domain": "nope.com"}))
        self.assertNotIn("other-token-123", self.everything())

    def test_add_matches_page(self):
        page = Client()
        page.force_login(self.user)
        with mock.patch("tracker.sources.bing.list_sites", return_value=[]):
            page.post("/api/account/connections/bing/", {"key": B_SECRET}, content_type="application/json")
        via_page = crypto.decrypt(BingConnection.objects.get().secret)
        BingConnection.objects.all().delete()
        self.ok("add_bing_key", api_key=B_SECRET)
        self.assertEqual(crypto.decrypt(BingConnection.objects.get().secret), via_page)

    def test_test_connection(self):
        g, b = self.seed_conns()
        with mock.patch("tracker.connections.service.test_google", return_value=(True, "Works. 2 properties.")) as tg, \
                mock.patch("tracker.connections.service.test_bing", return_value=(False, "Refused.")) as tb:
            self.assertEqual(self.ok("test_connection", kind="google", id=g.pk), {"ok": True, "message": "Works. 2 properties."})
            self.assertEqual(self.ok("test_connection", kind="bing", id=b.pk)["ok"], False)
        self.assertEqual((tg.call_count, tb.call_count), (1, 1))
        self.assertNotIn(G_SECRET + B_SECRET, self.everything())

    def test_not_owned_or_unknown(self):
        other = GoogleConnection.objects.create(owner=self.member, client_email="m@x", secret=crypto.encrypt(G_SECRET))
        for tool, extra in (("test_connection", {}), ("delete_connection", {"confirm": True})):
            self.assertIn("Connection not found", self.err(tool, kind="google", id=other.pk, **extra))
            self.assertIn("Connection not found", self.err(tool, kind="bing", id=999, **extra))
        self.assertTrue(GoogleConnection.objects.filter(pk=other.pk).exists())

    def test_delete_confirm(self):
        g, b = self.seed_conns()
        self.site.google_conn = g
        self.site.save()
        out = self.ok("delete_connection", kind="google", id=g.pk)
        self.assertIn("1 site uses it", out["would"])
        self.assertIn("Search Console and GA4 properties are cleared", out["would"])
        self.assertTrue(GoogleConnection.objects.filter(pk=g.pk).exists())
        self.ok("delete_connection", kind="google", id=g.pk, confirm=True)
        self.assertFalse(GoogleConnection.objects.filter(pk=g.pk).exists())
        self.site.refresh_from_db()
        self.assertIsNone(self.site.google_conn)
        out = self.ok("delete_connection", kind="bing", id=b.pk)
        self.assertIn("No sites use it", out["would"])
        self.ok("delete_connection", kind="bing", id=b.pk, confirm=True)
        self.assertFalse(BingConnection.objects.exists())
        self.assertEqual(list(McpCall.objects.filter(tool="delete_connection").order_by("id")
                              .values_list("status", flat=True)), ["preview", "done", "preview", "done"])

    def test_secrets_never_leak(self):
        g, b = self.seed_conns()
        with mock.patch("tracker.connections.service.test_google", return_value=(True, "Works.")), \
                mock.patch("tracker.connections.service.test_bing", return_value=(True, "Works.")):
            outs = [self.call("list_connections"), self.call("test_connection", kind="google", id=g.pk),
                    self.call("test_connection", kind="bing", id=b.pk),
                    self.call("delete_connection", kind="google", id=g.pk),
                    self.call("add_bing_key", api_key="newbingsecret999"),
                    self.call("add_google_bot", key_json=key_json()), self.call("list_audit_log", limit=500)]
        text = json.dumps(outs) + self.everything()
        for needle in (G_SECRET, B_SECRET, "newbingsecret999", PEM_BODY, crypto.encrypt(G_SECRET)[:20]):
            self.assertNotIn(needle, text)
        for row in list(GoogleConnection.objects.all()) + list(BingConnection.objects.all()):
            self.assertNotIn(row.secret, text)

    def test_find_my_sites(self):
        result = {"created": ["new.com"], "tracked": [], "linked": [], "errors": [], "unmatched": []}
        Site.objects.create(domain="new.com", backfill_pending=True)
        with mock.patch("tracker.connections.service.find_sites", return_value=result), \
                mock.patch("tracker.connections.service.subprocess.Popen") as popen:
            out = self.ok("find_my_sites")
        self.assertEqual((out["created"], out["backfill_started"]), (["new.com"], True))
        self.assertEqual(popen.call_args[0][0][-4:], ["sync", "--pending", "--site", "new.com"])
        result["created"] = []
        with mock.patch("tracker.connections.service.find_sites", return_value=result), \
                mock.patch("tracker.connections.service.subprocess.Popen") as popen:
            self.assertFalse(self.ok("find_my_sites")["backfill_started"])
        popen.assert_not_called()

    def test_attach_server_sites(self):
        with mock.patch("tracker.connections.service.attach_server_sites",
                        return_value={"attached": [DOMAIN], "errors": []}) as m:
            self.assertEqual(self.ok("attach_server_sites")["attached"], [DOMAIN])
        self.assertEqual(m.call_args[0][0], self.user)


class SiteTests(Base):
    def test_rename_site(self):
        self.assertEqual(self.call("rename_site", raw=self.change, domain=DOMAIN, name="  New   Name ")
                         ["structuredContent"]["site"]["name"], "New Name")
        self.assertEqual(Site.objects.get().name, "New Name")
        self.assertIn("Site not found", self.err("rename_site", domain="nope.com", name="x"))
        self.assertIn("name", self.err("rename_site", domain=DOMAIN, name="  "))

    def test_update_site_partial_and_empty(self):
        self.ok("update_site", domain=DOMAIN, ga4_property="properties/5")
        self.site.refresh_from_db()
        self.assertEqual((self.site.ga4_property, self.site.name, self.site.active), ("properties/5", "Trail Pass", True))
        self.assertIn("at least one", self.err("update_site", domain=DOMAIN))

    def test_update_site_off_confirm(self):
        out = self.ok("update_site", domain=DOMAIN, active=False)
        self.assertIn("Would switch off", out["would"])
        self.assertTrue(Site.objects.get().active)
        self.ok("update_site", domain=DOMAIN, active=False, confirm=True)
        self.assertFalse(Site.objects.get().active)
        self.assertEqual(list(McpCall.objects.filter(tool="update_site").order_by("id").values_list("status", flat=True)),
                         ["preview", "done"])


class SyncTests(Base):
    def popen(self):
        return mock.patch("tracker.connections.service.subprocess.Popen")

    def test_start_sync_all(self):
        with self.popen() as p:
            out = self.ok("start_sync")
        cmd = p.call_args[0][0]
        self.assertEqual(app_args(cmd), ["sync"])
        self.assertEqual((out["started"], out["sites"]), (True, [DOMAIN]))

    def test_start_sync_args(self):
        with self.popen() as p:
            self.ok("start_sync", domains=[DOMAIN], sources=["gsc", "ga4"], datasets=["core", "querypage"])
        self.assertEqual(app_args(p.call_args[0][0]), ["sync", "--site", DOMAIN, "--source", "gsc", "--source", "ga4",
                                                       "--datasets", "core,query_page"])

    def test_backfill_confirm(self):
        with self.popen() as p:
            out = self.ok("start_sync", domains=[DOMAIN], backfill=True)
            self.assertIn("Would start a full backfill for 1 site", out["would"])
            p.assert_not_called()
            self.ok("start_sync", domains=[DOMAIN], backfill=True, confirm=True)
        self.assertIn("--backfill", p.call_args[0][0])
        self.assertEqual(list(McpCall.objects.filter(tool="start_sync").order_by("id").values_list("status", flat=True)),
                         ["preview", "done"])

    def test_refuses_unfinished_run(self):
        SyncRun.objects.create(site=self.site, source="gsc")
        with self.popen() as p:
            text = self.err("start_sync", domains=[DOMAIN], sources=["gsc"])
            self.assertIn(f"{DOMAIN} (gsc)", text)
            self.assertTrue(self.err("start_sync"))
            p.assert_not_called()
            self.ok("start_sync", domains=[DOMAIN], sources=["bing"])
            self.assertEqual(p.call_count, 1)

    def test_old_or_finished_run_does_not_block(self):
        run = SyncRun.objects.create(site=self.site, source="gsc")
        SyncRun.objects.filter(pk=run.pk).update(started=timezone.now() - timezone.timedelta(hours=7))
        SyncRun.objects.create(site=self.site, source="bing", finished=timezone.now(), ok=True)
        with self.popen() as p:
            self.ok("start_sync", domains=[DOMAIN])
        self.assertEqual(p.call_count, 1)

    def test_bad_input(self):
        with self.popen() as p:
            self.assertIn("Site not found", self.err("start_sync", domains=["nope.com"]))
            self.assertIn("Unknown dataset", self.err("start_sync", datasets=["zzz"]))
            self.assertIn("must be among", self.err("start_sync", sources=["yahoo"]))
            Site.objects.update(active=False)
            self.assertIn("no active sites", self.err("start_sync").lower())
            self.assertIn("Switched off", self.err("start_sync", domains=[DOMAIN]))
            p.assert_not_called()

    def test_list_sync_runs(self):
        SyncRun.objects.create(site=self.site, source="gsc", ok=True, rows=7)
        SyncRun.objects.create(site=self.site, source="bing", finished=timezone.now())
        runs = self.ok("list_sync_runs", domain=DOMAIN)["runs"]
        self.assertEqual(len(runs), 2)
        self.assertEqual([r["running"] for r in runs], [False, True])
        self.assertEqual(len(self.ok("list_sync_runs", source="gsc")["runs"]), 1)
        self.assertIn("Site not found", self.err("list_sync_runs", domain="nope.com"))

    def test_run_job(self):
        for job in ("discover_sites", "inspect_urls", "check_alerts", "fetch_google_updates", "send_weekly_indexing",
                    "prune_live_cache"):
            with self.popen() as p:
                self.ok("run_job", job=job)
            self.assertEqual(app_args(p.call_args[0][0]), [job])
        with self.popen() as p:
            self.assertIn("takes no domain", self.err("run_job", job="check_alerts", domain=DOMAIN))
            self.assertIn("one of", self.err("run_job", job="rm_rf"))
            p.assert_not_called()


class KeyTests(Base):
    def test_list_keys(self):
        out = self.ok("list_api_keys")["keys"]
        self.assertEqual({k["name"] for k in out}, {"Reader", "Changer", "Admin"})
        text = json.dumps(out)
        for raw in (self.read, self.change, self.full):
            self.assertNotIn(raw, text)
        self.assertNotIn("key_hash", text)

    def test_create_key_once(self):
        out = self.ok("create_api_key", name="Laptop", level="change")
        raw = out["key"]
        self.assertTrue(raw.startswith("rtk_"))
        self.assertEqual(out["item"]["level"], "change")
        self.assertEqual(ApiKey.objects.get(name="Laptop").key_hash, ApiKey.hash_key(raw))
        self.assertNotIn(raw, json.dumps(self.ok("list_api_keys")))
        self.assertNotIn(raw, self.everything())
        self.assertFalse(self.rpc(raw, "get_sites", {})["isError"])

    def test_create_key_bad(self):
        self.assertIn("name", self.err("create_api_key", name=" ", level="read"))
        self.assertIn("one of", self.err("create_api_key", name="x", level="root"))

    def test_update_key(self):
        out = self.ok("update_api_key", id=self.rkey.pk, name="Renamed", level="change")
        self.assertEqual((out["item"]["name"], out["item"]["level"]), ("Renamed", "change"))
        self.assertEqual(ApiKey.objects.get(pk=self.rkey.pk).level, "change")
        self.assertIn("name or level", self.err("update_api_key", id=self.rkey.pk))
        self.assertIn("Key not found", self.err("update_api_key", id=9999, name="x"))

    def test_revoke_confirm(self):
        out = self.ok("revoke_api_key", id=self.rkey.pk)
        self.assertEqual(out["would"], f"Would revoke Reader ({self.rkey.prefix}...). Apps using it stop working right away.")
        self.assertIsNone(ApiKey.objects.get(pk=self.rkey.pk).revoked)
        self.ok("revoke_api_key", id=self.rkey.pk, confirm=True)
        self.assertIsNotNone(ApiKey.objects.get(pk=self.rkey.pk).revoked)
        self.assertIn("already revoked", self.err("revoke_api_key", id=self.rkey.pk))
        self.assertEqual(list(McpCall.objects.filter(tool="revoke_api_key").order_by("id").values_list("status", flat=True)),
                         ["preview", "done", "error"])

    def test_revoke_own_key_says_so(self):
        out = self.ok("revoke_api_key", id=self.fkey.pk)
        self.assertIn("This is the key making this call", out["would"])
        self.ok("revoke_api_key", id=self.fkey.pk, confirm=True)
        r = self.c.post("/mcp/", data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}),
                        content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {self.full}")
        self.assertEqual(r.status_code, 401)

    def test_other_users_key_not_found(self):
        key, _ = auth.new_key(self.root, "Root key")
        self.assertIn("API key not found", self.err("revoke_api_key", id=key.pk))
        self.assertNotIn("Root key", json.dumps(self.ok("list_api_keys")))


class EdgeTests(Base):
    def test_case_variants_refused(self):
        User.objects.create_user("Sam", password="pw-test-123")
        User.objects.create_user("sam", password="pw-test-123")
        self.assertEqual(self.ok("set_user_admin", username="Sam", admin=True)["user"]["username"], "Sam")
        self.assertIn("not found", self.err("set_user_admin", username="SAM", admin=True).lower())

    def test_sync_refused_while_locked(self):
        from tracker.mcp import jobs

        fd = jobs._lock("sync")
        self.addCleanup(os.close, fd)
        with mock.patch("tracker.connections.service.subprocess.Popen") as p:
            self.assertIn("still running", self.err("start_sync", domains=[DOMAIN], sources=["gsc"]))
            p.assert_not_called()

    def test_job_refused_while_running(self):
        from tracker.mcp import jobs

        fd = jobs._lock("job-check_alerts")
        self.addCleanup(os.close, fd)
        with mock.patch("tracker.connections.service.subprocess.Popen") as p:
            self.assertIn("already running", self.err("run_job", job="check_alerts"))
            p.assert_not_called()
            self.ok("run_job", job="fetch_google_updates")
        self.assertEqual(p.call_count, 1)

    def test_lock_passed_to_child(self):
        with mock.patch("tracker.connections.service.subprocess.Popen") as p:
            self.ok("run_job", job="prune_live_cache")
        self.assertEqual(len(p.call_args.kwargs["pass_fds"]), 1)

    def test_unknown_args_not_logged(self):
        self.err("add_bing_key", key="SECRET-BING-WRONG-NAME")
        row = McpCall.objects.get(tool="add_bing_key")
        self.assertEqual(row.args, {"key": "[unknown]"})
        self.assertNotIn("SECRET-BING-WRONG-NAME", self.everything())

    def test_row_written_before_action(self):
        seen = []

        def spy(*args, **kwargs):
            seen.append(list(McpCall.objects.values_list("tool", "error")))
            raise RuntimeError("boom")

        with mock.patch("tracker.connections.service.subprocess.Popen", side_effect=spy):
            r = self.c.post("/mcp/", data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                      "params": {"name": "run_job",
                                                                 "arguments": {"job": "prune_live_cache"}}}),
                            content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {self.full}")
        self.assertEqual(r.json()["error"]["code"], -32603)
        self.assertEqual(seen, [[("run_job", "Did not finish.")]])
        row = McpCall.objects.get()
        self.assertEqual((row.status, row.error), ("error", "Internal error."))


class DeleteSiteTests(Base):
    def popen(self):
        return mock.patch("tracker.connections.service.subprocess.Popen")

    def seed_site(self):
        from datetime import date

        from tracker.models import GscSiteDay, Note

        GscSiteDay.objects.create(site=self.site, date=date(2026, 11, 1), clicks=1, impressions=2, position=3)
        GscSiteDay.objects.create(site=self.site, date=date(2026, 11, 2), clicks=1, impressions=2, position=3)
        Note.objects.create(site=self.site, date=date(2026, 11, 1), title="x")
        other = Site.objects.create(name="Other", domain="other.example")
        port = Portfolio.objects.create(owner=self.user, name="P")
        port.sites.add(self.site, other)
        return other, port

    def test_change_key_refused(self):
        with self.popen() as p:
            self.assertEqual(self.err("delete_site", raw=self.change, domain=DOMAIN), tools.NOT_FULL)
            p.assert_not_called()
        self.assertTrue(Site.objects.get(domain=DOMAIN).active)

    def test_preview_changes_nothing(self):
        self.seed_site()
        with self.popen() as p:
            out = self.ok("delete_site", domain=DOMAIN)
            p.assert_not_called()
        self.assertTrue(out["needs_confirm"])
        self.assertIn(f"Would delete {DOMAIN}", out["would"])
        self.assertIn("2 days of Search Console data", out["would"])
        self.assertIn("1 note", out["would"])
        self.assertIn("taken out of 1 portfolio", out["would"])
        self.assertIn("cannot be undone", out["would"])
        self.assertTrue(Site.objects.get(domain=DOMAIN).active)
        self.assertEqual(McpCall.objects.get().status, "preview")

    def test_confirm_starts_delete(self):
        with self.popen() as p:
            out = self.ok("delete_site", domain=DOMAIN, confirm=True)
        self.assertEqual(out["deleting"], DOMAIN)
        self.assertEqual(app_args(p.call_args[0][0]), ["delete_site", "--site", DOMAIN])
        self.assertEqual(len(p.call_args.kwargs["pass_fds"]), 1)
        self.assertFalse(Site.objects.get(domain=DOMAIN).active)
        self.assertEqual(McpCall.objects.get().status, "done")

    def test_refused_while_syncing_or_deleting(self):
        from tracker.mcp import jobs

        SyncRun.objects.create(site=self.site, source="gsc")
        with self.popen() as p:
            self.assertIn("is syncing", self.err("delete_site", domain=DOMAIN, confirm=True))
            p.assert_not_called()
        SyncRun.objects.update(finished=timezone.now())
        fd = jobs._lock(f"delete-site-{self.site.pk}")
        self.addCleanup(os.close, fd)
        with self.popen() as p:
            self.assertIn("already being deleted", self.err("delete_site", domain=DOMAIN, confirm=True))
            p.assert_not_called()

    def test_unknown_site(self):
        self.assertIn("Site not found", self.err("delete_site", domain="nope.example", confirm=True))

    def test_command_deletes_everything(self):
        from django.core.management import call_command

        from tracker.models import GscSiteDay, Note

        other, port = self.seed_site()
        SiteMigration.objects.create(owner=self.user, name="M", from_site=self.site, to_site=other)
        with self.captureOnCommitCallbacks(execute=True):
            call_command("delete_site", "--site", DOMAIN, stdout=open(os.devnull, "w"))
        self.assertFalse(Site.objects.filter(domain=DOMAIN).exists())
        self.assertFalse(GscSiteDay.objects.exists() or Note.objects.exists() or SiteMigration.objects.exists())
        self.assertEqual(list(port.sites.values_list("domain", flat=True)), ["other.example"])

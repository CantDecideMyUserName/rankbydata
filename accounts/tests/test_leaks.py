import io
import json
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, override_settings

from ask import free
from competitors import triage
from competitors.models import Change, CheckRun, Competitor, MonitoredPage
from tracker.access import owned_site
from tracker.crypto import encrypt
from tracker.mcp import auth
from tracker.models import ApiKey, BingConnection, LiveCache, McpCall, Note, Portfolio, ShareLink, Site, SyncRun
from tracker.sources import creds, gsc_live

from .test_account import Base

User = get_user_model()
DAY = date.today() - timedelta(days=40)


class ServerAccessTests(Base):
    def setUp(self):
        super().setUp()
        self.mine = self.site(self.google())
        self.server = Site.objects.create(domain="server.com", gsc_property="sc-domain:server.com")

    def test_next_owner_never_gets_the_old_live_answers(self):
        rows = [{"keys": [], "clicks": 7, "impressions": 9, "position": 1}]
        with mock.patch("tracker.sources.gsc.fetch", return_value=rows) as fetch:
            gsc_live.live_query(self.mine, DAY, DAY, [])
            gsc_live.live_query(self.mine, DAY, DAY, [])
            self.assertEqual(fetch.call_count, 1)
            Site.objects.filter(pk=self.mine.pk).update(domain="old.com")
            new = self.site(self.google(User.objects.create_user("bob")), "ann.com")
            fetch.return_value = []
            self.assertEqual(gsc_live.live_query(new, DAY, DAY, []), [])
        self.mine.delete()
        self.assertEqual(list(LiveCache.objects.values_list("site", flat=True)), [new.pk])

    def test_server_keys_never_read_a_persons_site(self):
        self.assertTrue(owned_site(self.mine))
        with creds.use_site(self.mine):
            self.assertRaisesMessage(RuntimeError, "removed", creds.bing_login)
        with creds.use_site(self.server):
            self.assertEqual(creds.bing_login(), (None, None))
        Site.objects.filter(pk=self.mine.pk).update(
            google_conn=None, bing_conn=BingConnection.objects.create(owner=self.ann, secret=encrypt("k")))
        with creds.use_site(Site.objects.get(pk=self.mine.pk)):
            self.assertEqual(creds.bing_login(), (None, "k"))
            self.assertRaisesMessage(RuntimeError, "removed", creds.google_token, [])

    def test_server_scan_leaves_person_sites_alone(self):
        found = {"ann.com": "sc-domain:ann.com", "server.com": "https://server.com/"}
        with mock.patch("tracker.management.commands.discover_sites.Command.server_scan",
                        return_value=(found, {"ann.com": "https://ann.com/"}, {"ann.com": "properties/1"}, [])):
            call_command("discover_sites", stdout=io.StringIO())
        self.mine.refresh_from_db()
        self.assertEqual((self.mine.bing_site_url, self.mine.ga4_property), ("", ""))
        self.assertEqual(Site.objects.get(domain="server.com").gsc_property, "https://server.com/")

    @override_settings(DEEPSEEK_API_KEY="sk-server", AI_HOST_NAME="Host AI")
    def test_competitor_labels_wait_for_the_people_consent(self):
        used = []

        def label():
            for site in (self.mine, self.server):
                rival, _ = Competitor.objects.get_or_create(site=site, name="r", domain=f"r.{site.domain}")
                run = CheckRun.objects.create(competitor=rival, started="2026-12-01T00:00Z")
                page, _ = MonitoredPage.objects.get_or_create(
                    competitor=rival, url=f"https://r.{site.domain}/a", defaults={"first_seen": "2026-12-01T00:00Z"})
                Change.objects.create(competitor=rival, page=page, check_run=run, kind=Change.UPDATED,
                                      detected_at="2026-12-01T00:00Z", diff_hash=f"{site.domain}{len(used)}")
                with mock.patch.object(triage, "call_api", side_effect=lambda *a: used.append(site.domain) or {}):
                    triage.triage_run(run)

        label()
        self.assertEqual(used, ["server.com"])
        free.agree(self.ann)
        label()
        self.assertEqual(sorted(used), ["ann.com", "server.com", "server.com"])

    def test_a_key_we_cannot_read_is_an_answer_not_a_crash(self):
        self.mine.google_conn.secret = "broken"
        self.mine.google_conn.save()
        with mock.patch.object(creds, "oauth_client", return_value=("id", "secret")), \
                self.assertRaisesMessage(gsc_live.LiveError, "Google sign-in failed."):
            gsc_live.live_query(self.mine, DAY, DAY, [])

    def test_our_google_project_is_not_named(self):
        exc = RuntimeError('{"message": "Quota exceeded for consumer \'project_number:123456789012\'"}')
        text = gsc_live._short(exc)
        self.assertNotIn("123456789012", text)

    def test_the_server_bot_is_for_admins(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "key.json"
            path.write_text(json.dumps({"client_email": "sync-bot@server.iam.gserviceaccount.com"}))
            boss = Client()
            boss.force_login(User.objects.create_superuser("boss"))
            with override_settings(GOOGLE_KEY_FILE=path):
                for page in ("/account/connections/", "/how-it-works/", "/api/account/connections/", "/api/account/google-key/"):
                    self.assertNotIn("sync-bot", self.client.get(page).content.decode(), page)
                self.assertContains(boss.get("/api/account/google-key/"), "sync-bot@server")


class OtherPeopleTests(Base):
    def setUp(self):
        super().setUp()
        self.boss = User.objects.create_superuser("boss-name", "boss@example.org")
        self.shared = Site.objects.create(domain="shared.com", gsc_property="sc-domain:shared.com")
        self.folder = Portfolio.objects.create(owner=self.boss, name="Client")
        self.folder.sites.add(self.shared)
        self.folder.shared_with.add(self.ann)

    def test_names_of_others(self):
        day = date.today() - timedelta(days=3)
        Note.objects.create(site=self.shared, author=self.boss, date=day, title="launch")
        ShareLink.objects.create(site=self.shared, token_hash="a" * 64, prefix="p", created_by=self.boss)
        McpCall.objects.create(user=self.boss, tool="update_site", status="done")
        for path in ("/api/portfolios/", "/api/s/shared.com/notes/", "/api/s/shared.com/share/", "/api/api-keys/",
                     "/api/s/shared.com/tracking/timeline/", "/api/s/shared.com/today/", "/api/overview/meta/",
                     "/shared.com/settings/sharing/"):
            res = self.client.get(path)
            self.assertEqual(res.status_code, 200, path)
            self.assertNotIn("boss", res.content.decode(), path)
        self.assertIn("another user", self.client.get("/api/s/shared.com/notes/").content.decode())

    def test_share_link_ends_with_its_makers_access(self):
        site = self.site(self.google())
        ShareLink.objects.create(site=site, token_hash=ShareLink.hash_token("tok"), prefix="t", created_by=self.ann)
        nobody = Client()
        self.assertEqual(nobody.get("/share/tok/").status_code, 200)
        self.ann.is_active = False
        self.ann.save()
        self.assertEqual(nobody.get("/share/tok/").status_code, 404)
        self.ann.is_active = True
        self.ann.save()
        Site.objects.filter(pk=site.pk).update(google_conn=None)
        self.assertEqual(nobody.get("/share/tok/api/s/ann.com/meta/").status_code, 404)

    def test_no_names_of_settings(self):
        with override_settings(SITE_URL="", EMAIL_HOST="", DEEPSEEK_API_KEY=""):
            for path in ("/api/s/shared.com/share/", "/api/s/shared.com/ai/", "/api/email/prefs/", "/api/api-keys/",
                         "/api/s/shared.com/alerts/settings/", "/api/setup/sites/", "/shared.com/settings/sharing/",
                         "/shared.com/settings/alerts/", "/setup/", "/account/emails/"):
                text = self.client.get(path).content.decode()
                for word in ("SITE_URL", ".env", "DEEPSEEK"):
                    self.assertNotIn(word, text, path)
            for path in ("/api/email/test/", "/api/s/shared.com/share/", "/api/setup/ai/"):
                text = self.send("post", path).content.decode()
                for word in ("SITE_URL", ".env", "DEEPSEEK"):
                    self.assertNotIn(word, text, path)


class KeyTests(Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        conn = self.google()
        self.one, self.two = self.site(conn, "one.com"), self.site(conn, "two.com")

    def make(self, **data):
        r = self.send("post", "/api/api-keys/", {"name": "laptop", **data})
        self.assertEqual(r.status_code, 201, r.content)
        return r.json()

    def rpc(self, raw, tool="get_sites", **args):
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}
        return Client().post("/mcp/", json.dumps(body), content_type="application/json",
                             HTTP_AUTHORIZATION=f"Bearer {raw}")

    def sites(self, raw):
        return sorted(s["domain"] for s in self.rpc(raw).json()["result"]["structuredContent"]["sites"])

    def test_read_only_by_default(self):
        made = self.make()
        self.assertEqual((made["item"]["level"], made["item"]["sites"]), ("read", []))
        out = self.rpc(made["key"], "rename_site", domain="one.com", name="x").json()["result"]
        self.assertTrue(out["isError"])
        self.one.refresh_from_db()
        self.assertEqual(self.one.name, "one.com")

    def test_full_is_not_offered(self):
        self.assertEqual(self.send("post", "/api/api-keys/", {"name": "x", "level": "full"}).status_code, 400)
        pk = self.make()["item"]["id"]
        self.assertEqual(self.send("patch", f"/api/api-keys/{pk}/", {"level": "full"}).status_code, 400)

    def test_limited_to_chosen_sites(self):
        made = self.make(sites=["one.com"], level="change")
        self.assertEqual(made["item"]["sites"], ["one.com"])
        self.assertEqual(self.sites(made["key"]), ["one.com"])
        self.assertTrue(self.rpc(made["key"], "get_site_settings", domain="two.com").json()["result"]["isError"])
        # losing its last site opens nothing
        self.send("delete", "/api/account/sites/one.com/", {"confirm": "one.com"})
        self.assertEqual(self.sites(made["key"]), [])
        call_command("account_cleanup", stdout=io.StringIO())
        self.assertEqual(self.sites(made["key"]), [])

    def test_a_site_taken_away_is_gone_at_once(self):
        raw = self.make()["key"]
        self.assertEqual(self.sites(raw), ["one.com", "two.com"])
        Site.objects.filter(pk=self.two.pk).update(google_conn=None)
        self.assertEqual(self.sites(raw), ["one.com"])

    def test_disabled_users_key_is_refused_at_once(self):
        raw = self.make()["key"]
        self.ann.is_active = False
        self.ann.save()
        self.assertEqual(self.rpc(raw).status_code, 401)

    def test_calls_a_minute_count_for_all_keys_together(self):
        a, b = self.make()["key"], self.make()["key"]
        with override_settings(MCP_PER_MINUTE=2), \
                mock.patch("accounts.ratelimit.timezone.now", return_value=self.ann.date_joined):
            self.assertEqual([self.rpc(k).status_code for k in (a, b, a, b)], [200, 200, 429, 429])
            self.assertEqual(self.rpc(b).headers["Retry-After"], "60")
            other = auth.new_key(User.objects.create_user("bob"), "x")[1]
            self.assertEqual(self.rpc(other).status_code, 200)

    def test_calls_a_day_count_for_all_keys_together(self):
        a, b = self.make()["key"], self.make()["key"]
        with override_settings(MCP_PER_DAY=3), \
                mock.patch("accounts.ratelimit.timezone.now", return_value=self.ann.date_joined):
            self.assertEqual([self.rpc(k).status_code for k in (a, b, a, b, a)], [200, 200, 200, 429, 429])
            other = auth.new_key(User.objects.create_user("bob"), "x")[1]
            self.assertEqual(self.rpc(other).status_code, 200)

    def test_own_log_only(self):
        other = User.objects.create_user("bob")
        McpCall.objects.create(user=other, tool="bobs_tool", status="done", key=auth.new_key(other, "x")[0])
        self.sites(self.make()["key"])
        body = self.client.get("/api/api-keys/").json()
        self.assertEqual([row["tool"] for row in body["log"]], ["get_sites"])
        self.assertEqual(ApiKey.objects.count(), 2)
        self.assertEqual(len(body["items"]), 1)

    def test_settings_tool_hides_the_sync_log(self):
        SyncRun.objects.create(site=self.one, source="gsc", error="/srv/key.json is missing")
        self.assertNotIn("/srv/", self.rpc(self.make()["key"], "get_site_settings", domain="one.com").content.decode())

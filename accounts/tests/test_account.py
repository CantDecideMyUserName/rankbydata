import csv
import io
import json
import tempfile
import zipfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts import exports, removal
from accounts.models import DataExport, Removal
from tracker.connections import service
from tracker.crypto import decrypt, encrypt
from tracker.mcp import auth
from tracker.models import (
    ApiKey, BingConnection, ClarityConnection, Ga4SiteDay, GoogleConnection, GscQueryDay, GscSiteDay, LiveCache, McpCall, Note,
    OppAction, Portfolio, SavedFilter, ShareLink, Site, SyncRun,
)

from .fake import PASSWORD, LoginMixin
from tracker.tests.test_turn import app_args

User = get_user_model()
MAIL = "ann@example.com"


class Base(LoginMixin, TestCase):
    def setUp(self):
        super().setUp()
        popen = mock.patch("tracker.connections.service.subprocess.Popen")
        self.popen = popen.start()
        self.addCleanup(popen.stop)
        revoke = mock.patch("tracker.connections.oauth.requests.post")
        self.revoke = revoke.start()
        self.revoke.return_value.ok = True
        self.revoke.return_value.status_code = 200
        self.addCleanup(revoke.stop)
        self.log_in_as(MAIL)
        self.ann = User.objects.get(username=MAIL)

    def google(self, user=None, token="1//ANN", **kw):
        return GoogleConnection.objects.create(owner=user or self.ann, kind="oauth", client_email="ann@gmail.example",
                                               account_id="7", secret=encrypt(token), **kw)

    def site(self, conn, domain="ann.com", **kw):
        return Site.objects.create(domain=domain, name=domain, google_conn=conn, gsc_property=f"sc-domain:{domain}",
                                   **kw)

    def send(self, method, path, data=None, client=None):
        with self.captureOnCommitCallbacks(execute=True):
            return getattr(client or self.client, method)(path, json.dumps(data or {}), content_type="application/json")

    def spawned(self):
        return [app_args(c.args[0]) for c in self.popen.call_args_list]


class ProfileTests(Base):
    def test_shape(self):
        body = self.client.get("/api/account/").json()
        self.assertEqual((body["email"], body["is_admin"], body["confirm_text"], body["can_delete"]),
                         (MAIL, False, MAIL, True))

    def test_local_password(self):
        User.objects.create_user("local", "local@example.com", "old-Kettle-9x")
        c = Client()
        c.login(username="local", password="old-Kettle-9x")
        r = self.send("post", "/api/account/password/", {"current": "nope", "password": "new-Kettle-9x"}, c)
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (403, "wrong_password"))
        r = self.send("post", "/api/account/password/", {"current": "old-Kettle-9x", "password": "short"}, c)
        self.assertEqual(r.json()["error"]["code"], "weak_password")
        r = self.send("post", "/api/account/password/", {"current": "old-Kettle-9x", "password": "new-Kettle-9x"}, c)
        self.assertTrue(r.json()["changed"])
        self.assertEqual(c.get("/api/account/").status_code, 200)


class ConnectionTests(Base):
    def test_disconnect_google_revokes_and_keeps_the_site(self):
        conn = self.google()
        site = self.site(conn)
        path = f"/api/account/connections/google/{conn.pk}/"
        r = self.send("delete", path)
        self.assertEqual(r.json(), {"ok": True, "revoked": True})
        self.assertEqual(self.revoke.call_args.kwargs["data"], {"token": "1//ANN"})
        conn.refresh_from_db()
        self.assertEqual((conn.secret, conn.live), ("", False))
        row = self.client.get("/api/account/connections/").json()["google"][0]
        self.assertEqual((row["state"], row["sites"]), ("off", [site.domain]))

    def test_no_secret_is_shown(self):
        self.google(last_error="boom in /srv/key.json")
        text = self.client.get("/api/account/connections/").content.decode()
        self.assertNotIn("1//ANN", text)
        self.assertNotIn("/home", text)
        self.assertNotIn("secret", text)

    def test_a_refused_bing_key_leaves_the_old_one(self):
        bing = BingConnection.objects.create(owner=self.ann, secret=encrypt("good"))
        with mock.patch("tracker.sources.bing.list_sites", side_effect=RuntimeError("400 InvalidApiKey")):
            body = self.send("post", "/api/account/connections/bing/", {"key": "typo"}).json()
        self.assertEqual((body["works"], body["message"]),
                         (False, "Bing did not accept this key. Your earlier key is still in use."))
        bing.refresh_from_db()
        self.assertEqual((decrypt(bing.secret), bing.last_error), ("good", ""))
        with mock.patch("tracker.sources.bing.list_sites", return_value=[]):
            self.assertTrue(self.send("post", "/api/account/connections/bing/", {"key": "better"}).json()["works"])
        bing.refresh_from_db()
        self.assertEqual(decrypt(bing.secret), "better")

    def test_deleting_the_bing_key_keeps_the_site_theirs(self):
        bing = BingConnection.objects.create(owner=self.ann, secret=encrypt("k"))
        site = Site.objects.create(domain="b.com", bing_conn=bing, bing_site_url="https://b.com/")
        self.assertEqual(self.send("delete", f"/api/account/connections/bing/{bing.pk}/").status_code, 200)
        self.assertIsNone(self.client.get("/api/account/connections/").json()["bing"])
        self.assertEqual([s["domain"] for s in self.client.get("/api/account/sites/").json()["sites"]], ["b.com"])
        site.refresh_from_db()
        self.assertEqual(site.bing_site_url, "")
        with mock.patch("tracker.sources.bing.list_sites", return_value=["https://b.com/"]), \
                mock.patch("tracker.connections.service.spawn"):
            body = self.send("post", "/api/account/connections/bing/", {"key": "new-key"}).json()
        self.assertEqual((body["works"], body["linked"]), (True, ["b.com"]))

    def test_someone_elses(self):
        other = self.google(User.objects.create_user("bob"))
        for method in ("post", "delete"):
            r = self.send(method, f"/api/account/connections/google/{other.pk}/")
            self.assertEqual(r.status_code, 404)
        self.assertEqual(self.client.get(f"/api/account/connections/google/{other.pk}/sites/").status_code, 404)
        self.revoke.assert_not_called()


class PropertyTests(Base):
    def setUp(self):
        super().setUp()
        self.conn = self.google(scopes="https://www.googleapis.com/auth/analytics.readonly")
        self.mine = self.site(self.conn, ga4_property="properties/1")
        for name, value in (
                ("gsc.list_properties", ["https://www.ann.com/", "sc-domain:ann.com", "sc-domain:zed.com"]),
                ("ga4.named_properties", [{"id": "properties/2", "name": "Ann shop", "account": "Ann Ltd"},
                                          {"id": "properties/1", "name": "Ann blog", "account": "Ann Ltd"}])):
            patch = mock.patch(f"tracker.connections.service.{name}", return_value=value)
            patch.start()
            self.addCleanup(patch.stop)
        GscSiteDay.objects.create(site=self.mine, date=date(2026, 12, 1), clicks=1, impressions=2, position=3)
        Ga4SiteDay.objects.create(site=self.mine, date=date(2026, 12, 1), sessions=5, engaged=1, key_events=0,
                                  revenue=0, users=4, views=6)

    def change(self, domain="ann.com", **data):
        return self.send("patch", f"/api/account/sites/{domain}/", data)

    def test_listed_by_name(self):
        body = self.client.get(f"/api/account/connections/google/{self.conn.pk}/properties/").json()
        self.assertEqual(body["search_console"][0],
                         {"id": "sc-domain:ann.com", "name": "ann.com", "domain": "ann.com", "type": "domain"})
        self.assertEqual(body["search_console"][1]["name"], "https://www.ann.com/")
        self.assertEqual([p["name"] for p in body["analytics"]], ["Ann blog", "Ann shop"])
        self.assertEqual(body["errors"], [])

    def test_change_analytics(self):
        r = self.change(analytics_property="properties/2")
        self.assertEqual((r.status_code, r.json()["changed"]), (200, True))
        self.mine.refresh_from_db()
        self.assertEqual((self.mine.ga4_property, self.mine.backfill_pending), ("properties/2", True))
        self.assertEqual((Ga4SiteDay.objects.count(), GscSiteDay.objects.count()), (0, 1))
        self.assertEqual(self.spawned(), [["sync", "--pending", "--site", "ann.com"]])

    def test_turn_analytics_off(self):
        self.change(analytics_property="")
        self.mine.refresh_from_db()
        self.assertEqual((self.mine.ga4_property, self.mine.backfill_pending), ("", False))
        self.assertEqual(self.spawned(), [])

    def test_change_search_console(self):
        self.assertTrue(self.change(search_console="https://www.ann.com/").json()["changed"])
        self.assertEqual((Ga4SiteDay.objects.count(), GscSiteDay.objects.count()), (1, 0))
        self.assertFalse(self.change(search_console="https://www.ann.com/").json()["changed"])

    def test_only_what_their_google_account_sees(self):
        for data, text in (({"search_console": "sc-domain:bob.com"}, "from the list"),
                           ({"search_console": "sc-domain:zed.com"}, "not for ann.com"),
                           ({"analytics_property": "properties/9"}, "from the list"), ({}, "Pick a property")):
            r = self.change(**data)
            self.assertEqual(r.status_code, 400, data)
            self.assertIn(text, r.json()["error"]["message"])
        other = self.google(User.objects.create_user("bob"))
        self.assertEqual(self.change(google_account=other.pk, analytics_property="properties/2").status_code, 404)
        self.mine.refresh_from_db()
        self.assertEqual((self.mine.gsc_property, self.mine.ga4_property), ("sc-domain:ann.com", "properties/1"))

    def test_ended_account(self):
        GoogleConnection.objects.update(needs_reconnect=True)
        r = self.client.get(f"/api/account/connections/google/{self.conn.pk}/properties/")
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (409, "reconnect"))


class RemoveSiteTests(Base):
    def setUp(self):
        super().setUp()
        self.conn = self.google()
        self.gone = self.site(self.conn)
        GscSiteDay.objects.create(site=self.gone, date=date(2026, 12, 1), clicks=1, impressions=2, position=3)
        LiveCache.objects.create(key="a" * 64, site=self.gone, payload=[])
        ShareLink.objects.create(site=self.gone, token_hash=ShareLink.hash_token("t"), prefix="t", created_by=self.ann)

    def remove(self, domain="ann.com", confirm="ann.com"):
        return self.send("delete", f"/api/account/sites/{domain}/", {"confirm": confirm})

    def test_removed_with_its_data(self):
        self.assertEqual(self.remove(confirm="x").json()["error"]["code"], "confirm_mismatch")
        r = self.remove()
        self.assertEqual((r.status_code, r.json()["removed"]), (202, "ann.com"))
        self.assertEqual(self.client.get("/api/account/sites/").json()["sites"], [])
        self.assertEqual(self.client.get("/s/ann.com/").status_code, 404)
        self.assertEqual(Client().get("/share/t/").status_code, 404)
        self.assertEqual(self.spawned(), [["account_cleanup"]])
        with self.captureOnCommitCallbacks(execute=True):
            call_command("account_cleanup", stdout=io.StringIO())
        self.assertFalse(Site.all_objects.exists())
        self.assertFalse(GscSiteDay.objects.exists())
        self.assertFalse(LiveCache.objects.exists())
        self.conn.refresh_from_db()
        self.assertTrue(self.conn.live)

    def test_domain_is_free_at_once(self):
        self.remove()
        bob = User.objects.create_user("bob")
        conn = self.google(bob)
        out = service.add_picked(bob, conn, ["ann.com"], {"ann.com": "sc-domain:ann.com"}, {})
        self.assertEqual(out["added"], ["ann.com"])
        call_command("account_cleanup", stdout=io.StringIO())
        self.assertEqual(Site.all_objects.get().google_conn, conn)

    def test_not_a_site_that_was_shared(self):
        boss = User.objects.create_user("boss", is_staff=True)
        site = Site.objects.create(domain="boss.com")
        folder = Portfolio.objects.create(owner=boss, name="Shared")
        folder.sites.add(site)
        folder.shared_with.add(self.ann)
        rows = {s["domain"]: s["can_remove"] for s in self.client.get("/api/account/sites/").json()["sites"]}
        self.assertEqual(rows, {"ann.com": True, "boss.com": False})
        self.assertEqual(self.remove("boss.com", "boss.com").status_code, 403)
        self.assertTrue(Site.objects.filter(domain="boss.com").exists())

    def test_trash_does_not_list_it(self):
        self.remove()
        boss = User.objects.create_superuser("boss")
        c = Client()
        c.force_login(boss)
        self.assertEqual(c.get("/api/account/trash/").json()["sites"], [])

    def test_a_running_sync_goes_on_with_the_next_site(self):
        self.site(self.conn, "zed.com")
        seen = []

        def core(site, **kw):
            seen.append(site.domain)
            if site.domain == "ann.com":
                Site.all_objects.filter(pk=site.pk).delete()
                from django.db import IntegrityError
                raise IntegrityError("gone")

        with mock.patch("tracker.sync.sync_gsc", side_effect=core), mock.patch("tracker.sync.sync_gsc_extra",
                                                                               return_value=[]):
            with self.assertRaises(SystemExit):
                call_command("sync", site=["ann.com", "zed.com"], source=["gsc"], stdout=io.StringIO())
        self.assertEqual(seen, ["ann.com", "zed.com"])


class DeleteTests(Base):
    def setUp(self):
        super().setUp()
        self.conn = self.google()
        self.mine = self.site(self.conn)
        bing = BingConnection.objects.create(owner=self.ann, secret=encrypt("k"))
        Site.objects.filter(pk=self.mine.pk).update(bing_conn=bing)
        ClarityConnection.objects.create(site=self.mine, owner=self.ann, project_id="abcd", secret=encrypt("c"))
        Note.objects.create(site=self.mine, author=self.ann, date=date(2026, 12, 1), title="n")
        OppAction.objects.create(site=self.mine, user=self.ann, kind="striking", key="k", status="todo")
        SavedFilter.objects.create(user=self.ann, name="f", params="f=query:contains:a")
        Portfolio.objects.create(owner=self.ann, name="p").sites.add(self.mine)
        self.key, self.raw = auth.new_key(self.ann, "k")
        McpCall.objects.create(user=self.ann, key=self.key, tool="get_sites", status="done", level="read")
        self.bob = User.objects.create_user("bob")
        self.theirs = self.site(self.google(self.bob, token="1//BOB"), "bob.com")
        self.uid = self.ann.pk

    def ask(self, password=PASSWORD, confirm=MAIL):
        return self.send("post", "/api/account/delete/", {"password": password, "confirm": confirm})

    def refs(self):
        # every table that names them
        found = {}
        for model in apps.get_models():
            for f in model._meta.concrete_fields:
                if f.is_relation and f.related_model is User:
                    n = model._base_manager.filter(**{f.name: self.uid}).count()
                    if n:
                        found[f"{model._meta.label}.{f.name}"] = n
        return found

    def test_needs_password_and_email(self):
        self.assertEqual(self.ask(confirm="yes").json()["error"]["code"], "confirm_mismatch")
        r = self.ask(password="wrong")
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (403, "wrong_password"))
        self.assertEqual(self.client.get("/api/account/").status_code, 200)
        self.assertFalse(Removal.objects.exists())

    def test_all_of_it_goes(self):
        other = Client()
        self.log_in(MAIL, client=other)
        r = self.ask()
        self.assertEqual((r.status_code, r.json()["deleting"]), (202, True))
        for c in (self.client, other):
            self.assertEqual(c.get("/api/account/").status_code, 401)
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        r = Client().post("/mcp/", json.dumps(ping), content_type="application/json",
                          HTTP_AUTHORIZATION=f"Bearer {self.raw}")
        self.assertEqual(r.status_code, 401)
        self.assertFalse(Site.objects.filter(domain="ann.com").exists())
        self.assertEqual(self.spawned(), [["account_cleanup"]])
        with self.captureOnCommitCallbacks(execute=True):
            call_command("account_cleanup", stdout=io.StringIO())
        self.assertEqual(self.refs(), {})
        self.assertFalse(User.objects.filter(pk=self.uid).exists())
        self.assertEqual([c.kwargs["data"] for c in self.revoke.call_args_list], [{"token": "1//ANN"}])
        self.assertEqual(list(Site.all_objects.values_list("domain", flat=True)), ["bob.com"])
        for model in (Note, OppAction, SavedFilter, Portfolio, ApiKey, McpCall, ClarityConnection, BingConnection):
            self.assertFalse(model.objects.exists(), model.__name__)

    def test_same_email_can_come_back(self):
        self.ask()
        self.log_in_as(MAIL, client=Client())
        again = User.objects.get(username=MAIL)
        self.assertNotEqual(again.pk, self.uid)
        call_command("account_cleanup", stdout=io.StringIO())
        self.assertTrue(User.objects.filter(pk=again.pk).exists())

    def test_not_for_admins(self):
        boss = User.objects.create_superuser("boss", "boss@example.com", "x-Kettle-9x")
        c = Client()
        c.force_login(boss)
        r = self.send("post", "/api/account/delete/", {"password": "x-Kettle-9x", "confirm": "boss@example.com"}, c)
        self.assertEqual(r.status_code, 403)

    def test_a_failed_start_is_finished_by_the_hourly_run(self):
        self.popen.side_effect = OSError("no")
        self.assertEqual(self.ask().status_code, 202)
        self.popen.side_effect = None
        call_command("account_cleanup", "--hourly", stdout=io.StringIO())
        self.assertFalse(User.objects.filter(pk=self.uid).exists())


class ExportTests(Base):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "exports"
        setting = override_settings(EXPORT_DIR=self.folder)
        setting.enable()
        self.addCleanup(setting.disable)
        self.mine = self.site(self.google())
        GscQueryDay.objects.create(site=self.mine, date=date(2026, 12, 1), query="=cmd()", clicks=1, impressions=2,
                                   position=3)
        Note.objects.create(site=self.mine, author=self.ann, date=date(2026, 12, 1), title="my note")
        SyncRun.objects.create(site=self.mine, source="gsc", error="/srv/key.json")
        ShareLink.objects.create(site=self.mine, token_hash="f" * 64, prefix="abc", created_by=self.ann)
        auth.new_key(self.ann, "laptop")
        bob = User.objects.create_user("bob")
        self.site(GoogleConnection.objects.create(owner=bob, client_email="bob@gmail.example", secret="x"), "bob.com")

    def make(self):
        r = self.send("post", "/api/account/export/")
        self.assertEqual((r.status_code, r.json()["export"]["state"]), (202, "working"))
        self.assertEqual(self.spawned(), [["account_export", "--user", str(self.ann.pk)]])
        call_command(*self.spawned()[0])
        return self.client.get("/api/account/export/").json()["export"]

    def test_download(self):
        self.assertEqual(self.client.get("/api/account/export/").json()["export"], {"state": "none"})
        read = {"ann.com/a": {"at": "2026-12-03T02:00:00+00:00", "not_by": None}}
        Note.objects.update(read=read)
        info = self.make()
        self.assertEqual((info["state"], info["url"]), ("ready", "/api/account/export/file/"))
        r = self.client.get(info["url"])
        self.assertIn("no-store", r["Cache-Control"])
        zf = zipfile.ZipFile(io.BytesIO(b"".join(r.streaming_content)))
        names = set(zf.namelist())
        self.assertTrue({"account.json", "sites/ann.com/site.json", "sites/ann.com/gsc_query_day.csv",
                         "sites/ann.com/note.csv"} <= names, names)
        rows = list(csv.reader(io.StringIO(zf.read("sites/ann.com/gsc_query_day.csv").decode())))
        self.assertEqual(rows[1][rows[0].index("query")], "'=cmd()")
        rows = list(csv.reader(io.StringIO(zf.read("sites/ann.com/note.csv").decode())))
        self.assertEqual(json.loads(rows[1][rows[0].index("read")]), read)
        everything = b"".join(zf.read(n) for n in names).decode()
        for secret in ("bob", "/home", "1//ANN", "f" * 64, ApiKey.objects.get().key_hash,
                       GoogleConnection.objects.get(owner=self.ann).secret):
            self.assertNotIn(secret, everything)
        self.assertEqual((self.folder.stat().st_mode & 0o777), 0o700)

    def test_only_mine(self):
        self.make()
        c = Client()
        self.log_in_as("cat@example.com", client=c)
        self.assertEqual(c.get("/api/account/export/file/").status_code, 404)
        self.assertEqual(Client().get("/api/account/export/file/").status_code, 401)

    def test_old_ones_go(self):
        self.make()
        DataExport.objects.update(finished=timezone.now() - timedelta(days=8))
        call_command("account_cleanup", "--hourly", stdout=io.StringIO())
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertEqual(self.client.get("/api/account/export/").json()["export"], {"state": "none"})

    def test_deleting_the_account_deletes_the_file(self):
        self.make()
        self.send("post", "/api/account/delete/", {"password": PASSWORD, "confirm": MAIL})
        call_command("account_cleanup", stdout=io.StringIO())
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_no_secret_column_in_any_table(self):
        for model, _ in exports.tables():
            for f in exports.columns(model):
                self.assertNotRegex(f.name, r"secret|token(?!s)|(token|key)_hash|password", model.__name__)

    def test_a_failure_is_told(self):
        self.send("post", "/api/account/export/")
        with mock.patch("accounts.exports.account_json", side_effect=ValueError("x")), self.assertLogs("accounts.exports"):
            exports.run(self.ann)
        self.assertEqual(self.client.get("/api/account/export/").json()["export"]["state"], "failed")
        self.assertEqual(list(self.folder.iterdir()), [])


class OwnSitesTests(Base):
    def test_mixed_owners_stay(self):
        bing = BingConnection.objects.create(owner=User.objects.create_user("bob"), secret="x")
        self.site(self.google(), bing_conn=bing)
        self.assertEqual(removal.own_sites(self.ann), [])

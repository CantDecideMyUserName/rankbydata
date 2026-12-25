import io
import json
import tempfile
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from tracker import access, crypto
from tracker.connections import actions, service
from tracker.models import BingConnection, GoogleConnection, Site
from tracker.sources import bing, creds, google

User = get_user_model()
BING_KEY = "bingsecret0123456789abcdef"


def make_pem():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


PEM = make_pem()
PEM_BODY = "".join(PEM.splitlines()[1:-1])[:60]


def key_json(email="bot@proj.iam.gserviceaccount.com"):
    return json.dumps({"type": "service_account", "client_email": email, "private_key": PEM,
                       "project_id": "proj", "token_uri": "https://oauth2.googleapis.com/token", "private_key_id": "abc123keyid"}, indent=2)


class FakeCreds:
    valid = True

    def __init__(self, token):
        self.token = token


class CryptoTests(TestCase):
    def test_round_trip(self):
        token = crypto.encrypt("hello secret")
        self.assertNotIn("hello", token)
        self.assertEqual(crypto.decrypt(token), "hello secret")

    def test_explicit_key_and_wrong_key(self):
        from cryptography.fernet import Fernet
        with override_settings(CREDENTIALS_KEY=Fernet.generate_key().decode()):
            token = crypto.encrypt("topsecret")
            self.assertEqual(crypto.decrypt(token), "topsecret")
        with override_settings(CREDENTIALS_KEY=Fernet.generate_key().decode()):
            with self.assertRaises(crypto.CryptoError) as ctx:
                crypto.decrypt(token)
        self.assertNotIn("topsecret", str(ctx.exception))

    def test_bad_key_setting(self):
        with override_settings(CREDENTIALS_KEY="not-a-key"):
            with self.assertRaises(crypto.CryptoError):
                crypto.encrypt("x")


class CredsTests(TestCase):
    def setUp(self):
        self.u1 = User.objects.create_user("one", password="pw-one-12345")
        self.u2 = User.objects.create_user("two", password="pw-two-12345")
        self.g1 = GoogleConnection.objects.create(owner=self.u1, client_email="a@x", secret=crypto.encrypt(key_json("a@x")))
        self.g2 = GoogleConnection.objects.create(owner=self.u2, client_email="b@x", secret=crypto.encrypt(key_json("b@x")))
        self.b1 = BingConnection.objects.create(owner=self.u1, secret=crypto.encrypt("KEY-ONE"))
        self.b2 = BingConnection.objects.create(owner=self.u2, secret=crypto.encrypt("KEY-TWO"))
        self.s1 = Site.objects.create(domain="one.com", google_conn=self.g1, bing_conn=self.b1)
        self.s2 = Site.objects.create(domain="two.com", google_conn=self.g2, bing_conn=self.b2)
        self.s0 = Site.objects.create(domain="zero.com")
        creds.forget(None)
        creds.forget(self.g1.pk)
        creds.forget(self.g2.pk)
        self.addCleanup(creds.forget, None)

    def fake_info(self, info, scopes):
        return FakeCreds("tok-" + info["client_email"])

    def bing_key(self):
        got = mock.Mock(status_code=200, json=lambda: {"d": []})
        with mock.patch("requests.get", return_value=got) as get:
            bing.list_sites()
        return get.call_args.kwargs["params"]["apikey"]

    def test_google_token_follows_site(self):
        with mock.patch("google.oauth2.service_account.Credentials.from_service_account_info", side_effect=self.fake_info), \
                mock.patch("google.oauth2.service_account.Credentials.from_service_account_file",
                           return_value=FakeCreds("tok-server")):
            with creds.use_site(self.s1):
                self.assertEqual(google.session().headers["Authorization"], "Bearer tok-a@x")
            with creds.use_site(self.s2):
                self.assertEqual(google.session().headers["Authorization"], "Bearer tok-b@x")
            with creds.use_site(self.s0):
                self.assertEqual(google.session().headers["Authorization"], "Bearer tok-server")
            self.assertEqual(google.session().headers["Authorization"], "Bearer tok-server")

    def test_credentials_cached_and_invalidated_on_update(self):
        with mock.patch("google.oauth2.service_account.Credentials.from_service_account_info",
                        side_effect=self.fake_info) as made:
            with creds.use_site(self.s1):
                google.session()
                google.session()
                self.assertEqual(made.call_count, 1)
                self.g1.secret = crypto.encrypt(key_json("new@x"))
                self.g1.save()
                self.assertEqual(google.session().headers["Authorization"], "Bearer tok-new@x")
                self.assertEqual(made.call_count, 2)

    def test_bing_key_follows_site_and_falls_back_to_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "key"
            path.write_text("FILE-KEY\n")
            with override_settings(BING_KEY_FILE=str(path)):
                with creds.use_site(self.s1):
                    self.assertEqual(self.bing_key(), "KEY-ONE")
                with creds.use_site(self.s2):
                    self.assertEqual(self.bing_key(), "KEY-TWO")
                with creds.use_site(self.s0):
                    self.assertEqual(self.bing_key(), "FILE-KEY")
                self.assertEqual(self.bing_key(), "FILE-KEY")

    def test_threads_keep_their_own_site(self):
        from concurrent.futures import ThreadPoolExecutor

        def conn_for(conn_id):
            with creds.use_connections(bing=conn_id):
                return creds._current("bing")

        with ThreadPoolExecutor(4) as pool:
            got = list(pool.map(conn_for, [1, 2] * 20))
        self.assertEqual(got, [1, 2] * 20)
        self.assertIsNone(creds._current("bing"))

    def test_removed_connection_does_not_fall_back(self):
        with creds.use_connections(bing=99999):
            with self.assertRaises(RuntimeError):
                self.bing_key()

    def test_network_error_text_has_no_key(self):
        import requests
        with creds.use_site(self.s1), mock.patch("requests.get",
                                                 side_effect=requests.ConnectionError("https://x?apikey=KEY-ONE")):
            with self.assertRaises(RuntimeError) as ctx:
                bing.call("GetUserSites")
        self.assertNotIn("KEY-ONE", str(ctx.exception))


class PageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("member", password="pw-member-1")
        self.other = User.objects.create_user("other", password="pw-other-12")
        self.admin = User.objects.create_user("boss", password="pw-boss-123", is_staff=True)
        self.client.force_login(self.user)

    # key files are admin only
    def make_admin(self):
        User.objects.filter(pk=self.user.pk).update(is_staff=True)

    def upload(self, client=None, email="bot@proj.iam.gserviceaccount.com"):
        self.make_admin()
        return (client or self.client).post("/api/account/google-key/", {"key": key_json(email)}, content_type="application/json")

    def save_bing(self, client=None):
        with mock.patch("tracker.sources.bing.list_sites", return_value=[]):
            return (client or self.client).post("/api/account/connections/bing/", {"key": BING_KEY}, content_type="application/json")

    def assert_no_secret(self, response):
        body = response.content.decode()
        for needle in (PEM_BODY, "BEGIN PRIVATE KEY", "abc123keyid", BING_KEY, "private_key"):
            self.assertNotIn(needle, body)

    def test_login_required(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("rt:connections")).status_code, 302)
        self.assertEqual(self.client.post("/api/account/find-sites/").status_code, 401)

    def test_delete_removes_connection(self):
        self.upload()
        pk = GoogleConnection.objects.get().pk
        self.client.delete(f"/api/account/connections/google/{pk}/")
        self.assertFalse(GoogleConnection.objects.exists())

    def test_test_buttons_report_counts_without_secrets(self):
        self.upload()
        self.save_bing()
        g, b = GoogleConnection.objects.get(), BingConnection.objects.get()
        with mock.patch("tracker.sources.gsc.list_properties", return_value=["sc-domain:a.com", "https://b.com/"]), \
                mock.patch("tracker.sources.ga4.list_properties", return_value=[("properties/1", "A")]):
            r = self.client.post(f"/api/account/connections/google/{g.pk}/")
        self.assertContains(r, "2 Search Console properties")
        self.assertContains(r, "1 Analytics property")
        self.assert_no_secret(r)
        with mock.patch("tracker.sources.bing.list_sites", return_value=["https://a.com/"]):
            r = self.client.post(f"/api/account/connections/bing/{b.pk}/")
        self.assertContains(r, "1 Bing site")
        g.refresh_from_db()
        self.assertIsNotNone(g.last_ok)

    def test_attach_admin_only(self):
        self.assertEqual(self.client.post("/api/account/use-my-access/").status_code, 404)


class FindSitesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("finder", password="pw-find-1234")
        self.rival = User.objects.create_user("rival", password="pw-rival-123")
        self.g = GoogleConnection.objects.create(owner=self.user, client_email="a@x", secret=crypto.encrypt(key_json()))
        self.b = BingConnection.objects.create(owner=self.user, secret=crypto.encrypt(BING_KEY))
        self.rg = GoogleConnection.objects.create(owner=self.rival, client_email="r@x", secret=crypto.encrypt(key_json()))

    def patches(self):
        return (
            mock.patch("tracker.sources.gsc.list_properties",
                       return_value=["sc-domain:new.com", "https://www.old.com/", "sc-domain:mine.com"]),
            mock.patch("tracker.sources.bing.list_sites", return_value=["https://new.com/", "https://bingonly.com/"]),
            mock.patch("tracker.sources.ga4.list_properties", return_value=[("properties/9", "N")]),
            mock.patch("tracker.sources.ga4.default_stream_hosts", return_value=["https://new.com"]),
        )

    def test_creates_only_new_domains(self):
        server = Site.objects.create(domain="old.com", gsc_property="sc-domain:old.com")
        theirs = Site.objects.create(domain="mine.com", gsc_property="sc-domain:mine.com", google_conn=self.rg)
        p = self.patches()
        with p[0], p[1], p[2], p[3]:
            out = service.find_sites(self.user)
        self.assertEqual(sorted(out["created"]), ["bingonly.com", "new.com"])
        self.assertEqual(sorted(out["tracked"]), ["mine.com", "old.com"])
        new = Site.objects.get(domain="new.com")
        self.assertEqual((new.google_conn, new.bing_conn, new.backfill_pending), (self.g, self.b, True))
        self.assertEqual(new.gsc_property, "sc-domain:new.com")
        self.assertEqual(new.ga4_property, "properties/9")
        only = Site.objects.get(domain="bingonly.com")
        self.assertEqual((only.google_conn, only.bing_conn), (None, self.b))
        for s, conn in ((server, None), (theirs, self.rg)):
            s.refresh_from_db()
            self.assertEqual(s.google_conn, conn)
            self.assertIsNone(s.bing_conn)
            self.assertFalse(s.backfill_pending)

    def test_links_bing_on_own_sites_without_bing(self):
        bare = Site.objects.create(domain="new.com", gsc_property="sc-domain:new.com", google_conn=self.g)
        has_url = Site.objects.create(domain="bingonly.com", bing_site_url="https://bingonly.com/")
        p = self.patches()
        with p[0], p[1], p[2], p[3]:
            out = service.find_sites(self.user)
        self.assertEqual(out["linked"], ["new.com"])
        self.assertIn("bingonly.com", out["tracked"])
        bare.refresh_from_db()
        has_url.refresh_from_db()
        self.assertEqual((bare.bing_conn, bare.bing_site_url, bare.google_conn), (self.b, "https://new.com/", self.g))
        self.assertIsNone(has_url.bing_conn)

    def test_bing_key_never_opens_another_persons_site(self):
        theirs = Site.objects.create(domain="new.com", gsc_property="sc-domain:new.com", google_conn=self.rg)
        server = Site.objects.create(domain="bingonly.com", gsc_property="sc-domain:bingonly.com")
        p = self.patches()
        with p[0], p[1], p[2], p[3]:
            out = service.find_sites(self.user)
        self.assertEqual(out["linked"], [])
        self.assertIn("new.com", out["tracked"])
        for site in (theirs, server):
            site.refresh_from_db()
            self.assertEqual((site.bing_conn, site.bing_site_url), (None, ""))
            self.assertFalse(access.can_access(self.user, site))

    def test_trashed_sites_are_not_recreated(self):
        gone = Site.objects.create(domain="new.com", trashed_at=timezone.now(), active=False)
        p = self.patches()
        with p[0], p[1], p[2], p[3]:
            out = service.find_sites(self.user)
        self.assertEqual(out["trashed"], ["new.com"])
        self.assertNotIn("new.com", out["created"])
        self.assertEqual(Site.all_objects.filter(domain="new.com").count(), 1)
        gone.refresh_from_db()
        self.assertIsNone(gone.bing_conn)
        with p[0], p[1], p[2], p[3]:
            self.assertNotIn("trashed", actions.find(self.user))

    def test_no_backfill_when_nothing_new(self):
        self.client.force_login(self.user)
        Site.objects.create(domain="new.com")
        Site.objects.create(domain="bingonly.com")
        Site.objects.create(domain="old.com")
        Site.objects.create(domain="mine.com")
        p = self.patches()
        with p[0], p[1], p[2], p[3], mock.patch("tracker.connections.service.subprocess.Popen") as popen:
            self.client.post("/api/account/find-sites/")
        popen.assert_not_called()

    def test_error_from_google_is_short(self):
        with mock.patch("tracker.sources.gsc.list_properties", side_effect=RuntimeError("403 " + PEM_BODY)), \
                mock.patch("tracker.sources.ga4.list_properties", return_value=[]), \
                mock.patch("tracker.sources.bing.list_sites", return_value=[]):
            out = service.find_sites(self.user)
        self.assertNotIn(PEM_BODY, " ".join(out["errors"]))
        self.assertTrue(out["errors"])

    def test_discover_command_with_user(self):
        Site.objects.create(domain="old.com")
        p = self.patches()
        out = io.StringIO()
        with p[0], p[1], p[2], p[3]:
            call_command("discover_sites", "--user", "finder", stdout=out)
        self.assertIn("new new.com", out.getvalue())
        self.assertIn("already tracked; ask an admin to share it: old.com", out.getvalue())
        self.assertTrue(Site.objects.get(domain="new.com").backfill_pending)

    def test_admin_attach_only_matching_sites_without_connection(self):
        admin = User.objects.create_user("root", password="pw-root-1234", is_superuser=True)
        g = GoogleConnection.objects.create(owner=admin, client_email="adm@x", secret=crypto.encrypt(key_json()))
        a = Site.objects.create(domain="old.com")
        b = Site.objects.create(domain="unseen.com")
        c = Site.objects.create(domain="mine.com", google_conn=self.rg)
        p = self.patches()
        with p[0], p[1], p[2], p[3]:
            out = service.attach_server_sites(admin)
        self.assertEqual(out["attached"], ["old.com"])
        for s in (a, b, c):
            s.refresh_from_db()
        self.assertEqual((a.google_conn, b.google_conn, c.google_conn), (g, None, self.rg))

    def test_admin_attach_skips_persons_sites(self):
        admin = User.objects.create_user("root", password="pw-root-1234", is_superuser=True)
        GoogleConnection.objects.create(owner=admin, client_email="adm@x", secret=crypto.encrypt(key_json()))
        rb = BingConnection.objects.create(owner=self.rival, secret=crypto.encrypt(BING_KEY))
        theirs = Site.objects.create(domain="new.com", bing_site_url="https://new.com/", bing_conn=rb)
        p = self.patches()
        with p[0], p[1], p[2], p[3]:
            self.assertEqual(service.attach_server_sites(admin)["attached"], [])
        theirs.refresh_from_db()
        self.assertIsNone(theirs.google_conn)

    def test_admin_attach_fills_bing_url(self):
        admin = User.objects.create_user("root", password="pw-root-1234", is_superuser=True)
        b = BingConnection.objects.create(owner=admin, secret=crypto.encrypt(BING_KEY))
        site = Site.objects.create(domain="new.com")
        p = self.patches()
        with p[0], p[1], p[2], p[3]:
            self.assertEqual(service.attach_server_sites(admin)["attached"], ["new.com"])
        site.refresh_from_db()
        self.assertEqual((site.bing_conn, site.bing_site_url), (b, "https://new.com/"))


class SyncCommandTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("syncer", password="pw-sync-1234")
        self.g = GoogleConnection.objects.create(owner=self.user, client_email="a@x", secret=crypto.encrypt(key_json()))
        self.pending = Site.objects.create(domain="p.com", gsc_property="sc-domain:p.com", google_conn=self.g,
                                           backfill_pending=True)
        self.other = Site.objects.create(domain="o.com", gsc_property="sc-domain:o.com")

    def fake_runs(self, ok=True, error=""):
        from tracker.models import SyncRun
        seen = []

        def fake(site, backfill=False, log=print, **kw):
            seen.append((site.domain, backfill, creds._current("google")))
            return SyncRun.objects.create(site=site, source="gsc", ok=ok, error=error)

        return seen, fake

    def run_cmd(self, *args, ok=True, error=""):
        seen, fake = self.fake_runs(ok, error)
        with mock.patch("tracker.sync.sync_gsc", fake), mock.patch("tracker.sync.sync_gsc_extra", return_value=[]), \
                mock.patch("tracker.management.commands.sync.fetch_google_updates.fetch_safely"):
            try:
                call_command("sync", "--source", "gsc", *args, stdout=io.StringIO())
            except SystemExit:
                pass
        return seen

    def test_pending_runs_backfill_only_for_pending_and_clears_flag(self):
        seen = self.run_cmd("--pending")
        self.assertEqual(seen, [("p.com", True, self.g.pk)])
        self.pending.refresh_from_db()
        self.assertFalse(self.pending.backfill_pending)
        self.g.refresh_from_db()
        self.assertIsNotNone(self.g.last_ok)

    def test_each_site_uses_its_own_connection(self):
        seen = self.run_cmd()
        self.assertEqual(sorted(seen), [("o.com", False, None), ("p.com", False, self.g.pk)])

    def test_failure_records_short_error_and_keeps_pending(self):
        self.run_cmd("--pending", ok=False, error="403 forbidden for this property")
        self.pending.refresh_from_db()
        self.assertTrue(self.pending.backfill_pending)
        self.g.refresh_from_db()
        self.assertEqual(self.g.last_error, "403 forbidden for this property")

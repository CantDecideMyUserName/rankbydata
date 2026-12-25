import logging
import os
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import requests
from django.contrib.messages import get_messages
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import override_script_prefix
from django.urls import reverse
from django.utils import timezone

from tracker import crypto
from tracker import sync_bing
from tracker.connections import actions, bing_oauth, service
from tracker.models import BingConnection, GoogleConnection, Site
from tracker.sources import bing, creds

from .test_google_oauth import PW, SITE_URL, Keep, U, answer

ENV = {"BING_OAUTH_CLIENT_ID": "bing-client", "BING_OAUTH_CLIENT_SECRET": "BING-CLIENT-SECRET"}
CONNECTIONS = "/api/account/connections/"


class FakeBing:
    def __init__(self):
        self.calls, self.made = [], 0
        self.refresh, self.rotate = "REFRESH-SECRET-1", None
        self.exchange_error = self.refresh_error = None
        self.sites, self.dead, self.down = ["https://ann.com/"], set(), False

    def post(self, url, data=None, **kwargs):
        self.calls.append((data["grant_type"], data))
        if self.down:
            raise requests.ConnectionError(f"boom {data}")
        if data["grant_type"] == "authorization_code":
            if self.exchange_error is not None:
                return self.exchange_error
            out = {"access_token": "FIRST-ACCESS", "expires_in": 3599, "token_type": "bearer"}
            return answer(200, {**out, **({"refresh_token": self.refresh} if self.refresh else {})})
        if self.refresh_error is not None:
            return self.refresh_error
        self.made += 1
        out = {"access_token": f"ACCESS-{self.made}", "expires_in": 3599}
        return answer(200, {**out, **({"refresh_token": self.rotate} if self.rotate else {})})

    def get(self, url, params=None, headers=None, **kwargs):
        self.calls.append(("get", {"url": url, "params": params, "headers": headers or {}}))
        token = (headers or {}).get("Authorization", "").removeprefix("Bearer ")
        if token in self.dead:
            return answer(400, {"ErrorCode": 18, "Message": "ERROR!!! InvalidToken"})
        return answer(200, {"d": [{"Url": u, "IsVerified": True} for u in self.sites]})

    def named(self, name):
        return [d for n, d in self.calls if n == name]


@override_settings(SITE_URL=SITE_URL)
class Base(TestCase):
    def setUp(self):
        self.b = FakeBing()
        for patcher in (mock.patch.dict(os.environ, ENV), mock.patch("requests.post", self.b.post),
                        mock.patch("requests.get", self.b.get),
                        mock.patch("tracker.connections.service.subprocess.Popen")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(creds._bing.clear)
        self.logs, root = Keep(), logging.getLogger()
        root.addHandler(self.logs)
        self.addCleanup(root.removeHandler, self.logs)
        self.ann = U.objects.create_user("ann", "ann@example.com", PW)
        self.client.force_login(self.ann)

    def start(self, **query):
        r = self.client.get(reverse("rt:bing_connect"), query)
        return {k: v[0] for k, v in parse_qs(urlsplit(r["Location"]).query).items()}

    def back(self, **query):
        return self.client.get(reverse("rt:bing_callback"), query)

    def connect(self):
        self.back(code="CODE", state=self.start()["state"])
        return BingConnection.objects.get(owner=self.ann)

    def said(self, r):
        return " ".join(str(m) for m in get_messages(r.wsgi_request))


class SignInTests(Base):
    def test_asks_bing_to_read_only(self):
        r = self.client.get(reverse("rt:bing_connect"))
        self.assertTrue(r["Location"].startswith("https://www.bing.com/webmasters/oauth/authorize?"))
        q = self.start()
        self.assertEqual((q["scope"], q["response_type"], q["client_id"]), ("webmaster.read", "code", "bing-client"))
        self.assertEqual(q["redirect_uri"], SITE_URL + reverse("rt:bing_callback"))

    def test_the_registered_address_has_the_prefix_once(self):
        path = reverse("rt:bing_connect")
        with override_script_prefix("/dashboard/"):
            r = self.client.get(path, SCRIPT_NAME="/dashboard")
        self.assertIn("redirect_uri=https%3A%2F%2Frank.example%2Fdashboard%2Fsettings%2Fconnections%2Fbing%2Fcallback%2F&",
                      r["Location"])

    def test_connects_and_adds_the_sites(self):
        r = self.back(code="CODE", state=self.start()["state"])
        self.assertRedirects(r, reverse("dash:account_connections"), fetch_redirect_response=False)
        self.assertIn("Bing is connected, 1 site added.", self.said(r))
        conn = BingConnection.objects.get(owner=self.ann)
        self.assertEqual((conn.kind, conn.live, crypto.decrypt(conn.secret)), ("oauth", True, "REFRESH-SECRET-1"))
        site = Site.objects.get(domain="ann.com")
        self.assertEqual((site.bing_conn_id, site.bing_site_url), (conn.pk, "https://ann.com/"))
        sent = self.b.named("authorization_code")[0]
        self.assertEqual((sent["code"], sent["redirect_uri"]), ("CODE", SITE_URL + reverse("rt:bing_callback")))

    def test_setup_gets_its_own_page_back(self):
        r = self.back(code="CODE", state=self.start(**{"from": "setup"})["state"])
        self.assertEqual(r["Location"], reverse("dash:setup") + "?step=more")

    def test_a_forged_or_used_state_is_refused(self):
        state = self.start()["state"]
        for bad in ("", "made-up", state + "x"):
            self.assertIn("expired", self.said(self.back(code="CODE", state=bad)))
        self.back(code="CODE", state=state)
        self.assertEqual(len(self.b.named("authorization_code")), 1)
        self.assertIn("expired", self.said(self.back(code="CODE", state=state)))
        self.assertEqual(len(self.b.named("authorization_code")), 1)

    def test_another_person_cannot_finish_it(self):
        state = self.start()["state"]
        session = dict(self.client.session)
        self.client.force_login(U.objects.create_user("bob", "bob@example.com", PW))
        s = self.client.session
        s[bing_oauth.SESSION_KEY] = session[bing_oauth.SESSION_KEY]
        s.save()
        self.back(code="CODE", state=state)
        self.assertFalse(BingConnection.objects.exists())

    def test_cancel_and_errors_save_nothing(self):
        self.assertIn("cancelled", self.said(self.back(error="access_denied", state=self.start()["state"])))
        self.assertIn("did not complete", self.said(self.back(error="server_error", state=self.start()["state"])))
        self.b.exchange_error = answer(400, {"error": "invalid_grant"})
        self.assertIn("did not complete", self.said(self.back(code="CODE", state=self.start()["state"])))
        self.b.exchange_error, self.b.refresh = None, None
        self.assertIn("did not complete", self.said(self.back(code="CODE", state=self.start()["state"])))
        self.b.down = True
        self.assertIn("could not reach", self.said(self.back(code="CODE", state=self.start()["state"])))
        self.assertFalse(BingConnection.objects.exists())

    def test_off_without_keys(self):
        with mock.patch.dict(os.environ, {"BING_OAUTH_CLIENT_SECRET": ""}):
            r = self.client.get(reverse("rt:bing_connect"))
            self.assertEqual(r["Location"], reverse("dash:account_connections"))
            self.assertFalse(self.client.get(CONNECTIONS).json()["can_connect_bing"])
        self.assertTrue(self.client.get(CONNECTIONS).json()["can_connect_bing"])

    def test_needs_a_login(self):
        self.client.logout()
        for name in ("rt:bing_connect", "rt:bing_callback"):
            self.assertIn("login", self.client.get(reverse(name))["Location"])

    def test_no_secret_in_logs_or_answers(self):
        self.connect()
        self.b.refresh_error = answer(500, {"error": "server_error"})
        creds._bing.clear()
        shown = self.client.get(CONNECTIONS).content.decode()
        self.client.post(f"{CONNECTIONS}bing/{BingConnection.objects.get().pk}/", {}, content_type="application/json")
        for text in ("REFRESH-SECRET", "BING-CLIENT-SECRET", "ACCESS-1", "FIRST-ACCESS"):
            self.assertNotIn(text, shown)
            self.assertNotIn(text, "\n".join(self.logs.lines))


class TokenTests(Base):
    def setUp(self):
        super().setUp()
        self.conn = BingConnection.objects.create(owner=self.ann, kind="oauth", secret=crypto.encrypt("REFRESH-SECRET-1"))

    def sites(self):
        with creds.use_connections(bing=self.conn.pk):
            return bing.list_sites()

    def test_token_is_sent_and_kept(self):
        self.assertEqual((self.sites(), self.sites()), (["https://ann.com/"],) * 2)
        self.assertEqual(self.b.made, 1)
        got = self.b.named("get")[0]
        self.assertEqual(got["url"], "https://www.bing.com/webmaster/api.svc/json/GetUserSites")
        self.assertEqual((got["headers"], got["params"]), ({"Authorization": "Bearer ACCESS-1"}, {}))

    def test_an_ended_token_is_renewed_once(self):
        self.b.dead = {"ACCESS-1"}
        self.assertEqual(self.sites(), ["https://ann.com/"])
        self.b.dead = {f"ACCESS-{n}" for n in range(9)}
        with self.assertRaisesMessage(RuntimeError, "InvalidToken"):
            self.sites()
        self.assertEqual(self.b.made, 3)

    def test_ended_access_asks_to_connect_again(self):
        self.b.refresh_error = answer(400, {"error": "invalid_grant"})
        self.assertEqual(actions.test("bing", self.ann, self.conn.pk), (False, creds.BING_RECONNECT))
        self.conn.refresh_from_db()
        self.assertFalse(self.conn.live)
        row = self.client.get(CONNECTIONS).json()["bing"]
        self.assertEqual((row["live"], row["error"]), (False, creds.BING_RECONNECT))
        asked = len(self.b.calls)
        with self.assertRaises(creds.BingReconnectNeeded):
            self.sites()
        self.assertEqual(len(self.b.calls), asked)
        self.b.refresh_error = None
        self.assertTrue(self.connect().live)
        self.assertEqual(self.sites(), ["https://ann.com/"])

    def test_a_bing_outage_does_not_end_access(self):
        self.b.refresh_error = answer(503, {})
        self.assertFalse(actions.test("bing", self.ann, self.conn.pk)[0])
        self.b.refresh_error, self.b.down = None, True
        self.assertIn("Could not reach Bing", actions.test("bing", self.ann, self.conn.pk)[1])
        self.conn.refresh_from_db()
        self.assertTrue(self.conn.live)

    def test_a_new_refresh_token_is_saved(self):
        self.b.rotate = "REFRESH-SECRET-2"
        self.sites()
        self.conn.refresh_from_db()
        self.assertEqual(crypto.decrypt(self.conn.secret), "REFRESH-SECRET-2")

    def test_one_connection_key_or_account(self):
        actions.save_bing(self.ann, "PLAIN-KEY")
        self.sites()
        got = self.b.named("get")[-1]
        self.assertEqual(got["url"], "https://ssl.bing.com/webmaster/api.svc/json/GetUserSites")
        self.assertEqual((got["headers"], got["params"]), ({}, {"apikey": "PLAIN-KEY"}))
        self.assertEqual(self.connect().kind, "oauth")
        self.assertEqual(BingConnection.objects.count(), 1)

    def test_a_refused_key_leaves_the_account_connected(self):
        with mock.patch("tracker.sources.bing.list_sites", side_effect=RuntimeError("403")):
            r = self.client.post(f"{CONNECTIONS}bing/", {"key": "typo"}, content_type="application/json").json()
        self.assertEqual(r["message"], "Access was refused. Your earlier connection is still in use.")
        self.assertEqual(self.sites(), ["https://ann.com/"])

    def test_disconnect_deletes_our_access(self):
        self.connect()
        self.client.delete(f"{CONNECTIONS}bing/{self.conn.pk}/")
        self.assertIsNone(self.client.get(CONNECTIONS).json()["bing"])
        self.assertFalse(BingConnection.objects.exclude(secret="").exists())
        self.assertFalse(creds._bing)


class ManyBing(Base):
    """Each refresh token or key sees its own sites"""

    def setUp(self):
        super().setUp()
        self.can_see = {"A": ["https://ann.com/", "https://two.com/"], "B": ["https://other.com/"], "NONE": []}
        self.signs_in, self.asked = "A", []
        for name, fake in (("post", self.post), ("get", self.get)):
            patcher = mock.patch(f"requests.{name}", fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def post(self, url, data=None, **kwargs):
        if data["grant_type"] == "authorization_code":
            return answer(200, {"access_token": f"T-{self.signs_in}", "refresh_token": self.signs_in, "expires_in": 3599})
        if data["refresh_token"] not in self.can_see:
            return answer(400, {"error": "invalid_grant"})
        return answer(200, {"access_token": f"T-{data['refresh_token']}", "expires_in": 3599})

    def get(self, url, params=None, headers=None, **kwargs):
        self.asked.append(params)
        who = (headers or {}).get("Authorization", "").removeprefix("Bearer T-") or params.get("apikey")
        if who not in self.can_see:
            return answer(400, {"ErrorCode": 3, "Message": "ERROR!!! InvalidApiKey"})
        if url.endswith("GetUserSites"):
            return answer(200, {"d": [{"Url": u, "IsVerified": True} for u in self.can_see[who]]})
        if params["siteUrl"] not in self.can_see[who]:
            return answer(400, {"ErrorCode": 14, "Message": "ERROR!!! NotAuthorized"})
        return answer(200, {"d": []})

    def go(self, who):
        self.signs_in = who
        return self.said(self.back(code="CODE", state=self.start()["state"]))

    def key(self, key):
        return self.client.post(f"{CONNECTIONS}bing/", {"key": key}, content_type="application/json").json()

    def saved(self):
        conn = BingConnection.objects.get(owner=self.ann)
        return conn.kind, crypto.decrypt(conn.secret)

    def with_google(self, domain="ann.com", **more):
        g = GoogleConnection.objects.create(owner=self.ann, client_email="a@x", secret=crypto.encrypt("x"), kind="oauth")
        return Site.objects.create(domain=domain, google_conn=g, gsc_property=f"sc-domain:{domain}", **more)


class SwitchTests(ManyBing):
    def test_another_account_changes_nothing(self):
        self.go("A")
        self.client.get(reverse("dash:account_connections"))
        said = self.go("B")
        self.assertIn("can't see ann.com and two.com, so nothing was changed", said)
        self.assertEqual(self.saved(), ("oauth", "A"))
        self.assertFalse(Site.objects.filter(domain="other.com").exists())
        # the way it tells them
        self.client.delete(f"{CONNECTIONS}bing/{BingConnection.objects.get().pk}/")
        self.assertIn("1 site added", self.go("B"))
        self.assertEqual(self.saved(), ("oauth", "B"))

    def test_an_account_that_lost_one_site_says_which(self):
        self.go("A")
        self.can_see["A2"] = ["https://ann.com/"]
        self.assertIn("can't see two.com. Its Bing numbers will stop", self.go("A2"))
        self.assertEqual(self.saved(), ("oauth", "A2"))

    def test_a_working_key_survives_an_empty_account_and_an_outage(self):
        self.can_see["GOOD"] = ["https://ann.com/"]
        self.assertTrue(self.key("GOOD")["works"])
        self.go("NONE")
        self.assertEqual(self.saved(), ("key", "GOOD"))
        with mock.patch("requests.get", side_effect=requests.ConnectionError):
            self.assertIn("Your earlier key is still in use", self.go("A"))
        self.assertEqual(self.saved(), ("key", "GOOD"))

    def test_a_bad_key_is_never_saved(self):
        self.assertEqual(self.key("typo")["message"], "Bing did not accept this key.")
        self.assertFalse(BingConnection.objects.exists())
        self.go("A")
        self.assertFalse(self.key("typo")["works"])
        with self.assertRaises(actions.BingRefused):
            actions.save_bing(self.ann, "typo")
        self.assertEqual(self.saved(), ("oauth", "A"))

    def test_a_moved_address_is_picked_up(self):
        self.can_see.update(GOOD=["http://www.ann.com/"], NEW=["https://ann.com/"])
        self.key("GOOD")
        self.go("NEW")
        self.assertEqual(Site.objects.get().bing_site_url, "https://ann.com/")

    def test_no_sites_yet_is_said(self):
        self.assertIn("no verified sites for you yet", self.go("NONE"))


    def test_going_back_after_connecting_is_not_an_error(self):
        state = self.start()["state"]
        self.back(code="CODE", state=state)
        self.assertIn("Bing is already connected.", self.said(self.back(code="CODE", state=state)))

    def test_an_ended_connection_is_not_called_in_use(self):
        self.go("A")
        BingConnection.objects.update(needs_reconnect=True)
        self.assertEqual(self.key("typo")["message"], "Bing did not accept this key.")

    def test_an_odd_answer_and_an_outage_are_plain(self):
        self.go("A")
        pk = BingConnection.objects.get().pk
        for fake, said in ((mock.Mock(return_value=answer(200, {"x": 1})), "Bing sent an answer that could not be read."),
                           (mock.Mock(return_value=answer(500, {})), "Could not reach Bing. Try again in a minute."),
                           (mock.Mock(side_effect=requests.ConnectionError), "Could not reach Bing. Try again in a minute.")):
            with mock.patch("requests.get", fake):
                self.assertEqual(actions.test("bing", self.ann, pk), (False, said))

    def test_a_broken_answer_is_asked_again(self):
        answers = mock.Mock(side_effect=[answer(200, {"x": 1}), answer(200, {"d": [1]})])
        with mock.patch("requests.get", answers), mock.patch("tracker.sources.limits.pause") as pause, \
                mock.patch("tracker.sources.creds.bing_login", return_value=("", "key")):
            self.assertEqual(sync_bing._ask(bing.call, "GetPageQueryStats"), [1])
        pause.assert_called_once()


class AddingTests(ManyBing):
    def test_a_google_site_gets_bing_right_away(self):
        self.with_google()
        self.can_see["A"] = ["https://ann.com/"]
        with mock.patch("tracker.connections.service.spawn") as spawn:
            self.go("A")
        self.assertEqual([c.args[0] for c in spawn.call_args_list], [["sync", "--source", "bing", "--site", "ann.com"]])

    def test_google_sites_that_were_not_picked_stay_out(self):
        GoogleConnection.objects.create(owner=self.ann, client_email="bot@x", secret=crypto.encrypt("x"),
                                        kind=GoogleConnection.KEY)
        self.can_see["A"] = ["https://ann.com/"]
        google = {"ann.com": "sc-domain:ann.com", "secret.com": "sc-domain:secret.com"}
        with mock.patch("tracker.connections.service.scan", return_value=(google, {}, {}, [])):
            self.go("A")
        site = Site.objects.get()
        self.assertEqual((site.domain, site.gsc_property), ("ann.com", "sc-domain:ann.com"))

    def test_a_site_of_someone_else_is_explained(self):
        bob = BingConnection.objects.create(owner=U.objects.create_user("bob"), secret=crypto.encrypt("k"))
        Site.objects.create(domain="ann.com", bing_conn=bob, bing_site_url="https://ann.com/")
        said = self.go("A")
        self.assertIn("ann.com was not added, because someone else already added it", said)
        self.assertNotIn("bob", said)
        self.assertEqual(Site.objects.get(domain="ann.com").bing_conn, bob)

    def test_added_by_someone_in_the_same_second(self):
        real = Site.objects.create

        def late(**kw):
            if kw["domain"] == "ann.com":
                real(domain="ann.com")
            return real(**kw)
        with mock.patch.object(Site.objects, "create", late):
            self.assertIn("1 site added. ann.com was not added", self.go("A"))

    def test_the_whole_site_wins_over_a_folder(self):
        for urls in (["https://ann.com/", "https://ann.com/blog/"], ["https://ann.com/blog/", "http://ann.com/", "https://ann.com/"]):
            self.assertEqual(service.by_host(urls), {"ann.com": "https://ann.com/"})


class SyncTests(ManyBing):
    def run_bing(self, site):
        with creds.use_site(site):
            runs = sync_bing.sync(site, log=lambda text: None)
        service.record_runs(site, "bing", runs)
        return runs

    def test_a_reconnect_never_mixes_key_and_token(self):
        self.can_see["GOOD"] = ["https://ann.com/"]
        self.key("GOOD")
        real, conn = creds._bing_row, BingConnection.objects.get()

        def then_reconnects():
            row = real()
            BingConnection.objects.filter(pk=conn.pk).update(kind="oauth", secret=crypto.encrypt("A"))
            return row
        self.asked.clear()
        with mock.patch.object(creds, "_bing_row", then_reconnects), creds.use_connections(bing=conn.pk):
            bing.list_sites()
        self.assertEqual(self.asked, [{"apikey": "GOOD"}])

    def test_disconnecting_during_a_sync_does_not_stop_it(self):
        self.go("A")
        conn = BingConnection.objects.get()
        self.with_google("g.com", bing_conn=conn, bing_site_url="https://g.com/", ga4_property="properties/1")
        with mock.patch("tracker.sync.sync_gsc", lambda *a, **k: conn.delete() and None), \
                mock.patch("tracker.sync.sync_gsc_extra", return_value=[]), \
                mock.patch("tracker.sync_ga4.sync", return_value=[]) as analytics, \
                mock.patch("tracker.management.commands.sync.prepare_site") as reports, self.assertRaises(SystemExit):
            call_command("sync", site=["g.com"], workers=1, stdout=mock.Mock())
        analytics.assert_called_once()
        reports.assert_called_once()

    def test_an_old_error_does_not_land_on_a_new_connection(self):
        self.go("A")
        site, conn = Site.objects.get(domain="ann.com"), BingConnection.objects.get()
        service.record_runs(site, "bing", [mock.Mock(ok=False, error=creds.BING_RECONNECT)])
        conn.refresh_from_db()
        self.assertEqual(conn.last_error, "")

    def test_ended_bing_does_not_repeat_the_google_import(self):
        self.go("A")
        BingConnection.objects.update(needs_reconnect=True)
        self.with_google("g.com", bing_conn=BingConnection.objects.get(), bing_site_url="https://g.com/", backfill_pending=True)
        with mock.patch("tracker.sync.gsc.fetch", return_value=[]), \
                mock.patch("tracker.sync.sync_gsc_extra", return_value=[]), \
                mock.patch("tracker.sync_ga4.sync", return_value=[]), \
                mock.patch("tracker.management.commands.sync.prepare_site"), self.assertRaises(SystemExit):
            call_command("sync", pending=True, site=["g.com"], workers=1, stdout=mock.Mock())
        self.assertFalse(Site.objects.get(domain="g.com").backfill_pending)

    def test_setup_and_the_list_say_it_ended(self):
        self.go("A")
        del self.can_see["A"]
        creds._bing.clear()
        for site in Site.objects.all():
            self.run_bing(site)
        steps = {s["key"]: s for s in self.client.get(reverse("accounts:setup_status")).json()["steps"]}
        self.assertEqual((steps["connect"]["state"], steps["connect"]["text"]), ("problem", creds.BING_RECONNECT))
        rows = self.client.get("/api/account/site-connections/").json()["sites"]
        self.assertTrue(all(r["bing_ended"] for r in rows))
        self.assertTrue(actions.rows(self.ann)[0]["needs_reconnect"])

    def test_bing_errors_never_name_google(self):
        for raw in ("Bing did not accept the sign-in.", "Could not reach Bing (503).", "400 InvalidApiKey"):
            self.assertNotIn("Google", creds.public_error(raw))

    def test_a_trashed_site_keeps_its_owner(self):
        self.go("A")
        Site.objects.update(trashed_at=timezone.now(), active=False)
        self.client.delete(f"{CONNECTIONS}bing/{BingConnection.objects.get().pk}/")
        self.assertEqual({service.owner_ids(s) == {self.ann.pk} for s in Site.all_objects.all()}, {True})

    def test_old_code_can_still_save_a_key(self):
        now = timezone.now()
        with connection.cursor() as c:
            c.execute("INSERT INTO tracker_bingconnection (owner_id, name, secret, created, updated, last_error) "
                      "VALUES (%s, '', 'x', %s, %s, '')", [self.ann.pk, now, now])
        self.assertEqual((BingConnection.objects.get().kind, BingConnection.objects.get().needs_reconnect), ("key", False))

import json
import os
from datetime import date
from unittest import mock
from urllib.parse import unquote

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from tracker.connections import oauth, service
from tracker.models import GoogleConnection, GscSiteDay, Portfolio, Site
from tracker.tests.test_google_oauth import Base as GoogleBase

User = get_user_model()


def google(owner, email):
    return GoogleConnection.objects.create(owner=owner, name="Google", client_email=email, secret="x")


class FirstSyncTests(TestCase):
    URL = "/api/setup/first-sync/"

    def setUp(self):
        cache.clear()
        self.ann, self.bob = (User.objects.create_user(n, password="pw-test-123") for n in ("ann", "bob"))
        self.boss = User.objects.create_user("boss", is_superuser=True, is_staff=True)
        self.hers = Site.objects.create(name="A", domain="ann.example", gsc_property="sc-domain:ann.example",
                                        google_conn=google(self.ann, "ann@example.com"))
        self.his = Site.objects.create(name="B", domain="bob.example", gsc_property="sc-domain:bob.example",
                                       google_conn=google(self.bob, "bob@example.com"))
        spawn = mock.patch("tracker.connections.service.spawn")
        self.spawn = spawn.start()
        self.addCleanup(spawn.stop)
        self.client.force_login(self.ann)

    def send(self, **data):
        return self.client.post(self.URL, json.dumps(data), content_type="application/json")

    def pending(self):
        return list(Site.objects.filter(backfill_pending=True).values_list("domain", flat=True))

    def test_starts_my_sites_only(self):
        res = self.send()
        self.assertEqual((res.status_code, res.json()["sites"]), (202, ["ann.example"]))
        self.assertEqual(self.pending(), ["ann.example"])
        self.assertEqual(self.spawn.call_args.args[0], ["sync", "--pending", "--site", "ann.example"])

    def test_a_shared_site_is_not_started(self):
        shared = Portfolio.objects.create(owner=self.boss, name="P")
        shared.sites.add(self.his)
        shared.shared_with.add(self.ann)
        self.assertEqual(self.client.get("/api/s/bob.example/meta/").status_code, 200)
        self.assertEqual(self.send().json()["sites"], ["ann.example"])
        self.assertEqual(self.pending(), ["ann.example"])

    def test_sites_with_data_are_left_alone(self):
        GscSiteDay.objects.create(site=self.hers, date=date(2026, 12, 1), clicks=1, impressions=2, position=3)
        self.assertEqual(self.send().json()["sites"], [])
        self.spawn.assert_not_called()

    def test_each_source_has_its_own_list(self):
        self.assertEqual(self.send(source="ga4").json()["sites"], [])
        Site.objects.filter(pk=self.hers.pk).update(ga4_property="properties/1")
        self.assertEqual(self.send(source="ga4").json()["sites"], ["ann.example"])
        self.assertEqual(self.send(source="yahoo").status_code, 400)

    def test_bing_starts_beside_google(self):
        Site.objects.filter(pk=self.hers.pk).update(bing_site_url="https://ann.example/")
        self.send()
        self.assertEqual([c.args[0] for c in self.spawn.call_args_list], [
            ["sync", "--pending", "--site", "ann.example"], ["sync", "--source", "bing", "--site", "ann.example"]])

    def test_bing_alone_leaves_no_mark(self):
        Site.objects.filter(pk=self.hers.pk).update(bing_site_url="https://ann.example/")
        self.assertEqual(self.send(source="bing").json()["sites"], ["ann.example"])
        self.spawn.assert_called_once()
        self.assertEqual(self.spawn.call_args.args[0], ["sync", "--source", "bing", "--site", "ann.example"])
        self.assertEqual(self.pending(), [])

    def test_a_running_import_is_not_marked_again(self):
        fd = service._first_lock(self.hers)
        try:
            self.assertEqual(self.send().json()["sites"], ["ann.example"])
        finally:
            os.close(fd)
        self.spawn.assert_not_called()
        self.assertEqual(self.pending(), [])

    def test_an_admin_starts_every_site(self):
        self.client.force_login(self.boss)
        self.assertEqual(self.send().json()["sites"], ["ann.example", "bob.example"])

    def test_needs_a_login_and_a_post(self):
        self.assertEqual(self.client.get(self.URL).status_code, 405)
        self.client.logout()
        self.assertEqual(self.send().status_code, 401)

    def test_too_many_starts(self):
        for _ in range(10):
            self.send()
        self.assertEqual(self.send().status_code, 429)


class ReturnTests(GoogleBase):
    SETUP = "/setup/"

    def test_after_google_back_to_setup(self):
        r = self.back(self.start(**{"from": "setup"}))
        conn = GoogleConnection.objects.get(owner=self.ann)
        self.assertEqual(r["Location"], f"{self.SETUP}?step=sites&account={conn.pk}")
        # used once
        self.assertRegex(self.back(self.start())["Location"], r"^/account/connections/\?choose=\d+$")

    def test_cancelled_back_to_setup(self):
        r = self.back(self.start(**{"from": "setup"}), error="access_denied")
        self.assertEqual(r["Location"], self.SETUP)
        self.assertIn("You cancelled at Google", self.said(r))

    def test_failed_back_to_setup(self):
        self.g.exchange_error = (400, {"error": "invalid_grant"})
        r = self.back(self.start(**{"from": "setup"}))
        self.assertEqual(r["Location"], self.SETUP)
        self.assertFalse(GoogleConnection.objects.exists())
        with mock.patch.dict("os.environ", {"GOOGLE_OAUTH_CLIENT_ID": ""}):
            r = self.client.get(reverse("rt:google_connect"), {"from": "setup"})
        self.assertEqual(r["Location"], self.SETUP)

    def test_consent_again_keeps_the_start(self):
        self.g.refresh = None
        r = self.back(self.start(**{"from": "setup"}))
        self.assertTrue(r["Location"].startswith(oauth.AUTH_URI))
        self.g.refresh = "1//SECOND"
        state = r["Location"].split("state=")[1].split("&")[0]
        self.assertTrue(self.back({"state": unquote(state)})["Location"].startswith(f"{self.SETUP}?step=sites"))

    def test_addresses_are_never_used(self):
        for bad in ("https://evil.example/", "//evil.example", "/setup/", "dash:setup"):
            sent = self.start(**{"from": bad, "next": bad})
            r = self.client.get(reverse("rt:google_callback"),
                                {"state": sent["state"], "error": "access_denied", "from": "setup", "next": bad})
            self.assertEqual(r["Location"], reverse("dash:account_connections"), bad)

    def test_a_later_plain_start_forgets_setup(self):
        self.start(**{"from": "setup"})
        r = self.back(self.start(), error="access_denied")
        self.assertEqual(r["Location"], reverse("dash:account_connections"))

    def test_only_my_google_sites(self):
        self.back(self.start(**{"from": "setup"}))
        path = f"/api/account/connections/google/{GoogleConnection.objects.get().pk}/sites/"
        self.assertEqual(self.client.get(path).status_code, 200)
        self.client.force_login(self.bob)
        self.assertEqual(self.client.get(path).status_code, 404)

import json

from django.contrib.auth.models import User
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from tracker.api import opps_action
from tracker.mcp import auth
from tracker.models import IndexSetting, Site
from tracker.share import links

DOMAIN = "mypassdesk.example"
EMAIL_ON = {"EMAIL_HOST": "smtp.example.com", "DEFAULT_FROM_EMAIL": "rt@example.com",
            "SITE_URL": "https://rank.example.com"}


class Base(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="Trail", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}")
        self.other = Site.objects.create(name="Alpha", domain="aaa.example.com")
        self.user = User.objects.create_user("owner", password="pw-test-123", email="owner@example.com", is_staff=True)
        self.client.force_login(self.user)


class McpPathTests(Base):
    def test_no_trailing_slash(self):
        _, raw = auth.new_key(self.user, "Reader")
        msg = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
               "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}}}
        for path in ("/mcp", "/mcp/"):
            r = Client().post(path, json.dumps(msg), content_type="application/json",
                              HTTP_AUTHORIZATION=f"Bearer {raw}")
            self.assertEqual(r.status_code, 200, path)
            self.assertEqual(r.json()["result"]["protocolVersion"], "2025-06-18")


class ShareLogTests(Base):
    def setUp(self):
        super().setUp()
        _, self.token = links.create(self.site, self.user, "")
        self.root = reverse("rt:share", args=[self.token])
        self.anon = Client(enforce_csrf_checks=True)

    def test_writes_to_unknown_paths_do_not_log_token(self):
        with self.assertNoLogs("django.security.csrf"), self.assertNoLogs("django.request"):
            for path in (f"api/s/{DOMAIN}/notes/", f"api/s/{DOMAIN}/settings/brand/", "api/", "stray/x"):
                r = self.anon.post(self.root + path, "{}", content_type="application/json")
                self.assertEqual(r.status_code, 404, path)
                self.assertNotIn(self.token, r.content.decode())

    def test_viewer_is_read_only(self):
        with self.assertNoLogs("django.security.csrf"), self.assertNoLogs("django.request"):
            r = self.anon.post(self.root)
        self.assertEqual(r.status_code, 405)
        self.assertEqual(r["Referrer-Policy"], "no-referrer")


class TestEmailTests(Base):
    @override_settings(**EMAIL_ON)
    def test_link_points_at_current_site(self):
        r = self.client.post(reverse("rt:api:email_test") + f"?site={DOMAIN}")
        self.assertEqual(r.status_code, 200)
        self.assertIn(f"https://rank.example.com/{DOMAIN}/alerts/", mail.outbox[0].body)

    @override_settings(**EMAIL_ON)
    def test_unknown_site_falls_back(self):
        r = self.client.post(reverse("rt:api:email_test") + "?site=nope.example")
        self.assertEqual(r.status_code, 200)
        self.assertIn("/aaa.example.com/alerts/", mail.outbox[0].body)


class ActionCacheTests(Base):
    def test_material_follows_index_checks(self):
        before = opps_action._material(self.site)
        setting = IndexSetting.objects.create(site=self.site, enabled=True)
        on = opps_action._material(self.site)
        self.assertNotEqual(before, on)
        IndexSetting.objects.filter(pk=setting.pk).update(quota_used=5)
        self.assertNotEqual(on, opps_action._material(self.site))

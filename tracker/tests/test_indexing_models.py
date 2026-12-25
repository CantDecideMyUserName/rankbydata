from datetime import timedelta

from django.contrib.auth.models import User
from django.core.management import get_commands, load_command_class
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from tracker.analytics import indexing as idx
from tracker.models import (
    AlertEvent, ApiKey, EmailPref, IndexInspection, IndexPage, IndexSetting, IndexSitemap, ShareLink, Site,
    hash_secret,
)

DOMAIN = "mypassdesk.example"
SITE_API = ["indexing_summary", "indexing_chart", "indexing_pages", "indexing_export", "indexing_movements",
            "indexing_history", "indexing_inspect", "indexing_settings", "indexing_sitemaps",
            "indexing_sitemaps_validate", "indexing_sitemaps_refresh", "alert_settings", "alert_events",
            "alert_check", "share_link", "ai_status", "ai_runs"]
ROOT_API = ["email_prefs", "email_test", "api_keys"]


class Base(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="Trail", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}")
        self.user = User.objects.create_user("tester", password="pw-test-123", is_staff=True)
        self.client.force_login(self.user)


class ModelTests(Base):
    def test_hash(self):
        self.assertEqual(len(hash_secret("abc")), 64)
        self.assertEqual(ShareLink.hash_token("abc"), ApiKey.hash_key("abc"))

    def test_one_live_share_link(self):
        ShareLink.objects.create(site=self.site, token_hash=hash_secret("a"), prefix="a")
        with self.assertRaises(IntegrityError), transaction.atomic():
            ShareLink.objects.create(site=self.site, token_hash=hash_secret("b"), prefix="b")
        ShareLink.objects.filter(site=self.site).update(revoked=timezone.now())
        ShareLink.objects.create(site=self.site, token_hash=hash_secret("b"), prefix="b")

    def test_email_pref(self):
        p = EmailPref.objects.create(user=self.user)
        self.assertTrue(p.wants("weekly_indexing"))
        p.mode, p.drop_alerts = "custom", False
        self.assertTrue(p.wants("weekly_indexing"))
        self.assertFalse(p.wants("drop_alerts"))
        p.mode = "none"
        self.assertFalse(p.wants("weekly_indexing"))

    def test_alert_event_unique(self):
        today = timezone.localdate()
        kw = dict(user=self.user, site=self.site, kind="site", key="", label="All pages", metric="clicks",
                  before=100, after=50, window_start=today - timedelta(days=6), window_end=today)
        e = AlertEvent.objects.create(**kw)
        self.assertEqual(len(e.key_hash), 40)
        with self.assertRaises(IntegrityError), transaction.atomic():
            AlertEvent.objects.create(**kw)

    def test_index_tables(self):
        now = timezone.now()
        IndexSetting.objects.create(site=self.site)
        sm = IndexSitemap.objects.create(site=self.site, url=f"https://{DOMAIN}/sitemap.xml", origin="default")
        page = IndexPage.objects.create(site=self.site, url=f"https://{DOMAIN}/", sitemap=sm, first_seen=now)
        ins = IndexInspection.objects.create(page=page, inspected_at=now, checked_at=now, status="indexed",
                                             coverage_state="Submitted and indexed")
        page.latest = ins
        page.save()
        self.assertEqual(IndexPage.objects.get().latest.status, "indexed")
        self.assertFalse(self.site.index_setting.enabled)


class PageTests(Base):
    def test_logged_out(self):
        self.client.logout()
        for name in SITE_API:
            self.assertEqual(self.client.get(reverse(f"rt:api:{name}", args=[DOMAIN])).status_code, 401, name)
        for name in ROOT_API:
            self.assertEqual(self.client.get(reverse(f"rt:api:{name}")).status_code, 401, name)

    def test_share_unknown_token(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("rt:share", args=["nope"])).status_code, 404)

    def test_mcp_needs_key(self):
        self.client.logout()
        r = self.client.post(reverse("rt:mcp"), data="{}", content_type="application/json")
        self.assertGreaterEqual(r.status_code, 400)


class HookTests(Base):
    def test_hooks_off_by_default(self):
        self.assertEqual(idx.action_items(self.site), {"enabled": False, "total": 0, "items": []})
        self.assertEqual(idx.index_pct_by_site([self.site.pk]), {})

    def test_overview_card_has_index(self):
        r = self.client.get(reverse("rt:api:overview_cards"))
        self.assertEqual(r.status_code, 200)
        cards = r.json()["cards"]
        self.assertTrue(cards)
        self.assertIn("index", cards[0])

    def test_commands(self):
        cmds = get_commands()
        for name in ("inspect_urls", "check_alerts", "send_weekly_indexing"):
            self.assertEqual(cmds.get(name), "tracker", name)
            self.assertTrue(load_command_class("tracker", name).help)

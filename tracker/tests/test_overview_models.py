from datetime import date, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from tracker.models import ContentGroup, GoogleUpdate, LiveCache, Note, Portfolio, Site, SiteMigration, UserSitePref
from tracker.sources import ga4, gsc, gsc_live, offline

DOMAIN = "mypassdesk.example"


class Base(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="Trail", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}",
                                        ga4_property="properties/1")
        self.other = Site.objects.create(name="Tents", domain="tentdesk.example")
        self.user = User.objects.create_user("tester", password="pw-test-123", is_staff=True)
        self.client.force_login(self.user)


class ModelTests(Base):
    def test_defaults_and_uniques(self):
        self.assertEqual(self.site.tracking_window, 56)
        UserSitePref.objects.create(user=self.user, site=self.site, favourite=True)
        with self.assertRaises(IntegrityError), transaction.atomic():
            UserSitePref.objects.create(user=self.user, site=self.site)
        GoogleUpdate.objects.create(external_id="x1", name="November 2026 core update", kind="core",
                                    start=date(2026, 11, 10))
        with self.assertRaises(IntegrityError), transaction.atomic():
            GoogleUpdate.objects.create(external_id="x1", name="Again", start=date(2026, 11, 10))

    def test_portfolio_and_migration(self):
        p = Portfolio.objects.create(owner=self.user, name="Calculators")
        p.sites.add(self.site, self.other)
        self.assertEqual(p.color, "#3b6fe8")
        self.assertEqual(set(self.site.portfolios.all()), {p})
        SiteMigration.objects.create(owner=self.user, name="Move", from_site=self.site, to_site=self.other)
        with self.assertRaises(IntegrityError), transaction.atomic():
            SiteMigration.objects.create(owner=self.user, name="Bad", from_site=self.site, to_site=self.site)

    def test_note_pages_and_group_delete(self):
        g = ContentGroup.objects.create(site=self.site, name="Calculators")
        n = Note.objects.create(site=self.site, author=self.user, date=date(2026, 11, 1), title="New titles",
                                scope="pages", pages=" https://a.co/x \n\n/y\n")
        self.assertEqual(n.page_list(), ["https://a.co/x", "/y"])
        gn = Note.objects.create(site=self.site, date=date(2026, 11, 2), title="Group", scope="group",
                                 content_group=g)
        g.delete()
        gn.refresh_from_db()
        self.assertIsNone(gn.content_group)


class RouteTests(Base):
    def test_pages(self):
        self.assertEqual(reverse("rt:sites"), "/")
        self.assertEqual(self.client.get(reverse("rt:sites")).status_code, 200)
        self.assertEqual(reverse("rt:portfolio", args=[3]), "/p/3/")
        self.assertEqual(reverse("rt:migration", args=[4]), "/m/4/")

    def test_old_boards_are_gone(self):
        self.assertEqual(self.client.get("/legacy-sites/").status_code, 404)
        for old, new in (("", "google"), ("bing/", "bing"), ("ga4/", "analytics")):
            self.assertRedirects(self.client.get(f"/s/{DOMAIN}/legacy/{old}"), f"/{DOMAIN}/{new}/",
                                 fetch_redirect_response=False)

    def test_api_routes_need_login(self):
        self.client.logout()
        names = [("overview_meta", []), ("overview_cards", []), ("prefs", [DOMAIN]), ("portfolios", []),
                 ("portfolio", [1]), ("portfolio_site", [1, DOMAIN]), ("portfolio_view", [1]), ("migrations", []),
                 ("migration", [1]), ("migration_view", [1]), ("google_updates", []),
                 ("tracking_meta", [DOMAIN]), ("tracking_timeline", [DOMAIN]), ("tracking_settings", [DOMAIN]),
                 ("notes", [DOMAIN]), ("note", [DOMAIN, 1]), ("note_test", [DOMAIN, 1]), ("markers", [DOMAIN]),
                 ("compare", [DOMAIN]), ("compare_split", [DOMAIN, "queries"]), ("compare_bing", [DOMAIN]),
                 ("compare_split_ga4", [DOMAIN, "pages"])]
        for name, args in names:
            url = reverse(f"rt:api:{name}", args=args)
            self.assertEqual(self.client.get(url).status_code, 401, url)
        self.assertEqual(reverse("rt:api:compare_bing", args=[DOMAIN]), f"/api/s/{DOMAIN}/bing/compare/")
        self.assertEqual(reverse("rt:api:compare_split_ga4", args=[DOMAIN, "pages"]),
                         f"/api/s/{DOMAIN}/ga4/compare/pages/")


class OfflineTests(Base):
    def test_gsc_live_blocked_but_cache_served(self):
        start = date.today() - timedelta(days=30)
        end = date.today() - timedelta(days=3)
        with mock.patch.object(gsc, "fetch") as fetch, offline.no_live():
            with self.assertRaises(gsc_live.LiveError) as err:
                gsc_live.live_query(self.site, start, end, ["query"])
            self.assertEqual(str(err.exception), offline.MESSAGE)
            fetch.assert_not_called()
        key = gsc_live.cache_key(f"{self.site.pk}:{self.site.gsc_property}", start, end, ["query"], [], "web", 50000)
        LiveCache.objects.create(key=key, payload=[{"keys": ["a"]}])
        with offline.no_live():
            self.assertEqual(gsc_live.live_query(self.site, start, end, ["query"]), [{"keys": ["a"]}])
        self.assertFalse(offline.live_off())

    def test_ga4_live_blocked(self):
        with mock.patch.object(ga4.google, "post") as post, offline.no_live():
            with self.assertRaises(ga4.LiveError):
                ga4.live_report(self.site, [(date(2026, 11, 1), date(2026, 11, 7))], ["date"], ["sessions"])
            post.assert_not_called()

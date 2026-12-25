from datetime import UTC, date, datetime, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from tracker import keyword_actions, metrics
from tracker.analytics import dates, indexing, rx, sections
from tracker.models import AlertSetting, GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay, Site, SyncRun
from tracker.notify import alerts

DOMAIN = "trail.example"
LAST = date(2026, 11, 28)
PAGE = f"https://{DOMAIN}/calculator"
SLOW = r"(a|aa)+$"


def fetched_at(site, moment, dataset=""):
    run = SyncRun.objects.create(site=site, source="gsc", dataset=dataset, ok=True)
    SyncRun.objects.filter(pk=run.pk).update(started=moment)


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.site = Site.objects.create(name="Trail", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}")
        cls.user = User.objects.create_user("owner", password="pw-test-123", is_staff=True)
        site, query, page, pair = [], [], [], []
        for k in range(120):
            d = LAST - timedelta(days=k)
            site.append(GscSiteDay(site=cls.site, date=d, clicks=100, impressions=1000, position=5))
            page.append(GscPageDay(site=cls.site, date=d, page=PAGE, clicks=100, impressions=1000, position=5))
            for q, c in (("trail pass calculator online free", 60), ("acme trail pass for group rides", 40)):
                query.append(GscQueryDay(site=cls.site, date=d, query=q, clicks=c, impressions=500, position=7))
                pair.append(GscQueryPageDay(site=cls.site, date=d, query=q, page=PAGE, clicks=c, impressions=500,
                                            position=7))
        for model, rows in ((GscSiteDay, site), (GscQueryDay, query), (GscPageDay, page), (GscQueryPageDay, pair)):
            model.objects.bulk_create(rows)

    def setUp(self):
        cache.clear()
        self.client.force_login(self.user)

    def get(self, name, query=""):
        return self.client.get(reverse(f"rt:api:{name}", args=[DOMAIN]) + query)


class UnfinishedDayTests(Base):
    def setUp(self):
        super().setUp()
        d = LAST + timedelta(days=1)
        GscSiteDay.objects.create(site=self.site, date=d, clicks=3, impressions=90, position=5)
        GscPageDay.objects.create(site=self.site, date=d, page=PAGE, clicks=3, impressions=90, position=5)
        GscQueryDay.objects.create(site=self.site, date=d, query="trail pass calculator online free", clicks=3,
                                   impressions=90, position=7)
        # 18:02 on the 29th in California
        fetched_at(self.site, datetime(2026, 11, 30, 2, 2, tzinfo=UTC))

    def test_day_ends_in_google_time(self):
        for moment, want in ((datetime(2026, 11, 30, 2, 2, tzinfo=UTC), LAST),
                             (datetime(2026, 11, 30, 8, 30, tzinfo=UTC), LAST),
                             (datetime(2026, 11, 30, 20, 30, tzinfo=UTC), date(2026, 11, 29)),
                             (datetime(2026, 7, 2, 18, 59, tzinfo=UTC), date(2026, 6, 30)),
                             (datetime(2026, 7, 2, 19, 0, tzinfo=UTC), date(2026, 7, 1))):
            self.assertEqual(dates.last_ended(moment), want, moment)

    def test_every_page_ends_on_the_same_day(self):
        self.assertEqual(dates.data_bounds(self.site)[1], LAST)
        self.assertEqual(dates.unfinished_day(self.site), LAST + timedelta(days=1))
        end = LAST.isoformat()
        for name in ("chart", "queries", "pages", "opps_striking", "opps_action"):
            self.assertEqual(self.get(name, "?range=7d").json()["range"]["end"], end, name)
        chart = self.get("chart", "?range=7d").json()
        self.assertEqual((chart["totals"]["cur"]["clicks"], chart["totals"]["change"]["clicks"]["pct"]), (700, 0.0))
        self.assertEqual(self.client.get(reverse("rt:api:overview_cards")).json()["cards"][0]["through"], end)
        self.assertEqual(metrics.keyword_history(self.site, "google", "trail pass calculator online free")["window"].end,
                         LAST)
        self.assertEqual(indexing.click_range(self.site)[1], LAST)

    def test_custom_range_stops_at_the_last_full_day(self):
        r = self.get("chart", "?range=custom&start=2026-11-23&end=2026-11-29").json()
        self.assertEqual((r["range"]["end"], r["totals"]["cur"]["clicks"]), ("2026-11-28", 600))

    def test_no_drop_alert_for_an_unfinished_day(self):
        setting = AlertSetting.objects.create(site=self.site, user=self.user, enabled=True)
        self.assertEqual(alerts.latest_date(self.site), LAST)
        GscSiteDay.objects.filter(site=self.site, date__lt=LAST - timedelta(days=5)).update(clicks=110)
        self.assertEqual(alerts.evaluate(setting), [])

    def test_only_day_is_kept(self):
        new = Site.objects.create(name="New", domain="new.example", gsc_property="sc-domain:new.example")
        GscSiteDay.objects.create(site=new, date=LAST + timedelta(days=1), clicks=3, impressions=90, position=5)
        fetched_at(new, datetime(2026, 11, 30, 2, 2, tzinfo=UTC))
        self.assertEqual(dates.data_bounds(new), (LAST + timedelta(days=1),) * 2)


class SlowBrandTests(Base):
    def setUp(self):
        super().setUp()
        self.site.brand_regex = SLOW
        self.site.save()
        q = "a" * 60 + "b"
        GscQueryDay.objects.create(site=self.site, date=LAST, query=q, clicks=1, impressions=30, position=7)
        GscQueryPageDay.objects.create(site=self.site, date=LAST, query=q, page=PAGE, clicks=1, impressions=30, position=7)
        p = mock.patch.object(rx, "STEP", 0.02)
        p.start()
        self.addCleanup(p.stop)

    def test_opportunities_answer_without_the_brand(self):
        for name in ("opps_striking", "opps_cannibal", "opps_ctr", "opps_action"):
            r = self.get(name)
            self.assertEqual(r.status_code, 200, name)
            self.assertIn(sections.MESSAGES["slow_brand"], r.json()["warnings"], name)
            self.assertIsNone(r.json()["unavailable"], name)

    def test_branded_report_says_so(self):
        self.assertEqual(self.get("branded").json()["unavailable"],
                         {"code": "slow_brand", "message": sections.MESSAGES["slow_brand"]})

    def test_suggestions_do_not_hang(self):
        # one long word is no keyword
        got = [q for q, _ in keyword_actions.suggestions(self.site)]
        self.assertEqual(len(got), 2)


class SuggestionTests(Base):
    def test_brand_keywords_are_not_suggested(self):
        self.site.brand_keywords = "acme"
        self.site.save()
        self.assertEqual([q for q, _ in keyword_actions.suggestions(self.site)], ["trail pass calculator online free"])

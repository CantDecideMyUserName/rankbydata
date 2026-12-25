from datetime import date, timedelta

from accounts.tests.fake import LoginMixin
from tracker.analytics import tracking
from tracker.models import GoogleUpdate
from tracker.tests.test_tracking import Base as Data

START = date(2026, 10, 10)


class EffectsTests(LoginMixin, Data):
    def test_so_far_uses_the_same_number_of_whole_weeks(self):
        self.gsc_days(date(2026, 6, 1), date(2026, 11, 13))
        t = tracking.seo_test(self.site, tracking.Scope("site"), START, None, 56)
        s = t["so_far"]
        self.assertEqual((t["state"], t["after_totals"], s["days"]), ("waiting", None, 28))
        self.assertEqual(s["before"], {"start": "2026-09-13", "end": "2026-10-10"})
        self.assertEqual(s["after"], {"start": "2026-10-11", "end": "2026-11-07"})
        self.assertEqual(s["before_totals"]["clicks"], s["after_totals"]["clicks"])
        self.assertGreater(s["after_totals"]["clicks"], 0)

    def test_so_far_needs_a_week_after_and_data_before(self):
        self.gsc_days(date(2026, 6, 1), date(2026, 11, 13))
        site = tracking.Scope("site")
        self.assertIsNone(tracking.seo_test(self.site, site, date(2026, 11, 8), None, 28)["so_far"])
        self.assertIsNone(tracking.so_far(START, START, date(2026, 11, 13), START - timedelta(days=5), "impressions", None))
        self.assertNotIn("so_far", tracking.seo_test(self.site, site, date(2026, 8, 1), None, 28))

    def test_so_far_with_a_page_filter(self):
        days = (date(2026, 6, 1), date(2026, 11, 13))
        self.gsc_days(*days)
        self.gsc_pages(f"https://{self.site.domain}/a", *days, clicks=2)
        self.gsc_pages(f"https://{self.site.domain}/b", *days, clicks=5)
        GoogleUpdate.objects.create(external_id="u1", name="October 2026 core update", kind="core", start=START)
        r = self.api("tracking_timeline", range="12m", kind="updates", f="page:contains:/a").json()
        s = r["groups"][0]["items"][0]["test"]["so_far"]
        self.assertEqual((s["before_totals"]["clicks"], s["after_totals"]["clicks"]), (56, 56))

    def test_page_name_and_button(self):
        html = self.client.get(f"/dashboard/{self.site.domain}/notes/", follow=True)
        if html.status_code == 404:
            html = self.client.get(f"/{self.site.domain}/notes/", follow=True)
        self.assertContains(html, "Updates and effects")
        self.assertContains(html, 'class="pill" id="tm-a"')
        self.assertNotContains(html, "Notes and updates")

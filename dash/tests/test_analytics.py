from django.core.cache import cache

from accounts.tests.fake import LoginMixin
from prepared.models import Report
from tracker.models import Ga4EventDay, Ga4SiteDay
from tracker.tests.test_ga4 import THROUGH, Base as Data


class MetaTests(LoginMixin, Data):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def meta(self):
        # stored until the next sync
        Report.objects.all().delete()
        cache.clear()
        return self.client.get(f"/api/s/{self.site.domain}/ga4/meta/")

    def test_revenue_shows_only_when_the_site_has_some(self):
        Ga4SiteDay.objects.filter(site=self.site).update(revenue=0)
        self.assertFalse(self.meta().json()["has_revenue"])
        Ga4SiteDay.objects.filter(site=self.site, date=THROUGH).update(revenue=12.5)
        self.assertTrue(self.meta().json()["has_revenue"])

    def test_says_if_any_event_is_a_key_event(self):
        self.assertTrue(self.meta().json()["has_key_events"])
        Ga4EventDay.objects.filter(site=self.site, is_key_event=True).delete()
        self.assertFalse(self.meta().json()["has_key_events"])

    def test_another_person_gets_404(self):
        self.client.logout()
        self.log_in_as("other@example.com")
        self.assertEqual(self.meta().status_code, 404)

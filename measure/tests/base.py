import math
from datetime import date, timedelta

from django.contrib.auth.models import User
from django.core.cache import cache

from accounts.tests.fake import LoginMixin
from tracker.models import BingConnection, GscPageDay, GscQueryDay, GscSiteDay, Site

HOST = "https://shop.example"
START = date(2025, 9, 1)


class SiteMixin(LoginMixin):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.log_in_as("walker@example.com")
        self.me = User.objects.get(username="walker@example.com")
        self.conn = BingConnection.objects.create(owner=self.me, secret="x")
        self.site = Site.objects.create(name="Shop", domain="shop.example", gsc_property="sc-domain:shop.example",
                                        bing_conn=self.conn)

    def history(self, days, clicks=lambda n: 100, start=START):
        GscSiteDay.objects.bulk_create(
            GscSiteDay(site=self.site, date=start + timedelta(days=n), clicks=clicks(n), impressions=clicks(n) * 20,
                       position=5) for n in range(days))
        return start + timedelta(days=days - 1)

    def days(self, model, field, value, days, last, clicks=2, impressions=40, position=8):
        model.objects.bulk_create(
            model(site=self.site, date=last - timedelta(days=n), clicks=clicks, impressions=impressions,
                  position=position, **{field: value}) for n in range(days))

    def query(self, text, *args, **kwargs):
        self.days(GscQueryDay, "query", text, *args, **kwargs)

    def page(self, path, *args, **kwargs):
        self.days(GscPageDay, "page", HOST + path, *args, **kwargs)


def wave(n):
    # weekends are half, slow growth
    return round((100 + n / 2) * (0.5 if (START + timedelta(days=n)).weekday() > 4 else 1))


def seasons(n):
    return round(200 + 120 * math.sin(2 * math.pi * n / 364))

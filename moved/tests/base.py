import json
from datetime import date, timedelta
from urllib.parse import parse_qsl

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase

from moved import pairs
from tracker.models import (
    BingConnection, GscCountryDay, GscDeviceDay, GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay, Site,
)

DOMAIN = "moved.example"
HOME = f"https://{DOMAIN}"
LAST = date(2026, 11, 28)
DAY = timedelta(days=1)
SPAN = {"range": "custom", "start": "2026-11-01", "end": "2026-11-28", "cmp": "prev"}
# page, query, days ago, clicks, impressions, position
WEEKS = [
    ("/old", "blue shoes", (28, 130), 6, 100, 4),
    ("/old", "red shoes", (28, 130), 2, 40, 8),
    ("/old", "blue shoes", (24, 28), 2, 50, 6),
    ("/new", "blue shoes", (0, 26), 5, 90, 5),
    ("/new", "red shoes", (0, 20), 2, 50, 7),
    ("/guide/a", "shoe sizes", (0, 130), 3, 60, 3),
    ("/shop/first", "shoe shop", (40, 130), 4, 70, 9),
    ("/shop/b", "shoe shop", (0, 40), 4, 80, 8),
]


def url(path):
    return HOME + path


class Base(TestCase):
    domain = DOMAIN

    def setUp(self):
        super().setUp()
        cache.clear()
        self.ann = User.objects.create_user("ann", password="not-used-123")
        self.site = self.fill(self.domain, self.ann)
        self.client = Client()
        self.client.force_login(self.ann)

    def fill(self, domain, owner):
        conn = BingConnection.objects.create(owner=owner, secret="x")
        site = Site.objects.create(domain=domain, name=domain, gsc_property=f"sc-domain:{domain}", bing_conn=conn,
                                   bing_site_url=f"https://{domain}/")
        days = {}
        for path, query, (first, last), clicks, shown, position in WEEKS:
            for ago in range(first, last):
                days.setdefault(LAST - ago * DAY, []).append((f"https://{domain}{path}", query, clicks, shown, position))
        self.write(site, days)
        return site

    def write(self, site, days):
        def rows(model, field, pick):
            out = []
            for day, hits in days.items():
                sums = {}
                for hit in hits:
                    s = sums.setdefault(pick(hit), [0, 0, 0])
                    s[0], s[1], s[2] = s[0] + hit[2], s[1] + hit[3], s[2] + hit[3] * hit[4]
                for key, (clicks, shown, weight) in sums.items():
                    out.append(model(site=site, date=day, clicks=clicks, impressions=shown, position=weight / shown,
                                     **dict(zip(field, key))))
            model.objects.bulk_create(out)

        rows(GscSiteDay, (), lambda h: ())
        rows(GscPageDay, ("page",), lambda h: (h[0],))
        rows(GscQueryDay, ("query",), lambda h: (h[1],))
        rows(GscQueryPageDay, ("query", "page"), lambda h: (h[1], h[0]))
        rows(GscCountryDay, ("country",), lambda h: ("gbr" if h[4] < 7 else "usa",))
        rows(GscDeviceDay, ("device",), lambda h: ("MOBILE" if h[4] < 7 else "DESKTOP",))

    def move(self, *lines, site=None):
        with self.captureOnCommitCallbacks(execute=True):
            out = pairs.add(site or self.site, list(enumerate(lines, 1)))
        self.assertEqual(out["problems"], [])
        return out

    def get(self, path, domain=None, **params):
        path, _, query = path.partition("?")
        res = self.client.get(f"/api/s/{domain or self.domain}/{path}", {**SPAN, **dict(parse_qsl(query)), **params})
        self.assertEqual(res.status_code, 200, res.content[:300])
        return res.json()

    def send(self, method, path="redirects/", domain=None, client=None, **data):
        return getattr(client or self.client, method)(f"/api/s/{domain or self.domain}/{path}", json.dumps(data),
                                                      content_type="application/json")

    def pages(self, **params):
        rows = self.get("expand/pages/", per=500, **params)["rows"]
        return {r["label"]: r for r in rows}

    def clicks(self, **params):
        t = self.get("chart/", **params)["totals"]
        return t["cur"]["clicks"], t["prev"]["clicks"]

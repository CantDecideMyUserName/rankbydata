from datetime import date

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.http import QueryDict
from django.test import TestCase
from django.urls import reverse

from tracker.analytics.context import build_context
from tracker.analytics.opps import common
from tracker.analytics.state import parse_state
from tracker.api import opps as api_opps
from tracker.api.common import BadInput
from tracker.models import GscQueryDay, GscSiteDay, OppAction, Site

DOMAIN = "mypassdesk.example"
PAGES = {"striking": "striking", "cannibal": "cannibalization", "decay": "decay", "ctr": "ctr", "action": "action"}


class Base(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="Trail", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}")
        self.user = User.objects.create_user("tester", password="pw-test-123", is_staff=True)
        self.client.force_login(self.user)


class ModelTests(Base):
    def test_unique_per_site_kind_key(self):
        a = OppAction.objects.create(site=self.site, kind="striking", key="trail pass", status="done", user=self.user)
        self.assertEqual(a.key_hash, OppAction.hash_key("trail pass"))
        self.assertEqual(len(a.key_hash), 40)
        OppAction.objects.create(site=self.site, kind="ctr", key="trail pass", status="dismissed")
        with self.assertRaises(IntegrityError), transaction.atomic():
            OppAction.objects.create(site=self.site, kind="striking", key="trail pass", status="dismissed")


class PageTests(Base):
    def test_routes(self):
        self.assertEqual(reverse("rt:opps", args=[DOMAIN]), f"/s/{DOMAIN}/opportunities/")
        for rid, slug in PAGES.items():
            self.assertEqual(reverse(f"rt:opps_{rid}", args=[DOMAIN]), f"/s/{DOMAIN}/opportunities/{slug}/")
        self.assertEqual(reverse("rt:api:opps_striking", args=[DOMAIN]), f"/api/s/{DOMAIN}/opps/striking/")
        self.assertEqual(reverse("rt:api:opps_decay_heatmap", args=[DOMAIN]), f"/api/s/{DOMAIN}/opps/decay/heatmap/")
        self.assertEqual(reverse("rt:api:opps_action_item", args=[DOMAIN, 4]), f"/api/s/{DOMAIN}/opps/action/items/4/")

    def test_logged_out(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("rt:opps", args=[DOMAIN])).status_code, 302)
        for name in ("opps_striking", "opps_cannibal", "opps_decay", "opps_decay_heatmap", "opps_ctr", "opps_action",
                     "opps_action_lowvalue", "opps_action_items"):
            self.assertEqual(self.client.get(reverse(f"rt:api:{name}", args=[DOMAIN])).status_code, 401)


class HelperTests(Base):
    def ctx(self, qs=""):
        return build_context(self.site, parse_state(QueryDict(qs)), user=self.user)

    def test_paginate(self):
        rows, pg = common.paginate(list(range(250)), page=3, per=100)
        self.assertEqual(rows, list(range(200, 250)))
        self.assertEqual(pg, {"page": 3, "per": 100, "pages": 3, "total": 250})
        rows, pg = common.paginate([], page=9)
        self.assertEqual((rows, pg["page"], pg["pages"]), ([], 1, 1))

    def test_query_and_page_info(self):
        self.site.brand_keywords = "my pass"
        self.site.save()
        ctx = self.ctx()
        q = common.query_info(ctx, "my pass calc")
        self.assertTrue(q["branded"])
        self.assertEqual(q["filter"], "query:equals:my pass calc")
        self.assertFalse(common.query_info(ctx, "trail pass")["branded"])
        p = common.page_info(ctx, f"https://{DOMAIN}/calculators/x?a=1")
        self.assertEqual(p["label"], "/calculators/x?a=1")
        self.assertFalse(p["priority"])

    def test_run_envelope(self):
        GscSiteDay.objects.create(site=self.site, date=date(2026, 11, 13), clicks=5, impressions=50, position=4)
        GscQueryDay.objects.create(site=self.site, date=date(2026, 11, 13), query="a", clicks=5, impressions=50,
                                   position=4)
        ctx = self.ctx()

        def fn(data):
            src = common.need(ctx, "query", data)
            cur, _ = data.keyed(src, ("query",))
            return src, {"rows": sorted(cur)}

        out = common.run(ctx, "striking", fn)
        self.assertEqual(out["report"], "striking")
        self.assertNotIn("section", out)
        self.assertEqual((out["source"], out["rows"]), ("query_day", ["a"]))

        def gone(data):
            raise common.Unavailable("not_synced")

        out = common.run(ctx, "decay", gone)
        self.assertEqual(out["unavailable"]["code"], "not_synced")

    def test_api_params(self):
        qd = QueryDict("pmin=2.5&pmax=abc&sort=clicks&dir=asc&page=3&per=900&search=%20x%20")
        self.assertEqual(api_opps.decimal(qd, "pmin", 3, 1, 100), 2.5)
        self.assertEqual(api_opps.decimal(qd, "nope", 3, 1, 100), 3)
        with self.assertRaises(BadInput):
            api_opps.decimal(qd, "pmax", 10, 1, 100)
        self.assertEqual(api_opps.table_params(qd, ("clicks",)),
                         {"sort": "clicks", "desc": False, "search": "x", "page": 3, "per": 500})

    def test_stored(self):
        from tracker.models import GscQueryPageDay

        ctx = self.ctx()
        data = common.Data(ctx)
        with self.assertRaises(common.Unavailable):
            common.stored(data, "query_page_day", date(2026, 1, 1), date(2026, 11, 13))
        GscSiteDay.objects.create(site=self.site, date=date(2026, 2, 1), clicks=1, impressions=5, position=3)
        GscQueryPageDay.objects.create(site=self.site, date=date(2026, 3, 1), query="a", page="https://x/a",
                                       clicks=1, impressions=5, position=3)
        data = common.Data(self.ctx())
        self.assertEqual(common.stored(data, "query_page_day", date(2026, 1, 1), date(2026, 3, 1)), "query_page_day")
        self.assertEqual(data.warnings, ["Data starts on 1 Feb 2026.", "Query and page data starts on 1 Mar 2026."])
        self.assertEqual(common.stored(common.Data(self.ctx()), "page_day", date(2026, 2, 1), date(2026, 3, 1)),
                         "page_day")

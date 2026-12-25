from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase

from accounts.tests.fake import LoginMixin
from aisearch import report
from aisearch.models import AiCountryDay, AiDeviceDay
from aisearch.sync import FIRST_DAY
from tracker.models import (ContentGroup, GscCountryDay, GscDeviceDay, GscPageDay, GscSiteDay, GscTypePageDay, GscTypeSiteDay, Site,
                            SyncRun)

URL = "https://x.test"
WEB_START = FIRST_DAY - timedelta(days=30)
LAST = FIRST_DAY + timedelta(days=70)
# page: AI clicks, times shown, all Google clicks
PAGES = {"/a": (6, 60, 10), "/b": (2, 40, 4), "/c": (0, 100, 1)}
COUNTRIES = {"gbr": (7, 150, 12), "usa": (1, 50, 3)}
DEVICES = {"MOBILE": (5, 120, 6), "DESKTOP": (3, 80, 9)}


def days(start, end):
    return [start + timedelta(days=n) for n in range((end - start).days + 1)]


def web(site, start, end):
    for d in days(start, end):
        GscSiteDay.objects.create(site=site, date=d, clicks=15, impressions=900, position=5)
        for model, field, rows in ((GscPageDay, "page", PAGES), (GscCountryDay, "country", COUNTRIES),
                                   (GscDeviceDay, "device", DEVICES)):
            model.objects.bulk_create(
                model(site=site, date=d, clicks=g, impressions=300, position=5,
                      **{field: URL + k if field == "page" else k}) for k, (_, _, g) in rows.items())


def answers(site, start, end, times=1):
    for d in days(start, end):
        GscTypeSiteDay.objects.create(site=site, date=d, search_type="ai", clicks=8 * times, impressions=200)
        GscTypePageDay.objects.bulk_create(GscTypePageDay(
            site=site, date=d, search_type="ai", page=URL + k, clicks=c * times, impressions=i)
            for k, (c, i, _) in PAGES.items())
        for model, field, rows in ((AiCountryDay, "country", COUNTRIES), (AiDeviceDay, "device", DEVICES)):
            model.objects.bulk_create(model(site=site, date=d, clicks=c * times, impressions=i, **{field: k})
                                      for k, (c, i, _) in rows.items())


class Base(LoginMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("tester", password="pw-test-123", is_staff=True)
        cls.site = Site.objects.create(name="X", domain="x.test", gsc_property="sc-domain:x.test", brand_regex="xco")
        web(cls.site, WEB_START, LAST)
        answers(cls.site, FIRST_DAY, LAST)

    def setUp(self):
        super().setUp()
        cache.clear()
        self.client.force_login(self.user)
        self.live = mock.patch("tracker.sources.gsc_live.live_query", side_effect=AssertionError("live")).start()
        self.addCleanup(mock.patch.stopall)

    def get(self, path="", site=None, **params):
        r = self.client.get(f"/api/s/{(site or self.site).domain}/google-ai/{path}", {"range": "7d", **params})
        return r.status_code, r.json()

    def custom(self, start, end, **params):
        return self.get(range="custom", start=start.isoformat(), end=end.isoformat(), **params)[1]


class OverviewTests(Base):
    def test_share_takes_ai_clicks_out_of_all_google_clicks(self):
        code, r = self.get(cmp="prev")
        self.assertEqual((code, r["unavailable"], r["notice"], r["comparable"], r["live"]),
                         (200, None, None, True, False))
        cur = r["totals"]["cur"]
        self.assertEqual((cur["clicks"], cur["google_clicks"], cur["impressions"]), (56, 105, 1400))
        self.assertEqual((cur["share"], cur["ctr"], cur["position"]), (round(56 / 105, 4), 0.04, None))
        self.assertEqual(r["totals"]["change"]["clicks"]["abs"], 0)
        self.assertEqual(r["series"]["cur"]["clicks"], [8] * 7)
        self.assertEqual(r["series"]["cur"]["google_clicks"], [15] * 7)
        self.assertEqual(len(r["prev_buckets"]), 7)

    def test_weeks_and_months_add_up_to_the_total(self):
        for g in ("day", "week", "month"):
            _, r = self.get(range="28d", g=g)
            self.assertEqual(r["range"]["granularity"], g)
            self.assertEqual((sum(r["series"]["cur"]["clicks"]), sum(r["series"]["cur"]["google_clicks"])),
                             (28 * 8, 28 * 15), g)

    def test_comparison_before_the_first_day_shows_no_rise(self):
        start = FIRST_DAY + timedelta(days=3)
        r = self.custom(start, start + timedelta(days=13), cmp="prev")
        self.assertEqual((r["comparable"], r["totals"]["prev"], r["totals"]["change"], r["series"]["prev"]),
                         (False, None, None, None))
        self.assertEqual(r["totals"]["cur"]["clicks"], 14 * 8)
        self.assertEqual(r["notice"], "No earlier data to compare. Google shares these numbers from 18 May 2026.")
        _, p = self.get("pages/", range="custom", start=start.isoformat(),
                        end=(start + timedelta(days=13)).isoformat(), cmp="prev")
        self.assertEqual({(x["prev"], x["change"]) for x in p["rows"]}, {(None, None)})

    def test_days_before_the_first_day_do_not_thin_the_share(self):
        r = self.custom(FIRST_DAY - timedelta(days=10), FIRST_DAY + timedelta(days=9), cmp="prev")
        self.assertEqual((r["range"]["start"], r["range"]["days"]), (FIRST_DAY.isoformat(), 10))
        self.assertEqual((r["totals"]["cur"]["google_clicks"], r["totals"]["cur"]["share"]), (150, round(8 / 15, 4)))
        self.assertIsNone(r["totals"]["prev"])

    def test_only_dates_before_the_first_day(self):
        r = self.custom(FIRST_DAY - timedelta(days=20), FIRST_DAY - timedelta(days=5))
        self.assertEqual(r["unavailable"]["code"], "too_early")
        self.assertIn("18 May 2026", r["unavailable"]["message"])
        self.assertNotIn("totals", r)

    def test_late_ai_numbers_end_both_lines_on_the_same_day(self):
        GscTypeSiteDay.objects.filter(date__gt=LAST - timedelta(days=4)).delete()
        _, r = self.get()
        self.assertEqual(r["range"]["end"], (LAST - timedelta(days=4)).isoformat())
        self.assertEqual((r["totals"]["cur"]["clicks"], r["totals"]["cur"]["google_clicks"]), (56, 105))


class FilterTests(Base):
    def test_page_country_and_device(self):
        for f, clicks, google in ((f"page:equals:{URL}/a", 42, 70), ("page:contains:/b", 14, 28),
                                  ("country:include:gbr", 49, 84), ("device:include:DESKTOP", 21, 63)):
            _, r = self.get(f=f)
            self.assertEqual((r["totals"]["cur"]["clicks"], r["totals"]["cur"]["google_clicks"], r["live"]),
                             (clicks, google, False), f)

    def test_search_filters_say_why_they_do_not_work(self):
        for f in ("query:contains:tax", "brand:only", "pos:top10"):
            for path in ("", "pages/", "places/"):
                _, r = self.get(path, f=f)
                self.assertEqual(r["unavailable"], {
                    "code": "no_queries",
                    "message": "Google does not share queries for AI answers, so query filters do not work here."}, f)

    def test_two_filters_ask_google_for_both_numbers(self):
        def google(site, start, end, dims, filters=(), search_type="web", **kw):
            clicks = 4 if search_type == "ai" else 10
            keys = [start.isoformat() if d == "date" else f"{URL}/a" for d in dims]
            return [{"keys": keys, "clicks": clicks, "impressions": 100, "ctr": clicks / 100, "position": None}]

        self.live.side_effect = google
        for path in ("", "pages/"):
            _, r = self.get(path, f="country:include:gbr" if path else ["country:include:gbr", "page:contains:/a"])
            cur = r["rows"][0]["cur"] if path else r["totals"]["cur"]
            self.assertEqual((r["live"], cur["clicks"], cur["google_clicks"], cur["share"]), (True, 4, 10, 0.4), path)
        self.assertEqual({c.kwargs.get("search_type") or c.args[5] for c in self.live.call_args_list}, {"ai", "web"})

    def test_failed_live_answer_is_asked_again(self):
        bad = report.Unavailable("live_error", "Google did not answer.")
        with mock.patch.object(report.Report, "_live", side_effect=bad) as live:
            for _ in range(2):
                _, r = self.get("pages/", f="country:include:gbr")
                self.assertEqual((r["unavailable"]["code"], "rows" in r), ("live_error", False))
        self.assertEqual(live.call_count, 2)


class ListTests(Base):
    def test_pages_have_their_own_share_and_missed_clicks(self):
        _, r = self.get("pages/", cmp="prev")
        self.assertEqual([x["label"] for x in r["rows"]], ["/a", "/b", "/c"])
        a, b, c = r["rows"]
        self.assertEqual((a["cur"]["clicks"], a["cur"]["google_clicks"], a["cur"]["share"]), (42, 70, 0.6))
        self.assertEqual((a["filter"], a["cur"]["position"]), (f"page:equals:{URL}/a", None))
        # 700 shown at 4 percent
        self.assertEqual((r["average_ctr"], a["missed"], b["missed"], c["missed"]), (0.04, 0, 0, 28))

    def test_pages_of_a_starred_group_are_marked(self):
        ContentGroup.objects.create(site=self.site, name="A", priority=True,
                                    rules=[{"field": "page", "op": "contains", "value": "/a"}])
        _, r = self.get("pages/")
        self.assertEqual({x["label"]: x["priority"] for x in r["rows"]}, {"/a": True, "/b": False, "/c": False})

    def test_growing_and_new_pages(self):
        first = LAST - timedelta(days=6)
        GscTypePageDay.objects.filter(page=f"{URL}/a", date__lt=first).update(clicks=1)
        GscTypePageDay.objects.filter(page=f"{URL}/b", date__lt=first).delete()
        a, b, _ = self.get("pages/", cmp="prev")[1]["rows"]
        self.assertEqual((a["change"]["abs"], b["prev"]["clicks"], b["change"]["new"]), (35, 0, True))

    def test_long_list_keeps_as_many_pages_as_it_can(self):
        with mock.patch.object(report, "MAX_ROWS", 2):
            _, r = self.get("pages/")
        self.assertEqual(([x["label"] for x in r["rows"]], r["total_rows"]), (["/a", "/b"], 3))

    def test_countries_and_devices(self):
        _, r = self.get("places/")
        self.assertEqual([(x["label"], x["cur"]["clicks"], x["cur"]["google_clicks"]) for x in r["countries"]["rows"]],
                         [("United Kingdom", 49, 84), ("United States", 7, 21)])
        self.assertEqual([(x["key"], x["cur"]["share"]) for x in r["devices"]["rows"]],
                         [("MOBILE", round(5 / 6, 4)), ("DESKTOP", round(3 / 9, 4))])


class StateTests(Base):
    def test_not_connected_and_not_synced(self):
        for prop, code in (("", "not_connected"), ("sc-domain:new.test", "not_synced")):
            site = Site.objects.create(name=code, domain=f"{code}.test", gsc_property=prop)
            for path in ("", "pages/", "places/"):
                status, r = self.get(path, site)
                self.assertEqual((status, r["unavailable"]["code"], r["through"]), (200, code, None))

    def test_google_data_without_ai_numbers_yet(self):
        site = Site.objects.create(name="W", domain="w.test", gsc_property="sc-domain:w.test")
        web(site, LAST - timedelta(days=9), LAST)
        self.assertEqual(self.get(site=site)[1]["unavailable"]["code"], "not_synced")
        cache.clear()
        SyncRun.objects.create(site=site, source="gsc", dataset="ai", ok=True, start_date=FIRST_DAY, end_date=LAST)
        _, r = self.get(site=site, cmp="off")
        cur = r["totals"]["cur"]
        self.assertEqual((r["unavailable"], r["last"], cur["clicks"], cur["ctr"], cur["google_clicks"], cur["share"]),
                         (None, None, 0, None, 105, 0))


class AccessTests(Base):
    def test_login_and_another_person(self):
        self.client.logout()
        for path in ("", "pages/", "places/"):
            self.assertEqual(self.get(path)[0], 401, path)
        self.log_in_as("other@example.com")
        for path in ("", "pages/", "places/"):
            self.assertEqual(self.get(path)[0], 404, path)

    def test_only_reads(self):
        self.assertEqual(self.client.post("/api/s/x.test/google-ai/").status_code, 405)

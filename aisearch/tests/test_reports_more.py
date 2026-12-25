import csv
import io
from datetime import date

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from tracker.analytics import sections as S
from tracker.models import (
    ContentGroup, GscSiteDay, GscTypePageDay, GscTypeSiteDay, Keyword, SyncRun, TopicCluster,
)

from .world import A, DAY, LAST, OLD, ai, ctx, every, make_site, web

NO_SEARCHES = "Google does not share queries for AI answers."
RULE = [{"field": "page", "op": "contains", "value": "/shop/"}]


def pages(site, page, start, end, clicks):
    GscTypePageDay.objects.bulk_create(
        GscTypePageDay(site=site, date=d, search_type="ai", page=page, clicks=clicks, impressions=clicks * 10)
        for d in every(start, end))


class PageReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.site = make_site(brand_keywords="acme")
        web(cls.site, date(2026, 5, 1))
        ai(cls.site)
        week = LAST - 6 * DAY
        # A grows, OLD is gone, B is flat
        pages(cls.site, "https://x.test/new/one", week, LAST, 5)
        pages(cls.site, OLD, week - 7 * DAY, week - DAY, 4)
        GscTypePageDay.objects.filter(page=A, date__gte=week).update(clicks=6, impressions=60)

    def test_growing_and_decaying_pages(self):
        up = S.pages(ctx(self.site, "range=7d"), tab="growing")
        self.assertEqual([(r["label"], r["cur"]["clicks"], r["prev"]["clicks"]) for r in up["rows"]],
                         [("/new/one", 35, 0), ("/shop/a", 42, 14)])
        self.assertEqual(up["rows"][1]["change"]["pct"], 200.0)
        down = S.pages(ctx(self.site, "range=7d"), tab="decaying")
        self.assertEqual([(r["label"], r["cur"]["clicks"], r["prev"]["clicks"]) for r in down["rows"]],
                         [("/shop/old", 0, 28)])

    def test_new_pages_but_not_new_searches(self):
        out = S.new_rankings(ctx(self.site, "range=7d"), "pages")
        self.assertEqual([r["label"] for r in out["rows"]], ["/new/one"])
        out = S.new_rankings(ctx(self.site, "range=7d"), "queries")
        self.assertEqual(out["unavailable"], {"code": "non_web", "message": NO_SEARCHES})
        self.assertEqual(S.expand(ctx(self.site, "range=7d"), "new_pages")["total_rows"], 1)

    def test_other_types_still_have_no_new_pages(self):
        out = S.new_rankings(ctx(self.site, "range=7d&type=discover"), "pages")
        self.assertEqual(out["unavailable"]["code"], "non_web")

    def test_content_groups_use_page_rules(self):
        shop = ContentGroup.objects.create(site=self.site, name="Shop", rules=RULE)
        ContentGroup.objects.create(site=self.site, name="By search",
                                    rules=[{"field": "query", "op": "contains", "value": "a"}])
        out = S.groups(ctx(self.site, "range=7d"))
        self.assertEqual([(r["label"], r["cur"]["clicks"], r["prev"]["clicks"], r["cur"]["position"])
                          for r in out["rows"]], [("Shop", 42, 42, None)])
        self.assertIn("Groups with query rules need Web search data and were skipped.", out["warnings"])
        chart = S.chart(ctx(self.site, f"range=7d&f=group:{shop.pk}"))
        self.assertEqual((chart["source"], chart["totals"]["cur"]["clicks"]), ("type_page_day", 42))

    def test_searches_brand_topics_and_position_are_refused(self):
        TopicCluster.objects.create(site=self.site, name="T", rules=[{"field": "query", "op": "contains", "value": "a"}])
        Keyword.objects.create(site=self.site, text="a")
        c = ctx(self.site, "range=7d&f=country:include:gbr")
        for fn in (S.queries, S.clusters, S.branded, S.query_counting, S.tracked):
            self.assertEqual(fn(c)["unavailable"], {"code": "non_web", "message": NO_SEARCHES}, fn.__name__)
        for f in ("query:contains:a", "brand:only", "pos:top3", "preset:paa"):
            for fn in (S.chart, S.pages, S.countries, S.queries):
                gone = fn(ctx(self.site, f"range=7d&f={f}"))["unavailable"]
                self.assertEqual(gone["code"], "non_web_filter", f)
                self.assertTrue(gone["message"].startswith("Google does not share queries"), f)

    def test_position_is_null_never_zero(self):
        for metric in ("clicks", "position"):
            for fn in (S.pages, S.countries, S.devices, S.groups):
                for r in fn(ctx(self.site, "range=7d"), metric=metric)["rows"]:
                    self.assertEqual((r["cur"]["position"], r["prev"]["position"]), (None, None))
                    if metric == "position":
                        self.assertEqual(r["change"], {"abs": None, "pct": None, "better": None, "new": False})
        out = S.expand(ctx(self.site, "range=7d"), "pages", sort="position")
        self.assertEqual(out["total_rows"], 3)
        t = S.chart(ctx(self.site, "range=7d"))["totals"]
        self.assertEqual((t["cur"]["position"], t["prev"]["position"], t["change"]["position"]["abs"]), (None,) * 3)

    def test_downloads_leave_position_empty(self):
        self.client.force_login(User.objects.create_superuser("boss"))
        for section in ("pages", "countries", "devices", "groups", "chart", "new_pages"):
            url = reverse("rt:api:export", args=[self.site.domain, section])
            rows = list(csv.DictReader(io.StringIO(self.client.get(f"{url}?type=ai&range=7d").content.decode())))
            self.assertTrue(rows, section)
            self.assertEqual({r[k] for r in rows for k in ("Position", "Previous position")}, {""}, section)
        url = reverse("rt:api:export", args=[self.site.domain, "queries"])
        self.assertEqual(len(self.client.get(f"{url}?type=ai&range=7d").content.splitlines()), 1)


class FirstDayTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.site = make_site()
        web(cls.site, date(2026, 1, 1))
        ai(cls.site)

    def test_nothing_is_compared_with_days_google_does_not_have(self):
        # 18 May starts, 31 May is in June's comparison
        for q in ("range=custom&start=2026-06-01&end=2026-06-30", "range=6m", "range=28d&cmp=yoy",
                  "range=custom&start=2026-05-01&end=2026-06-30",
                  "range=custom&start=2026-05-01&end=2026-05-31&cmp=custom&cstart=2026-07-01&cend=2026-07-31"):
            c = ctx(self.site, q)
            out = S.chart(c)
            self.assertGreater(out["totals"]["cur"]["clicks"], 0)
            self.assertEqual((out["compare"], out["comparable"], out["totals"]["prev"], out["totals"]["change"],
                              out["series"]["prev"], out["prev_buckets"]), (None, False, None, None, None, None), q)
            for fn in (S.pages, S.countries, S.devices, S.groups):
                self.assertTrue(all(r["prev"] is None and r["change"] is None for r in fn(c)["rows"]), q)
            why = "The comparison period starts before the first day of data (18 May 2026)."
            up = S.pages(c, tab="growing")
            self.assertEqual((up["rows"], up["notice"]), ([], why))
            new = S.new_rankings(c, "pages")["unavailable"]
            self.assertEqual(new, {"code": "no_comparison", "message": why})

    def test_the_first_fair_comparison(self):
        # 18 May to 14 June is the first full month
        out = S.chart(ctx(self.site, "range=custom&start=2026-06-15&end=2026-07-12"))
        self.assertEqual((out["comparable"], out["compare"]["start"]), (True, "2026-05-18"))
        self.assertEqual(out["totals"]["change"]["clicks"]["pct"], 0.0)

    def test_no_comparison_asked(self):
        out = S.chart(ctx(self.site, "range=6m&cmp=off"))
        self.assertEqual((out["compare"], out["comparable"]), (None, None))
        self.assertEqual(S.pages(ctx(self.site, "range=6m&cmp=off"), tab="growing")["notice"], S.NO_COMPARISON)

    def test_web_keeps_its_comparison(self):
        out = S.chart(ctx(self.site, "type=web&range=6m"))
        self.assertEqual(out["compare"]["mode"], "prev")
        self.assertIs(out["comparable"], False)

    def test_custom_range_before_the_first_day(self):
        out = S.chart(ctx(self.site, "range=custom&start=2026-05-01&end=2026-05-20&cmp=off"))
        self.assertEqual(out["totals"]["cur"]["clicks"], 9)
        self.assertEqual(out["series"]["cur"]["clicks"], [None] * 17 + [3] * 3)
        self.assertIn("Data starts on 18 May 2026. Earlier days have no data.", out["warnings"])


class QuietSiteTests(TestCase):
    # Google may send no row for a day without AI answers
    @classmethod
    def setUpTestData(cls):
        cls.site = make_site()
        web(cls.site, date(2026, 5, 10))
        ai(cls.site, date(2026, 8, 1), date(2026, 8, 3))

    def read(self, start=date(2025, 8, 25), end=LAST):
        SyncRun.objects.create(site=self.site, source="gsc", dataset="ai", ok=True, start_date=start, end_date=end)

    def test_days_follow_web_once_ai_answers_were_read(self):
        c = ctx(self.site)
        self.assertEqual((c.earliest, c.through), (date(2026, 8, 1), date(2026, 8, 3)))
        self.read()
        c = ctx(self.site)
        self.assertEqual((c.earliest, c.through), (date(2026, 5, 18), LAST))
        out = S.chart(ctx(self.site, "range=7d"))
        self.assertEqual((out["series"]["cur"]["clicks"], out["comparable"]), ([0] * 7, True))
        out = S.chart(ctx(self.site, "range=custom&start=2026-07-15&end=2026-08-14"))
        self.assertEqual((out["totals"]["cur"]["clicks"], out["totals"]["prev"]["clicks"], out["comparable"]), (9, 0, True))

    def test_never_past_the_last_read_or_before_web(self):
        self.read(end=date(2026, 9, 1))
        GscSiteDay.objects.filter(date__lt=date(2026, 7, 1)).delete()
        c = ctx(self.site)
        self.assertEqual((c.earliest, c.through), (date(2026, 7, 1), date(2026, 9, 1)))

    def test_a_site_without_ai_answers(self):
        GscTypeSiteDay.objects.all().delete()
        self.read()
        c = ctx(self.site)
        self.assertIsNone(c.earliest)
        self.assertEqual(S.chart(c)["totals"]["cur"]["clicks"], 0)
        self.assertEqual(S.pages(c)["rows"], [])
        self.assertEqual({t["id"]: t["has_data"] for t in S.meta(c)["search_types"]}["ai"], False)

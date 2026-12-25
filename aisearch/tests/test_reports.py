from datetime import date
from unittest import mock

from django.test import TestCase

from tracker.analytics import sections as S
from tracker.models import GscTypeSiteDay
from tracker.sources import creds, gsc, gsc_live

from .world import A, B, ai, ctx, make_site, web

TWO = ("clicks", "impressions")


def two(row):
    return tuple(row[k] for k in TWO)


class PlaceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.site = make_site()
        web(cls.site, date(2026, 5, 1))
        ai(cls.site)
        # other types stay out
        GscTypeSiteDay.objects.create(site=cls.site, date=date(2026, 12, 1), search_type="image", clicks=99,
                                      impressions=99, position=1)

    def test_countries_and_devices_come_from_their_own_tables(self):
        for fn, source, first, second in ((S.countries, "ai_country_day", "gbr", "usa"),
                                          (S.devices, "ai_device_day", "MOBILE", "DESKTOP")):
            out = fn(ctx(self.site, "range=7d"))
            self.assertEqual((out["source"], out["unavailable"], out["live"]), (source, None, False))
            self.assertEqual([(r["key"], *two(r["cur"])) for r in out["rows"]], [(first, 14, 140), (second, 7, 70)])
            self.assertEqual([two(r["prev"]) for r in out["rows"]], [(14, 140), (7, 70)])
            self.assertEqual({r[w]["position"] for r in out["rows"] for w in ("cur", "prev")}, {None})

    def test_one_place_filter_uses_its_own_table(self):
        for f, source in (("country:include:gbr", "ai_country_day"), ("country:exclude:usa", "ai_country_day"),
                          ("device:include:MOBILE", "ai_device_day")):
            out = S.chart(ctx(self.site, f"range=7d&f={f}"))
            self.assertEqual((out["source"], two(out["totals"]["cur"])), (source, (14, 140)), f)
            self.assertEqual(out["series"]["cur"]["clicks"], [2] * 7)
            self.assertEqual(out["series"]["cur"]["position"], [None] * 7)
            self.assertIsNone(out["totals"]["cur"]["position"])

    def test_page_filter_uses_the_page_table(self):
        out = S.chart(ctx(self.site, f"range=7d&f=page:equals:{B}"))
        self.assertEqual((out["source"], two(out["totals"]["cur"])), ("type_page_day", (7, 70)))
        self.assertEqual([r["url"] for r in S.pages(ctx(self.site, "f=page:contains:shop"))["rows"]], [A])


class LiveTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.site = make_site()
        web(cls.site, date(2026, 5, 1))
        ai(cls.site)

    def setUp(self):
        for p in (mock.patch.object(gsc_live, "live_earliest", lambda today=None: date(2026, 6, 1)),
                  mock.patch.object(creds, "use_site")):
            p.start()
            self.addCleanup(p.stop)

    # Google sends no position here
    def google(self, rows):
        def answer(url, body, **kw):
            return {"rows": [] if body["startRow"] else
                    [{"keys": [k[d] for d in body["dimensions"]], "clicks": 4, "impressions": 40, "ctr": .1} for k in rows]}
        return mock.patch.object(gsc, "post", side_effect=answer)

    def test_mixed_filters_ask_google_for_ai_answers_only(self):
        row = {"page": A, "country": "GBR", "device": "MOBILE", "date": "2026-12-09"}
        cases = ((S.chart, "f=country:include:gbr&f=device:include:MOBILE", ["date"]),
                 (S.pages, "f=country:include:gbr", ["page"]), (S.countries, f"f=page:equals:{A}", ["country"]),
                 (S.devices, "f=country:include:gbr", ["device"]))
        for fn, q, dims in cases:
            with self.google([row]) as post:
                out = fn(ctx(self.site, f"range=7d&{q}"))
            asked = [c.args[1] for c in post.call_args_list]
            self.assertEqual((out["source"], out["live"], out["unavailable"]), ("live", True, None), q)
            self.assertEqual({(b["scope"], b["type"], tuple(b["dimensions"])) for b in asked},
                             {("generativeAi", "web", tuple(dims))})
            cur = out["totals"]["cur"] if fn is S.chart else out["rows"][0]["cur"]
            self.assertEqual((*two(cur), cur["position"]), (4, 40, None))

    def test_web_and_ai_answers_are_kept_apart(self):
        row = {"country": "gbr", "page": A}
        q = f"range=7d&cmp=off&f=page:equals:{A}"
        with self.google([row]) as post:
            for _ in range(2):
                S.countries(ctx(self.site, q))
            self.assertEqual(post.call_count, 1)
            S.countries(ctx(self.site, f"{q}&type=web"))
        self.assertEqual(["scope" in c.args[1] for c in post.call_args_list], [True, False])

    def test_never_asks_for_days_before_the_first_one(self):
        with mock.patch.object(gsc_live, "live_earliest", lambda today=None: date(2026, 1, 1)), \
                self.google([{"country": "gbr"}]) as post:
            q = f"range=custom&cmp=off&f=page:equals:{A}"
            out = S.countries(ctx(self.site, f"{q}&start=2025-02-01&end=2026-06-30"))
            self.assertEqual((out["unavailable"], out["rows"][0]["cur"]["clicks"]), (None, 4))
            self.assertEqual([c.args[1]["startDate"] for c in post.call_args_list], ["2026-05-18"])
            out = S.countries(ctx(self.site, f"{q}&start=2026-04-01&end=2026-05-10"))
            self.assertEqual((out["unavailable"], out["rows"], post.call_count), (None, [], 1))

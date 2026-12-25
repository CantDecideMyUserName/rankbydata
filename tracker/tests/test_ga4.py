import csv
import io
import json
from datetime import date, timedelta
from unittest import mock
from urllib.parse import urlencode

from django.contrib.auth.models import User
from django.core.cache import cache
from django.http import QueryDict
from django.test import TestCase
from django.urls import reverse

from tracker import sync_ga4
from tracker.analytics.errors import StateError
from tracker.analytics.ga4 import context, sections, state
from tracker.analytics.ga4 import filters as gfilters
from tracker.models import (
    ContentGroup, Ga4CountryDay, Ga4DeviceDay, Ga4EventDay, Ga4NotFoundDay, Ga4PageDay, Ga4SiteDay, Ga4SourceDay,
    LiveCache, SavedFilter, Site, SyncRun,
)
from tracker.sources import ga4 as ga4src

DOMAIN = "mypassdesk.example"
THROUGH = date(2026, 11, 13)
CUR_START = date(2026, 11, 7)
TOTALS = {"cur": [690, 345, 14, 73.5, 600], "prev": [550, 270, 7, 0, 480]}


class FakeGA4:
    def __init__(self):
        self.calls = []
        self.replies = {}
        self.error = None

    def __call__(self, url, body, **kw):
        self.calls.append((url, body))
        if self.error:
            raise self.error
        if url.endswith(":batchRunReports"):
            return {"reports": [self.report(r) for r in body["requests"]]}
        return self.report(body)

    def report(self, body):
        dims = tuple(d["name"] for d in body.get("dimensions", []))
        ranges = body["dateRanges"]
        multi = len(ranges) > 1
        heads = [{"name": d} for d in dims] + ([{"name": "dateRange"}] if multi else [])
        fn = self.replies.get(dims)
        rows = []
        for n, r in enumerate(ranges):
            name = r.get("name", f"date_range_{n}")
            for dv, mv in (fn(name, r, body) if fn else []):
                vals = list(dv) + ([name] if multi else [])
                rows.append({"dimensionValues": [{"value": str(v)} for v in vals],
                             "metricValues": [{"value": str(m)} for m in mv]})
        return {"dimensionHeaders": heads, "rows": rows, "rowCount": len(rows)}

    def live_bodies(self):
        return [b for u, b in self.calls if u.endswith(":runReport")]


def seed(site):
    pages, sources, sites, countries, devices, events = [], [], [], [], [], []
    d = date(2026, 10, 17)
    while d <= THROUGH:
        cur = d >= CUR_START
        sites.append(Ga4SiteDay(site=site, date=d, sessions=100 if cur else 80, engaged=50 if cur else 40,
                                key_events=2 if cur else 1, revenue=10.5 if cur else 0, users=90 if cur else 70,
                                views=150))
        for page, ch, s, e, k, r in (("/calculators/a", "Organic Search", 60, 30, 2, 10.5),
                                     ("/blog/b", "Direct", 40, 20, 0, 0)):
            pages.append(Ga4PageDay(site=site, date=d, page=page, channel=ch, sessions=s if cur else s - 10,
                                    engaged=e, key_events=k if cur else k / 2, views=s, revenue=r if cur else 0,
                                    users=s - 5))
        for src, med, s in (("google", "organic", 60), ("(direct)", "(none)", 35), ("chatgpt.com", "referral", 5)):
            sources.append(Ga4SourceDay(site=site, date=d, source=src, medium=med,
                                        sessions=s if cur else {60: 50, 35: 28, 5: 2}[s], engaged=s // 2,
                                        key_events=2 if src == "google" and cur else 0, revenue=0, users=s))
        for c, s in (("GB", 90), ("US", 10)):
            countries.append(Ga4CountryDay(site=site, date=d, country=c, sessions=s if cur else s * 4 // 5,
                                           engaged=s // 2, key_events=0, revenue=0, users=s))
        for dev, s in (("desktop", 70), ("mobile", 30)):
            devices.append(Ga4DeviceDay(site=site, date=d, device=dev, sessions=s if cur else s * 4 // 5,
                                        engaged=s // 2, key_events=0, revenue=0, users=s))
        events.append(Ga4EventDay(site=site, date=d, event_name="generate_lead", is_key_event=True,
                                  event_count=2 if cur else 1, users=2))
        events.append(Ga4EventDay(site=site, date=d, event_name="page_view", is_key_event=False,
                                  event_count=300 if cur else 240, users=90))
        if cur:
            Ga4NotFoundDay.objects.create(site=site, date=d, page_path="/ghost", page_title="Page not found",
                                          source_medium="chatgpt.com / referral", sessions=1, views=1)
            Ga4NotFoundDay.objects.create(site=site, date=d, page_path="/ghost", page_title="Page not found",
                                          source_medium="google / organic", sessions=1, views=2)
            Ga4NotFoundDay.objects.create(site=site, date=d, page_path="/old", page_title="404 | Site",
                                          source_medium="(direct) / (none)", sessions=0, views=1)
        d += timedelta(days=1)
    for model, objs in ((Ga4PageDay, pages), (Ga4SourceDay, sources), (Ga4SiteDay, sites),
                        (Ga4CountryDay, countries), (Ga4DeviceDay, devices), (Ga4EventDay, events)):
        model.objects.bulk_create(objs)
    # newest day still filling
    Ga4SiteDay.objects.create(site=site, date=THROUGH + timedelta(days=1), sessions=9, engaged=4, key_events=0,
                              revenue=0, users=9, views=12)


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.site = Site.objects.create(name="Trail", domain=DOMAIN, ga4_property="properties/1")
        cls.user = User.objects.create_user("tester", password="pw-test-123", is_staff=True)
        seed(cls.site)

    def setUp(self):
        cache.clear()
        self.fake = FakeGA4()
        self.fake.replies[()] = lambda name, r, body: [((), TOTALS[name])]
        patcher = mock.patch("tracker.sources.google.post", self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def ctx(self, q="range=7d", site=None):
        st = state.parse_state(QueryDict(q))
        return context.build_context(site or self.site, st, user=self.user)


class StateTests(TestCase):
    def test_parse_filters(self):
        f = state.parse_filter("page:equals:https://mypassdesk.example/a/b?x=1")
        self.assertEqual((f.value, f.raw), ("/a/b?x=1", "page:equals:/a/b?x=1"))
        self.assertEqual(state.parse_filter("page:regex:^https?://[^/]+/a").value, "^https?://[^/]+/a")
        f = state.parse_filter("country:include:gbr,US")
        self.assertEqual((f.value, f.raw), (("GB", "US"), "country:include:GB,US"))
        self.assertEqual(state.parse_filter("device:exclude:MOBILE").value, ("mobile",))
        self.assertEqual(state.parse_filter("event:include:generate_lead,page_view").value,
                         ("generate_lead", "page_view"))
        self.assertEqual(state.parse_filter("source:any:google / organic\nbing / organic").value,
                         ("google / organic", "bing / organic"))
        for raw in ("preset:organic", "preset:llm", "preset:referral", "preset:social", "seo", "priority", "group:3"):
            self.assertIsNotNone(state.parse_filter(raw), raw)
        bad = ("preset:paa", "seo:1", "country:include:xx1", "query:contains:x", "event:maybe:x", "page:contains:")
        for raw in bad:
            self.assertIsNone(state.parse_filter(raw), raw)

    def test_google_filters_are_dropped_with_label(self):
        st = state.parse_state(QueryDict("f=query:contains:ltd&f=page:contains:/a&f=pos:top10&f=nonsense"))
        self.assertEqual([f.raw for f in st.filters], ["page:contains:/a"])
        self.assertIn("Filter ignored on GA4: Query contains ltd", st.warnings)
        self.assertIn("Filter ignored on GA4: Top 10", st.warnings)
        self.assertIn("Filter ignored: nonsense", st.warnings)

    def test_metrics_and_canonical_query(self):
        st = state.parse_state(QueryDict("m=clicks&type=image"))
        self.assertEqual(st.metrics, ("sessions",))
        self.assertEqual(state.state_to_query(st), "")
        st = state.parse_state(QueryDict("m=sessions,users,event_count&f=country:include:gbr"))
        self.assertEqual(st.metrics, ("sessions", "users"))
        self.assertEqual(state.state_to_query(st), "m=sessions%2Cusers&f=country%3Ainclude%3AGB")
        self.assertIn("event_count", state.METRICS)


class EngineTests(Base):
    def test_chart_totals_match_ga4_and_series_from_site_day(self):
        out = sections.chart(self.ctx("range=7d&m=sessions,users"))
        self.assertIsNone(out["unavailable"])
        self.assertEqual(out["source"], "site_day")
        self.assertEqual(out["totals_source"], "live")
        self.assertEqual(out["totals"]["cur"]["sessions"], 690)
        self.assertEqual(out["totals"]["cur"]["key_events"], 14)
        self.assertEqual(out["totals"]["cur"]["users"], 600)
        self.assertEqual(out["totals"]["change"]["sessions"]["abs"], 140)
        self.assertEqual(out["series"]["cur"]["sessions"], [100] * 7)
        self.assertEqual(out["series"]["cur"]["users"], [90] * 7)
        self.assertEqual(out["series"]["prev"]["sessions"], [80] * 7)
        self.assertFalse(out["live"])
        body = self.fake.live_bodies()[0]
        self.assertEqual(body["dimensions"], [])
        self.assertEqual([r["name"] for r in body["dateRanges"]], ["cur", "prev"])
        self.assertNotIn("dimensionFilter", body)

    def two_filter_days(self, dims):
        # GA4 lists every date under both ranges
        def rows(name, r, body):
            out = []
            for n in range(14):
                d = date(2026, 10, 31) + timedelta(days=n)
                inside = r["startDate"] <= d.isoformat() <= r["endDate"]
                v = (30 if name == "cur" else 20) if inside else 0
                out.append(([d.strftime("%Y%m%d"), "chatgpt.com"][:len(dims)], [v, v, 0, 0, v]))
            return out

        self.fake.replies[dims] = rows

    def test_two_filters_keep_the_earlier_period(self):
        self.two_filter_days(("date",))
        out = sections.chart(self.ctx("range=7d&f=source:contains:chatgpt&f=device:include:mobile"))
        self.assertEqual(out["source"], "live")
        self.assertEqual(out["series"]["cur"]["sessions"], [30] * 7)
        self.assertEqual(out["series"]["prev"]["sessions"], [20] * 7)

    def test_two_filters_keep_the_earlier_ai_period(self):
        self.two_filter_days(("date", "sessionSource"))
        out = sections.ai(self.ctx("range=7d&f=source:contains:chatgpt&f=device:include:mobile"))
        self.assertEqual((out["totals"]["cur"]["total"], out["totals"]["prev"]["total"]), (210, 140))

    def test_ai_overlapping_periods_count_days_once(self):
        out = sections.ai(self.ctx("range=custom&start=2026-11-07&end=2026-11-13&cmp=custom"
                                   "&cstart=2026-11-01&cend=2026-11-10"))
        self.assertEqual(out["totals"]["cur"]["total"], 35)

    def test_chart_falls_back_to_sum_of_days(self):
        self.fake.error = RuntimeError("500 boom")
        out = sections.chart(self.ctx())
        self.assertIsNone(out["unavailable"])
        self.assertEqual(out["totals"]["cur"]["sessions"], 700)
        self.assertIsNone(out["totals"]["cur"]["users"])
        self.assertIn(sections.TOTALS_FAIL, out["warnings"])

    def test_week_users_warning(self):
        out = sections.chart(self.ctx("range=custom&start=2026-10-19&end=2026-11-13&g=week&m=users"))
        self.assertEqual(out["range"]["granularity"], "week")
        self.assertTrue(all(v is None for v in out["series"]["cur"]["users"]))
        self.assertIn(sections.USERS_DAY, out["warnings"])

    def test_organic_preset_uses_source_table(self):
        out = sections.chart(self.ctx("range=7d&f=preset:organic"))
        self.assertEqual(out["source"], "source_day")
        stored = sum(Ga4SourceDay.objects.filter(site=self.site, medium="organic", date__gte=CUR_START)
                     .values_list("sessions", flat=True))
        self.assertEqual(sum(out["series"]["cur"]["sessions"]), stored)
        flt = self.fake.live_bodies()[0]["dimensionFilter"]
        self.assertEqual(flt["filter"]["fieldName"], "sessionMedium")
        self.assertEqual(flt["filter"]["stringFilter"]["value"], "organic")

    def test_organic_on_landing_pages_uses_channel(self):
        out = sections.pages(self.ctx("range=7d&f=preset:organic"))
        self.assertEqual(out["source"], "page_day")
        self.assertEqual([r["key"] for r in out["rows"]], ["/calculators/a"])
        self.assertIn(sections.CHANNEL_NOTES["preset:organic"], out["warnings"])

    def test_pages(self):
        out = sections.pages(self.ctx())
        self.assertEqual(out["source"], "page_day")
        row = out["rows"][0]
        self.assertEqual(row["key"], "/calculators/a")
        self.assertEqual(row["url"], f"https://{DOMAIN}/calculators/a")
        self.assertEqual(row["filter"], "page:equals:/calculators/a")
        self.assertEqual(row["cur"]["sessions"], 420)
        self.assertEqual(row["cur"]["eng_rate"], 0.5)
        self.assertEqual(row["cur"]["revenue"], 73.5)
        self.assertIsNone(row["cur"]["users"])
        self.assertEqual(row["change"]["abs"], 70)

    def test_empty_and_not_set_pages(self):
        for page, n in (("", 3), ("(not set)", 5)):
            Ga4PageDay.objects.create(site=self.site, date=THROUGH, page=page, channel="Direct", sessions=n,
                                      engaged=1, key_events=0, views=n)
        rows = {r["key"]: r for r in sections.pages(self.ctx())["rows"]}
        self.assertEqual((rows[""]["label"], rows[""]["filter"]), ("(no path)", "page:regex:^$"))
        self.assertIsNone(rows["(not set)"]["url"])
        out = sections.pages(self.ctx("range=7d&f=page:regex:^$"))
        self.assertEqual([r["key"] for r in out["rows"]], [""])
        g = ContentGroup.objects.create(site=self.site, name="Not blog",
                                        rules=[{"field": "page", "op": "not_contains", "value": "/blog/"}])
        out = sections.pages(self.ctx(f"range=7d&f=group:{g.id}"))
        self.assertEqual([r["key"] for r in out["rows"]], ["/calculators/a"])

    def test_auto_groups_use_path_filters(self):
        out = sections.groups(self.ctx())
        labels = {r["label"]: r for r in out["rows"]}
        self.assertEqual(set(labels), {"/calculators/", "/blog/"})
        self.assertTrue(labels["/blog/"]["auto"])
        f = labels["/calculators/"]["filter"]
        self.assertEqual(f, "page:regex:^/calculators(/|$)")
        page = sections.pages(self.ctx("range=7d&f=" + f))
        self.assertEqual([r["key"] for r in page["rows"]], ["/calculators/a"])

    def test_content_groups_match_full_urls(self):
        g = ContentGroup.objects.create(site=self.site, name="Blog", priority=True,
                                        rules=[{"field": "page", "op": "regex", "value": r"^https://[^/]+/blog/"}])
        out = sections.groups(self.ctx())
        self.assertEqual([(r["label"], r["cur"]["sessions"]) for r in out["rows"]], [("Blog", 280)])
        chart = sections.chart(self.ctx(f"range=7d&f=group:{g.id}"))
        self.assertEqual(chart["source"], "page_day")
        self.assertEqual(chart["totals"]["cur"]["sessions"], 280)

    def test_group_with_query_rules_only_is_an_error(self):
        g = ContentGroup.objects.create(site=self.site, name="Q",
                                        rules=[{"field": "query", "op": "contains", "value": "x"}])
        with self.assertRaises(StateError) as e:
            self.ctx(f"range=7d&f=group:{g.id}")
        self.assertEqual(e.exception.raw, f"group:{g.id}")

    def test_sources_countries_devices(self):
        src = sections.sources(self.ctx())
        ai = next(r for r in src["rows"] if r["key"] == "chatgpt.com / referral")
        self.assertTrue(ai["ai"])
        self.assertEqual(ai["group"], "AI")
        self.assertEqual(ai["filter"], "source:equals:chatgpt.com / referral")
        c = sections.countries(self.ctx())["rows"][0]
        self.assertEqual((c["key"], c["label"], c["iso2"], c["filter"]),
                         ("GB", "United Kingdom", "gb", "country:include:GB"))
        d = sections.devices(self.ctx())["rows"][0]
        self.assertEqual((d["label"], d["filter"]), ("Desktop", "device:include:desktop"))

    def test_events_key_only_with_live_users(self):
        self.fake.replies[("eventName", "isKeyEvent")] = lambda name, r, body: [(("generate_lead", "true"), [14, 9])]
        out = sections.events(self.ctx())
        self.assertEqual(out["source"], "event_day")
        self.assertEqual([r["key"] for r in out["rows"]], ["generate_lead"])
        row = out["rows"][0]
        self.assertEqual(row["cur"], {"event_count": 14, "users": 9})
        self.assertTrue(row["is_key_event"])
        flt = self.fake.live_bodies()[-1]["dimensionFilter"]
        self.assertEqual(flt["filter"]["fieldName"], "isKeyEvent")
        out = sections.events(self.ctx(), key_only=False)
        self.assertEqual([r["key"] for r in out["rows"]], ["page_view", "generate_lead"])

    def test_event_filter_goes_live(self):
        self.fake.replies[("date",)] = lambda name, r, body: [(("20261110",), [3, 3, 3, 0, 3])] if name == "cur" else []
        out = sections.chart(self.ctx("range=7d&f=event:include:generate_lead"))
        self.assertEqual(out["source"], "live")
        self.assertTrue(out["live"])
        self.assertEqual(out["series"]["cur"]["sessions"][3], 3)
        self.assertEqual(out["series"]["cur"]["sessions"][0], 0)
        body = next(b for b in self.fake.live_bodies() if b["dimensions"])
        self.assertEqual(body["dimensionFilter"]["filter"]["inListFilter"]["values"], ["generate_lead"])

    def test_notfound_marks_ai_visits(self):
        out = sections.notfound(self.ctx())
        rows = {r["key"]: r for r in out["rows"]}
        ghost = rows["/ghost"]
        self.assertEqual(ghost["cur"], {"sessions": 14, "views": 21})
        self.assertTrue(ghost["ai"])
        self.assertEqual((ghost["group"], ghost["ai_sessions"], ghost["title"]), ("chatgpt.com", 7, "Page not found"))
        self.assertFalse(rows["/old"]["ai"])
        self.assertEqual(rows["/old"]["source_medium"], "(direct) / (none)")

    def test_notfound_empty_state(self):
        other = Site.objects.create(name="O", domain="o.test", ga4_property="properties/2")
        SyncRun.objects.create(site=other, source="ga4", dataset="notfound", ok=True)
        out = sections.notfound(self.ctx(site=other))
        self.assertIsNone(out["unavailable"])
        self.assertEqual(out["rows"], [])

    def test_ai_section(self):
        out = sections.ai(self.ctx())
        self.assertEqual(out["totals"]["cur"]["chatgpt"], 35)
        self.assertEqual(out["totals"]["cur"]["total"], 35)
        self.assertEqual(out["totals"]["cur"]["all"], 700)
        self.assertEqual(out["share"]["cur"], 0.05)
        self.assertEqual([a["id"] for a in out["assistants"]], ["chatgpt"])
        self.assertEqual(out["change"]["total"]["abs"], 21)

    def test_country_filter_sends_live_pages(self):
        self.fake.replies[("landingPage",)] = lambda name, r, body: [(("/calculators/a",), [50, 25, 1, 0, 40])]
        out = sections.pages(self.ctx("range=7d&f=country:include:GB"))
        self.assertEqual(out["source"], "live")
        self.assertEqual(out["rows"][0]["cur"]["users"], 40)
        body = next(b for b in self.fake.live_bodies() if b["dimensions"])
        self.assertEqual(body["dimensionFilter"]["filter"]["fieldName"], "countryId")
        self.assertEqual(body["dimensionFilter"]["filter"]["inListFilter"]["values"], ["GB"])

    def test_python_filters_add_dims(self):
        g = ContentGroup.objects.create(site=self.site, name="Calc",
                                        rules=[{"field": "page", "op": "contains", "value": "/calculators/"}])
        self.fake.replies[("countryId", "landingPage")] = lambda name, r, body: [
            (("GB", "/calculators/a"), [40, 20, 0, 0, 30]), (("GB", "/blog/b"), [9, 4, 0, 0, 9])]
        out = sections.countries(self.ctx(f"range=7d&f=group:{g.id}&f=device:include:mobile"))
        self.assertEqual(out["rows"][0]["cur"]["sessions"], 40)
        body = next(b for b in self.fake.live_bodies() if b["dimensions"])
        self.assertEqual([d["name"] for d in body["dimensions"]], ["countryId", "landingPage"])

    def test_quota_error(self):
        self.fake.error = RuntimeError('429 {"error": {"status": "RESOURCE_EXHAUSTED"}}')
        out = sections.devices(self.ctx("range=7d&f=country:include:GB"))
        self.assertEqual(out["unavailable"], {"code": "live_error", "message": ga4src.QUOTA_MSG})

    def test_live_cache(self):
        self.fake.replies[("deviceCategory",)] = lambda name, r, body: [(("mobile",), [5, 2, 0, 0, 5])]
        for _ in range(2):
            sections.devices(self.ctx("range=7d&f=country:include:GB"))
        bodies = [b for b in self.fake.live_bodies() if b["dimensions"]]
        self.assertEqual(len(bodies), 1)
        self.assertEqual(LiveCache.objects.count(), 1)

    def test_not_connected(self):
        other = Site.objects.create(name="N", domain="n.test")
        out = sections.chart(self.ctx(site=other))
        self.assertEqual(out["unavailable"]["code"], "not_connected")
        self.assertEqual(out["unavailable"]["message"], "Connect Google Analytics under Account, Connections.")
        self.assertEqual(self.fake.calls, [])

    def test_growing_and_decaying(self):
        grow = sections.pages(self.ctx(), tab="growing")
        self.assertEqual([r["key"] for r in grow["rows"]], ["/blog/b", "/calculators/a"])
        decay = sections.pages(self.ctx(), tab="decaying")
        self.assertEqual(decay["rows"], [])
        off = sections.pages(self.ctx("range=7d&cmp=off"), tab="growing")
        self.assertEqual(off["notice"], sections.NO_COMPARISON)

    def test_newest_day_is_left_out(self):
        self.assertEqual(context.data_bounds(self.site)[1], THROUGH)
        self.assertEqual(self.ctx("range=1d").range.end, THROUGH)

    def test_page_regex_on_full_url_stays_in_python(self):
        self.assertTrue(gfilters.path_anchored("^/calculators/"))
        self.assertTrue(gfilters.path_anchored("^/(blog|news)/"))
        self.assertFalse(gfilters.path_anchored("^/blog|calc"))
        self.assertFalse(gfilters.path_anchored(r"co\.uk/calculators/"))
        rx = urlencode({"f": r"page:regex:co\.uk/calculators/"})
        stored = sections.pages(self.ctx(f"range=7d&cmp=off&{rx}"))
        self.assertEqual(stored["source"], "page_day")
        self.fake.replies[("landingPage",)] = lambda name, r, body: [
            (("/calculators/a",), [50, 25, 1, 0, 40]), (("/blog/b",), [9, 4, 0, 0, 9])]
        live = sections.pages(self.ctx(f"range=7d&cmp=off&{rx}&f=device:include:desktop"))
        self.assertEqual(live["source"], "live")
        self.assertEqual([r["key"] for r in live["rows"]], [r["key"] for r in stored["rows"]])
        body = next(b for b in self.fake.live_bodies() if b["dimensions"])
        self.assertEqual(body["dimensionFilter"]["filter"]["fieldName"], "deviceCategory")
        out = sections.chart(self.ctx(f"range=7d&cmp=off&{rx}"))
        self.assertEqual(out["totals_source"], "page_day")
        self.assertEqual(out["totals"]["cur"]["sessions"], sum(out["series"]["cur"]["sessions"]))
        path = sections.pages(self.ctx("range=7d&cmp=off&f=page:regex:^/calculators/&f=device:include:desktop"))
        body = [b for b in self.fake.live_bodies() if b["dimensions"]][-1]
        names = [e["filter"]["fieldName"] for e in body["dimensionFilter"]["andGroup"]["expressions"]]
        self.assertEqual(sorted(names), ["deviceCategory", "landingPage"])
        self.assertEqual(path["source"], "live")

    def test_users_with_filter_warns_on_day_chart(self):
        out = sections.chart(self.ctx("range=7d&m=sessions,users&f=preset:organic"))
        self.assertTrue(all(v is None for v in out["series"]["cur"]["users"]))
        self.assertIn(sections.USERS_FILTER, out["warnings"])
        out = sections.chart(self.ctx("range=7d&m=sessions,users"))
        self.assertNotIn(sections.USERS_FILTER, out["warnings"])

    def test_saved_filter_drops_google_dims(self):
        sf = SavedFilter.objects.create(user=self.user, site=None, name="Mixed",
                                        params="f=query%3Acontains%3Altd&f=device%3Ainclude%3Adesktop")
        ctx = self.ctx(f"range=7d&f=saved:{sf.id}")
        self.assertIn("Filter ignored on GA4: Query contains ltd", ctx.warnings)
        self.assertEqual(ctx.filters.chips[0]["label"], "Mixed")
        out = sections.chart(ctx)
        self.assertEqual(out["source"], "device_day")
        self.assertEqual(sum(out["series"]["cur"]["sessions"]), 490)


class ApiTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def url(self, name, *args):
        return reverse(f"rt:api:ga4:{name}", args=(DOMAIN, *args))

    def test_meta(self):
        resp = self.client.get(self.url("meta"), {"range": "7d"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertNotIn("search_types", data)
        self.assertEqual(data["countries"][0], {"code": "GB", "iso2": "gb", "name": "United Kingdom"})
        self.assertEqual(data["devices"][0], {"code": "desktop", "label": "Desktop"})
        self.assertEqual(data["sources"][0], "google / organic")
        self.assertEqual(data["events"][0], {"name": "generate_lead", "is_key_event": True})
        self.assertEqual(data["through"], "2026-11-13")

    def test_bad_group_is_a_red_chip(self):
        resp = self.client.get(self.url("meta"), {"range": "7d", "f": "group:999"})
        chip = resp.json()["chips"][0]
        self.assertEqual(chip["error"], "Section not found.")
        resp = self.client.get(self.url("pages"), {"range": "7d", "f": "group:999"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"]["filter"], "group:999")

    def test_sections_answer(self):
        self.fake.replies[("eventName", "isKeyEvent")] = lambda name, r, body: []
        for name in ("chart", "groups", "pages", "sources", "countries", "devices", "events", "notfound", "ai"):
            resp = self.client.get(self.url(name), {"range": "7d"})
            self.assertEqual(resp.status_code, 200, name)
            self.assertTrue(resp.json()["ok"], name)
        resp = self.client.get(self.url("events"), {"range": "7d", "key": "0", "sm": "event_count"})
        self.assertEqual(len(resp.json()["rows"]), 2)

    def test_expand_and_export(self):
        resp = self.client.get(self.url("expand", "pages"), {"range": "7d", "sort": "eng_rate", "dir": "asc"})
        data = resp.json()
        self.assertEqual(data["columns"][0], "label")
        self.assertEqual(data["sort"], "eng_rate")
        resp = self.client.get(self.url("export", "pages"), {"range": "7d"})
        self.assertIn(f"{DOMAIN}-ga4-pages-2026-11-07-2026-11-13.csv", resp["Content-Disposition"])
        rows = list(csv.reader(io.StringIO(resp.content.decode())))
        self.assertEqual(rows[0][:4], ["Landing page", "Sessions", "Engaged sessions", "Eng. rate"])
        self.assertEqual(rows[1][:6], ["/calculators/a", "420", "210", "50.00%", "14", "73.5"])
        resp = self.client.get(self.url("export", "chart"), {"range": "7d"})
        self.assertEqual(resp.status_code, 200)

    def test_save_ga4_filter(self):
        params = "f=preset%3Aorganic&f=country%3Ainclude%3AGB&f=query%3Acontains%3Ax"
        body = {"name": "Organic GB", "site": DOMAIN, "params": params, "source": "ga4"}
        resp = self.client.post(reverse("rt:api:saved_filters"), json.dumps(body), content_type="application/json")
        self.assertEqual(resp.status_code, 201)
        item = resp.json()["item"]
        self.assertEqual(item["filters"], ["preset:organic", "country:include:GB"])
        self.assertEqual(item["labels"], ["Organic", "Country is United Kingdom"])
        meta = self.client.get(self.url("meta"), {"f": f"saved:{item['id']}"}).json()
        self.assertEqual(meta["chips"][0]["label"], "Organic GB")
        listed = self.client.get(reverse("rt:api:saved_filters"), {"site": DOMAIN, "source": "ga4"}).json()
        self.assertEqual(listed["items"][0]["labels"], ["Organic", "Country is United Kingdom"])

    def test_settings_edit_keeps_ga4_conditions(self):
        body = {"name": "Mix", "site": None, "source": "ga4",
                "filters": ["page:contains:/blog", "source:contains:bing", "preset:organic"]}
        resp = self.client.post(reverse("rt:api:saved_filters"), json.dumps(body), content_type="application/json")
        item = resp.json()["item"]
        self.assertEqual(item["source"], "ga4")
        url = reverse("rt:api:saved_filter", args=(item["id"],)) + f"?site={DOMAIN}"
        patch = {"name": "Mix 2", "site": None, "filters": item["filters"]}
        resp = self.client.patch(url, json.dumps(patch), content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["item"]["filters"], body["filters"])
        sf = SavedFilter.objects.create(user=self.user, site=None, name="SEO", params="f=seo")
        url = reverse("rt:api:saved_filter", args=(sf.id,))
        resp = self.client.patch(url, json.dumps({"name": "SEO only", "filters": ["seo"]}),
                                 content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["item"]["filters"], ["seo"])


class SyncTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="S", domain="s.test", ga4_property="properties/9")
        self.fake = FakeGA4()
        end = lambda r: r["endDate"].replace("-", "")  # noqa: E731
        main = [10, 5, 1, 2.5, 8]
        self.fake.replies.update({
            ("date", "landingPage", "sessionDefaultChannelGroup"): lambda n, r, b: [
                ((end(r), "/a", "Organic Search"), main + [12])],
            ("date", "sessionSource", "sessionMedium"): lambda n, r, b: [((end(r), "google", "organic"), main)],
            ("date",): lambda n, r, b: [((end(r),), main + [12])],
            ("date", "countryId"): lambda n, r, b: [((end(r), "GB"), main), ((end(r), "(not set)"), main)],
            ("date", "deviceCategory"): lambda n, r, b: [((end(r), "Mobile"), main)],
            ("date", "eventName", "isKeyEvent"): lambda n, r, b: [((end(r), "generate_lead", "true"), [3, 2]),
                                                                  ((end(r), "page_view", "(not set)"), [40, 9])],
            ("date", "pagePath", "pageTitle", "sessionSourceMedium"): lambda n, r, b: [
                ((end(r), "/ghost", "Page not found", "chatgpt.com / referral"), [1, 2])],
        })
        patcher = mock.patch("tracker.sources.google.post", self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_fills_every_table(self):
        runs = sync_ga4.sync(self.site, log=lambda m: None)
        self.assertEqual([r.dataset for r in runs], ["", "site", "country", "device", "events", "notfound"])
        self.assertTrue(all(r.ok for r in runs), [r.error for r in runs])
        self.assertTrue(Ga4PageDay.objects.filter(site=self.site, revenue=2.5, users=8).exists())
        self.assertTrue(Ga4SiteDay.objects.filter(site=self.site, views=12).exists())
        self.assertEqual(set(Ga4CountryDay.objects.values_list("country", flat=True)), {"GB", "ZZ"})
        self.assertEqual(set(Ga4DeviceDay.objects.values_list("device", flat=True)), {"mobile"})
        self.assertTrue(Ga4EventDay.objects.get(event_name="generate_lead").is_key_event)
        self.assertFalse(Ga4EventDay.objects.get(event_name="page_view").is_key_event)
        self.assertEqual(Ga4NotFoundDay.objects.get().source_medium, "chatgpt.com / referral")
        batches = [b for u, b in self.fake.calls if u.endswith(":batchRunReports")]
        extras = batches[-1]["requests"]
        self.assertEqual(len(extras), 5)
        self.assertEqual(extras[-1]["dimensionFilter"], ga4src.NOT_FOUND_FILTER)
        self.assertTrue(all(len(b["requests"]) == 2 for b in batches[:-1]))

    def test_resync_replaces_window(self):
        sync_ga4.sync(self.site, log=lambda m: None)
        n = Ga4SiteDay.objects.count()
        sync_ga4.sync(self.site, log=lambda m: None)
        self.assertEqual(Ga4SiteDay.objects.count(), n)

    def test_empty_dataset_resumes_after_last_run(self):
        self.fake.replies[("date", "pagePath", "pageTitle", "sessionSourceMedium")] = lambda n, r, b: []
        sync_ga4.sync(self.site, log=lambda m: None)
        run = SyncRun.objects.filter(site=self.site, dataset="notfound").latest("id")
        self.fake.calls.clear()
        sync_ga4.sync(self.site, log=lambda m: None, datasets=("notfound",), core=False)
        req = self.fake.calls[0][1]["requests"][0]
        self.assertEqual(req["dateRanges"][0]["startDate"], (run.end_date - timedelta(days=5)).isoformat())

    def test_failure_marks_runs(self):
        self.fake.error = RuntimeError("500 boom")
        runs = sync_ga4.sync(self.site, log=lambda m: None)
        self.assertEqual(len(runs), 6)
        self.assertFalse(any(r.ok for r in runs))
        self.assertEqual(len(self.fake.calls), 2)

    def test_no_property(self):
        self.assertEqual(sync_ga4.sync(Site.objects.create(name="X", domain="x.test")), [])

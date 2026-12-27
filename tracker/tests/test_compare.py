from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.http import QueryDict
from django.test import TestCase
from django.urls import reverse

from tracker.analytics import compare as cmp
from tracker.analytics.state import ViewState, parse_filter
from tracker.api.engine import load
from tracker.models import (
    BingPageWeek, BingQueryPageWeek, BingQueryWeek, BingSiteDay, ContentGroup, Ga4PageDay, Ga4SiteDay, GscPageDay,
    GscQueryDay, GscQueryPageDay, GscSiteDay, SavedFilter, Site, SyncRun, TopicCluster,
)

DOMAIN = "mypassdesk.example"
HOST = f"https://{DOMAIN}"
END = date(2026, 11, 13)
DAYS = 40
A, B, G = f"{HOST}/calculators/a", f"{HOST}/calculators/b", f"{HOST}/guides/g"
# daily query-page rows
QP = [
    ("trail pass calculator", A, 10, 100, 2.0),
    ("trail pass calculator", G, 1, 50, 9.0),
    ("ltd edition", A, 5, 40, 3.0),
    ("guide to trail pass", G, 2, 60, 6.0),
    ("rare", B, 0, 5, 40.0),
    ("zeta", G, 2, 30, 4.0),
]


def api(name, *args, source="google"):
    suffix = {"google": "", "bing": "_bing", "ga4": "_ga4"}[source]
    return reverse(f"rt:api:{name}{suffix}", args=[DOMAIN, *args])


def section(name, *args, source="google"):
    ns = {"google": "rt:api:", "bing": "rt:api:bing:", "ga4": "rt:api:ga4:"}[source]
    return reverse(f"{ns}{name}", args=[DOMAIN, *args])


def no_network(test):
    patcher = mock.patch("tracker.sources.google.session", side_effect=RuntimeError("no network in tests"))
    patcher.start()
    test.addCleanup(patcher.stop)


class DiffTests(TestCase):
    def test_counts_and_pct(self):
        self.assertEqual(cmp.diff(3000, 50, "clicks"), {"abs": 2950, "pct": 5900.0, "better": "a"})
        self.assertEqual(cmp.diff(50, 3000, "clicks")["better"], "b")
        self.assertEqual(cmp.diff(124, 0, "clicks"), {"abs": 124, "pct": None, "better": "a"})
        self.assertEqual(cmp.diff(5, 5, "clicks"), {"abs": 0, "pct": 0.0, "better": None})
        self.assertEqual(cmp.diff(None, 5, "clicks"), {"abs": None, "pct": None, "better": None})

    def test_ratios_and_position(self):
        self.assertEqual(cmp.diff(0.0192, 0.0069, "ctr"), {"abs": 0.0123, "pct": 178.3, "better": "a"})
        self.assertEqual(cmp.diff(8.3, 14.0, "position"), {"abs": -5.7, "pct": -40.7, "better": "a"})
        self.assertEqual(cmp.diff(14.0, 8.3, "position")["better"], "b")
        self.assertEqual(cmp.diff(0.5811, 0.6474, "eng_rate"), {"abs": -0.0663, "pct": -10.2, "better": "b"})
        self.assertEqual(cmp.diff(10.25, 0.5, "revenue")["abs"], 9.75)
        self.assertEqual(cmp.diff(10.5, 0.5, "revenue")["abs"], 10)


class SideTests(TestCase):
    def test_parse_sides_google(self):
        eng = load("google")
        qd = QueryDict("f1=group:1&f1=nonsense&f2=query:contains:ltd&f2=query:contains:ltd")
        a, b, warnings = cmp.parse_sides(eng, qd)
        self.assertEqual([f.raw for f in a], ["group:1"])
        self.assertEqual([f.raw for f in b], ["query:contains:ltd"])
        self.assertEqual(warnings, ["Filter ignored: nonsense"])

    def test_parse_sides_per_source(self):
        a, b, warnings = cmp.parse_sides(load("bing"), QueryDict("f1=country:include:gbr&f2=page:contains:/a"))
        self.assertEqual((a, [f.raw for f in b]), ((), ["page:contains:/a"]))
        self.assertEqual(warnings, ["Filter ignored on Bing: Country is United Kingdom"])
        a, b, warnings = cmp.parse_sides(load("ga4"), QueryDict("f1=country:include:gbr&f2=query:contains:x"))
        self.assertEqual([f.raw for f in a], ["country:include:GB"])
        self.assertEqual(b, ())
        self.assertEqual(warnings, ["Filter ignored on GA4: Query contains x"])

    def test_side_state(self):
        base = ViewState(compare="yoy", filters=(parse_filter("device:include:MOBILE"),))
        side = (parse_filter("group:1"), parse_filter("device:include:MOBILE"))
        st = cmp.side_state(base, side)
        self.assertEqual([f.raw for f in st.filters], ["device:include:MOBILE", "group:1"])
        self.assertEqual(st.compare, "off")


def spec(label=str, extra=None):
    return SimpleNamespace(label=label, make=lambda k: {"key": k, "label": label(k), "filter": f"query:equals:{k}",
                                                        **(extra or {})})


def cur(clicks, impressions, position=None):
    return {"clicks": clicks, "impressions": impressions, "ctr": round(clicks / impressions, 4) if impressions else None,
            "position": position}


class MergeTests(TestCase):
    def test_order_by_larger_side_and_label(self):
        a = {"x": cur(10, 100, 2.0), "y": cur(3, 50, 5.0), "t2": cur(4, 20)}
        b = {"y": cur(30, 300, 9.0), "z": cur(5, 900, 30.0), "t1": cur(4, 20)}
        total, rows = cmp.merge_rows({"a": (spec(), a), "b": (spec(), b)}, "clicks", 10)
        self.assertEqual(total, 5)
        self.assertEqual([r["key"] for r in rows], ["y", "x", "z", "t1", "t2"])
        y = rows[0]
        self.assertEqual((y["a"]["clicks"], y["b"]["clicks"]), (3, 30))
        self.assertEqual(y["diff"], {"abs": -27, "pct": -90.0, "better": "b"})
        x = rows[1]
        self.assertIsNone(x["b"])
        self.assertEqual(x["diff"], {"abs": 10, "pct": None, "better": "a"})
        self.assertEqual(x["filter"], "query:equals:x")
        self.assertNotIn("cur", x)

    def test_ties_put_the_bigger_row_first(self):
        a = {"a small": cur(0, 2), "m": cur(0, 30)}
        b = {"z big": cur(0, 148), "m": cur(0, 5)}
        total, rows = cmp.merge_rows({"a": (spec(), a), "b": (spec(), b)}, "clicks", 2)
        self.assertEqual((total, [r["key"] for r in rows]), (3, ["z big", "m"]))

    def test_position_sorts_by_impressions(self):
        a = {"x": cur(10, 100, 2.0), "y": cur(3, 50, 5.0)}
        b = {"z": cur(5, 900, 30.0)}
        total, rows = cmp.merge_rows({"a": (spec(), a), "b": (spec(), b)}, "position", 2)
        self.assertEqual(total, 3)
        self.assertEqual([r["key"] for r in rows], ["z", "x"])
        self.assertEqual(rows[0]["diff"], {"abs": None, "pct": None, "better": None})


class GoogleFixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.site = Site.objects.create(name="Trail", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}",
                                       bing_site_url=f"{HOST}/", ga4_property="properties/1")
        cls.user = User.objects.create_user("tester", password="pw-test-123", is_staff=True)
        cls.calc = ContentGroup.objects.create(site=cls.site, name="Calculators", priority=True,
                                               rules=[{"field": "page", "op": "contains", "value": "/calculators/"}])
        cls.guides = ContentGroup.objects.create(site=cls.site, name="Guides",
                                                 rules=[{"field": "page", "op": "contains", "value": "/guides/"}])
        cls.cluster = TopicCluster.objects.create(site=cls.site, name="Trail pass",
                                                  rules=[{"field": "query", "op": "contains", "value": "trail pass"}])
        site_rows, page_rows, query_rows, qp_rows = [], [], [], []
        for n in range(DAYS):
            day = END - timedelta(days=n)
            bump = n % 3
            pages, queries = {}, {}
            for q, p, c, i, pos in QP:
                c2 = c + (bump if c else 0)
                qp_rows.append(GscQueryPageDay(site=cls.site, date=day, query=q, page=p, clicks=c2, impressions=i,
                                               position=pos))
                for store, key in ((pages, p), (queries, q)):
                    acc = store.setdefault(key, [0, 0, 0.0])
                    acc[0] += c2
                    acc[1] += i
                    acc[2] += pos * i
            for p, (c, i, pw) in pages.items():
                # anonymized extra on pages
                page_rows.append(GscPageDay(site=cls.site, date=day, page=p, clicks=c + 1, impressions=i + 10,
                                            position=round(pw / i, 2)))
            for q, (c, i, pw) in queries.items():
                query_rows.append(GscQueryDay(site=cls.site, date=day, query=q, clicks=c, impressions=i,
                                              position=round(pw / i, 2)))
            site_rows.append(GscSiteDay(site=cls.site, date=day, clicks=60, impressions=400, position=7.0))
        GscSiteDay.objects.bulk_create(site_rows)
        GscPageDay.objects.bulk_create(page_rows)
        GscQueryDay.objects.bulk_create(query_rows)
        GscQueryPageDay.objects.bulk_create(qp_rows)
        SyncRun.objects.create(site=cls.site, source="gsc", ok=True, finished=datetime.now(timezone.utc))

    def setUp(self):
        cache.clear()
        no_network(self)
        self.client.force_login(self.user)

    def get(self, url, params):
        resp = self.client.get(url, params)
        self.assertEqual(resp.status_code, 200, resp.content[:400])
        return resp.json()


class GoogleSummaryTests(GoogleFixture):
    def test_totals_and_series_match_the_tab(self):
        sides = {"a": f"group:{self.calc.pk}", "b": f"group:{self.guides.pk}"}
        body = self.get(api("compare"), {"range": "28d", "f1": sides["a"], "f2": sides["b"]})
        self.assertEqual(body["section"], "compare")
        self.assertIsNone(body["compare"])
        self.assertEqual(body["labels"], {"a": "Calculators", "b": "Guides"})
        self.assertEqual(body["filters"], {"a": [sides["a"]], "b": [sides["b"]]})
        self.assertTrue(body["chips"]["a"][0]["priority"])
        self.assertIsNone(body["chips"]["b"][0]["error"])
        self.assertEqual(body["unavailable"], {"a": None, "b": None})
        self.assertEqual(len(body["buckets"]), 28)
        for side, raw in sides.items():
            tab = self.get(section("chart"), {"range": "28d", "cmp": "off", "f": raw})
            self.assertEqual(body["totals"][side], tab["totals"]["cur"])
            self.assertEqual(body["series"][side], tab["series"]["cur"])
            self.assertEqual(body["sources"][side], tab["source"])
        ta, tb = body["totals"]["a"], body["totals"]["b"]
        for m in ("clicks", "impressions", "ctr", "position"):
            self.assertEqual(body["diff"][m], cmp.diff(ta[m], tb[m], m))
        self.assertEqual(body["diff"]["position"]["better"], "a")

    def test_base_filter_applies_to_both_sides(self):
        body = self.get(api("compare"), {"range": "28d", "f": "query:contains:trail pass", "cmp": "yoy",
                                         "f1": f"group:{self.calc.pk}", "f2": f"group:{self.guides.pk}"})
        tab = self.get(section("chart"), {"range": "28d", "cmp": "off", "f": ["query:contains:trail pass",
                                                                              f"group:{self.guides.pk}"]})
        self.assertEqual(body["totals"]["b"], tab["totals"]["cur"])
        self.assertEqual(body["labels"]["b"], "Guides")

    def test_any_type_against_any_type(self):
        sf = SavedFilter.objects.create(user=self.user, site=None, name="Ltd",
                                        params="f=query%3Acontains%3Altd")
        body = self.get(api("compare"), {"f1": f"cluster:{self.cluster.pk}", "f2": f"saved:{sf.pk}"})
        self.assertEqual(body["labels"], {"a": "Trail pass", "b": "Ltd"})
        self.assertGreater(body["totals"]["a"]["clicks"], body["totals"]["b"]["clicks"])

    def test_errors(self):
        resp = self.client.get(api("compare"), {"f1": "group:1"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"], {"code": "bad_input", "message": "Pick two filters to compare."})
        resp = self.client.get(api("compare"), {"f1": "nonsense", "f2": "query:contains:x"})
        self.assertEqual(resp.json()["error"]["code"], "bad_input")
        resp = self.client.get(api("compare"), {"f1": "query:contains:x", "f2": "query:regex:(abc"})
        self.assertEqual(resp.status_code, 400)
        err = resp.json()["error"]
        self.assertEqual((err["code"], err["side"], err["filter"]), ("bad_state", "b", "query:regex:(abc"))
        resp = self.client.get(api("compare"), {"f1": "cluster:999", "f2": "query:contains:x"})
        self.assertEqual(resp.json()["error"]["side"], "a")
        resp = self.client.get(api("compare"), {"f": "query:regex:(abc", "f1": "query:contains:x",
                                                "f2": "query:contains:y"})
        err = resp.json()["error"]
        self.assertEqual(err["filter"], "query:regex:(abc")
        self.assertNotIn("side", err)
        self.assertEqual(self.client.get(reverse("rt:api:compare", args=["nope.example"]),
                                         {"f1": "query:contains:x", "f2": "query:contains:y"}).status_code, 404)

    def test_cached(self):
        params = {"f1": f"group:{self.calc.pk}", "f2": f"group:{self.guides.pk}"}
        first = self.get(api("compare"), params)
        with mock.patch.object(cmp, "summary", side_effect=AssertionError("not cached")):
            self.assertEqual(self.get(api("compare"), params), first)


class GoogleSplitTests(GoogleFixture):
    def tab_rows(self, raw, name, sm="clicks"):
        body = self.get(section("expand", name), {"range": "28d", "cmp": "off", "f": raw, "sm": sm, "per": 500})
        return {r["key"]: r["cur"] for r in body["rows"]}

    def test_queries_exact_for_every_row(self):
        a, b = f"group:{self.calc.pk}", f"group:{self.guides.pk}"
        body = self.get(api("compare_split", "queries"), {"range": "28d", "f1": a, "f2": b, "sm": "clicks",
                                                          "limit": 1})
        self.assertEqual(body["section"], "compare_queries")
        self.assertEqual(body["metric"], "clicks")
        self.assertEqual(body["labels"], {"a": "Calculators", "b": "Guides"})
        self.assertEqual(body["total_rows"], 5)
        row = body["rows"][0]
        self.assertEqual(row["key"], "trail pass calculator")
        ta, tb = self.tab_rows(a, "queries"), self.tab_rows(b, "queries")
        # not in Guides' top row
        self.assertGreater(tb["guide to trail pass"]["clicks"], tb["trail pass calculator"]["clicks"])
        self.assertEqual(row["a"], ta["trail pass calculator"])
        self.assertEqual(row["b"], tb["trail pass calculator"])
        self.assertEqual(row["diff"], cmp.diff(row["a"]["clicks"], row["b"]["clicks"], "clicks"))
        self.assertTrue(row["serp"].startswith("https://www.google.com/search?q="))
        full = self.get(api("compare_split", "queries"), {"range": "28d", "f1": a, "f2": b})
        self.assertEqual(len(full["rows"]), 5)
        for r in full["rows"]:
            self.assertEqual(r["a"], ta.get(r["key"]))
            self.assertEqual(r["b"], tb.get(r["key"]))
        values = [max(x["clicks"] for x in (r["a"], r["b"]) if x) for r in full["rows"]]
        self.assertEqual(values, sorted(values, reverse=True))

    def test_pages_and_position(self):
        a, b = "page:contains:/calculators/", "page:contains:/guides/"
        body = self.get(api("compare_split", "pages"), {"f1": a, "f2": b, "sm": "position"})
        keys = [r["key"] for r in body["rows"]]
        self.assertEqual(keys, [A, G, B])
        self.assertEqual(body["rows"][0]["url"], A)
        self.assertIsNone(body["rows"][1]["a"])
        self.assertEqual(body["rows"][1]["b"], self.tab_rows(b, "pages", "position")[G])

    def test_split_errors(self):
        params = {"f1": "query:contains:x", "f2": "query:contains:y"}
        resp = self.client.get(api("compare_split", "sources"), params)
        self.assertEqual((resp.status_code, resp.json()["error"]["code"]), (404, "not_found"))
        resp = self.client.get(api("compare_split", "queries"), {**params, "sm": "sessions"})
        self.assertEqual(resp.status_code, 400)
        resp = self.client.get(api("compare_split", "queries"), {**params, "f2": "query:regex:(x"})
        self.assertEqual(resp.json()["error"]["side"], "b")

    def test_live_side_unavailable(self):
        body = self.get(api("compare_split", "countries"), {"f1": "page:contains:/calculators/",
                                                            "f2": "page:contains:/guides/"})
        self.assertEqual(body["unavailable"]["code"], "live_error")
        self.assertEqual(body["unavailable"]["side"], "a")
        self.assertNotIn("rows", body)
        with mock.patch.object(cmp, "split", wraps=cmp.split) as again:
            self.get(api("compare_split", "countries"), {"f1": "page:contains:/calculators/",
                                                         "f2": "page:contains:/guides/"})
        self.assertEqual(again.call_count, 1)


class BingTests(GoogleFixture):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        fridays = [END - timedelta(weeks=n) for n in range(6)]
        d = END - timedelta(days=60)
        days = []
        while d <= END:
            days.append(BingSiteDay(site=cls.site, date=d, clicks=20, impressions=400))
            d += timedelta(days=1)
        BingSiteDay.objects.bulk_create(days)
        for k, w in enumerate(fridays):
            BingPageWeek.objects.bulk_create([
                BingPageWeek(site=cls.site, week=w, page=A, clicks=12 + k, impressions=120, position=3),
                BingPageWeek(site=cls.site, week=w, page=G, clicks=2, impressions=60, position=8),
            ])
            BingQueryWeek.objects.create(site=cls.site, week=w, query="trail pass calculator", clicks=10,
                                         impressions=100, position=2)
            BingQueryPageWeek.objects.bulk_create([
                BingQueryPageWeek(site=cls.site, week=w, query="trail pass calculator", page=A, clicks=9 + k,
                                  impressions=90, position=2),
                BingQueryPageWeek(site=cls.site, week=w, query="how much", page=G, clicks=1, impressions=30,
                                  position=12),
            ])

    def test_bing_summary_and_split(self):
        a, b = "page:contains:/calculators/", "page:contains:/guides/"
        body = self.get(api("compare", source="bing"), {"f1": a, "f2": b})
        self.assertEqual(body["source"], "bing")
        self.assertEqual(body["range"]["granularity"], "week")
        tab = self.get(section("chart", source="bing"), {"cmp": "off", "f": a})
        self.assertEqual(body["totals"]["a"], tab["totals"]["cur"])
        split = self.get(api("compare_split", "queries", source="bing"), {"f1": a, "f2": b})
        self.assertEqual([r["key"] for r in split["rows"]], ["trail pass calculator", "how much"])
        self.assertTrue(split["rows"][0]["serp"].startswith("https://www.bing.com/"))
        resp = self.client.get(api("compare_split", "countries", source="bing"), {"f1": a, "f2": b})
        self.assertEqual(resp.status_code, 404)


class Ga4Tests(GoogleFixture):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        rows, sites = [], []
        for n in range(DAYS):
            day = END - timedelta(days=n)
            sites.append(Ga4SiteDay(site=cls.site, date=day, sessions=100, engaged=50, key_events=2, revenue=1.5,
                                    users=90, views=120))
            for page, ch, s, e, k in (("/calculators/a", "Organic Search", 60, 30, 2), ("/guides/g", "Direct", 25, 20, 0),
                                      ("/calculators/b", "Direct", 15, 3, 0)):
                rows.append(Ga4PageDay(site=cls.site, date=day, page=page, channel=ch, sessions=s, engaged=e,
                                       key_events=k, views=s, revenue=0, users=s))
        Ga4SiteDay.objects.bulk_create(sites)
        Ga4PageDay.objects.bulk_create(rows)

    def test_ga4_summary_and_split(self):
        a, b = f"group:{self.calc.pk}", "page:contains:/guides/"
        body = self.get(api("compare", source="ga4"), {"f1": a, "f2": b})
        self.assertEqual(body["totals"]["a"]["sessions"], 75 * 28)
        self.assertEqual(body["totals"]["b"]["sessions"], 25 * 28)
        self.assertEqual(body["diff"]["eng_rate"]["better"], "b")
        split = self.get(api("compare_split", "pages", source="ga4"), {"f1": a, "f2": b, "sm": "eng_rate"})
        self.assertEqual([r["key"] for r in split["rows"]], ["/guides/g", "/calculators/a", "/calculators/b"])
        tab = self.get(section("expand", "pages", source="ga4"), {"cmp": "off", "f": a, "per": 500})
        cur = {r["key"]: r["cur"] for r in tab["rows"]}
        self.assertEqual(split["rows"][1]["a"], cur["/calculators/a"])
        self.assertEqual(split["rows"][1]["url"], f"{HOST}/calculators/a")
        gone = self.get(api("compare_split", "countries", source="ga4"), {"f1": a, "f2": b})
        self.assertEqual(gone["unavailable"]["code"], "live_error")
        resp = self.client.get(api("compare_split", "queries", source="ga4"), {"f1": a, "f2": b})
        self.assertEqual(resp.status_code, 404)

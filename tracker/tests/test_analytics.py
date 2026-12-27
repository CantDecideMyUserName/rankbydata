import re
import sys
from datetime import date, timedelta
from unittest import mock
from urllib.parse import quote

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.http import QueryDict
from django.test import SimpleTestCase, TestCase

from tracker.analytics import sections as S
from tracker.analytics.context import build_context
from tracker.analytics.countries import COUNTRIES, country_info
from tracker.analytics.dates import (
    DateRange, allowed_granularities, compare_buckets, compare_shift, comparison_range, make_buckets, preset_label,
    preset_range, resolve_granularity, resolve_range,
)
from tracker.analytics.errors import StateError
from tracker.analytics import rx
from tracker.analytics.filters import (
    PRESET_REGEX, brand_gsc_regex, brand_predicate, compile_rules, filter_label, gsc_text_filter, rule_predicate, validate_rules,
)
from tracker.analytics.sources import choose_source
from tracker.analytics.state import (
    filters_to_query, parse_filter, parse_state, state_to_query,
)
from tracker.models import (
    ContentGroup, GscCountryDay, GscDeviceDay, GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay, GscTypePageDay,
    GscTypeSiteDay, Keyword, KeywordGroup, SavedFilter, Site, TopicCluster,
)

T = date(2026, 3, 28)
FRI = date(2026, 11, 13)
D = timedelta(days=1)


def st(qs=""):
    return parse_state(QueryDict(qs))


def days(start, end):
    d = start
    while d <= end:
        yield d
        d += D


class DatePresetTests(SimpleTestCase):
    def test_fixed_presets(self):
        cases = {
            "1d": ("2026-11-13", "2026-11-13"), "7d": ("2026-11-07", "2026-11-13"),
            "14d": ("2026-10-31", "2026-11-13"), "28d": ("2026-10-17", "2026-11-13"),
            "lw": ("2026-11-02", "2026-11-08"), "tm": ("2026-11-01", "2026-11-13"),
            "lm": ("2026-10-01", "2026-10-31"), "tq": ("2026-10-01", "2026-11-13"),
            "lq": ("2026-07-01", "2026-09-30"), "ytd": ("2026-01-01", "2026-11-13"),
            "3m": ("2026-08-14", "2026-11-13"), "6m": ("2026-05-14", "2026-11-13"),
            "8m": ("2026-03-14", "2026-11-13"), "12m": ("2025-11-14", "2026-11-13"),
            "16m": ("2025-07-14", "2026-11-13"), "2y": ("2024-11-14", "2026-11-13"),
            "3y": ("2023-11-14", "2026-11-13"),
        }
        for pid, (a, b) in cases.items():
            r = preset_range(pid, FRI)
            self.assertEqual((r.start.isoformat(), r.end.isoformat()), (a, b), pid)

    def test_last_week_on_sunday(self):
        r = preset_range("lw", date(2026, 11, 15))
        self.assertEqual((r.start, r.end), (date(2026, 11, 9), date(2026, 11, 15)))

    def test_month_clamping(self):
        self.assertEqual(preset_range("3m", date(2026, 5, 31)).start, date(2026, 3, 1))
        self.assertEqual(preset_range("12m", date(2028, 2, 29)).start, date(2027, 3, 1))
        self.assertEqual(preset_range("lq", date(2026, 2, 10)), DateRange(date(2025, 10, 1), date(2025, 12, 31)))

    def test_label(self):
        self.assertEqual(preset_label("1d", FRI), "Friday 13 Nov")
        self.assertEqual(preset_label("lw", FRI), "Last Week")

    def test_custom_swapped_and_clamped(self):
        s = st("range=custom&start=2026-12-20&end=2026-11-01")
        self.assertEqual(resolve_range(s, FRI), DateRange(date(2026, 11, 1), FRI))

    def test_custom_missing_dates_falls_back(self):
        s = st("range=custom&start=2026-11-01")
        self.assertEqual(s.range_id, "28d")
        self.assertTrue(s.warnings)


class GranularityTests(SimpleTestCase):
    def test_allowed(self):
        r = lambda n: DateRange(FRI - timedelta(days=n - 1), FRI)  # noqa: E731
        self.assertEqual(allowed_granularities(r(21)), ["day"])
        self.assertEqual(allowed_granularities(r(22)), ["day", "week"])
        self.assertEqual(allowed_granularities(r(27)), ["day", "week"])
        self.assertEqual(allowed_granularities(r(28)), ["day", "week", "month"])

    def test_resolve_and_fallback(self):
        r28 = preset_range("28d", FRI)
        self.assertEqual(resolve_granularity(st("g=month"), r28), "month")
        self.assertEqual(resolve_granularity(st("g=month"), preset_range("14d", FRI)), "day")
        self.assertEqual(resolve_granularity(st("g=week"), r28), "week")
        self.assertEqual(resolve_granularity(st(), preset_range("6m", FRI)), "week")
        self.assertEqual(resolve_granularity(st("g=month"), preset_range("6m", FRI)), "month")

    def test_buckets(self):
        b = make_buckets(DateRange(date(2026, 11, 4), date(2026, 11, 20)), "week")
        self.assertEqual([(x.start.day, x.end.day, x.partial) for x in b], [(4, 8, True), (9, 15, False), (16, 20, True)])
        b = make_buckets(DateRange(date(2026, 8, 14), FRI), "month")
        self.assertEqual((b[0].start, b[0].partial), (date(2026, 8, 14), True))
        self.assertEqual(len(b), 4)
        self.assertTrue(b[-1].partial)
        self.assertEqual(b[-1].start, date(2026, 11, 1))


class ComparisonTests(SimpleTestCase):
    def rng(self):
        return DateRange(date(2026, 11, 7), FRI)

    def test_previous_period(self):
        self.assertEqual(comparison_range(st(), self.rng()), DateRange(date(2026, 10, 31), date(2026, 11, 6)))

    def test_previous_month_clamps(self):
        self.assertEqual(comparison_range(st("cmp=pm"), self.rng()), DateRange(date(2026, 10, 7), date(2026, 10, 13)))
        r = DateRange(date(2026, 3, 29), date(2026, 3, 31))
        self.assertEqual(comparison_range(st("cmp=pm"), r), DateRange(date(2026, 2, 28), date(2026, 3, 2)))
        r = DateRange(date(2026, 10, 17), date(2026, 11, 13))
        s = st("cmp=pm")
        c = comparison_range(s, r)
        self.assertEqual((c, c.days), (DateRange(date(2026, 9, 17), date(2026, 10, 14)), 28))
        prev = compare_buckets(make_buckets(r, "day"), compare_shift(s, r), c)
        self.assertEqual(len({b.start for b in prev}), 28)

    def test_year_over_year(self):
        r = comparison_range(st("cmp=yoy"), self.rng())
        self.assertEqual(r, DateRange(date(2025, 11, 8), date(2025, 11, 14)))
        self.assertEqual(r.start.weekday(), self.rng().start.weekday())
        r = comparison_range(st("cmp=yoy&mw=0"), self.rng())
        self.assertEqual(r, DateRange(date(2025, 11, 7), date(2025, 11, 13)))
        shift = compare_shift(st("cmp=yoy&mw=0"), self.rng())
        self.assertEqual(shift(date(2028, 2, 29)), date(2027, 2, 28))

    def test_custom_and_off(self):
        s = st("cmp=custom&cstart=2026-09-01&cend=2026-09-10")
        self.assertEqual(comparison_range(s, self.rng()), DateRange(date(2026, 9, 1), date(2026, 9, 10)))
        self.assertEqual(compare_shift(s, self.rng())(date(2026, 11, 8)), date(2026, 9, 2))
        self.assertIsNone(comparison_range(st("cmp=off"), self.rng()))
        self.assertIsNone(compare_shift(st("cmp=off"), self.rng()))

    def test_buckets_align(self):
        rng = DateRange(date(2026, 11, 2), date(2026, 11, 15))
        s = st("cmp=yoy")
        b = compare_buckets(make_buckets(rng, "week"), compare_shift(s, rng), comparison_range(s, rng))
        self.assertEqual([(x.start, x.end) for x in b],
                         [(date(2025, 11, 3), date(2025, 11, 9)), (date(2025, 11, 10), date(2025, 11, 16))])


class StateTests(SimpleTestCase):
    def test_defaults(self):
        s = st()
        self.assertEqual((s.range_id, s.compare, s.metrics, s.search_type), ("28d", "prev", ("clicks",), "web"))
        self.assertEqual(state_to_query(s), "")

    def test_round_trip(self):
        qs = ("range=custom&start=2026-01-01&end=2026-02-01&g=week&cmp=yoy&mw=0&chg=abs&trend=0"
              "&m=clicks%2Cposition&type=image&f=page%3Aequals%3Ahttps%3A%2F%2Fx.com%2Fa%3Fb%3D1")
        s = st(qs)
        self.assertEqual(s.filters[0].value, "https://x.com/a?b=1")
        self.assertEqual(st(state_to_query(s)), s)
        self.assertEqual(state_to_query(st("range=7d&f=query:contains:limited")), "range=7d&f=query%3Acontains%3Alimited")

    def test_bad_values(self):
        s = st("range=99d&cmp=nope&type=x&m=foo&f=query:bogus:x&f=country:include:gb")
        self.assertEqual((s.range_id, s.compare, s.search_type, s.metrics), ("28d", "prev", "web", ("clicks",)))
        self.assertEqual(s.filters, ())
        self.assertEqual(len(s.warnings), 5)

    def test_parse_filter(self):
        self.assertEqual(parse_filter("query:any:a\nb\n\na").value, ("a", "b"))
        self.assertEqual(parse_filter("page:contains:https://x.com:8080/").value, "https://x.com:8080/")
        self.assertEqual(parse_filter("country:include:GBR,usa").value, ("gbr", "usa"))
        self.assertEqual(parse_filter("device:exclude:mobile").value, ("MOBILE",))
        self.assertEqual(parse_filter("cluster:4").value, "4")
        self.assertEqual(parse_filter("priority").dim, "priority")
        for bad in ("query:contains:", "pos:top5", "brand:maybe", "cluster:x", "device:include:TV", "nope:x", ""):
            self.assertIsNone(parse_filter(bad), bad)

    def test_filters_to_query(self):
        fs = [parse_filter("query:contains:a b"), parse_filter("device:include:MOBILE")]
        self.assertEqual(filters_to_query(fs), "f=query%3Acontains%3Aa%20b&f=device%3Ainclude%3AMOBILE")


class RuleTests(SimpleTestCase):
    def test_query_ops(self):
        q = "Trail Pass Limited Edition"
        self.assertTrue(rule_predicate("query", "contains", "limited")(q))
        self.assertFalse(rule_predicate("query", "not_contains", "LIMITED")(q))
        self.assertTrue(rule_predicate("query", "equals", "trail pass limited edition")(q))
        self.assertTrue(rule_predicate("query", "not_equals", "trail pass")(q))
        self.assertFalse(rule_predicate("query", "regex", "^trail")(q))
        self.assertTrue(rule_predicate("query", "regex", "(?i)^trail")(q))
        self.assertTrue(rule_predicate("query", "not_regex", "^trail")(q))
        self.assertTrue(rule_predicate("query", "any", ["ltd", "limited"])(q))
        self.assertTrue(rule_predicate("query", "any", "ltd,limited")(q))
        self.assertFalse(rule_predicate("query", "not_any", ("ltd", "Edition"))(q))

    def test_page_ops(self):
        u = "https://example.com/Calculators/ltd?x=1"
        self.assertTrue(rule_predicate("page", "equals", "/calculators/ltd?x=1")(u))
        self.assertTrue(rule_predicate("page", "equals", u)(u))
        self.assertFalse(rule_predicate("page", "equals", "http://www.example.com/Calculators/ltd?x=1")(u))
        self.assertFalse(rule_predicate("page", "equals", "https://example.com/calculators/ltd?x=1")(u))
        self.assertFalse(rule_predicate("page", "equals", "/calculators/ltd")(u))
        self.assertTrue(rule_predicate("page", "not_equals", "/calculators/ltd")(u))
        self.assertTrue(rule_predicate("page", "contains", "?x=")(u))
        self.assertTrue(rule_predicate("page", "regex", r"^https?://[^/]+/Calculators(/|$)")(u))
        frag = "https://example.com/guide#part-2"
        self.assertFalse(rule_predicate("page", "equals", "https://example.com/guide")(frag))
        self.assertFalse(rule_predicate("page", "equals", "/guide")(frag))
        self.assertTrue(rule_predicate("page", "equals", "/guide#part-2")(frag))

    def test_page_equals_gsc_filter_matches_python(self):
        u = "https://www.example.com/guide"
        self.assertEqual(gsc_text_filter("page", "equals", u), {"dimension": "page", "operator": "equals", "expression": u})
        self.assertEqual(gsc_text_filter("page", "not_equals", u)["operator"], "notEquals")
        g = gsc_text_filter("page", "equals", "/guide")
        self.assertEqual(g["expression"], r"(?i)^https?://[^/]+/guide$")
        expr = re.compile(g["expression"])
        pred = rule_predicate("page", "equals", "/guide")
        for url in ("https://www.example.com/guide", "http://example.com/Guide", "https://example.com/guide#x",
                    "https://example.com/guide/", "https://example.com/a/guide"):
            self.assertEqual(bool(expr.search(url)), pred(url), url)

    def test_regex_limits(self):
        with self.assertRaises(re.error):
            rule_predicate("query", "regex", "a" * 501)
        self.assertEqual(validate_rules([{"field": "query", "op": "regex", "value": "a" * 501}]),
                         ["Rule 1: regex can be 500 characters at most."])
        slow = rx.safe_search(r"(a|aa)+$")
        with mock.patch.object(rx, "STEP", 0.05), self.assertRaises(rx.SlowRegex):
            slow("a" * 60 + "b")
        fast = rx.safe_search(r"(\w+\s?)+calculator")
        self.assertFalse(fast("trail pass for dog walking groups in england"))

    def test_regex_size(self):
        big = ["a{90000}", "a{90000,}?", "a{90000}+", "(?:b|a{90000})", "(b)(?(1)a{90000}|c)", "[[:alpha:]]{90000}",
               "(?x)a{9000 0}", "a{9999999999}"]
        big += [f"({kind}a{{90000}})b" for kind in ("?=", "?!", "?<=", "?<!", "?>", "?i:")]
        big += ["(?:" * n + "a" + f"){q}" * n for n, q in ((14, "+"), (14, "+?"), (14, "{1,2}"), (5, "{9}"))]
        big += ["(?x)" + "(?:" * 5 + "a" + "\u00a0{9})" * 5, "(" * 60 + "a" + ")" * 60, "(" * 240 + "a" + ")" * 240,
                "(?:" + "(?:\\w+x){20}" * 30 + ")"]
        for bad in big + ["a{e<=1}", "(?:a(?=(b)))*", "(?a)(?u)a"]:
            with self.subTest(bad):
                with self.assertRaises(re.error):
                    rx.check(bad)
                self.assertEqual(len(validate_rules([{"field": "query", "op": "regex", "value": bad}])), 1)
        self.assertEqual(validate_rules([{"field": "query", "op": "regex", "value": "a{90000}"}]),
                         ["Rule 1: regex is not valid (too complex, make it simpler)"])
        words = "|".join(f"word{n}" for n in range(60))
        for good in (*PRESET_REGEX.values(), r"^((?!(foo|bar)).)*$", "^.{150,}$", ".{500}", r"(\S+\s+){10,}", "a{0,90000}",
                     f"^(?:({words})\\s*)+$", r"^https?://[^/]+/(?:[^/]+/){3,}[^/]*$", "(?x) trail \\ pass # note",
                     r"/[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}/?$", r"\{id\}", "{x}", "é+", "[[a]", ""):
            with self.subTest(good):
                self.assertIsNotNone(rx.check(good))

    def test_regex_size_covers_memory(self):
        with mock.patch.object(rx, "MAX_SIZE", 10 ** 5):
            for value in ("(?:" * 10 + "a" + ")+" * 10, "(?:(?:ab){9}c){99}", "(a){900,}", "(?>a*+){900}", "[a-c]{900}",
                          "(?:(?=a)b|c?){900}", "(?:a|bc|(?!d)e?){300}", "(a)(?:(?(1)b|c)\\1){900}"):
                with self.subTest(value):
                    self.assertLess(sys.getsizeof(rx.check(value)), 300 * rx._measure(value, 0))

    def test_compile_and_validate(self):
        qp, pp = compile_rules([{"field": "query", "op": "contains", "value": "a"},
                                {"field": "query", "op": "not_contains", "value": "b"}])
        self.assertIsNone(pp)
        self.assertTrue(qp("xa"))
        self.assertFalse(qp("ab"))
        errs = validate_rules([{"field": "query", "op": "contains", "value": "a"},
                               {"field": "query", "op": "regex", "value": "(a"},
                               {"field": "url", "op": "contains", "value": "a"},
                               {"field": "page", "op": "any", "value": []}])
        self.assertEqual(errs[0], "Rule 2: regex is not valid (missing ), unterminated subpattern)")
        self.assertEqual(len(errs), 3)
        self.assertEqual(validate_rules([]), ["Add at least one rule."])

    def test_presets(self):
        paa, lt, llm = (rule_predicate("query", "regex", PRESET_REGEX[k]) for k in ("paa", "longtail", "llm"))
        self.assertTrue(paa("how much is trail pass"))
        self.assertFalse(paa("showing how"))
        self.assertTrue(lt("one two three four five"))
        self.assertFalse(lt("one two three four"))
        self.assertTrue(llm("best trail pass calculator"))
        self.assertTrue(llm("calculator for visitors in wales"))
        self.assertFalse(llm("trail pass calculator"))

    def test_brand(self):
        site = Site(domain="a.com", brand_keywords="Acme, acme corp,,", brand_regex="")
        self.assertTrue(brand_predicate(site)("ACME login"))
        self.assertFalse(brand_predicate(site)("widgets"))
        site = Site(domain="a.com", brand_keywords="", brand_regex=r"\bac+me\b")
        self.assertTrue(brand_predicate(site)("Accme shop"))
        self.assertIsNone(brand_predicate(Site(domain="a.com")))

    def test_refused_brand_pattern_is_left_out(self):
        site = Site(domain="a.com", brand_keywords="acme", brand_regex="a{90000}")
        self.assertIsNone(site.brand_pattern())
        self.assertTrue(brand_predicate(site)("acme login"))
        self.assertEqual(brand_gsc_regex(site), "(?i)(acme)")
        self.assertIsNone(brand_predicate(Site(domain="a.com", brand_regex="a{90000}")))


class FixtureMixin:
    @classmethod
    def setUpTestData(cls):
        cls.site = site = Site.objects.create(name="Example", domain="example.com",
                                              gsc_property="sc-domain:example.com", brand_keywords="acme")
        cls.other = Site.objects.create(name="Other", domain="other.com")
        cur = list(days(T - 6 * D, T))
        prev = list(days(T - 13 * D, T - 7 * D))
        rows = []
        for d in cur:
            rows.append((d, "acme login", "/login", 2, 10, 1.0))
            rows.append((d, "widget price", "/shop/widget", 5, 100, 4.0))
        rows.append((date(2026, 3, 25), "new thing", "/blog/new", 1, 20, 15.0))
        rows.append((date(2026, 3, 23), "volatile", "/blog/volatile", 2, 10, 6.0))
        rows.append((date(2026, 3, 24), "volatile", "/blog/volatile", 0, 5, 100.0))
        for d in prev:
            rows.append((d, "acme login", "/login", 1, 10, 1.0))
            rows.append((d, "widget price", "/shop/widget", 10, 100, 3.0))
        rows.append((date(2026, 3, 16), "old thing", "/blog/old", 3, 30, 8.0))
        site_days, page_days = {}, {}
        for d, q, p, c, i, pos in rows:
            url = "https://example.com" + p
            GscQueryDay.objects.create(site=site, date=d, query=q, clicks=c, impressions=i, position=pos)
            GscQueryPageDay.objects.create(site=site, date=d, query=q, page=url, clicks=c, impressions=i, position=pos)
            a = site_days.setdefault(d, [0, 0])
            a[0] += c
            a[1] += i
            extra = (1, 5) if p == "/shop/widget" else (0, 0)
            page_days[(d, url)] = (c + extra[0], i + extra[1], pos)
        for (d, url), (c, i, pos) in page_days.items():
            GscPageDay.objects.create(site=site, date=d, page=url, clicks=c, impressions=i, position=pos)
        for d, (c, i) in site_days.items():
            GscSiteDay.objects.create(site=site, date=d, clicks=c + 3, impressions=i + 50, position=5.0)
        for d in cur + prev:
            n = 2 if d in cur else 1
            GscCountryDay.objects.create(site=site, date=d, country="gbr", clicks=5 * n, impressions=50, position=4.0)
            GscCountryDay.objects.create(site=site, date=d, country="usa", clicks=1, impressions=10 * n, position=9.0)
            GscDeviceDay.objects.create(site=site, date=d, device="MOBILE", clicks=3 * n, impressions=40, position=5.0)
            GscDeviceDay.objects.create(site=site, date=d, device="DESKTOP", clicks=2, impressions=20, position=6.0)
            GscTypeSiteDay.objects.create(site=site, date=d, search_type="discover", clicks=n, impressions=10, position=None)
            GscTypePageDay.objects.create(site=site, date=d, search_type="discover", page="https://example.com/blog/new",
                                          clicks=n, impressions=10, position=None)
        grp = KeywordGroup.objects.create(site=site, name="Products", priority=True)
        Keyword.objects.create(site=site, text="widget price", group=grp, volume=100)
        Keyword.objects.create(site=site, text="never seen")
        cls.user = get_user_model().objects.create_user("eng-test", password="x", is_staff=True)

    def setUp(self):
        cache.clear()

    def ctx(self, qs="range=7d", user=None):
        return build_context(self.site, st(qs), user)


class ContextTests(FixtureMixin, TestCase):
    def test_bounds_and_ranges(self):
        c = self.ctx()
        self.assertEqual(c.through, T)
        self.assertEqual(c.range, DateRange(T - 6 * D, T))
        self.assertEqual(c.compare, DateRange(T - 13 * D, T - 7 * D))

    def test_custom_compare_warnings(self):
        c = self.ctx("range=7d&cmp=custom&cstart=2026-03-20&cend=2026-03-23")
        self.assertIn("The comparison period overlaps the selected range.", c.warnings)
        self.assertIn("The comparison period is not the same length as the selected range.", c.warnings)

    def test_range_before_data_warns(self):
        self.assertTrue(any("Data starts on" in w for w in self.ctx("range=28d").warnings))

    def test_sources(self):
        cases = {
            "": (None, "site_day"), "f=query:contains:a": (None, "query_day"),
            "f=page:contains:a": ("query", "query_page_day"), "f=pos:top10": ("page", "query_page_day"),
            "f=country:include:gbr": (None, "country_day"), "f=device:include:MOBILE": ("country", "live"),
            "f=brand:only&f=page:contains:x": (None, "query_page_day"), "f=group:999": None,
        }
        self.assertEqual(choose_source(self.ctx("range=7d")), "site_day")
        self.assertEqual(choose_source(self.ctx("range=7d"), "branded"), "site_day+query_day")
        self.assertEqual(choose_source(self.ctx("f=page:contains:a"), "branded"), "page_day+query_page_day")
        for qs, want in cases.items():
            if want is None:
                with self.assertRaises(StateError):
                    self.ctx(qs)
                continue
            self.assertEqual(choose_source(self.ctx(qs), want[0]), want[1], qs)
        self.assertEqual(choose_source(self.ctx("type=discover")), "type_site_day")
        self.assertEqual(choose_source(self.ctx("type=discover&f=page:contains:a")), "type_page_day")
        self.assertEqual(choose_source(self.ctx("type=discover"), "query"), "unavailable")


class FilterCompileTests(FixtureMixin, TestCase):
    def test_bad_regex(self):
        with self.assertRaises(StateError) as e:
            self.ctx("f=query:regex:(abc")
        self.assertTrue(str(e.exception).endswith("this pattern is not valid"))
        self.assertEqual(e.exception.raw, "query:regex:(abc")

    def test_brand_needs_terms(self):
        with self.assertRaises(StateError):
            build_context(self.other, st("f=brand:only"))
        f = self.ctx("f=brand:exclude").filters
        self.assertFalse(f.query("acme login"))
        self.assertTrue(f.query("widget"))
        self.assertEqual(f.chips[0]["label"], "Non-Branded Queries")

    def test_foreign_ids(self):
        c = TopicCluster.objects.create(site=self.other, name="X", rules=[{"field": "query", "op": "contains", "value": "a"}])
        with self.assertRaises(StateError):
            self.ctx(f"f=cluster:{c.id}")
        other_user = get_user_model().objects.create_user("eng-other", password="x")
        sf = SavedFilter.objects.create(user=other_user, site=None, name="Mine", params="f=query%3Acontains%3Aa")
        with self.assertRaises(StateError):
            self.ctx(f"f=saved:{sf.id}", user=self.user)

    def test_saved_expands(self):
        sf = SavedFilter.objects.create(user=self.user, site=self.site, name="Shop mobile",
                                        params="f=page%3Acontains%3Ashop&f=device%3Ainclude%3AMOBILE&f=saved%3A1")
        f = self.ctx(f"f=saved:{sf.id}", user=self.user).filters
        self.assertEqual(f.levels, {"page", "device"})
        self.assertEqual(f.chips, [{"f": f"saved:{sf.id}", "label": "Shop mobile", "level": "page",
                                    "priority": False, "error": None}])

    def test_country_device_and_gsc(self):
        f = self.ctx("f=country:exclude:gbr,usa&f=device:include:MOBILE&f=query:not_any:a%0Ab").filters
        self.assertFalse(f.country("gbr"))
        self.assertTrue(f.country("fra"))
        self.assertTrue(f.device("MOBILE"))
        self.assertFalse(f.device("TABLET"))
        self.assertIn({"dimension": "country", "operator": "notEquals", "expression": "usa"}, f.gsc)
        self.assertIn({"dimension": "device", "operator": "equals", "expression": "MOBILE"}, f.gsc)
        self.assertIn({"dimension": "query", "operator": "excludingRegex", "expression": "(?i)(a|b)"}, f.gsc)
        f = self.ctx("f=query:regex:(?<!x)y&f=country:include:gbr,usa").filters
        self.assertEqual(f.live_dims, {"query", "country"})

    def test_labels(self):
        cases = {
            "query:contains:x": "Query contains x", "query:not_contains:x": "Query doesn't contain x",
            "query:equals:x": "Query is x", "query:not_equals:x": "Query isn't x",
            "query:regex:x": "Query matches regex x", "query:any:a\nb\nc": "Query matches any of 3",
            "query:not_any:a\nb": "Query matches none of 2", "page:equals:https://example.com/a": "Page is /a",
            "country:include:gbr": "Country is United Kingdom", "country:include:gbr,usa,irl": "Country is any of 3",
            "country:exclude:gbr": "Country isn't United Kingdom", "device:include:MOBILE": "Device is Mobile",
            "pos:top10": "Top 10", "pos:11to20": "Position 11 to 20", "preset:paa": "People Also Ask",
            "preset:longtail": "Long Tail Keywords", "preset:llm": "LLM Queries", "priority": "Priority Pages",
            "brand:only": "Branded Queries",
        }
        for raw, label in cases.items():
            self.assertEqual(filter_label(self.site, parse_filter(raw)), label, raw)

    def test_priority_pages(self):
        TopicCluster.objects.create(site=self.site, name="Brand", priority=True,
                                    rules=[{"field": "query", "op": "contains", "value": "acme"}])
        ContentGroup.objects.create(site=self.site, name="Blog", priority=True,
                                    rules=[{"field": "page", "op": "contains", "value": "/blog/new"}])
        f = self.ctx("f=priority").filters
        self.assertTrue(f.page("https://example.com/login"))
        self.assertTrue(f.page("https://example.com/blog/new"))
        self.assertFalse(f.page("https://example.com/shop/widget"))
        self.assertTrue(f.chips[0]["priority"])


class ChartTests(FixtureMixin, TestCase):
    def test_unfiltered_equals_site_day(self):
        out = S.chart(self.ctx())
        self.assertEqual(out["source"], "site_day")
        self.assertEqual(out["totals"]["cur"], {"clicks": 73, "impressions": 1155, "ctr": 0.0632, "position": 5.0})
        self.assertEqual(out["totals"]["prev"]["clicks"], 101)
        self.assertEqual(out["totals"]["change"]["clicks"], {"abs": -28, "pct": -27.7, "better": False, "new": False})
        self.assertEqual(out["series"]["cur"]["clicks"], [10, 12, 10, 11, 10, 10, 10])
        self.assertEqual(len(out["prev_buckets"]), 7)
        self.assertEqual(out["prev_buckets"][0], {"start": "2026-03-15", "end": "2026-03-15"})

    def test_empty_buckets_and_off(self):
        out = S.chart(self.ctx("range=14d&cmp=off"))
        self.assertIsNone(out["compare"])
        self.assertIsNone(out["series"]["prev"])
        self.assertIsNone(out["totals"]["change"])
        out = S.chart(self.ctx("range=28d"))
        self.assertIsNone(out["series"]["cur"]["clicks"][0])
        self.assertIsNone(out["series"]["prev"]["clicks"][0])

    def test_week_buckets(self):
        out = S.chart(self.ctx("range=28d&g=week"))
        self.assertEqual(out["range"]["start"], "2026-03-01")
        self.assertEqual(out["totals"], S.chart(self.ctx("range=28d&g=day"))["totals"])
        self.assertTrue(out["buckets"][-1]["partial"])
        self.assertEqual(out["series"]["cur"]["clicks"][-1], 63)

    def test_filtered_sources(self):
        out = S.chart(self.ctx("range=7d&f=query:contains:widget"))
        self.assertEqual((out["source"], out["totals"]["cur"]["clicks"], out["totals"]["cur"]["position"]),
                         ("query_day", 35, 4.0))
        out = S.chart(self.ctx("range=7d&f=page:equals:/shop/widget"))
        self.assertEqual((out["source"], out["totals"]["cur"]["clicks"]), ("page_day", 42))
        out = S.chart(self.ctx("range=7d&f=query:contains:widget&f=page:contains:shop"))
        self.assertEqual((out["source"], out["totals"]["cur"]["clicks"]), ("query_page_day", 35))

    def test_position_filter_per_day(self):
        out = S.chart(self.ctx("range=7d&f=pos:top10"))
        self.assertEqual(out["source"], "query_day")
        self.assertEqual(out["totals"]["cur"]["clicks"], 14 + 35 + 2)
        self.assertEqual(out["totals"]["cur"]["impressions"], 70 + 700 + 10)
        out = S.chart(self.ctx("range=7d&f=pos:top10&f=page:contains:/blog/"))
        self.assertEqual((out["source"], out["totals"]["cur"]["clicks"]), ("query_page_day", 2))
        out = S.chart(self.ctx("range=7d&f=pos:11to20"))
        self.assertEqual(out["totals"]["cur"]["clicks"], 1)
        out = S.pages(self.ctx("range=7d&f=pos:top10"))
        self.assertEqual(out["source"], "query_page_day")
        self.assertEqual({r["label"]: r["cur"]["clicks"] for r in out["rows"]},
                         {"/login": 14, "/shop/widget": 35, "/blog/volatile": 2})

    def test_non_web(self):
        c = self.ctx("range=7d&type=discover")
        out = S.chart(c)
        self.assertEqual((out["source"], out["totals"]["cur"]["clicks"]), ("type_site_day", 14))
        self.assertIsNone(out["totals"]["cur"]["position"])
        self.assertEqual(S.queries(c)["unavailable"]["code"], "non_web")
        self.assertEqual(S.pages(c)["source"], "type_page_day")
        self.assertEqual(S.chart(self.ctx("type=discover&f=query:contains:a"))["unavailable"]["code"], "non_web_filter")


class ListTests(FixtureMixin, TestCase):
    def test_queries_all(self):
        out = S.queries(self.ctx())
        self.assertEqual(out["source"], "query_day")
        self.assertEqual([r["key"] for r in out["rows"]], ["widget price", "acme login", "volatile", "new thing"])
        r = out["rows"][0]
        self.assertEqual(r["cur"], {"clicks": 35, "impressions": 700, "ctr": 0.05, "position": 4.0})
        self.assertEqual(r["change"], {"abs": -35, "pct": -50.0, "better": False, "new": False})
        self.assertTrue(r["tracked"])
        self.assertEqual(r["filter"], "query:equals:widget price")
        self.assertEqual(r["serp"], "https://www.google.com/search?q=widget+price&pws=0")
        self.assertEqual(out["total_rows"], 4)

    def test_growing_decaying(self):
        out = S.queries(self.ctx(), tab="growing")
        self.assertEqual([r["key"] for r in out["rows"]], ["volatile", "new thing", "acme login"])
        out = S.queries(self.ctx(), tab="decaying")
        self.assertEqual([r["key"] for r in out["rows"]], ["old thing", "widget price"])
        self.assertEqual(out["rows"][0]["change"]["pct"], -100.0)
        out = S.queries(self.ctx(), tab="decaying", metric="position")
        self.assertEqual([r["key"] for r in out["rows"]], ["widget price"])
        out = S.queries(self.ctx("cmp=off"), tab="growing")
        self.assertEqual((out["rows"], out["notice"]), ([], S.NO_COMPARISON))
        out = S.pages(self.ctx(), tab="growing", metric="impressions")
        self.assertEqual([r["label"] for r in out["rows"]], ["/blog/new", "/blog/volatile"])

    def test_pages_and_groups(self):
        out = S.pages(self.ctx())
        self.assertEqual(out["rows"][0]["label"], "/shop/widget")
        self.assertEqual(out["rows"][0]["cur"]["clicks"], 42)
        out = S.groups(self.ctx())
        self.assertTrue(out["auto"])
        got = {r["key"]: (r["cur"]["clicks"], r["filter"]) for r in out["rows"]}
        self.assertEqual(got["/shop/"], (42, "page:regex:^https?://[^/]+/shop(/|$)"))
        self.assertEqual(got["/blog/"][0], 3)
        self.assertEqual(got["/"], (14, "page:not_regex:^https?://[^/]+/(blog|shop)(/|$)"))
        root = build_context(self.site, st("range=7d&f=" + quote(got["/"][1], safe="")))
        self.assertEqual(S.chart(root)["totals"]["cur"]["clicks"], 14)
        ContentGroup.objects.create(site=self.site, name="Blog", rules=[{"field": "page", "op": "contains", "value": "/blog/"}])
        ContentGroup.objects.create(site=self.site, name="Widget queries", priority=True,
                                    rules=[{"field": "query", "op": "contains", "value": "widget"}])
        out = S.groups(self.ctx())
        self.assertFalse(out["auto"])
        got = {r["label"]: r["cur"]["clicks"] for r in out["rows"]}
        self.assertEqual(got, {"Blog": 3, "Widget queries": 35})
        self.assertEqual(out["source"], "page_day+query_page_day")

    def test_clusters(self):
        self.assertEqual(S.clusters(self.ctx())["unavailable"]["code"], "no_clusters")
        a = TopicCluster.objects.create(site=self.site, name="Brand", priority=True,
                                        rules=[{"field": "query", "op": "contains", "value": "acme"}])
        TopicCluster.objects.create(site=self.site, name="Things", rules=[{"field": "query", "op": "regex", "value": "thing$"}])
        TopicCluster.objects.create(site=self.site, name="All", rules=[{"field": "query", "op": "any", "value": ["acme", "thing"]}])
        TopicCluster.objects.create(site=self.site, name="Shop", rules=[{"field": "page", "op": "contains", "value": "/shop/"}])
        out = S.clusters(self.ctx())
        got = {r["label"]: (r["cur"]["clicks"], r["prev"]["clicks"]) for r in out["rows"]}
        self.assertEqual(got, {"Brand": (14, 7), "Things": (1, 3), "All": (15, 10), "Shop": (35, 70)})
        self.assertEqual(out["source"], "query_day+query_page_day")
        brand = next(r for r in out["rows"] if r["label"] == "Brand")
        self.assertEqual((brand["filter"], brand["priority"], brand["id"]), (f"cluster:{a.id}", True, a.id))
        rows = S.queries(self.ctx())["rows"]
        self.assertTrue(next(r for r in rows if r["key"] == "acme login")["priority"])
        out = S.chart(self.ctx(f"range=7d&f=cluster:{a.id}"))
        self.assertEqual(out["totals"]["cur"]["clicks"], 14)

    def test_countries_devices(self):
        out = S.countries(self.ctx())
        self.assertEqual(out["source"], "country_day")
        r = out["rows"][0]
        self.assertEqual((r["key"], r["label"], r["iso2"], r["cur"]["clicks"], r["filter"]),
                         ("gbr", "United Kingdom", "gb", 70, "country:include:gbr"))
        out = S.devices(self.ctx(), tab="decaying")
        self.assertEqual(out["rows"], [])
        out = S.devices(self.ctx(), tab="growing")
        self.assertEqual([r["label"] for r in out["rows"]], ["Mobile"])
        out = S.countries(self.ctx("range=7d&f=country:include:usa"))
        self.assertEqual([r["key"] for r in out["rows"]], ["usa"])

    def test_new_rankings(self):
        out = S.new_rankings(self.ctx())
        self.assertEqual([r["key"] for r in out["rows"]], ["new thing", "volatile"])
        self.assertIsNone(out["rows"][0]["change"]["pct"])
        out = S.new_rankings(self.ctx(), kind="pages")
        self.assertEqual([r["label"] for r in out["rows"]], ["/blog/new", "/blog/volatile"])
        self.assertEqual(S.new_rankings(self.ctx("cmp=off"))["unavailable"]["code"], "no_comparison")

    def test_tracked(self):
        out = S.tracked(self.ctx())
        self.assertEqual([r["key"] for r in out["rows"]], ["widget price", "never seen"])
        first, last = out["rows"]
        self.assertEqual((first["group"], first["volume"], first["priority"]), ("Products", 100, True))
        self.assertEqual(last["cur"], {"clicks": 0, "impressions": 0, "ctr": None, "position": None})
        out = S.tracked(self.ctx("range=7d&f=query:contains:never"))
        self.assertEqual([r["key"] for r in out["rows"]], ["never seen"])


class BrandedTests(FixtureMixin, TestCase):
    def test_anonymized(self):
        out = S.branded(self.ctx())
        self.assertEqual(out["source"], "site_day+query_day")
        self.assertEqual(out["totals"]["cur"], {"branded": 14, "non_branded": 38, "anonymized": 21, "total": 73})
        self.assertEqual(out["totals"]["prev"], {"branded": 7, "non_branded": 73, "anonymized": 21, "total": 101})
        self.assertEqual(out["series"]["cur"]["anonymized"], [3] * 7)
        self.assertEqual(out["share"]["cur"]["anonymized"], round(21 / 73, 4))
        self.assertEqual(out["change"]["branded"], {"abs": 7, "pct": 100.0, "better": True, "new": False})

    def test_floor_and_filters(self):
        GscSiteDay.objects.filter(site=self.site, date=T).update(clicks=0)
        out = S.branded(self.ctx())
        self.assertEqual(out["series"]["cur"]["anonymized"][-1], 0)
        out = S.branded(self.ctx("range=7d&f=page:contains:/shop/"))
        self.assertEqual(out["source"], "page_day+query_page_day")
        self.assertEqual(out["totals"]["cur"], {"branded": 0, "non_branded": 35, "anonymized": 7, "total": 42})
        out = S.branded(self.ctx("range=7d&f=query:contains:a"), metric="impressions")
        self.assertEqual(out["totals"]["cur"]["anonymized"], 0)
        self.assertEqual(S.branded(build_context(self.other, st()))["unavailable"]["code"], "no_brand")


class CountingTests(FixtureMixin, TestCase):
    def test_buckets(self):
        out = S.query_counting(self.ctx())
        cur = out["series"]["cur"]
        self.assertEqual(cur["total"], [2, 3, 3, 3, 2, 2, 2])
        self.assertEqual(cur["1-3"], [1] * 7)
        self.assertEqual(cur["4-10"], [1, 2, 1, 1, 1, 1, 1])
        self.assertEqual(cur["11-20"], [0, 0, 0, 1, 0, 0, 0])
        self.assertEqual(cur["21+"], [0, 0, 1, 0, 0, 0, 0])
        self.assertEqual(out["avg"]["cur"]["total"], 2.4)
        self.assertEqual(out["avg"]["prev"]["total"], 2.1)
        self.assertEqual(out["change"]["total"], {"abs": 0.3, "pct": 14.3, "better": True, "new": False})

    def test_filtered_paths_agree(self):
        fast = S.query_counting(self.ctx("range=14d"))["series"]["cur"]
        slow = S.query_counting(self.ctx("range=14d&f=query:not_contains:zzz"))["series"]["cur"]
        pages = S.query_counting(self.ctx("range=14d&f=page:contains:example.com"))["series"]["cur"]
        self.assertEqual(fast, slow)
        self.assertEqual(fast, pages)

    def test_week_mean_and_page_merge(self):
        GscQueryPageDay.objects.create(site=self.site, date=T, query="widget price",
                                       page="https://example.com/shop/other", clicks=0, impressions=100, position=30.0)
        out = S.query_counting(self.ctx("range=7d&f=page:contains:/shop/"))
        self.assertEqual(out["series"]["cur"]["total"][-1], 1)
        self.assertEqual(out["series"]["cur"]["11-20"][-1], 1)
        out = S.query_counting(self.ctx("range=28d&g=week"))
        self.assertEqual(out["series"]["cur"]["total"][-1], 2.5)


class ExpandExportTests(FixtureMixin, TestCase):
    def test_expand(self):
        out = S.expand(self.ctx(), "queries", sort="label", search="I", per=2, page=2)
        self.assertEqual(out["total_rows"], 4)
        self.assertEqual((out["pages"], out["page"], out["dir"]), (2, 2, "asc"))
        self.assertEqual([r["key"] for r in out["rows"]], ["volatile", "widget price"])
        out = S.expand(self.ctx(), "queries", sort="position")
        self.assertEqual(out["rows"][0]["key"], "acme login")
        out = S.expand(self.ctx(), "new_queries")
        self.assertEqual((out["section"], out["kind"], out["total_rows"]), ("new", "queries", 2))
        self.assertEqual((out["sort"], out["dir"]), (None, None))
        card = S.queries(self.ctx(), tab="growing", limit=100)["rows"]
        out = S.expand(self.ctx(), "queries", tab="growing")
        self.assertEqual([r["key"] for r in out["rows"]], [r["key"] for r in card])
        self.assertIsNone(out["sort"])
        with mock.patch.object(S, "MAX_ROWS", 2):
            out = S.expand(self.ctx(), "queries")
        self.assertTrue(out["capped"])
        self.assertEqual(out["total_rows"], 2)
        out = S.expand(self.ctx(), "tracked", sort="change", desc=False)
        self.assertEqual(out["columns"][:3], ["label", "group", "volume"])

    def test_export(self):
        header, rows = S.export_rows(self.ctx(), "queries")
        rows = list(rows)
        self.assertEqual(header[:5], ["Query", "Clicks", "Impressions", "CTR", "Position"])
        self.assertEqual(rows[0], ["widget price", 35, 700, "5.00%", "4.0", 70, 700, "10.00%", "3.0"])
        header, rows = S.export_rows(self.ctx("cmp=off"), "pages")
        self.assertEqual(header, ["Page", "Clicks", "Impressions", "CTR", "Position"])
        self.assertEqual(list(rows)[0][0], "https://example.com/shop/widget")
        header, rows = S.export_rows(self.ctx(), "chart")
        self.assertEqual(header[5], "Previous date")
        self.assertEqual(rows[0][:2], ["2026-03-22", 10])
        header, rows = S.export_rows(self.ctx(), "counting")
        self.assertEqual(rows[0], ["2026-03-22", 2, 1, 1, 0, 0])
        header, rows = S.export_rows(self.ctx(), "branded")
        self.assertEqual(rows[0], ["2026-03-22", 2, 5, 3])
        header, rows = S.export_rows(self.ctx(), "tracked")
        self.assertEqual(header[:2], ["Keyword", "Group"])


class MetaPreviewTests(FixtureMixin, TestCase):
    def test_meta(self):
        SavedFilter.objects.create(user=self.user, site=None, name="No params", params="f=page%3Anot_contains%3A%3F")
        GscTypeSiteDay.objects.create(site=self.site, date=date(2026, 3, 1), search_type="news", clicks=0,
                                      impressions=0, position=None)
        m = S.meta(self.ctx("range=7d&g=day&f=query:contains:acme", user=self.user))
        self.assertEqual(m["query"], "range=7d&f=query%3Acontains%3Aacme")
        self.assertEqual(m["presets"][0]["label"], "Saturday 28 Mar")
        self.assertEqual(len(m["presets"]), 18)
        self.assertEqual([o["id"] for o in m["compare_options"]], ["off", "prev", "yoy", "pm", "custom"])
        self.assertEqual(m["chips"][0]["label"], "Query contains acme")
        self.assertEqual(m["saved_filters"][0]["name"], "No params")
        self.assertEqual(m["countries"][0]["code"], "gbr")
        self.assertTrue(m["brand_configured"])
        has = {t["id"]: t["has_data"] for t in m["search_types"]}
        self.assertEqual(has, {"web": True, "ai": False, "ai_disc": False, "discover": True, "news": False, "image": False, "video": False})

    def test_preview(self):
        out = S.preview_rules(self.site, "cluster", [{"field": "query", "op": "contains", "value": "thing"}])
        self.assertEqual((out["matches"], out["unit"], out["sample"]), (2, "queries", ["old thing", "new thing"]))
        out = S.preview_rules(self.site, "group", [{"field": "page", "op": "contains", "value": "/nothing/"}])
        self.assertEqual(out["warnings"], ["These expressions do not match any pages"])
        out = S.preview_rules(self.site, "group", [{"field": "query", "op": "contains", "value": "widget"}])
        self.assertEqual(out["sample"], ["https://example.com/shop/widget"])
        out = S.preview_rules(self.site, "brand", {"brand_keywords": "ACME", "brand_regex": ""})
        self.assertEqual(out["sample"], ["acme login"])
        with self.assertRaises(StateError):
            S.preview_rules(self.site, "cluster", [{"field": "query", "op": "regex", "value": "("}])


class FakeLive:
    class LiveError(Exception):
        pass

    class LiveRangeError(Exception):
        pass

    def __init__(self, rows=None, error=None, earliest=date(2025, 1, 1)):
        self.calls = []
        self.rows = rows or (lambda start, end, dims: [])
        self.error = error
        self.earliest = earliest

    def live_earliest(self, today=None):
        return self.earliest

    def live_query(self, site, start, end, dimensions, filters=(), search_type="web", row_limit=50000):
        self.calls.append({"start": start, "end": end, "dims": list(dimensions), "filters": list(filters)})
        if self.error:
            raise self.error
        return self.rows(start, end, list(dimensions))


def live_rows(start, end, dims):
    cur = start >= T - 6 * D
    base = {"country": ["gbr", "fra"], "device": ["MOBILE", "DESKTOP"], "query": ["widget price", "acme login"]}
    out = []
    for n in range(2):
        keys = []
        for dim in dims:
            keys.append(start.isoformat() if dim == "date" else base[dim][n])
        out.append({"keys": keys, "clicks": (10 if cur else 5) * (n + 1), "impressions": 100, "ctr": 0.1,
                    "position": 3.0 + n})
    return out


class LiveTests(FixtureMixin, TestCase):
    def patch(self, fake):
        return mock.patch("tracker.analytics.data.live_client", return_value=fake)

    def test_countries_with_query_filter(self):
        fake = FakeLive(live_rows)
        with self.patch(fake):
            out = S.countries(self.ctx("range=7d&f=query:contains:widget"))
        self.assertTrue(out["live"])
        self.assertEqual(out["source"], "live")
        self.assertEqual([r["key"] for r in out["rows"]], ["fra", "gbr"])
        self.assertEqual(out["rows"][0]["cur"]["clicks"], 20)
        self.assertEqual(out["rows"][0]["prev"]["clicks"], 10)
        self.assertEqual(fake.calls[0]["dims"], ["country"])
        self.assertEqual(fake.calls[0]["filters"], [{"dimension": "query", "operator": "contains", "expression": "widget"}])
        self.assertEqual(len(fake.calls), 2)

    def test_python_side_filters(self):
        fake = FakeLive(live_rows)
        with self.patch(fake):
            out = S.devices(self.ctx("range=7d&f=country:include:gbr,irl"))
        self.assertEqual(fake.calls[0]["dims"], ["device", "country"])
        self.assertEqual([r["key"] for r in out["rows"]], ["MOBILE"])
        with self.patch(fake):
            out = S.chart(self.ctx("range=7d&f=device:include:MOBILE&f=pos:top3"))
        self.assertEqual(fake.calls[-1]["dims"], ["date", "query"])
        # site level positions decide
        self.assertEqual(out["totals"]["cur"]["clicks"], 20)

    def test_live_errors(self):
        with self.patch(FakeLive(live_rows, earliest=date(2026, 3, 20))):
            out = S.countries(self.ctx("range=7d&f=query:contains:a"))
        self.assertEqual(out["unavailable"]["code"], "live_range")
        self.assertNotIn("rows", out)
        with self.patch(FakeLive(error=FakeLive.LiveError("Quota exceeded."))):
            out = S.queries(self.ctx("range=7d&f=country:include:gbr"))
        self.assertEqual(out["unavailable"], {"code": "live_error", "message": "Quota exceeded."})

    def test_cap_warning(self):
        many = lambda s, e, dims: [{"keys": [f"q{n}"], "clicks": 1, "impressions": 1, "ctr": 1.0, "position": 1.0}  # noqa: E731
                                   for n in range(3)]
        with self.patch(FakeLive(many)), mock.patch("tracker.analytics.data.MAX_ROWS", 3):
            out = S.queries(self.ctx("range=7d&f=device:include:MOBILE"))
        self.assertIn("Live data capped at 50,000 rows.", out["warnings"])


class ConsistencyTests(FixtureMixin, TestCase):
    def patch(self, fake):
        return mock.patch("tracker.analytics.data.live_client", return_value=fake)

    def test_position_rule_is_site_level(self):
        url = "https://example.com/shop/other"
        for d in days(T - 6 * D, T):
            GscQueryPageDay.objects.create(site=self.site, date=d, query="widget price", page=url, clicks=1,
                                           impressions=20, position=30.0)
        rows = {r["url"]: r["cur"] for r in S.pages(self.ctx("range=7d&f=pos:top10"))["rows"]}
        self.assertEqual(rows[url]["clicks"], 7)
        for page, want in rows.items():
            out = S.chart(self.ctx("range=7d&f=pos:top10&f=" + quote(f"page:equals:{page}")))
            got = out["totals"]["cur"]
            self.assertEqual((got["clicks"], got["impressions"]), (want["clicks"], want["impressions"]), page)

    def test_page_row_click_is_exact(self):
        frag = "https://example.com/shop/widget#price"
        www = "https://www.example.com/shop/widget"
        for d in days(T - 6 * D, T):
            GscPageDay.objects.create(site=self.site, date=d, page=frag, clicks=1, impressions=7, position=2.0)
            GscPageDay.objects.create(site=self.site, date=d, page=www, clicks=1, impressions=3, position=2.0)
        rows = {r["url"]: r for r in S.pages(self.ctx("range=7d"))["rows"]}
        self.assertEqual(rows[frag]["label"], "/shop/widget#price")
        for url, row in rows.items():
            c = self.ctx("range=7d&f=" + quote(row["filter"]))
            self.assertEqual(S.chart(c)["totals"]["cur"]["impressions"], row["cur"]["impressions"], url)
            self.assertEqual([r["url"] for r in S.pages(c)["rows"]], [url])

    def test_missing_extras_use_live_or_say_so(self):
        GscCountryDay.objects.filter(site=self.site).delete()
        fake = FakeLive(live_rows)
        with self.patch(fake):
            out = S.countries(self.ctx("range=7d"))
        self.assertEqual((out["source"], out["live"]), ("live", True))
        self.assertEqual(fake.calls[0]["dims"], ["country"])
        with self.patch(FakeLive(live_rows, earliest=T)):
            out = S.countries(self.ctx("range=7d"))
        self.assertEqual(out["unavailable"]["code"], "not_synced")
        GscQueryPageDay.objects.filter(site=self.site, date__lt=T - 6 * D).delete()
        with self.patch(FakeLive(live_rows, earliest=T)):
            out = S.queries(self.ctx("range=7d&f=page:contains:shop"))
        self.assertEqual(out["source"], "query_page_day")
        self.assertIn("Query and page data starts on 22 Mar 2026.", out["warnings"])
        self.assertEqual(out["rows"][0]["cur"]["clicks"], 35)

    def test_slow_regex_is_a_red_chip(self):
        GscQueryDay.objects.create(site=self.site, date=T, query="a" * 45 + "b", clicks=0, impressions=1, position=50)
        with mock.patch.object(rx, "STEP", 0.01):
            with self.assertRaises(StateError) as e:
                self.ctx("range=7d&f=" + quote("query:regex:(a|aa)+$"))
            self.assertEqual(e.exception.raw, "query:regex:(a|aa)+$")
            self.assertIn("too slow", str(e.exception))
            with self.assertRaises(StateError):
                self.ctx("range=7d&f=" + quote("query:regex:(a|aa)+$"))
            TopicCluster.objects.create(site=self.site, name="Slow",
                                        rules=[{"field": "query", "op": "regex", "value": "(a|aa)+$"}])
            out = S.clusters(self.ctx("range=7d"))
        self.assertIn("Topic Slow was skipped: its regex is too slow.", out["warnings"])

    def test_refused_regex_skips_only_its_topic(self):
        for name, value in (("Big", "a{90000}"), ("Fine", "widget")):
            TopicCluster.objects.create(site=self.site, name=name, priority=True,
                                        rules=[{"field": "query", "op": "regex", "value": value}])
        out = S.clusters(self.ctx("range=7d"))
        self.assertEqual([r["label"] for r in out["rows"]], ["Fine"])
        self.assertIn("Topic Big was skipped: Rule 1: regex is not valid (too complex, make it simpler)", out["warnings"])
        self.assertEqual(S.queries(self.ctx("range=7d&f=priority"))["rows"][0]["label"], "widget price")
        with self.assertRaises(StateError):
            S.preview_rules(self.site, "brand", {"brand_regex": "a{90000}"})

    def test_saved_label_needs_owner(self):
        other = get_user_model().objects.create_user("eng-other2", password="x")
        sf = SavedFilter.objects.create(user=other, site=self.site, name="Secret", params="f=query%3Acontains%3Aa")
        f = parse_filter(f"saved:{sf.id}")
        self.assertEqual(filter_label(self.site, f, self.user), f"Saved filter {sf.id}")
        self.assertEqual(filter_label(self.site, f, other), "Secret")

    def test_custom_compare_with_weeks(self):
        c = self.ctx("range=custom&start=2026-03-04&end=2026-03-28&g=week&cmp=custom&cstart=2026-02-07&cend=2026-03-03")
        self.assertEqual((c.granularity, c.range), ("week", DateRange(date(2026, 3, 4), T)))
        self.assertEqual(c.compare, DateRange(date(2026, 2, 7), date(2026, 3, 3)))
        self.assertFalse([w for w in c.warnings if "comparison" in w])
        cur, prev = c.buckets[-1], c.prev_buckets[-1]
        self.assertEqual((cur.end - cur.start).days, (prev.end - prev.start).days)

    def test_custom_dates_have_a_floor(self):
        c = self.ctx("range=custom&start=0202-01-01&end=2026-03-28&cmp=yoy&g=month")
        self.assertEqual(c.range.start, date(2023, 3, 28))
        self.assertTrue(any(w.startswith("Dates before 28 Mar 2023 are not available") for w in c.warnings))
        self.assertIsNone(S.chart(c)["unavailable"])
        c = self.ctx("range=7d&cmp=custom&cstart=0001-01-01&cend=0001-01-07")
        self.assertEqual(c.compare, DateRange(date(2023, 3, 28), date(2023, 3, 28)))
        self.assertEqual(S.meta(c)["min_date"], "2023-03-28")


class CountryTableTests(SimpleTestCase):
    def test_lookup(self):
        self.assertEqual(COUNTRIES["gbr"], ("gb", "United Kingdom"))
        self.assertEqual(country_info("zzz"), ("", "Unknown Region"))
        self.assertEqual(country_info("abc"), ("", "ABC"))

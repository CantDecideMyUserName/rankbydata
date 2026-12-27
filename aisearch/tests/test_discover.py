import json
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.http import QueryDict
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.tests.fake import LoginMixin
from aisearch.models import AiDiscoverCountryDay
from ask import tools as ask_tools
from ask.tests.base import AskCase
from reports.tests.test_sheets import Read
from tracker import sync
from tracker.analytics import overview as ov, sections as S
from tracker.models import (
    ContentGroup, GscCountryDay, GscDeviceDay, GscPageDay, GscTypePageDay, GscTypeSiteDay, Portfolio, SyncRun, TopicCluster,
)
from tracker.share import links
from tracker.sources import gsc
from tracker.tests.test_mcp import DOMAIN, Base as McpBase

from . import world as w

TODAY = date.today()
A = "https://x.test/shop/a"
BUSY = (w.FIRST_DAY + 3 * w.DAY, w.FIRST_DAY + 5 * w.DAY, w.FIRST_DAY + 90 * w.DAY)
NO_SEARCHES = "Google does not share queries for AI in Discover."
NO_DEVICES = "Google does not share devices for AI in Discover."


# a row for every day, most of them zero
def google(busy=(), broken=()):
    def post(url, body, **kw):
        dims = body["dimensions"]
        if "device" in dims:
            raise RuntimeError("400: Requests for Discover cannot be grouped by device.")
        if set(broken) & set(dims):
            raise RuntimeError("500: down")
        keys, out = {"page": [A], "country": ["gbr", "USA"]}.get(dims[-1], [None]), []
        for d in w.every(date.fromisoformat(body["startDate"]), date.fromisoformat(body["endDate"])):
            if d in busy:
                out += [{"keys": [d.isoformat(), *([k] if k else [])], "clicks": 2 // len(keys), "impressions": 50 // len(keys),
                         "ctr": .04} for k in keys]
            elif dims == ["date"]:
                out.append({"keys": [d.isoformat()], "clicks": 0, "impressions": 0, "ctr": 0})
        return {"rows": out, "responseAggregationType": "byPage"}

    return post


class SyncTests(TestCase):
    def setUp(self):
        self.site = w.make_site()

    def run_sync(self, *busy, broken=(), **kw):
        with mock.patch.object(gsc, "post", side_effect=google(busy, broken)) as post:
            (run,) = sync.sync_gsc_extra(self.site, datasets=("ai_disc",), log=lambda *a: None, **kw)
        return run, [c.args[1] for c in post.call_args_list]

    def days(self, **kw):
        return GscTypeSiteDay.objects.filter(site=self.site, search_type="ai_disc", **kw)

    def test_a_site_without_any_costs_one_request(self):
        run, asked = self.run_sync()
        self.assertTrue(run.ok, run.error)
        ((body),) = asked
        self.assertEqual((body["scope"], body["type"], body["dimensions"], body["startDate"]),
                         ("generativeAi", "discover", ["date"], w.FIRST_DAY.isoformat()))
        self.assertEqual(self.days(clicks=0, impressions=0).count(), (TODAY - w.FIRST_DAY).days + 1)
        self.assertFalse(GscTypePageDay.objects.exists() or AiDiscoverCountryDay.objects.exists())

    def test_details_only_around_the_days_that_have_some(self):
        run, asked = self.run_sync(*BUSY)
        self.assertTrue(run.ok, run.error)
        spans = [(b["dimensions"][-1], b["startDate"], b["endDate"]) for b in asked[1:]]
        first, second, late = (d.isoformat() for d in BUSY)
        self.assertCountEqual(spans, [("page", first, second), ("country", first, second),
                                      ("page", late, late), ("country", late, late)])
        self.assertEqual(self.days(impressions=50, clicks=2, position=None).count(), 3)
        self.assertEqual(set(GscTypePageDay.objects.values_list("search_type", "page", "clicks", "position")),
                         {("ai_disc", A, 2, None)})
        self.assertEqual(set(AiDiscoverCountryDay.objects.values_list("country", "clicks", "impressions")),
                         {("gbr", 1, 25), ("usa", 1, 25)})
        self.assertEqual(run.rows, (TODAY - w.FIRST_DAY).days + 1 + 3 + 6)

    def test_next_run_reads_only_the_last_days(self):
        self.run_sync()
        run, asked = self.run_sync()
        self.assertEqual(run.start_date, TODAY - timedelta(days=sync.REFRESH_DAYS))
        self.assertEqual(len(asked), 1)

    def test_a_day_google_takes_back(self):
        near = TODAY - 2 * w.DAY
        self.run_sync(near)
        self.assertEqual(AiDiscoverCountryDay.objects.count(), 2)
        self.run_sync()
        self.assertFalse(AiDiscoverCountryDay.objects.exists() or GscTypePageDay.objects.exists())
        self.assertFalse(self.days(impressions__gt=0).exists())

    def test_other_types_stay_as_they_are(self):
        w.ai(self.site)
        w.disc(self.site)
        self.run_sync(backfill=True)
        kinds = GscTypeSiteDay.objects.filter(impressions__gt=0).values_list("search_type", flat=True)
        self.assertEqual(set(kinds), {"ai", "discover"})

    def test_a_failed_detail_leaves_the_days_as_they_were(self):
        run, _ = self.run_sync(BUSY[0], broken=("country",))
        self.assertFalse(run.ok)
        self.assertFalse(self.days().exists() or GscTypePageDay.objects.exists())
        self.assertEqual(sync.counted([run]), [])


class ReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.site = w.make_site(brand_keywords="acme")
        w.web(cls.site, date(2026, 5, 1))
        w.disc(cls.site)

    def ctx(self, query="", kind="ai_disc"):
        return w.ctx(self.site, f"range=7d&{query}", kind=kind)

    def test_everything_ai_answers_can_do(self):
        chart = S.chart(self.ctx())
        self.assertEqual((chart["source"], chart["totals"]["cur"]["clicks"], chart["totals"]["cur"]["position"]),
                         ("type_site_day", 14, None))
        self.assertEqual((chart["totals"]["prev"]["clicks"], chart["comparable"]), (14, True))
        self.assertEqual([(r["label"], r["cur"]["clicks"]) for r in S.pages(self.ctx())["rows"]], [("/shop/a", 14)])
        self.assertEqual({r["code"]: r["cur"]["clicks"] for r in S.countries(self.ctx())["rows"]}, {"gbr": 7, "usa": 7})
        shop = ContentGroup.objects.create(site=self.site, name="Shop",
                                           rules=[{"field": "page", "op": "contains", "value": "/shop/"}])
        self.assertEqual([r["cur"]["clicks"] for r in S.groups(self.ctx())["rows"]], [14])
        for f, clicks in (("page:contains:shop", 14), ("page:contains:nope", 0), (f"group:{shop.pk}", 14),
                          ("country:include:gbr", 7), ("country:exclude:gbr", 7)):
            self.assertEqual(S.chart(self.ctx(f"f={f}"))["totals"]["cur"]["clicks"], clicks, f)

    def test_discover_and_web_keep_their_own_numbers(self):
        self.assertEqual(S.chart(self.ctx(kind="discover"))["totals"]["cur"]["clicks"], 70)
        self.assertEqual(S.chart(self.ctx(kind="web"))["totals"]["cur"]["clicks"], 70)
        self.assertEqual(S.chart(self.ctx(kind="ai"))["totals"]["cur"]["clicks"], 0)

    def test_what_google_does_not_share(self):
        TopicCluster.objects.create(site=self.site, name="T", rules=[{"field": "query", "op": "contains", "value": "a"}])
        for fn in (S.queries, S.clusters, S.branded, S.query_counting):
            self.assertEqual(fn(self.ctx())["unavailable"], {"code": "non_web", "message": NO_SEARCHES}, fn.__name__)
        self.assertEqual(S.devices(self.ctx())["unavailable"]["message"], NO_DEVICES)
        for f in ("query:contains:a", "brand:only", "pos:top3", "device:include:MOBILE"):
            for fn in (S.chart, S.pages, S.countries, S.devices):
                gone = fn(self.ctx(f"f={f}"))["unavailable"]
                self.assertEqual(gone["code"], "non_web_filter", (f, fn.__name__))
                self.assertIn("positions or devices for AI in Discover", gone["message"])

    def test_page_and_country_together_ask_google(self):
        with mock.patch.object(gsc, "post", side_effect=google(list(w.every(w.LAST - 6 * w.DAY, w.LAST)))) as post, \
                mock.patch("tracker.sources.gsc_live.live_earliest", return_value=date(2026, 1, 1)):
            got = S.countries(self.ctx("cmp=off&f=page:contains:shop"))
        self.assertTrue(got["live"])
        self.assertTrue(all((c.args[1]["scope"], c.args[1]["type"]) == ("generativeAi", "discover")
                            for c in post.call_args_list))

    def test_no_comparison_with_days_before_the_first(self):
        chart = S.chart(w.ctx(self.site, "range=6m", kind="ai_disc"))
        self.assertEqual((chart["compare"], chart["totals"]["prev"]), (None, None))


class PageTests(LoginMixin, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.me = get_user_model().objects.create_user("boss", password="x", is_superuser=True, is_staff=True)
        self.site = w.make_site()
        w.web(self.site, date(2026, 5, 1))
        w.ai(self.site)
        self.client.force_login(self.me)

    def get(self, path, **q):
        res = self.client.get(f"/api/{path}", q)
        self.assertEqual(res.status_code, 200, res.content[:300])
        return res.json()

    def own(self, **q):
        return self.get("s/x.test/google-ai/", **{"range": "7d", **q})

    def test_nothing_when_a_site_has_none(self):
        zero = [GscTypeSiteDay(site=self.site, date=d, search_type="ai_disc", clicks=0, impressions=0)
                for d in w.every(w.FIRST_DAY, w.LAST)]
        GscTypeSiteDay.objects.bulk_create(zero)
        self.assertIsNone(self.own()["discover"])
        types = {t["id"]: t["has_data"] for t in self.get("s/x.test/meta/")["search_types"]}
        self.assertEqual((types["ai"], types["ai_disc"]), (True, False))

    def test_its_own_number_with_its_share_of_discover(self):
        w.disc(self.site)
        got = self.own(cmp="prev")
        self.assertEqual(got["discover"]["cur"],
                         {"clicks": 14, "impressions": 350, "ctr": 0.04, "discover_clicks": 70, "share": 0.2})
        self.assertEqual(got["discover"]["prev"], got["discover"]["cur"])
        # never added to these
        self.assertEqual((got["totals"]["cur"]["clicks"], got["totals"]["cur"]["google_clicks"]), (21, 70))
        self.assertIsNone(self.own(cmp="off")["discover"]["prev"])

    def test_filters(self):
        w.disc(self.site)
        for model, field, value in ((GscCountryDay, "country", "gbr"), (GscDeviceDay, "device", "MOBILE"), (GscPageDay, "page", A)):
            model.objects.bulk_create(model(site=self.site, date=d, clicks=5, impressions=50, position=5, **{field: value})
                                      for d in w.every(date(2026, 5, 1), w.LAST))
        self.assertEqual(self.own(f="page:contains:shop")["discover"]["cur"]["share"], 0.2)
        # Discover itself has no countries
        by_country = self.own(f="country:include:gbr")["discover"]["cur"]
        self.assertEqual((by_country["clicks"], by_country["discover_clicks"], by_country["share"]), (7, None, None))
        self.assertIsNone(self.own(f="device:include:MOBILE")["discover"])

    def test_without_ai_answers_in_search(self):
        other = w.make_site("y.test")
        w.web(other, date(2026, 5, 1))
        w.disc(other)
        SyncRun.objects.create(site=other, source="gsc", dataset="ai", ok=True, finished=timezone.now(), end_date=w.LAST)
        got = self.get("s/y.test/google-ai/", range="7d")
        self.assertEqual((got["totals"]["cur"]["impressions"], got["discover"]["cur"]["clicks"]), (0, 14))

    def test_many_sites(self):
        w.disc(self.site)
        plain = w.make_site("plain.test")
        w.web(plain, date(2026, 5, 1))
        cards = {c["domain"]: c for c in self.get("overview/cards/", type="ai_disc", range="28d")["cards"]}
        self.assertEqual({d: (c["has_data"], c["totals"]["cur"]["clicks"]) for d, c in cards.items()},
                         {"x.test": (True, 56), "plain.test": (False, 0)})
        self.assertTrue(next(t for t in self.get("overview/meta/")["search_types"] if t["id"] == "ai_disc")["has_data"])
        folder = Portfolio.objects.create(owner=self.me, name="All")
        folder.sites.set([self.site, plain])
        self.assertEqual(self.get(f"portfolios/{folder.pk}/view/", type="ai_disc", range="28d")["totals"]["cur"]["clicks"], 56)
        state = ov.parse_overview(QueryDict("type=ai_disc&range=28d"), self.me, multi_metric=True)
        rows = lambda section: ov.group_section("portfolio", folder, [self.site, plain], state, self.me, section)
        for section, clicks in (("pages", [56]), ("countries", [28, 28])):
            self.assertEqual([r["cur"]["clicks"] for r in rows(section)["rows"]], clicks, section)
        for section, why in (("queries", NO_SEARCHES), ("devices", NO_DEVICES)):
            self.assertEqual(rows(section)["unavailable"]["message"], why, section)
        cards = self.get("overview/cards/", type="ai_disc", f="device:include:MOBILE")["cards"]
        self.assertIn("devices for AI in Discover", str([c["unavailable"] for c in cards]))

    def test_client_link_and_its_files(self):
        w.disc(self.site)
        anon, token = Client(), links.create(self.site, self.me, "type=ai_disc&range=28d")[1]
        root = reverse("rt:share", args=[token])
        read = lambda part: anon.get(f"{root}api/s/x.test/{part}").json()
        self.assertEqual([t["id"] for t in read("meta/")["search_types"]], ["ai_disc"])
        self.assertEqual(read("chart/?type=web")["totals"]["cur"]["clicks"], 56)
        self.assertEqual(sorted(r["cur"]["clicks"] for r in read("countries/")["rows"]), [28, 28])
        self.assertTrue(read("devices/")["unavailable"])
        book = Read(anon.get(f"{root}report.xlsx").content)
        self.assertIn("Countries", book.names)
        self.assertNotIn("Devices", book.names)


class AgentTests(McpBase):
    def setUp(self):
        super().setUp()
        w.disc(self.site)

    def test_tools(self):
        ask = {"domain": DOMAIN, "range": "28d"}
        self.assertEqual(self.ok("get_discover_traffic", **ask)["totals"]["clicks"], 280)
        own = self.ok("get_discover_traffic", ai_only=True, group_by="page", **ask)
        self.assertEqual((own["totals"]["clicks"], [r["clicks"] for r in own["rows"]]), (56, [56]))
        got = self.ok("get_search_traffic", search_type="ai_disc", group_by="country", **ask)
        self.assertEqual([r["clicks"] for r in got["rows"]], [28, 28])
        self.assertEqual(self.err("get_search_traffic", search_type="ai_disc", group_by="device", **ask), NO_DEVICES)
        self.assertEqual(self.err("list_queries", search_type="ai_disc", **ask), NO_SEARCHES)


class AskTests(AskCase):
    def test_reads_it(self):
        end = timezone.localdate() - 3 * w.DAY
        for site, times in ((self.mine, 1), (self.theirs, 777)):
            w.disc(site, start=end - 59 * w.DAY, end=end, times=times)
        request = mock.Mock(user=self.me, META={})
        text, (link,), ok = ask_tools.run(request, self.mine, "get_performance", {"type": "ai_disc"})
        self.assertTrue(ok)
        self.assertEqual(json.loads(text)["data"]["totals"]["clicks"], 56)
        self.assertIn("AI in Discover", link["label"])
        self.assertIn("type=ai_disc", link["href"])
        text, _, ok = ask_tools.run(request, self.theirs, "get_performance", {"type": "ai_disc"})
        self.assertFalse(ok)
        self.assertNotIn("777", text)

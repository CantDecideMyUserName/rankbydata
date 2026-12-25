from datetime import date

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.http import QueryDict
from django.test import TestCase

from tracker.analytics import overview as ov
from tracker.models import GoogleConnection, Portfolio

from . import world as w

User = get_user_model()
LATE = date(2026, 10, 10)
NO_SEARCHES = "Google does not share queries for AI answers."
EARLY = "The comparison period starts before the first day of data"


# old: from day one. late: started mid way. web: no AI answers
class ManySitesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.me, self.other = User.objects.create_user("ann"), User.objects.create_user("bob")
        self.old, self.late, self.plain = (self.site(self.me, d) for d in ("old.test", "late.test", "plain.test"))
        w.ai(self.old)
        w.ai(self.late, start=LATE)
        self.folder = Portfolio.objects.create(owner=self.me, name="All")
        self.folder.sites.set([self.old, self.late, self.plain])
        self.pair = Portfolio.objects.create(owner=self.me, name="Old ones")
        self.pair.sites.set([self.old, self.plain])
        self.client.force_login(self.me)

    def site(self, user, domain):
        conn = GoogleConnection.objects.create(owner=user, client_email=f"bot@{domain}", secret="x")
        site = w.make_site(domain, google_conn=conn)
        w.web(site, date(2026, 1, 1))
        return site

    def get(self, path, query="", kind="ai", status=200):
        res = self.client.get(f"/api/{path}?type={kind}&{query}")
        self.assertEqual(res.status_code, status, res.content[:300])
        return res.json()

    def cards(self, query="", kind="ai"):
        return {c["domain"]: c for c in self.get("overview/cards/", query, kind)["cards"]}

    def view(self, folder, query=""):
        return self.get(f"portfolios/{folder.pk}/view/", query)

    def test_cards(self):
        cards = self.cards("range=28d")
        for domain, clicks, has in (("old.test", 84, True), ("late.test", 84, True), ("plain.test", 0, False)):
            totals = cards[domain]["totals"]
            self.assertEqual((totals["cur"]["clicks"], cards[domain]["has_data"]), (clicks, has), domain)
            self.assertIsNone(totals["cur"]["position"])
        old = cards["old.test"]
        self.assertEqual((old["totals"]["prev"]["clicks"], old["totals"]["change"]["clicks"]["pct"], old["comparable"]),
                         (84, 0, True))
        self.assertIsNone(old["totals"]["change"]["position"]["abs"])

    def test_a_site_that_started_late_shows_no_rise(self):
        # 3 months back: 11 Sep, before late.test
        cards = self.cards("range=3m")
        late, old = cards["late.test"], cards["old.test"]
        self.assertEqual((late["comparable"], late["totals"]["prev"], late["totals"]["change"]), (False, None, None))
        self.assertIsNone(late["series"]["prev"])
        self.assertIn("10 Oct 2026", " ".join(late["warnings"]))
        self.assertEqual(old["comparable"], True)
        self.assertEqual(old["totals"]["change"]["clicks"]["abs"], 0)

    def test_days_before_ai_answers_existed(self):
        for query in ("range=6m", "range=12m", "range=28d&cmp=yoy", "range=custom&start=2026-05-01&end=2026-06-30"):
            body = self.get("overview/cards/", query)
            self.assertIsNone(body["compare"], query)
            self.assertIn("18 May 2026", " ".join(body["warnings"]), query)
            for c in body["cards"]:
                self.assertEqual((c["totals"]["prev"], c["totals"]["change"]), (None, None), (query, c["domain"]))
            for folder in (self.folder, self.pair):
                got = self.view(folder, query)
                self.assertEqual((got["totals"]["prev"], got["totals"]["change"], got["series"]["prev"]),
                                 (None, None, None), query)
        # web has the older days
        self.assertIsNotNone(self.cards("range=6m", "web")["old.test"]["totals"]["prev"])

    def test_first_period_that_can_be_compared(self):
        # 18 May to 14 Jun, then 15 Jun to 12 Jul
        ok = "range=custom&start=2026-06-15&end=2026-07-12"
        self.assertEqual(self.cards(ok)["old.test"]["totals"]["prev"]["clicks"], 84)
        self.assertIsNone(self.cards("range=custom&start=2026-06-14&end=2026-07-11")["old.test"]["totals"]["prev"])

    def test_growth_order_puts_sites_without_a_comparison_last(self):
        body = self.get("overview/cards/", "range=3m&sort=growth")
        self.assertEqual([c["domain"] for c in body["cards"]], ["old.test", "late.test", "plain.test"])

    def test_portfolio_totals(self):
        got = self.view(self.folder, "range=28d")
        self.assertEqual((got["totals"]["cur"]["clicks"], got["totals"]["prev"]["clicks"], got["comparable"]), (168, 168, True))
        self.assertIsNone(got["totals"]["cur"]["position"])
        # one late site takes the comparison away
        got = self.view(self.folder, "range=3m")
        self.assertEqual((got["totals"]["prev"], got["totals"]["change"], got["comparable"]), (None, None, False))
        got = self.view(self.pair, "range=3m")
        self.assertEqual((got["totals"]["change"]["clicks"]["abs"], got["comparable"]), (0, True))

    def lists(self, folder, name, query):
        state = ov.parse_overview(QueryDict(f"type=ai&{query}"), self.me, multi_metric=True)
        return ov.group_section("portfolio", folder, ov.portfolio_sites(folder, self.me), state, self.me, name)

    def test_lists_of_many_sites(self):
        got = self.lists(self.folder, "pages", "range=28d")
        self.assertEqual(sorted((r["url"], r["cur"]["clicks"], r["prev"]["clicks"]) for r in got["rows"]),
                         [(f"https://{d}.test{p}", n, n) for d in ("late", "old")
                          for p, n in (("/blog/b", 28), ("/shop/a", 56))])
        self.assertEqual({r["cur"]["position"] for r in got["rows"]}, {None})
        for name in ("countries", "devices"):
            rows = self.lists(self.folder, name, "range=28d")["rows"]
            self.assertEqual(sorted(r["cur"]["clicks"] for r in rows), [56, 112], name)
        late = self.lists(self.folder, "pages", "range=3m")
        self.assertIsNone(late["compare"])
        self.assertEqual({r["prev"] and r["prev"].get("clicks") for r in late["rows"]}, {None})
        self.assertIn(EARLY, " ".join(late["warnings"]))
        self.assertIsNotNone(self.lists(self.pair, "pages", "range=3m")["compare"])

    def test_searches_are_refused(self):
        for name in ("queries", "counting"):
            got = self.lists(self.folder, name, "range=28d")
            self.assertEqual(got["unavailable"]["message"], NO_SEARCHES)
            self.assertFalse(got.get("rows"))
        for raw in ("query:contains:tea", "pos:top10"):
            card = self.cards(f"range=28d&f={raw}")["old.test"]
            self.assertIn("Google does not share queries", card["unavailable"]["message"], raw)
            self.assertIsNone(card["totals"], raw)

    def test_page_country_and_device_filters(self):
        for raw, clicks in (("page:contains:/shop/", 56), ("country:include:gbr", 56), ("device:include:DESKTOP", 28)):
            card = self.cards(f"range=28d&f={raw}")["old.test"]
            self.assertEqual((card["totals"]["cur"]["clicks"], card["totals"]["prev"]["clicks"]), (clicks, clicks), raw)
            late = self.cards(f"range=3m&f={raw}")["late.test"]
            self.assertIsNone(late["totals"]["prev"], raw)

    def test_another_person_sees_none_of_it(self):
        mine = self.site(self.other, "bob.test")
        self.client.force_login(self.other)
        self.assertEqual(list(self.cards("range=28d")), ["bob.test"])
        self.assertEqual(self.cards("range=28d")["bob.test"]["totals"]["cur"]["clicks"], 0)
        types = {t["id"]: t["has_data"] for t in self.get("overview/meta/")["search_types"]}
        self.assertFalse(types["ai"])
        self.get(f"portfolios/{self.folder.pk}/view/", status=404)
        for section in ("meta", "chart", "pages", "countries", "devices", "groups"):
            self.get(f"s/old.test/{section}/", status=404)
        # a portfolio they are given shows only their own
        self.folder.shared = True
        self.folder.save()
        self.folder.sites.add(mine)
        res = self.client.get(f"/api/portfolios/{self.folder.pk}/view/?type=ai&range=28d")
        self.assertNotIn("old.test", res.content.decode())

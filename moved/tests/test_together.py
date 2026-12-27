from aisearch.models import AiDiscoverCountryDay
from score import store
from tracker.models import ContentGroup, GscQueryPageDay, GscTypePageDay, GscTypeSiteDay

from .base import DAY, LAST, Base, url


# redirects next to the other reports
class TogetherTests(Base):
    def star(self, field, value):
        return ContentGroup.objects.create(site=self.site, name="Starred", priority=True,
                                           rules=[{"field": field, "op": "contains", "value": value}])

    def starred(self, group):
        return sum(store.starred_days(self.site, [group], LAST - 129 * DAY, LAST).values())

    def test_starred_score_counts_the_old_page(self):
        group = self.star("page", "/new")
        new = self.starred(group)
        old = self.starred(ContentGroup(site=self.site, name="x", rules=[
            {"field": "page", "op": "contains", "value": "/old"}]))
        self.assertGreater(old, 0)
        self.move("/old /new")
        self.assertEqual(self.starred(group), new + old)

    def test_starred_score_by_query_counts_the_old_page(self):
        # only the new page has this query
        GscQueryPageDay.objects.create(site=self.site, date=LAST, query="green shoes", page=url("/new"), clicks=0,
                                       impressions=9, position=5)
        group = self.star("query", "green")
        new, both = self.starred(group), self.starred(ContentGroup(site=self.site, name="x", rules=[
            {"field": "page", "op": "regex", "value": "/(old|new)$"}]))
        self.assertGreater(both, new)
        self.move("/old /new")
        self.assertEqual(self.starred(group), both)

    def test_a_new_redirect_makes_the_starred_score_old(self):
        self.star("page", "/new")
        store.count(self.site)
        self.assertIsNotNone(store.for_sites([self.site])[self.site.pk]["starred"])
        self.move("/old /new")
        self.assertIsNone(store.for_sites([self.site])[self.site.pk]["starred"])
        self.assertIsNotNone(self.get("score/")["starred"]["now"])
        store.count(self.site)
        self.assertIsNotNone(store.for_sites([self.site])[self.site.pk]["starred"])

    def test_two_filters_side_by_side(self):
        sides = {"f1": "page:contains:/new", "f2": "page:contains:/guide", "cmp": "off", "start": "2026-10-01"}
        before = self.get("compare/", **sides)["totals"]
        self.move("/old /new")
        after = self.get("compare/", **sides)["totals"]
        self.assertGreater(after["a"]["clicks"], before["a"]["clicks"])
        self.assertEqual(after["b"], before["b"])
        rows = {r["label"]: r for r in self.get("compare/pages/", **sides)["rows"]}
        self.assertNotIn("/old", rows)
        self.assertEqual(rows["/new"]["a"]["clicks"], after["a"]["clicks"])

    def test_ai_in_discover(self):
        days = [LAST - n * DAY for n in range(28)]
        for path, clicks in (("/old", 2), ("/new", 3)):
            GscTypePageDay.objects.bulk_create(GscTypePageDay(
                site=self.site, date=d, page=url(path), search_type="ai_disc", clicks=clicks, impressions=50) for d in days)
        GscTypeSiteDay.objects.bulk_create(GscTypeSiteDay(
            site=self.site, date=d, search_type="ai_disc", clicks=5, impressions=100) for d in days)
        AiDiscoverCountryDay.objects.bulk_create(AiDiscoverCountryDay(
            site=self.site, date=d, country="gbr", clicks=5, impressions=100) for d in days)
        self.assertEqual({k: r["cur"]["clicks"] for k, r in self.pages(type="ai_disc").items()}, {"/old": 56, "/new": 84})
        self.move("/old /new")
        self.assertEqual({k: r["cur"]["clicks"] for k, r in self.pages(type="ai_disc").items()}, {"/new": 140})

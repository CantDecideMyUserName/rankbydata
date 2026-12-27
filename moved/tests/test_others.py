from datetime import timedelta

from editor import hints
from editor.tests.base import HOME as SHEDS, EditorCase
from measure import outlook, speed
from moved.models import Redirect
from tracker.models import GscTypePageDay, GscTypeSiteDay

from .base import DAY, LAST, Base, url


class EditorTests(EditorCase):
    def setUp(self):
        super().setUp()
        self.query("/huts", "garden hut", 700, 5)
        self.query("/huts", "dry shed", 300, 8)
        self.dates = self.day - timedelta(days=27), self.day

    def read(self):
        rows = {r["page"]: r for r in hints.worth(self.site, self.own, self.dates)}
        queries = {r["query"]: r["impressions"] for r in hints.page_queries(self.site, f"{SHEDS}/sheds", self.dates)}
        return rows[f"{SHEDS}/sheds"], queries

    def test_the_new_page_has_the_old_queries(self):
        row, queries = self.read()
        self.assertNotIn("garden hut", queries)
        Redirect.objects.create(site=self.site, old=f"{SHEDS}/huts", new=f"{SHEDS}/sheds")
        joined, more = self.read()
        self.assertEqual((more["garden hut"], more["dry shed"]), (700, queries["dry shed"] + 300))
        self.assertEqual((joined["queries"], joined["impressions"]), (row["queries"] + 1, row["impressions"] + 1000))
        self.assertGreater(joined["clicks"], row["clicks"])


class MeasureTests(Base):
    def test_speed_ranks_by_joined_clicks(self):
        before = speed.page_clicks(self.site)
        self.move("/old /new")
        after = speed.page_clicks(self.site)
        self.assertNotIn(url("/old"), after)
        self.assertEqual(sum(v[0] for v in before.values()), sum(v[0] for v in after.values()))

    def test_forecast_of_a_page(self):
        def total(page):
            what, item = outlook.target(self.site, f"page:{url(page)}")
            return sum(outlook.series(self.site, what, item, LAST - 100 * DAY, LAST)["clicks"])

        old, new = total("/old"), total("/new")
        self.move("/old /new")
        self.assertEqual(total("/new"), old + new)

    def test_ai_answers_in_google(self):
        for n in range(28):
            day = LAST - n * DAY
            GscTypeSiteDay.objects.create(site=self.site, date=day, search_type="ai", clicks=3, impressions=30)
            for path, clicks in (("/old", 1), ("/new", 2)):
                GscTypePageDay.objects.create(site=self.site, date=day, search_type="ai", page=url(path), clicks=clicks,
                                              impressions=clicks * 10)

        def pages():
            return {r["label"]: r["cur"]["impressions"] for r in self.get("google-ai/pages/")["rows"]}

        self.assertEqual(pages(), {"/new": 560, "/old": 280})
        whole = self.get("google-ai/")["totals"]
        self.move("/old /new")
        self.assertEqual(pages(), {"/new": 840})
        self.assertEqual(self.get("google-ai/")["totals"], whole)

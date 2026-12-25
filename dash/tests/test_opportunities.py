from datetime import timedelta

from django.contrib.auth.models import User
from django.core.cache import cache

from accounts.tests.fake import LoginMixin
from tracker.models import BingConnection, Site
from tracker.tests.test_opps_plan import HOST, THROUGH, Base

LEFT = "/api/s/trailpass.example/opportunities/left-out/"
QUERIES = "/api/s/trailpass.example/opportunities/queries/"


class OpportunityTests(LoginMixin, Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.log_in_as("walker@example.com")
        me = User.objects.get(username="walker@example.com")
        Site.objects.update(bing_conn=BingConnection.objects.create(owner=me, secret="x"))
        for n in range(14):
            self.seen(f"trail pass on snow in valley {n}", 0, 90, 8, "/snow")
        self.seen("trail pass rates 2019", 0, 90, 8, "/rates")
        self.seen("trail pass on boats", 0, 15, 8, "/boats")

    def tasks(self):
        return self.client.get("/api/s/trailpass.example/opps/action/").json()

    def test_every_query_left_out_is_listed_with_its_reason(self):
        got = self.client.get(LEFT).json()
        self.assertEqual(got["total"], self.tasks()["left_out"]["total"])
        why = {r["query"]: r["reason"] for r in got["rows"]}
        self.assertEqual((why["trail pass rates 2019"], why["trail pass on boats"]), ("year", "small"))
        self.assertTrue(all(r["help"] for r in got["rows"]))
        year = next(r for r in self.tasks()["left_out"]["reasons"] if r["key"] == "year")
        self.assertEqual(year["examples"], ["trail pass rates 2019"])

    def test_left_out_filters_searches_and_pages(self):
        year = self.client.get(LEFT, {"reason": "year"}).json()
        self.assertEqual([r["query"] for r in year["rows"]], ["trail pass rates 2019"])
        self.assertEqual(self.client.get(LEFT, {"search": "BOATS"}).json()["pagination"]["total"], 1)
        self.assertEqual(self.client.get(LEFT, {"search": "nothing"}).json()["rows"], [])
        self.assertEqual(len(self.client.get(LEFT, {"per": 1, "page": 2}).json()["rows"]), 1)
        self.assertEqual(self.client.get(LEFT, {"reason": "nope"}).status_code, 400)

    def test_a_task_gives_all_its_queries(self):
        task = next(i for i in self.tasks()["items"] if i["key"] == f"{HOST}/snow")
        self.assertEqual((len(task["queries"]), task["query_count"]), (12, 14))
        got = self.client.get(QUERIES, {"kind": task["kind"], "key": task["key"]}).json()
        self.assertEqual(len(got["rows"]), 14)
        self.assertEqual(got["rows"][:12], task["queries"])
        self.assertEqual(self.client.get(QUERIES, {"kind": "striking", "key": f"{HOST}/other"}).json()["rows"], [])
        self.assertEqual(self.client.get(QUERIES, {"kind": "striking"}).status_code, 400)
        self.assertEqual(self.client.get(QUERIES, {"kind": "nope", "key": "x"}).status_code, 400)

    def test_steps_carry_their_own_numbers(self):
        self.seen("snow refund", 0, 40, 1, day=THROUGH - timedelta(days=2))
        for item in self.tasks()["items"]:
            for step in item["steps"]:
                self.assertTrue({"clicks", "impressions", "position"} <= set(step))
                self.assertLessEqual(step["impressions"], item["impressions"])

    def test_other_people_get_nothing(self):
        self.client.logout()
        self.assertEqual(self.client.get(LEFT).status_code, 401)
        self.log_in_as("other@example.com")
        for url in (LEFT, QUERIES):
            self.assertEqual(self.client.get(url, {"kind": "striking", "key": "x"}).status_code, 404)

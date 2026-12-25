import json

from django.contrib.auth.models import User
from django.core.cache import cache

from accounts.tests.fake import LoginMixin
from tracker.analytics.opps import topic_pick
from tracker.models import BingConnection, ContentGroup, GscPageDay, Site, TopicCluster
from tracker.tests.test_opps_plan import HOST, THROUGH, Base

TOPICS = "/api/s/trailpass.example/topics/"
OUTSIDE = f"{TOPICS}outside/"


def rule(value, op="contains", field="query"):
    return [{"field": field, "op": op, "value": value}]


class TopicTests(LoginMixin, Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.log_in_as("walker@example.com")
        me = User.objects.get(username="walker@example.com")
        Site.objects.update(bing_conn=BingConnection.objects.create(owner=me, secret="x"))
        self.refund = TopicCluster.objects.create(site=self.site, name="Refund", rules=rule("refund"))
        self.seen("trail pass refund", 20, 3000, 4, "/refund")
        self.seen("trail pass refund deadline", 1, 60, 9, "/blog/deadline")
        self.seen("refund for bad weather days", 0, 80, 40, "/blog/deadline")
        for n, q in enumerate(("limited edition trail pass", "limited edition buying a map", "limited editions list",
                               "trail pass for a limited edition")):
            self.seen(q, 2, 90 - n, 8, "/limited-edition")

    def get(self, url=TOPICS, **qs):
        return self.client.get(url, qs).json()

    def test_topic_has_its_hub_pages_and_gaps(self):
        got = self.get()
        topic = got["items"][0]
        self.assertEqual((topic["name"], topic["cur"]["clicks"], topic["cur"]["impressions"]), ("Refund", 21, 3140))
        self.assertEqual(topic["main"], f"{HOST}/refund")
        pages = {p["label"]: p for p in topic["pages"]}
        self.assertEqual((pages["/refund"]["clicks"], pages["/refund"]["top_query"]), (20, "trail pass refund"))
        self.assertEqual(pages["/blog/deadline"]["queries"], 2)
        self.assertEqual([g["query"] for g in topic["gaps"]], ["refund for bad weather days"])
        self.assertEqual((topic["gap_count"], got["gaps"][0]["topics"]), (1, [self.refund.id]))
        self.assertEqual(sum(v or 0 for v in topic["series"]["clicks"]), 21)
        self.assertEqual(len(topic["series"]["clicks"]), len(got["buckets"]))

    def test_shares_add_up(self):
        got = self.get()
        for key in ("clicks", "impressions"):
            self.assertEqual(got["inside"]["cur"][key] + got["outside"]["cur"][key], got["total"]["cur"][key])
        self.assertEqual(got["inside"]["cur"]["clicks"], 21)

    def test_suggests_phrases_the_site_has_a_page_for(self):
        got = {s["name"]: s for s in self.get()["suggested"]}
        self.assertEqual(list(got), ["Limited edition"])
        self.assertEqual(got["Limited edition"]["main"]["label"], "/limited-edition")
        self.assertEqual(got["Limited edition"]["queries"], 4)
        TopicCluster.objects.create(site=self.site, name="Editions", rules=rule("limited"))
        self.assertEqual(self.get()["suggested"], [])

    def test_short_words_do_not_match_inside_others(self):
        self.assertEqual(topic_pick.rule_of(["camp"], ["camp map", "campus", "campaign"]), rule(r"\b(camp)s?\b", "regex"))
        self.assertEqual(topic_pick.rule_of(["camp"], ["camp map", "find camp"]), rule("camp"))
        self.assertEqual(topic_pick.rule_of(["to let", "to lets"], ["ride to work"]), rule("to let"))

    def test_queries_with_no_topic(self):
        rows = self.get(OUTSIDE)
        names = [r["key"] for r in rows["rows"]]
        self.assertIn("limited edition trail pass", names)
        self.assertNotIn("trail pass refund", names)
        self.assertEqual(self.get(OUTSIDE, search="EDITIONS")["pagination"]["total"], 1)
        self.assertEqual(self.get(OUTSIDE, search="nothing")["rows"], [])
        self.assertEqual(len(self.get(OUTSIDE, per=1, page=2)["rows"]), 1)
        self.assertGreaterEqual(self.get(OUTSIDE, every=1)["pagination"]["total"], rows["pagination"]["total"])

    def test_sections_come_from_folders_until_there_are_some(self):
        for path, clicks in (("/blog/deadline", 3), ("/blog/other", 2), ("/refund", 9)):
            GscPageDay.objects.create(site=self.site, date=THROUGH, page=f"{HOST}{path}", clicks=clicks,
                                      impressions=50, position=5)
        got = self.get(kind="sections")
        self.assertTrue(got["auto"])
        blog = next(i for i in got["items"] if i["name"] == "/blog/")
        self.assertEqual((blog["cur"]["clicks"], blog["page_count"]), (5, 2))
        ContentGroup.objects.create(site=self.site, name="Blog", rules=rule("/blog/", field="page"))
        got = self.get(kind="sections")
        self.assertEqual((got["auto"], [i["name"] for i in got["items"]]), (False, ["Blog"]))
        self.assertEqual(got["items"][0]["pages"][0]["clicks"], 3)
        self.assertEqual([r["label"] for r in self.get(OUTSIDE, kind="sections")["rows"]], ["/refund"])

    def test_no_topics_yet(self):
        TopicCluster.objects.all().delete()
        got = self.get()
        self.assertEqual((got["items"], got["inside"]["cur"]["clicks"]), ([], 0))
        self.assertIsNone(got["unavailable"])

    def test_bad_input(self):
        for qs in ({"kind": "x"}, {"sort": "x"}, {"page": "x"}):
            self.assertEqual(self.client.get(OUTSIDE, qs).status_code, 400, qs)

    def test_other_people_get_nothing(self):
        self.client.logout()
        self.assertEqual(self.client.get(TOPICS).status_code, 401)
        self.log_in_as("other@example.com")
        for url in (TOPICS, OUTSIDE):
            self.assertEqual(self.client.get(url).status_code, 404)
        made = self.client.post("/api/s/trailpass.example/settings/clusters/", json.dumps(
            {"name": "Mine", "rules": rule("x")}), content_type="application/json")
        self.assertEqual(made.status_code, 404)

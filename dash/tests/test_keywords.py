import json
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.cache import cache

from accounts.tests.fake import LoginMixin
from tracker import keyword_actions as ka
from tracker.models import BingConnection, BingQueryWeek, DismissedSuggestion, Keyword, KeywordGroup, Site
from tracker.tests.test_opps_plan import HOST, THROUGH, Base

S = "/api/s/trailpass.example/"
TRACKED, GROUPS, IDEAS, HISTORY = (f"{S}{x}/" for x in ("tracked-keywords", "keyword-groups", "keyword-ideas",
                                                       "keyword-history"))


class KeywordTests(LoginMixin, Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.log_in_as("walker@example.com")
        me = User.objects.get(username="walker@example.com")
        Site.objects.update(bing_conn=BingConnection.objects.create(owner=me, secret="x"))
        self.head = KeywordGroup.objects.create(site=self.site, name="Head")
        self.refund = Keyword.objects.create(site=self.site, text="trail pass refund", group=self.head)
        self.seen("trail pass refund", 20, 3000, 4, "/refund")
        self.seen("trail pass refund", 10, 1000, 8, "/old-refund", day=THROUGH.replace(day=1))
        self.seen("trail pass refund", 5, 500, 12, day=THROUGH.replace(month=9, day=25))

    def send(self, method, url, **data):
        r = getattr(self.client, method)(url, json.dumps(data), content_type="application/json")
        return r.status_code, r.json()

    def get(self, url=TRACKED, **qs):
        return self.client.get(url, qs).json()

    def test_board(self):
        got = self.get()
        k = got["items"][0]
        self.assertEqual((k["cur"]["clicks"], k["cur"]["impressions"], k["cur"]["position"]), (30, 4000, 5.0))
        self.assertEqual((k["prev"]["clicks"], k["prev"]["position"]), (5, 12.0))
        self.assertEqual((k["best"], k["page"]["key"], k["group"]), (4.0, f"{HOST}/refund", self.head.pk))
        self.assertEqual([p for p in k["series"] if p], [8.0, 4.0])
        self.assertEqual(len(k["series"]), len(got["buckets"]))
        self.assertEqual(got["groups"], [{"id": self.head.pk, "name": "Head", "priority": False}])

    def test_a_keyword_nobody_searched(self):
        Keyword.objects.create(site=self.site, text="moon tax")
        k = next(x for x in self.get()["items"] if x["text"] == "moon tax")
        self.assertEqual((k["cur"]["position"], k["cur"]["clicks"], k["best"], k["page"], k["series"]),
                         (None, 0, None, None, []))

    def test_add_move_volume_remove_and_bring_back(self):
        code, got = self.send("post", TRACKED, keywords="River  Level fees\ntrail pass refund\n\n", group=self.head.pk)
        self.assertEqual((code, len(got["added"]), got["had"]), (201, 1, 1))
        new = Keyword.objects.get(pk=got["added"][0])
        self.assertEqual((new.text, new.group), ("river level fees", self.head))
        self.assertEqual(len(self.get()["items"]), 2)
        self.assertEqual(self.send("patch", TRACKED, ids=[new.pk], group=None)[1]["moved"], 1)
        self.assertEqual(self.send("patch", f"{TRACKED}{new.pk}/", volume=900)[1]["volume"], 900)
        for bad in ("9", -1, True, 1.5):
            self.assertEqual(self.send("patch", f"{TRACKED}{new.pk}/", volume=bad)[0], 400, bad)
        self.assertEqual(self.send("delete", TRACKED, ids=[self.refund.pk])[1]["removed"], 1)
        back = [{"text": "trail pass refund", "group": self.head.pk, "volume": 40}]
        self.assertEqual(self.send("post", TRACKED, items=back)[0], 201)
        k = Keyword.objects.get(text="trail pass refund")
        self.assertEqual((k.group, k.volume), (self.head, 40))

    def test_a_tracked_keyword_keeps_its_group(self):
        other = KeywordGroup.objects.create(site=self.site, name="Other")
        got = self.send("post", TRACKED, keywords="trail pass refund\nsnow map", group=other.pk)[1]
        self.assertEqual((len(got["added"]), got["had"]), (1, 1))
        self.refund.refresh_from_db()
        self.assertEqual(self.refund.group, self.head)

    def test_wrong_input(self):
        for data in ({"keywords": " \n"}, {"keywords": 5}, {"keywords": [1]}, {"keywords": "x" * 301},
                     {"keywords": "\n".join(f"word {n}" for n in range(1001))}, {"items": ["x"]}, {"items": [{}]}):
            self.assertEqual(self.send("post", TRACKED, **data)[0], 400, str(data)[:60])
        self.assertEqual(self.send("post", TRACKED, keywords="a", group=999)[0], 404)
        self.assertEqual(self.send("delete", TRACKED, ids=[])[0], 400)
        self.assertEqual(self.send("patch", TRACKED, ids="1")[0], 400)

    def test_groups(self):
        code, got = self.send("post", GROUPS, name="Money", priority=True)
        self.assertEqual((code, got["item"]["name"], got["item"]["priority"]), (201, "Money", True))
        url = f"{GROUPS}{got['item']['id']}/"
        self.assertEqual(self.send("post", GROUPS, name="Money")[0], 400)
        self.assertEqual(self.send("post", GROUPS)[0], 400)
        self.assertEqual(self.send("patch", url, name="Cash")[1]["item"], {**got["item"], "name": "Cash"})
        self.assertEqual(self.send("patch", url, priority=False)[1]["item"]["priority"], False)
        self.assertEqual(self.send("patch", url, name=" ")[0], 400)
        self.assertEqual([g["name"] for g in self.get()["groups"]], ["Cash", "Head"])
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.assertEqual(self.client.delete(url).status_code, 404)

    def test_ideas(self):
        self.seen("trail pass on snow", 3, 200, 5, "/snow")
        self.seen("snow trail pass", 1, 90, 6, "/snow")
        self.seen("refund of trail pass", 1, 90, 6, "/refund")
        self.seen("trailpassdesk login", 9, 90, 1, "/")
        self.seen("trail pass calculator 2019", 9, 90, 1, "/")
        self.seen("ab1 2cd", 1, 300, 3, "/contact")
        for n in range(60):
            self.seen(f"trail pass in town {n}", 0, 1, 50)
        got = self.get(IDEAS)["items"]
        self.assertEqual([(x["query"], x["clicks"], x["page"]["label"]) for x in got],
                         [("trail pass on snow", 3, "/snow")])
        self.assertEqual([q for q, _ in ka.suggestions(self.site)], ["trail pass on snow"])
        self.assertEqual(self.send("post", IDEAS, action="hide", queries=["trail pass on snow"])[0], 200)
        self.assertEqual(self.get(IDEAS)["items"], [])
        self.send("post", IDEAS, action="show", queries=["trail pass on snow"])
        self.assertFalse(DismissedSuggestion.objects.exists())
        code, got = self.send("post", IDEAS, action="track", queries=["trail pass on snow"], group=self.head.pk)
        self.assertEqual((code, len(got["added"])), (201, 1))
        self.assertEqual(self.get(IDEAS)["items"], [])
        self.assertEqual(self.send("post", IDEAS, action="eat", queries=["x"])[0], 400)

    def test_history(self):
        got = self.get(HISTORY, q=" Trail Pass  refund")
        self.assertEqual(got["tracked"], {"id": self.refund.pk, "volume": None,
                                          "group": {"id": self.head.pk, "name": "Head"}})
        self.assertEqual(got["weeks"][0]["cur"], {"clicks": 20, "impressions": 3000, "position": 4.0})
        self.assertEqual(got["groups"], [{"id": self.head.pk, "name": "Head"}])
        self.assertIsNone(self.get(HISTORY, q="nothing here")["tracked"])
        self.assertEqual(self.client.get(HISTORY, {"q": "x", "source": "yahoo"}).status_code, 400)

    def test_a_bing_week_starts_six_days_before_its_date(self):
        BingQueryWeek.objects.create(site=self.site, week=THROUGH, query="trail pass refund", clicks=2, impressions=9, position=3)
        w = self.get(HISTORY, q="trail pass refund", source="bing")["weeks"][0]
        self.assertEqual((w["start"], w["cur"]["impressions"]), ((THROUGH - timedelta(days=6)).isoformat(), 9))

    def test_another_person_sees_nothing(self):
        other = Site.objects.create(name="Other", domain="other.example")
        k = Keyword.objects.create(site=other, text="secret")
        g = KeywordGroup.objects.create(site=other, name="Secret")
        self.assertEqual(self.send("patch", f"{TRACKED}{k.pk}/", volume=1)[0], 404)
        self.assertEqual(self.send("delete", TRACKED, ids=[k.pk])[1]["removed"], 0)
        self.assertEqual(self.send("patch", TRACKED, ids=[self.refund.pk], group=g.pk)[0], 404)
        self.assertEqual(self.send("patch", f"{GROUPS}{g.pk}/", name="Mine")[0], 404)
        for url in (TRACKED, GROUPS, IDEAS, HISTORY, f"{TRACKED}{k.pk}/", f"{GROUPS}{g.pk}/"):
            theirs = url.replace("trailpass.example", "other.example")
            method = "get" if url in (TRACKED, IDEAS, HISTORY) else "post" if url == GROUPS else "patch"
            self.assertEqual(self.send(method, theirs)[0] if method != "get" else self.client.get(theirs).status_code,
                             404, url)
        self.assertTrue(Keyword.objects.filter(pk=k.pk).exists())
        self.client.logout()
        self.assertIn(self.client.get(TRACKED).status_code, (302, 401, 403))

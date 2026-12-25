from datetime import date, timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.http import QueryDict
from django.test import SimpleTestCase, TestCase

from competitors.models import Competitor
from tracker.analytics.context import build_context
from tracker.analytics.opps import benchmark as B
from tracker.analytics.opps import cannibal, ctr, decay, plan, results, rules, striking
from tracker.analytics.opps import words as W
from tracker.analytics.state import parse_state
from tracker.models import GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay, OppAction, Site

DOMAIN = "trailpass.example"
HOST = f"https://{DOMAIN}"
THROUGH = date(2026, 11, 13)
FILL = ("trail pass calculator", "trail pass rates", "trail pass for group ride", "dog walking group trail pass",
        "trail pass on snow", "how much is trail pass", "trail pass refund", "river level fees")


class WordTests(SimpleTestCase):
    def test_spellings_are_one_query(self):
        self.assertEqual(W.same("Trail pass rates"), W.same("rate of trail pass"))
        self.assertNotEqual(W.same("trail pass rates"), W.same("trail pass refund"))

    def test_years(self):
        self.assertEqual(W.years("trail pass rates 2024 to 2025"), [2024, 2025])
        self.assertEqual(W.years("mountain bike act 2018"), [])
        self.assertEqual(W.years("outdoor garden award 2020"), [])

    def test_jump_links_are_the_same_page(self):
        self.assertEqual(W.page_url(f"{HOST}/a#rates"), f"{HOST}/a")


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.site = Site.objects.create(name="Trail Pass Desk", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}")
        self.user = User.objects.create_user("tester", password="pw-test-123", is_staff=True)
        for n in range(140):
            day = THROUGH - timedelta(days=n)
            GscSiteDay.objects.create(site=self.site, date=day, clicks=5, impressions=50, position=8)
        for n in (0, 139):
            GscPageDay.objects.create(site=self.site, date=THROUGH - timedelta(days=n), page=f"{HOST}/zz", clicks=0,
                                      impressions=0, position=90)
            GscQueryPageDay.objects.create(site=self.site, date=THROUGH - timedelta(days=n), query="zz", clicks=0,
                                           page=f"{HOST}/zz", impressions=0, position=90)
        for q in FILL:
            self.seen(q, 0, 1, 60, day=THROUGH - timedelta(days=60))

    def seen(self, query, clicks, impressions, position, path=None, day=THROUGH - timedelta(days=3), total=True):
        if total:
            GscQueryDay.objects.create(site=self.site, date=day, query=query, clicks=clicks, impressions=impressions,
                                       position=position)
        if path:
            GscQueryPageDay.objects.create(site=self.site, date=day, query=query, page=f"{HOST}{path}", clicks=clicks,
                                           impressions=impressions, position=position)

    def ctx(self, qs="range=28d"):
        return build_context(self.site, parse_state(QueryDict(qs)), user=self.user)

    def plan(self, rows=()):
        ctx = self.ctx()
        return plan.tasks(plan.find(ctx), plan.losing(ctx), rows, THROUGH)


class RuleTests(Base):
    def reason(self, q, *args):
        return rules.Rules(self.ctx()).reason(q, *args)

    def test_past_years(self):
        self.assertEqual(self.reason("trail pass rates 2024"), "year")
        self.assertEqual(self.reason("trail pass 2025 to 2026"), None)
        self.assertEqual(self.reason("trail pass rates 2027"), None)
        self.assertEqual(self.reason("hiking act 2003 trail pass"), None)

    def test_one_word(self):
        self.assertEqual(self.reason("calculator"), "word")
        self.assertEqual(self.reason("refund", 5, [f"{HOST}/trail-pass-refund"]), None)
        self.assertEqual(self.reason("dwg", 5, [f"{HOST}/dog-walking-group"]), None)
        self.assertEqual(self.reason("tpdt5"), None)

    def test_junk(self):
        for q in ("site:example.org trail pass", "12345", "лесная тропа", " ".join(["trail"] * 17)):
            with self.subTest(q):
                self.assertEqual(self.reason(q), "junk")

    def test_no_topic_in_it(self):
        for q in ("yes", "yes please", "are you sure", "how much is it", "ok thanks"):
            with self.subTest(q):
                self.assertEqual(self.reason(q, 3), "chat")
        self.assertIsNone(self.reason("the who", 5, [f"{HOST}/the-who-tour"]))
        self.assertIsNone(self.reason("how much is trail pass", 5))

    def test_own_name(self):
        self.site.brand_keywords = "deskco"
        self.site.save()
        self.assertEqual(self.reason("deskco login"), "own")
        self.assertEqual(self.reason("trailpass.example"), "own")
        self.assertEqual(self.reason("trailpassdesk reviews"), "own")
        # plain words of the subject
        self.assertEqual(self.reason("trail pass", 8), None)

    def test_a_name_in_most_queries_is_the_subject(self):
        site = Site.objects.create(name="Rates", domain="rates.example", gsc_property="sc-domain:rates.example")
        GscSiteDay.objects.create(site=site, date=THROUGH, clicks=1, impressions=9, position=3)
        for q in ("rates today", "daily rates", "hourly rates"):
            GscQueryDay.objects.create(site=site, date=THROUGH, query=q, clicks=0, impressions=9, position=5)
        ctx = build_context(site, parse_state(QueryDict("range=28d")), user=self.user)
        self.assertIsNone(rules.Rules(ctx).reason("tent rates"))

    def test_other_brands(self):
        Competitor.objects.create(site=self.site, name="Hike Helper", domain="hikehelper.example")
        self.assertEqual(self.reason("hikehelper trail pass"), "rival")
        self.assertEqual(self.reason("hike helper"), "rival")
        self.assertEqual(self.reason("example.org trail pass"), "rival")
        self.assertEqual(self.reason("trail pass reddit"), "rival")

    def test_reports_leave_the_same_out(self):
        for q in ("yes", "trail pass rates 2019", "trail pass day ticket"):
            self.seen(q, 1, 400, 5, "/rates")
            self.seen(q, 0, 300, 9, "/other", total=False)
        for name, fn in (("striking", striking.striking), ("cannibal", cannibal.cannibal), ("ctr", ctr.ctr_report)):
            with self.subTest(name):
                out = fn(self.ctx())
                self.assertEqual([r["key"] for r in out["rows"]], ["trail pass day ticket"])
                self.assertEqual((out["hidden"]["total"], [r["key"] for r in out["hidden"]["reasons"]]),
                                 (2, ["year", "chat"]))
                self.assertEqual(len(fn(self.ctx(), noise=True)["rows"]), 3)
        self.assertEqual(len(list(striking.export_rows(self.ctx())[1])), 1)


class ChanceTests(SimpleTestCase):
    def test_a_better_position(self):
        got = plan.chance(2, 1000, 8, 1)
        own = (2 + plan.PRIOR) / (1000 * B.expected_ctr(8) + plan.PRIOR)
        likely = B.expected_ctr(4) * own
        self.assertEqual((got["kind"], got["target"]), ("striking", 4))
        self.assertAlmostEqual(got["likely"], likely)
        self.assertAlmostEqual(got["gain"], (likely * 1000 - 2) / 2)

    def test_a_better_title(self):
        got = plan.chance(20, 1000, 1.4, 1)
        self.assertEqual((got["kind"], got["target"], got["likely"]), ("ctr", None, B.expected_ctr(1.4)))
        self.assertAlmostEqual(got["gain"], (1000 * B.expected_ctr(1.4) - 20) / 2)

    def test_nothing_to_gain(self):
        self.assertIsNone(plan.chance(300, 1000, 1.4, 1))
        self.assertNotEqual(plan.chance(0, 1000, 9, 1)["kind"], "ctr")

    def test_targets(self):
        self.assertEqual([plan.next_position(p) for p in (1.6, 3, 4.2, 5, 8, 10, 16, 20)], [1, 2, 2, 3, 4, 5, 8, 10])


class PlanTests(Base):
    def test_one_query_one_page(self):
        self.seen("trail pass on snow", 4, 3000, 6, "/snow")
        self.seen("snow trail pass", 1, 2000, 7, "/snow")
        self.seen("trail pass on snow", 0, 100, 30, "/other", total=False)
        self.seen("trail pass refund", 3, 2500, 5, "/refund")
        tasks, _ = self.plan()
        self.assertEqual(sorted(t["page"] for t in tasks), [f"{HOST}/refund", f"{HOST}/snow"])
        queries = [q["query"] for t in tasks for q in t["queries"]]
        self.assertEqual(len(queries), len(set(queries)))
        snow = next(t for t in tasks if t["page"].endswith("/snow"))
        self.assertEqual((snow["query_count"], snow["impressions"], snow["clicks"]), (2, 5000, 5))
        self.assertEqual(snow["impact"], round(sum(q["gain"] for q in snow["queries"])))
        self.assertEqual(snow["effort"], "medium")
        for text in (snow["title"], snow["why"], snow["steps"][0]["title"], snow["steps"][0]["text"]):
            self.assertTrue(text)

    def test_noise_and_small_queries_are_counted(self):
        self.seen("trail pass on snow", 4, 3000, 6, "/snow")
        self.seen("yes", 0, 900, 4, "/snow")
        self.seen("trail pass rates 2021", 0, 900, 4, "/snow")
        self.seen("trail pass on deep snow", 0, 15, 6, "/snow")
        self.seen("what is trail pass", 1, 5000, 1.2, "/snow")
        tasks, left = self.plan()
        self.assertEqual([q["query"] for q in tasks[0]["queries"]], ["trail pass on snow"])
        self.assertEqual({r[0]: r[4] for r in left}, {"yes": "chat", "trail pass rates 2021": "year",
                                                     "trail pass on deep snow": "small", "what is trail pass": "top"})

    def test_two_pages_for_one_query(self):
        self.seen("trail pass on snow", 6, 6000, 7)
        self.seen("trail pass on snow", 5, 3500, 6, "/snow", total=False)
        self.seen("trail pass on snow", 1, 2500, 9, "/ice", total=False)
        task = self.plan()[0][0]
        self.assertEqual((task["kind"], task["page"], task["title"]),
                         ("cannibal", f"{HOST}/snow", 'Make /snow the one page for "trail pass on snow"'))
        self.assertEqual([x["label"] for x in task["queries"][0]["rivals"]], ["/snow", "/ice"])
        self.assertIn("Link /ice to /snow", task["steps"][0]["text"])
        self.assertIn("42% of the impressions", task["steps"][0]["why"])

    def test_new_page_only_when_no_page_is_about_it(self):
        self.seen("trail pass rates", 200, 3000, 2, "/trail-pass-rates")
        self.seen("tent repair fees", 0, 9000, 34, "/trail-pass-rates")
        self.seen("fees of a tent repair", 0, 4000, 41, "/trail-pass-rates")
        # its page is only weak
        self.seen("dog friendly beach", 0, 9000, 34, "/dog-beach")
        self.seen("dogs friendly beech", 0, 9000, 34, "/dog-beach")
        new = [t for t in self.plan()[0] if t["new_page"]]
        self.assertEqual([t["key"] for t in new], ["tent repair fees"])
        self.assertEqual((new[0]["query_count"], new[0]["page"], new[0]["impressions"]), (2, None, 13000))
        self.assertIn("No page is about them", new[0]["why"])

    def test_falling_demand_is_not_a_loss(self):
        after, before = THROUGH - timedelta(days=20), THROUGH - timedelta(days=80)
        for path, now, then in (("/season", (20, 200), (200, 2000)), ("/lost", (20, 2000), (200, 2000))):
            for day, (c, i) in ((after, now), (before, then)):
                GscPageDay.objects.create(site=self.site, date=day, page=f"{HOST}{path}", clicks=c, impressions=i,
                                          position=4)
                self.seen(f"trail pass {path[1:]}", c, i, 4, path, day)
        rows = {r["page"]: r for r in plan.losing(self.ctx())}
        self.assertEqual(rows[f"{HOST}/season"]["recoverable"], 0)
        self.assertEqual((rows[f"{HOST}/lost"]["recoverable"], rows[f"{HOST}/lost"]["searches"]), (180, 0.0))
        tasks = {t["page"]: t for t in self.plan()[0]}
        self.assertEqual(tasks[f"{HOST}/lost"]["kind"], "decay")
        self.assertNotIn("decay", [s["kind"] for s in tasks.get(f"{HOST}/season", {"steps": []})["steps"]])
        self.assertIn("while people search as much as before", tasks[f"{HOST}/lost"]["steps"][0]["why"])

    def test_page_gone_from_google(self):
        GscPageDay.objects.create(site=self.site, date=THROUGH - timedelta(days=80), page=f"{HOST}/gone", clicks=90,
                                  impressions=900, position=4)
        task = self.plan()[0][0]
        self.assertEqual((task["title"], task["steps"][0]["title"]),
                         ("Check /gone, it no longer shows on Google", "Check that the page still opens"))

    def test_little_sites_get_a_list_too(self):
        self.assertEqual([plan.least_gain(n) for n in (0, 900, 6000, 10 ** 6)], [1, 1, 4, 25])


class ResultTests(Base):
    def test_page_tasks_are_measured_by_page(self):
        done = THROUGH - timedelta(days=30)
        for n in range(1, 60):
            GscPageDay.objects.create(site=self.site, date=THROUGH - timedelta(days=n), page=f"{HOST}/snow",
                                      clicks=4 if n < 30 else 2, impressions=50, position=5)
        for key in (f"{HOST}/snow", f"{HOST}/snow#2"):
            OppAction.objects.create(site=self.site, kind="striking", key=key, status="done", done_on=done)
        items = results.results(self.site)["items"]
        self.assertEqual([(i["page"]["label"], i["query"], i["state"], i["after"]["clicks"] > i["before"]["clicks"])
                          for i in items], [("/snow", None, "complete", True)] * 2)
        self.assertEqual({i["filter"] for i in items}, {f"page:equals:{HOST}/snow"})
        self.assertEqual(results.results(self.site)["clicks"]["tasks"], 1)


class DemandTests(SimpleTestCase):
    def test_demand(self):
        same = [("a", 50, 10, 1000, 1000, 4000, 5000)]
        self.assertEqual(decay.demand(same), 1.0)
        self.assertEqual(decay.demand([("a", 50, 10, 1000, 250, 4000, 1000)]), 0.25)
        self.assertIsNone(decay.demand([("a", 1, 0, 10, 10, 40, 50)]))
        # off page one says nothing
        self.assertIsNone(decay.demand([("a", 50, 10, 1000, 250, 4000, 5000)]))

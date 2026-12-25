from datetime import timedelta
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from measure import forecast as F
from measure import whatif
from tracker.models import ContentGroup, Keyword, KeywordGroup, TopicCluster

from .base import HOST, START, SiteMixin, seasons, wave

URL = "/api/s/shop.example/forecast/"


class LineTests(SimpleTestCase):
    def test_flat_stays_flat(self):
        made = F.forecast(START, [50] * 120, 90, True)
        self.assertAlmostEqual(sum(made["line"]), 4500, delta=1)
        self.assertTrue(all(low < v < high for low, v, high in zip(made["low"], made["line"], made["high"])))

    def test_weekends_stay_low(self):
        line = F.forecast(START, [wave(n) for n in range(200)], 28, True)["line"]
        days = [(START + timedelta(days=200 + n)).weekday() for n in range(28)]
        work = [v for d, v in zip(days, line) if d < 5]
        rest = [v for d, v in zip(days, line) if d > 4]
        self.assertAlmostEqual(sum(rest) / len(rest) / (sum(work) / len(work)), 0.5, delta=0.05)

    def test_range_gets_wider(self):
        made = F.forecast(START, [wave(n) for n in range(200)], 180, True)
        self.assertGreater(made["high"][179] / made["low"][179], made["high"][0] / made["low"][0])

    def test_last_year_is_used_with_enough_history(self):
        values = [seasons(n) for n in range(420)]
        self.assertTrue(F.forecast(START, values, 90, True)["yearly"])
        self.assertFalse(F.forecast(START, values[60:], 90, True)["yearly"])

    def test_beats_repeating_when_there_is_a_season(self):
        found = F.check(START, [seasons(n) for n in range(500)], 90, True)
        self.assertLess(found["guesses"]["ours"]["off"], found["guesses"]["repeat"]["off"])

    def test_too_little_history_has_no_line(self):
        self.assertEqual(F.refuse([50] * 40, 90), "short")
        self.assertEqual(F.refuse([50] * 80, 90), "horizon")
        self.assertEqual(F.refuse([50] * 80 + [0] * 28, 90), "quiet")
        self.assertIsNone(F.refuse([50] * 90, 90))


class RateTests(SimpleTestCase):
    def test_rate_never_goes_up_further_down(self):
        got = whatif.curve([{"position": 1, "clicks": 100, "impressions": 1000},
                            {"position": 2, "clicks": 300, "impressions": 1000},
                            {"position": 5, "clicks": 20, "impressions": 900}])
        rates = [got[n]["rate"] for n in sorted(got)]
        self.assertEqual(rates, sorted(rates, reverse=True))
        self.assertTrue(got[2]["own"])
        self.assertFalse(got[3]["own"])


class PageTests(SiteMixin, TestCase):
    def get(self, path="", **qs):
        return self.client.get(URL + path, qs)

    def test_whole_site(self):
        last = self.history(200, wave)
        got = self.get().json()
        clicks = got["metrics"]["clicks"]
        self.assertEqual((clicks["days"], clicks["why"], got["through"]), (200, None, last.isoformat()))
        self.assertLess(clicks["low"], clicks["line"])
        self.assertLess(clicks["line"], clicks["high"])
        self.assertEqual(sum(m["clicks"]["line"] for m in got["months"]), clicks["line"])
        self.assertEqual(clicks["check"]["days"], 110)

    def test_a_year_ahead_needs_a_year(self):
        self.history(200, wave)
        got = self.get(ahead=12).json()["metrics"]["clicks"]
        self.assertEqual(got["why"], "horizon")
        self.assertNotIn("line", got)
        self.assertEqual(self.get(ahead=7).status_code, 400)

    def test_new_site_says_so(self):
        self.assertIsNone(self.get().json()["through"])
        self.history(30)
        self.assertEqual(self.get().json()["metrics"]["clicks"]["why"], "short")

    def test_topic_section_and_page(self):
        last = self.history(200, wave)
        self.query("blue shoes", 200, last, clicks=4)
        self.query("red hats", 200, last, clicks=1)
        self.page("/shoes", 200, last, clicks=3)
        self.page("/hats", 200, last, clicks=5)
        topic = TopicCluster.objects.create(site=self.site, name="Shoes",
                                            rules=[{"field": "query", "op": "contains", "value": "shoes"}])
        part = ContentGroup.objects.create(site=self.site, name="Hats",
                                           rules=[{"field": "page", "op": "contains", "value": "/hats"}])
        for of, per_day in ((f"topic:{topic.pk}", 4), (f"section:{part.pk}", 5), (f"page:{HOST}/shoes", 3)):
            got = self.get(of=of).json()
            self.assertAlmostEqual(got["metrics"]["clicks"]["line"], per_day * got["days"], delta=2, msg=of)
        self.assertEqual(self.get(of="topic:999").status_code, 404)
        self.assertEqual(self.get(of=f"page:{HOST}/nothing").status_code, 404)

    def test_keyword_moves_up(self):
        last = self.history(200, wave)
        self.query("blue shoes", 28, last, clicks=1, impressions=100, position=9)
        got = self.get("what-if/", keyword="Blue  Shoes", to=1).json()
        self.assertEqual((got["clicks"], got["moved"]), (28, 1))
        self.assertGreater(got["likely"], 28)
        self.assertLessEqual(got["likely"], 2800)
        same = self.get("what-if/", keyword="blue shoes", to=10).json()
        self.assertEqual((same["likely"], same["there"]), (28, 1))
        self.assertEqual(self.get("what-if/", keyword="blue shoes", to=11).status_code, 400)

    def test_group_moves_up(self):
        last = self.history(200, wave)
        group = KeywordGroup.objects.create(site=self.site, name="Shoes")
        for text in ("blue shoes", "red shoes", "never seen"):
            Keyword.objects.create(site=self.site, text=text, group=group)
        for text in ("blue shoes", "red shoes"):
            self.query(text, 28, last, clicks=1, impressions=100, position=9)
        got = self.get("what-if/", group=group.pk, to=3).json()
        self.assertEqual((got["clicks"], got["total_rows"], got["unseen"]), (56, 2, 1))
        self.assertEqual(self.get("what-if/", group="all", to=3).json()["total_rows"], 2)
        self.assertEqual(self.get("what-if/", group=group.pk + 1, to=3).status_code, 404)

    def test_someone_else_gets_nothing(self):
        self.history(200, wave)
        other = self.client_class()
        other.force_login(User.objects.create_user("stranger"))
        for path in ("", "choices/", "what-if/?keyword=a&to=1"):
            self.assertEqual(other.get(URL + path).status_code, 404)

    def test_check_command_prints_the_errors(self):
        self.history(200, wave)
        out = StringIO()
        call_command("forecast_check", stdout=out)
        self.assertIn("shop.example | clicks | 110", out.getvalue())
        self.assertIn("2 tests", out.getvalue())

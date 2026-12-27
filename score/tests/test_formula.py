import math
import random

from django.test import SimpleTestCase

from score import formula as F

# Monday first, quiet weekends
WEEK = (1.1, 1.2, 1.2, 1.1, 1, .7, .7)
YEAR = 364


def series(level, days=483, seed=1, noise=.08):
    rnd = random.Random(seed)
    out = []
    # level gets days ago
    for ago in range(days - 1, -1, -1):
        mean = level(ago) * WEEK[(days - 1 - ago) % 7] * max(.2, rnd.gauss(1, noise))
        out.append(max(0, round(rnd.gauss(mean, math.sqrt(mean)))))
    return out


def judge(level, *args, **kw):
    return F.judge(series(level, *args, **kw))


# busiest half a year before
def season(ago):
    return 100 * math.exp(-.7 * math.cos(2 * math.pi * ago / YEAR))


class SeriesTests(SimpleTestCase):
    def seen(self, level, low, high, trend, days=483):
        found = [judge(level, days, seed) for seed in range(20)]
        for r in found:
            self.assertTrue(low <= r.score <= high, r)
        if trend:
            # chance fools it now and then
            self.assertGreaterEqual(sum(r.trend == trend for r in found), 19, [r.trend for r in found])

    def test_flat_big_and_small_score_alike(self):
        self.seen(lambda ago: 3000, 93, 100, "steady")
        self.seen(lambda ago: 60, 88, 100, "steady")
        self.seen(lambda ago: 6, 78, 100, None)

    def test_growing(self):
        self.seen(lambda ago: 300 / 3 ** (min(ago, YEAR) / YEAR), 97, 100, "growing")

    def test_slow_decline(self):
        self.seen(lambda ago: 100 * 4 ** (min(ago, YEAR) / YEAR), 20, 40, "falling")
        # one good month is not health
        r = judge(lambda ago: (1.35 if ago < 28 else 1) * 150 * 2 ** (min(ago, YEAR) / YEAR))
        self.assertTrue(55 <= r.score <= 80, r)

    def test_one_huge_day_changes_nothing(self):
        flat = series(lambda ago: 300)
        for ago in (3, 10, 40):
            spike = list(flat)
            spike[-1 - ago] = 6000
            a, b = F.judge(flat), F.judge(spike)
            self.assertLessEqual(abs(a.score - b.score), 2)
            self.assertEqual((b.trend, b.evened), ("steady", a.evened + 1))

    def test_a_missing_day_or_week_at_google(self):
        flat = series(lambda ago: 300)
        for ago, n in ((5, 1), (40, 1), (30, 6)):
            gap, missing = list(flat), [False] * len(flat)
            for k in range(ago, ago + n):
                gap[-1 - k], missing[-1 - k] = 0, True
            r = F.judge(gap, missing)
            self.assertLessEqual(abs(r.score - F.judge(flat).score), 3)
            self.assertEqual(r.trend, "steady")

    def test_weekends_are_no_loss(self):
        flat = series(lambda ago: 300, noise=.02)
        scores = {F.judge(flat[:len(flat) - k]).score for k in range(7)}
        self.assertLessEqual(max(scores) - min(scores), 3)

    def test_low_season(self):
        self.seen(season, 85, 100, "steady")
        self.assertTrue(judge(season).seasonal)
        # a real loss still shows
        self.seen(lambda ago: season(ago) * (.6 if ago < 42 else 1), 60, 80, "falling")

    def test_no_season_is_guessed_without_a_year(self):
        r = judge(season, 300)
        self.assertFalse(r.seasonal)
        self.assertLess(r.score, 50)

    def test_a_season_starts_to_count_at_15_months(self):
        for days in range(400, 500, 5):
            r = judge(season, days)
            self.assertEqual((r.seasonal, "year" in r.lengths), (days >= 455, days >= 455), days)

    def test_no_growing_beside_a_clear_drop(self):
        weeks = [4] * 14 + [8, 12, 20, 28, 26, 28, 30, 29, 31, 28, 30, 29, 19, 18, 18, 19]
        r = F.judge([n for n in weeks for _ in range(7)])
        self.assertNotEqual(r.trend, "growing", r)

    def test_new_sites(self):
        r = judge(lambda ago: 50, 42)
        self.assertEqual((r.score, r.trend, r.reason), (None, "", "Needs 8 weeks of Google data, has 6 weeks."))
        self.assertIsNone(F.judge([]).score)
        r = judge(lambda ago: 100 - ago, 70)
        self.assertEqual((r.score, r.trend, set(r.lengths)), (100, "growing", {"month", "week"}))
        # quiet days before the start
        r = F.judge([0] * 300 + series(lambda ago: 80, 130))
        self.assertGreater(r.score, 85)

    def test_almost_no_clicks(self):
        r = F.judge([0, 0, 1, 0, 0, 0, 1] * 60)
        self.assertEqual((r.score, r.reason), (None, "Too few clicks. Needs 50 in 28 days."))
        self.assertIsNone(F.judge([0] * 400).score)

    def test_dead_sites(self):
        def dead(since):
            return lambda ago: 0 if ago < since else 100
        self.seen(dead(7), 45, 70, "falling")
        self.seen(dead(28), 15, 35, "falling")
        self.seen(dead(90), 0, 15, None)
        self.seen(dead(400), 0, 0, "steady")

    def test_lost_half_in_a_week(self):
        def lost(since):
            return lambda ago: 150 if ago < since else 300
        self.seen(lost(7), 72, 88, "falling")
        self.seen(lost(28), 58, 72, "falling")
        # long ago is not falling now
        self.seen(lost(200), 45, 60, None)

    def test_same_data_same_answer(self):
        xs = series(lambda ago: 40)
        self.assertEqual(F.judge(xs), F.judge(list(xs)))

    def test_only_the_last_16_months_count(self):
        xs = series(lambda ago: 100)
        self.assertEqual(F.judge([5000] * 700 + xs[-F.LOOK_BACK:], first=0).score, F.judge(xs[-F.LOOK_BACK:]).score)

    def test_odd_input_never_breaks(self):
        rnd = random.Random(3)
        for n in (56, 57, 118, 119, 120, 419, 420, 455, 482, 900):
            for make in (lambda: 0, lambda: 1, lambda: rnd.randint(0, 5), lambda: rnd.choice([0, 0, 0, 900])):
                r = F.judge([make() for _ in range(n)])
                self.assertTrue(r.score is None and r.reason or 0 <= r.score <= 100 and r.trend, (n, r))

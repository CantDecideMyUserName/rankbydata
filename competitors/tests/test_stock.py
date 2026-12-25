import random
from datetime import timedelta
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from competitors.models import Change
from tracker.notify.models import PageAlert, PageAlertItem
from tracker.tests.test_page_alert_chain import APP, D, Chain
from tracker.tests.test_page_alert_chain import page as linked

NOINDEX = '<meta name="robots" content="noindex">'


# products sell out and come back
@override_settings(DEEPSEEK_API_KEY="", **APP)
class StockTests(Chain, TestCase):
    def open(self, pages, head=""):
        self.dice, self.now, self.head = random.Random(3), timezone.now(), head
        self.good = {"/p%04d" % i: linked("P%d" % i) for i in range(pages)}
        self.fake.pages.update(self.good)
        self.out, self.day = {}, 0
        self.night()

    def night(self):
        self.now += timedelta(days=1)
        with mock.patch("django.utils.timezone.now", return_value=self.now):
            self.check()
            sent = self.mails()
        with mock.patch("django.utils.timezone.now", return_value=self.now + timedelta(hours=5)):
            sent += self.daily()
        self.assertLessEqual(len(sent), 1)
        return [subject for subject, _ in sent]

    def sell_out(self, paths, nights=99):
        for p in paths:
            self.out[p] = self.day + nights
            self.fake.pages[p] = linked("Shop", text="Out of stock", head=self.head)

    def trade(self, sold, new=0):
        self.day += 1
        for p in [p for p, until in self.out.items() if until <= self.day]:
            del self.out[p]
            self.fake.pages[p] = self.good[p]
        left = [p for p in self.good if p not in self.out]
        for p in self.dice.sample(left, self.dice.randint(sold // 2, sold * 3 // 2)):
            self.sell_out([p], self.dice.randint(2, 12))
        for i in range(new):
            p = "/n%03d-%d" % (self.day, i)
            self.good[p] = self.fake.pages[p] = linked("New %s" % p)
        return self.night()

    def untold(self):
        told = PageAlertItem.objects.values("change")
        return Change.objects.exclude(pk__in=told).exclude(severity=Change.MINOR)

    def one_a_week(self, pages, sold, head="", new=0):
        self.open(pages, head)
        nights = [bool(self.trade(sold, new)) for _ in range(28)]
        self.assertTrue(nights[0])
        self.assertLessEqual(sum(nights), 7, nights)
        self.assertNotIn([False] * 7, [nights[i:i + 7] for i in range(22)])
        oldest = self.untold().order_by("detected_at").first()
        self.assertTrue(oldest is None or self.now - oldest.detected_at < timedelta(days=7))

    def test_small_shop(self):
        self.one_a_week(60, 3, NOINDEX)

    def test_big_shop(self):
        self.one_a_week(200, 8)

    def test_big_hidden_shop(self):
        self.one_a_week(200, 8, NOINDEX)

    def test_growing_shop(self):
        self.one_a_week(120, 8, new=6)

    def busy(self):
        self.open(100, NOINDEX)
        for _ in range(12):
            self.trade(4)
        while not self.trade(4):
            pass
        self.assertEqual(self.trade(4), [])

    def test_home_does_not_wait(self):
        self.busy()
        self.sell_out(["/"])
        self.assertIn("hidden from Google", self.night()[0])

    def test_a_big_night_does_not_wait(self):
        self.busy()
        self.sell_out([p for p in self.good if p not in self.out][:20])
        before = self.untold().count()
        self.assertIn("hidden from Google", self.night()[0])
        # with all that waited
        self.assertGreater(before, 0)
        self.assertIn(" to ", PageAlert.objects.latest("created").content["when"])
        self.assertEqual(self.untold().count(), 0)

    def test_other_news_does_not_wait(self):
        self.busy()
        waiting = set(self.untold().values_list("pk", flat=True))
        page = next(p for p in self.good if p not in self.out)
        self.fake.pages[page] = linked("P9", head=NOINDEX)
        self.assertEqual(self.night(), ["Critical: 1 page of %s is hidden from Google" % D])
        self.assertLessEqual(waiting, set(self.untold().values_list("pk", flat=True)))

    def test_it_is_told_at_once_after_a_calm_month(self):
        self.busy()
        self.fake.pages.update(self.good)
        for _ in range(8):
            self.night()
        self.now += timedelta(days=29)
        self.sell_out(list(self.good)[:2])
        self.assertEqual(self.night(), ["Critical: 2 pages of %s are hidden from Google" % D])
        self.assertEqual(PageAlert.objects.latest("created").items.count(), 2)

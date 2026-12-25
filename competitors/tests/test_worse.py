from datetime import timedelta
from unittest import mock

import requests
from django.test import TestCase, override_settings
from django.utils import timezone

from competitors.running import NoLock
from tracker.notify.models import PageAlert
from tracker.tests.test_page_alert_chain import D, Chain, page
from tracker.tests.test_page_alerts import APP

from .helpers import HTML

SILENT, GONE, BROKEN = [requests.Timeout()], (404, HTML, ""), (500, HTML, "")


# a site that could not be read, night after night
@override_settings(DEEPSEEK_API_KEY="", **APP)
class WorseTests(Chain, TestCase):
    def setUp(self):
        super().setUp()
        self.now = timezone.now()
        self.good = self.fake.pages | {"/p%02d" % i: page("P%d" % i) for i in range(6, 40)}
        self.fake.pages = dict(self.good)
        for _ in range(3):
            self.night()

    def night(self):
        self.now += timedelta(days=1)
        with mock.patch("django.utils.timezone.now", return_value=self.now):
            self.last = self.check()
            sent = self.mails()
        with mock.patch("django.utils.timezone.now", return_value=self.now + timedelta(hours=5)):
            sent += self.daily()
        self.assertLessEqual(len(sent), 1)
        return [subject for subject, _ in sent]

    # pages 1 to n, home is 0
    def bad(self, answer, first, last):
        self.fake.pages = dict(self.good) | dict.fromkeys(list(self.good)[first:last], answer)

    def assertTold(self, n=None):
        title = "%s of 40 pages of %s" % (n, D) if n and self.last.pages_checked else D
        self.assertEqual(self.sent, [f"Critical: {title} could not be read"], self.last.note)

    def nights(self, n):
        first, *more = [self.night() for _ in range(n)]
        self.sent = first
        self.assertEqual(more, [[]] * (n - 1), self.last.note)

    def test_each_new_kind_is_told_once(self):
        self.bad(SILENT, 1, 21)
        self.nights(3)
        self.assertTold(20)
        for answer in (GONE, BROKEN, SILENT, GONE):
            self.bad(answer, 0, 40)
            self.nights(6)
            self.assertTold()

    def test_down_with_its_robots(self):
        self.bad(SILENT, 1, 21)
        self.nights(2)
        self.bad(BROKEN, 0, 40)
        self.fake.extra = {self.fake.url("/robots.txt"): BROKEN}
        self.nights(3)
        self.assertTold()
        # the same trouble by another note
        self.fake.extra = {}
        self.nights(3)
        self.assertEqual(self.sent, [])

    def test_more_pages(self):
        self.bad(SILENT, 1, 21)
        self.nights(2)
        self.assertTold(20)
        self.bad(SILENT, 1, 30)
        self.nights(2)
        self.assertEqual(self.sent, [])
        self.bad(SILENT, 1, 31)
        self.nights(2)
        self.assertTold(30)
        self.bad(SILENT, 1, 22)
        self.nights(2)
        self.assertEqual(self.sent, [])

    # some silent before, the others gone now
    def test_every_unread_page_counts(self):
        self.bad(SILENT, 1, 25)
        self.nights(2)
        self.assertTold(24)
        self.fake.pages = dict.fromkeys(self.good, GONE) | dict.fromkeys(list(self.good)[1:25], SILENT)
        self.nights(4)
        self.assertTold()
        self.assertEqual(self.last.discovery["lost"][:2], [40, 40])

    def test_home_joins(self):
        self.bad(SILENT, 1, 25)
        self.nights(2)
        self.bad(SILENT, 0, 25)
        self.nights(3)
        self.assertTold(25)
        self.assertTrue(self.last.discovery["home"])

    def test_after_it_worked_again(self):
        for _ in range(3):
            self.bad(SILENT, 1, 25)
            self.nights(2)
            self.assertTold(24)
            self.bad(SILENT, 0, 0)
            self.nights(1)
            self.assertEqual(self.sent, [])

    # half and half, more of one or the other
    def test_mixed_errors_are_one_state(self):
        busy = (429, HTML, "")
        for night in range(6):
            self.bad(SILENT, 1, 13 + night % 2 * 4)
            self.fake.pages |= dict.fromkeys(list(self.good)[13 + night % 2 * 4:29], busy)
            self.assertEqual(len(self.night()), int(night == 0), self.last.note)

    def test_a_new_kind_on_most_pages(self):
        self.bad(SILENT, 0, 40)
        self.nights(2)
        self.assertTold()
        self.fake.pages |= dict.fromkeys(list(self.good)[:24], GONE)
        # a check may stop before it sees them
        self.assertEqual(sum(len(self.night()) for _ in range(6)), 1)

    def test_our_own_lock_is_not_their_site(self):
        self.bad(SILENT, 1, 25)
        self.nights(1)
        with mock.patch("competitors.check.take", side_effect=NoLock("no lock")):
            self.assertEqual(self.night(), [])
        self.assertEqual(self.night(), [])
        self.assertEqual(PageAlert.objects.count(), 1)

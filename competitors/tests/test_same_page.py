import re
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings

from competitors import check
from competitors.models import Change, MonitoredPage, Snapshot
from competitors.review import build_fields
from tracker.notify import page_alerts
from tracker.notify.models import PageAlert
from tracker.tests.test_page_alert_chain import APP, Chain, D
from tracker.tests.test_page_alert_chain import page as linked

from .helpers import HTML
from .test_capture import page
from .test_trouble import Days

WORK = page("Maintenance", "We are back soon.")


class SamePageTests(Days):
    # each visit gets a new number
    def visit(self, request):
        self.n = getattr(self, "n", 0) + 1
        text = "We are back soon. 2026-12-25 10:%02d Request 7f3a%06d" % (self.n % 60, self.n)
        return (200, HTML, page("Maintenance", text))

    def site_of(self, n, **special):
        super().site_of(n - 1, **special)
        self.fake.pages["/"] = page("Home", "Home text")

    def everywhere(self, robots=True):
        self.good = dict(self.fake.pages)
        for path in self.good:
            self.fake.pages[path] = self.visit
        if robots:
            self.fake.extra = {self.url(p): self.visit for p in ("/robots.txt", "/sitemap.xml")}

    def back(self):
        self.fake.pages, self.fake.extra = self.good, {}

    def test_one_night_is_one_row(self):
        for robots in (True, False):
            with self.subTest(robots):
                MonitoredPage.objects.all().delete()
                self.site_of(60)
                self.day()
                copies = Snapshot.objects.count()
                self.everywhere(robots)
                run = self.day()
                change = self.only(run)
                self.assertEqual((change.pages, change.page_ids, change.severity), (60, [], Change.CRITICAL))
                self.assertEqual(change.triage_summary, '60 of 60 pages now show the same content: "Maintenance"')
                self.assertEqual((run.pages_checked, run.pages_failed), (60, 0))
                self.assertEqual({f["name"] for f in build_fields(change)}, {"title", "headings", "main_text"})
                self.assertFalse(MonitoredPage.objects.filter(is_file=False, in_sitemap=False).exists())
                self.back()
                run = self.day()
                self.assertEqual((run.changes.count(), run.pages_checked, run.note), (0, 60, ""))
                self.assertEqual(set(MonitoredPage.objects.values_list("trouble", flat=True)), {""})
                self.assertEqual(Snapshot.objects.count(), copies)
                self.fake.pages["/p004"] = page("P4", "New words")
                self.told(self.day(), "/p004")

    def test_many_nights_are_one_row(self):
        self.site_of(60)
        self.day()
        self.everywhere()
        counts = [self.day().changes.count() for _ in range(4)]
        self.back()
        self.fake.pages["/p010"] = page("P10", "New words")
        counts.append(self.day().changes.count())
        self.assertEqual(counts, [1, 0, 0, 0, 1])

    def test_it_ends_in_a_real_failure(self):
        self.site_of(60)
        self.day()
        self.everywhere(robots=False)
        self.day()
        self.back()
        self.put((404, HTML, ""), "/p003")
        self.put((500, HTML, ""), "/p005")
        self.day()
        self.told(self.day(), *[])
        self.assertEqual(sorted(Change.objects.exclude(kind=Change.UPDATED).values_list("page__url", flat=True)),
                         [self.url("/p003"), self.url("/p005")])

    # part of a site, so it may be meant
    def test_some_pages_show_the_same(self):
        self.site_of(60)
        self.day()
        some = ["/p%03d" % i for i in range(20, 35)]
        self.put(WORK, *some)
        run = self.day()
        change = self.only(run)
        pks = MonitoredPage.objects.filter(url__in=[self.url(p) for p in some]).order_by("pk").values_list("pk", flat=True)
        self.assertEqual((change.pages, change.page_ids, change.severity), (15, list(pks), Change.IMPORTANT))
        self.assertEqual(change.triage_summary, '15 of 60 pages now show the same content: "Maintenance"')
        self.assertEqual([self.day().changes.count() for _ in range(2)], [0, 0])
        self.assertEqual(self.live(some[0]).latest_snapshot().title, "Maintenance")
        self.put(page("Maintenance", "We are open again."), some[0])
        self.told(self.day(), some[0])

    def test_a_new_design_is_not_the_same_page(self):
        self.site_of(60)
        self.day()
        self.fake.pages = {p: re.sub("<title>(.*?)</title>", r"<title>\1 | New name</title>", body)
                           for p, body in self.fake.pages.items()}
        run = self.day()
        self.assertEqual((run.changes.count(), run.pages_checked), (60, 60))
        self.assertEqual(self.day().changes.count(), 0)

    def test_pages_that_were_alike_before(self):
        self.fake.pages = {"/p%03d" % i: page("Soon", "Coming soon") for i in range(30)}
        self.day()
        self.fake.pages = {p: page("Later", "Coming later") for p in self.fake.pages}
        run = self.day()
        self.assertEqual({c.detail.get("same") for c in run.changes.all()}, {None})
        self.assertEqual(self.day().changes.count(), 0)

    def test_little_room_to_keep_pages(self):
        self.site_of(60)
        self.day()
        self.everywhere()
        with mock.patch.object(check, "HELD_BYTES", 0):
            run = self.day()
        self.assertEqual(run.pages_checked, 60)
        self.back()
        self.assertEqual(self.day().pages_failed, 0)


@override_settings(DEEPSEEK_API_KEY="", **APP)
class MaintenanceAlertTests(Chain, TestCase):
    def test_one_alert(self):
        self.fake.pages.update({"/p%d/" % i: linked("P%d" % i, "/") for i in range(34)})
        self.check()
        self.mails()
        good = dict(self.fake.pages)
        self.fake.pages = dict.fromkeys(good, WORK)
        self.fake.extra = {self.fake.url(p): (200, HTML, WORK) for p in ("/robots.txt", "/sitemap.xml")}
        sent = []
        for _ in range(3):
            self.check()
            sent += self.mails() + self.daily()
        (subject, body), = sent
        self.assertEqual(subject, "Critical: 40 pages of %s have problems" % D)
        self.assertIn('- Same edit on 40 pages: 40 of 40 pages now show the same content: "Maintenance"', body)
        change = Change.objects.get(detail__has_key="same")
        self.client.force_login(self.user)
        row = self.client.get(f"/api/s/{D}/competitors/changes/{change.pk}/").json()
        self.assertEqual((row["pages"], row["group"]["count"], row["severity"]), (40, 40, "critical"))
        for path in (f"competitors/changes/?change={change.pk}", f"tracking/impact/?change={change.pk}", "tracking/results/"):
            self.assertEqual(self.client.get(f"/api/s/{D}/{path}").status_code, 200, path)
        self.fake.pages, self.fake.extra = good, {}
        self.check()
        self.assertEqual((self.mails(), self.daily(), PageAlert.objects.count()), ([], [], 1))
        self.assertIsNone(page_alerts.tracking(self.site)["failed"])
        self.assertEqual(mail.outbox, [])

from datetime import timedelta
from types import SimpleNamespace

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from competitors import actions
from competitors.models import Change
from tracker.analytics import tracking
from tracker.notify import page_alerts as pa
from tracker.tests.test_page_alert_chain import APP, Chain, D

from .helpers import html
from .test_trouble import Days


@override_settings(DEEPSEEK_API_KEY="", **APP)
class SixPagesTests(Chain, TestCase):
    def test_every_place_says_six(self):
        pa.save_setting(self.user, self.site, {"enabled": True, "level": "all"})
        for path, body in self.fake.pages.items():
            self.fake.pages[path] = body.replace("<footer>", '<footer><a href="/c/">See C</a>')
        run = self.check()
        change = run.changes.get(kind=Change.UPDATED)
        self.assertEqual((change.pages, change.page_ids), (6, []))
        gained = run.changes.get(kind=Change.LINKS)
        self.assertEqual((gained.page.url, gained.detail["links"]["gained"]), (f"https://{D}/c/", 4))
        (subject, body), = self.mails()
        self.assertEqual(subject, f"6 pages changed on {D}")
        self.assertIn("- Same edit on 6 pages: 1 link added", body)
        self.assertIn("6 minor", body)
        self.client.force_login(self.user)
        alert = self.client.get(f"/api/s/{D}/alerts/new/").json()["items"][0]
        self.assertTrue(alert["top"][0]["text"].startswith("6 pages: 1 link added"), alert["top"])
        rows = self.client.get(f"/api/s/{D}/competitors/changes/").json()["rows"]
        self.assertEqual(sorted(r["pages"] for r in rows), [1, 6])
        one = self.client.get(f"/api/s/{D}/competitors/changes/{change.pk}/").json()
        self.assertEqual((one["pages"], one["group"]["count"]), (6, 6))
        (item,) = tracking.change_items(self.site, Change.objects.filter(pk=change.pk))
        self.assertEqual((item["title"], item["change"]["pages"]), ("6 pages", 6))
        got = actions.run_detail(self.own, run)
        self.assertEqual((dict(got["kinds"])["Updated"], got["recent"][0].changes_n), (6, 7))

    def test_robots_is_one(self):
        self.fake.robots = "User-agent: *\nDisallow: /b/\n"
        self.assertEqual(self.check().changes.get(page__is_file=True).pages, 1)


class ManyEditsTests(Days):
    def pages_with(self, edited, link="/y"):
        return {"/p%02d" % i: html(title="P%d" % i, body="<main><h1>P%d</h1></main><footer><a href=\"/x\">X</a>%s</footer>"
                                   % (i, '<a href="%s">Y</a>' % link if i in edited else "")) for i in range(30)}

    def setUp(self):
        super().setUp()
        self.fake.pages = self.pages_with(())
        self.day()

    def test_no_question_per_row(self):
        for n in range(4):
            self.fake.pages = self.pages_with(range(10), "/y%d" % n)
            self.day()
        self.assertEqual(list(Change.objects.values_list("pages", flat=True)), [10] * 4)

        def asked(call, rows):
            with CaptureQueriesContext(connection) as seen:
                call(rows)
            return len(seen)

        ids = list(Change.objects.values_list("pk", flat=True))
        for call in (lambda pks: pa.entries(pa._load(Change.objects.filter(pk__in=pks))),
                     lambda pks: tracking.change_items(self.site, Change.objects.filter(pk__in=pks))):
            self.assertEqual(asked(call, ids[:1]), asked(call, ids))

    def told_pages(self, change):
        (item,) = tracking.change_items(self.site, Change.objects.filter(pk=change.pk))
        group = actions.sitewide_group(change)
        return [change.page.url] + group["urls"], group["more"], item["scope"]["label"]

    def test_edits_name_their_own_pages(self):
        url = lambda i: self.url("/p%02d" % i)  # noqa: E731
        # 18 of 30 is more than half
        self.fake.pages = self.pages_with(range(12, 30))
        change = self.only(self.day())
        urls, more, label = self.told_pages(change)
        self.assertEqual((sorted(urls), more, change.pages), ([url(i) for i in range(12, 30)], 0, 18))
        self.assertNotEqual(label, "All pages")
        both = self.pages_with(range(12, 30))
        for i in range(30):
            both["/p%02d" % i] = both["/p%02d" % i].replace("</footer>", '<a href="/%s">New</a></footer>' % ("a" if i < 15 else "b"))
        self.fake.pages = both
        for change, pages in zip(self.day().changes.order_by("page__url"), (range(15), range(15, 30))):
            urls, more, label = self.told_pages(change)
            self.assertEqual((sorted(urls), more), ([url(i) for i in pages], 0))
            self.assertNotEqual(label, "All pages")
        self.fake.pages = {p: body.replace("</footer>", '<a href="/all">All</a></footer>') for p, body in both.items()}
        change = self.only(self.day())
        self.assertEqual((change.pages, change.page_ids, self.told_pages(change)[2]), (30, [], "All pages"))

    def test_one_page_without_the_edit_is_not_all(self):
        self.fake.pages = self.pages_with(range(29))
        change = self.only(self.day())
        self.assertEqual((change.pages, len(change.page_ids)), (29, 29))
        self.assertEqual((self.marks(change, "/p05"), self.marks(change, "/p29")), ([29], []))

    def test_chart_of_one_page_shows_its_edits_only(self):
        self.fake.pages = self.pages_with(range(10))
        change = self.only(self.day())
        self.assertEqual((self.marks(change, "/p05"), self.marks(change, "/p20")), ([10], []))

    def marks(self, change, path):
        day = timezone.localdate(change.detected_at)
        ctx = SimpleNamespace(range=SimpleNamespace(start=day - timedelta(days=1), end=day),
                              buckets=[SimpleNamespace(start=day - timedelta(days=1)), SimpleNamespace(start=day)])
        vis = SimpleNamespace(active=True, universe=lambda: [], resolve=lambda urls: urls,
                              pred=lambda url: url == self.url(path))
        return [x["pages"] for d in tracking.page_marks(self.site, ctx, vis) for x in d["items"]]

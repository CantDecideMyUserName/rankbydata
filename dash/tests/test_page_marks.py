from datetime import datetime, time, timedelta

from django.utils import timezone

from competitors.models import Change, CheckRun, Competitor
from dash.tests.test_competitors import Base
from tracker.models import ContentGroup, GscPageDay, GscSiteDay

DAY = timedelta(days=1)


class MarkTests(Base):
    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        self.end = self.today - 3 * DAY
        GscSiteDay.objects.bulk_create([GscSiteDay(site=self.site, date=self.today - n * DAY, clicks=1, impressions=9,
                                                   position=3) for n in range(3, 200)])
        self.own = Competitor.objects.create(site=self.site, name="Mine", domain="mine.com", is_own_site=True)
        now = timezone.now()
        self.check = CheckRun.objects.create(competitor=self.own, started=now, finished=now)

    def made(self, path, day, severity=Change.MINOR, file=False, **kw):
        c = self.change(path, comp=self.own, run=self.check, **kw)
        at = timezone.make_aware(datetime.combine(day, time(9)))
        Change.objects.filter(pk=c.pk).update(detected_at=at, severity=severity)
        if file:
            c.page.is_file = True
            c.page.save()
        return c

    def marks(self, **params):
        r = self.client.get(f"/api/s/{self.site.domain}/markers/", params)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["changes"]

    def test_shape_and_what_is_left_out(self):
        a = self.made("/a", self.end - 5 * DAY, Change.CRITICAL, summary="Hidden from Google")
        b = self.made("/b", self.end - 5 * DAY)
        self.made("/auto", self.end - 5 * DAY, label=Change.AUTOMATED)
        self.made("/old", self.end - 60 * DAY)
        self.change("/rival", days=8)
        day = (self.end - 5 * DAY).isoformat()
        self.assertEqual(self.marks(), [{"date": day, "first": day, "last": day, "count": 2, "critical": 1, "items": [
            {"id": a.pk, "title": "/a", "kind": "updated", "severity": "critical", "pages": 1, "date": day,
             "what": "Hidden from Google"},
            {"id": b.pk, "title": "/b", "kind": "updated", "severity": "minor", "pages": 1, "date": day,
             "what": "Page title, page content"}]}])

    def test_other_keys_stay(self):
        r = self.client.get(f"/api/s/{self.site.domain}/markers/").json()
        self.assertEqual(set(r), {"ok", "source", "range", "updates", "notes", "hidden_notes", "window", "changes",
                                  "own_site"})
        self.assertEqual((r["changes"], r["own_site"]), ([], self.own.pk))
        self.own.delete()
        r = self.client.get(f"/api/s/{self.site.domain}/markers/").json()
        self.assertEqual((r["changes"], r["own_site"]), ([], None))

    def test_a_site_wide_edit_is_one_item(self):
        first = self.made("/a", self.end, group="same")
        self.made("/b", self.end, Change.IMPORTANT, group="same")
        self.made("/c", self.end, group="same")
        (mark,) = self.marks()
        self.assertEqual((mark["count"], mark["critical"]), (1, 0))
        item = mark["items"][0]
        self.assertEqual((item["id"], item["title"], item["pages"], item["severity"]),
                         (first.pk, "3 pages", 3, "important"))

    def test_the_day_is_the_one_the_change_opens_with(self):
        day = self.end - 9 * DAY
        first = self.made("/a", day, group="same")
        self.made("/b", day + DAY, group="same")
        (mark,) = self.marks()
        self.assertEqual((mark["first"], mark["last"], mark["items"][0]["date"]), (day.isoformat(),) * 3)
        panel = self.api(f"changes/{first.pk}/")[1]
        self.assertEqual(panel["at"][:10], day.isoformat())

    def test_by_week_and_month(self):
        monday = self.end - timedelta(days=self.end.weekday() + 28)
        for n in (0, 3, 6, 7):
            self.made(f"/p{n}", monday + n * DAY)
        self.assertEqual([m["count"] for m in self.marks(range="3m", g="day")], [1, 1, 1, 1])
        self.assertEqual([(m["date"], m["count"]) for m in self.marks(range="3m", g="week")],
                         [(monday.isoformat(), 3), ((monday + 7 * DAY).isoformat(), 1)])
        months = self.marks(range="6m", g="month")
        self.assertEqual(sum(m["count"] for m in months), 4)
        self.assertTrue(all(m["date"].endswith("-01") for m in months))

    def test_follows_the_page_filter(self):
        self.made("/calculators/x/", self.end)
        self.made("/guides/y", self.end)
        self.made("/robots.txt", self.end, Change.CRITICAL, file=True)
        both = [self.made("/guides/z", self.end, group="edit"), self.made("/calculators/w", self.end, group="edit")]
        # Google drops the slash
        GscPageDay.objects.create(site=self.site, date=self.end, page="https://www.mine.com/calculators/x", clicks=1,
                                  impressions=1, position=1)
        group = ContentGroup.objects.create(site=self.site, name="Guides",
                                            rules=[{"field": "page", "op": "contains", "value": "/guides/"}])

        def seen(**params):
            return [(t["title"], t["id"]) if t["pages"] == 2 else t["title"] for m in self.marks(**params)
                    for t in m["items"]]

        self.assertEqual(seen(f="page:equals:https://www.mine.com/calculators/x"), ["robots.txt", "/calculators/x/"])
        self.assertEqual(seen(f="page:not_equals:https://www.mine.com/calculators/x"),
                         ["robots.txt", ("2 pages", both[0].pk), "/guides/y"])
        self.assertEqual(seen(f=f"group:{group.pk}"), ["robots.txt", ("2 pages", both[0].pk), "/guides/y"])
        self.assertEqual(seen(f="page:contains:/calculators/"),
                         ["robots.txt", ("2 pages", both[1].pk), "/calculators/x/"])
        # query filters hide nothing
        self.assertEqual(len(seen(f="query:contains:x")), 4)
        file = next(t for m in self.marks() for t in m["items"] if t["title"] == "robots.txt")
        self.assertEqual(file["pages"], 0)

    def test_long_days_are_cut(self):
        for n in range(33):
            self.made(f"/p{n}", self.end)
        (mark,) = self.marks()
        self.assertEqual((mark["count"], len(mark["items"])), (33, 30))

    def test_first_and_last_day_of_all_changes(self):
        monday = self.end - timedelta(days=self.end.weekday() + 28)
        self.made("/early", monday)
        for n in range(31):
            self.made(f"/p{n}", monday + 2 * DAY)
        self.made("/late", monday + 5 * DAY)
        mark = next(m for m in self.marks(range="3m", g="week") if m["count"] == 33)
        self.assertNotIn(monday.isoformat(), {t["date"] for t in mark["items"]})
        self.assertEqual((mark["first"], mark["last"]), (monday.isoformat(), (monday + 5 * DAY).isoformat()))

    def test_another_person_sees_nothing(self):
        self.made("/a", self.end)
        self.mine()
        self.assertEqual(self.client.get(f"/api/s/{self.site.domain}/markers/").status_code, 404)

import csv
import io
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.test import override_settings
from django.utils import timezone

from competitors.models import Change, CheckRun, Competitor, Snapshot
from dash.tests.test_competitors import Base
from tracker.analytics import rivals
from tracker.models import GscQueryDay, GscQueryPageDay, GscSiteDay

DAY = timedelta(days=1)


class Rivals(Base):
    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        self.last = self.today - 3 * DAY
        GscSiteDay.objects.bulk_create([GscSiteDay(site=self.site, date=self.today - n * DAY, clicks=1, impressions=9,
                                                   position=3) for n in range(3, 120)])

    def rival(self, days, title="Group ride trail pass calculator | Rival", h1="Group rides",
              path="/group-ride-trail-pass-2026", **kw):
        c = self.change(path, new=(title, "a\nc"), **kw)
        Snapshot.objects.filter(pk=c.after_id).update(headings=[["h1", h1]])
        day = self.today - days * DAY
        Change.objects.filter(pk=c.pk).update(
            detected_at=timezone.make_aware(datetime.combine(day, time(9))))
        return c, day

    def query(self, text, day, clicks=0, impressions=10, position=5, page="https://mine.com/group-rides"):
        GscQueryDay.objects.create(site=self.site, date=day, query=text, clicks=clicks, impressions=impressions,
                                   position=position)
        GscQueryPageDay.objects.create(site=self.site, date=day, query=text, page=page, clicks=clicks,
                                       impressions=impressions, position=position)

    def ask(self, change, **kw):
        return self.api(f"changes/{change.pk}/searches/", **kw)


class SearchesTests(Rivals):
    def test_numbers_on_both_sides(self):
        c, day = self.rival(40)
        q = "trail pass on group rides"
        self.query(q, day - 28 * DAY, 3, 10, 4)
        self.query(q, day - DAY, 1, 30, 8)
        self.query(q, day + DAY, 0, 20, 10, page="https://mine.com/old")
        self.query(q, day + 28 * DAY, 5, 60, 6)
        # the day itself and beyond
        for d in (day, day - 29 * DAY, day + 29 * DAY):
            self.query(q, d, 500, 5000, 1)
        self.query("group ride trail pass calculator", day - DAY, 0, 3, 50)
        code, r = self.ask(c)
        self.assertEqual((code, r["state"], r["days"], r["ready_on"], r["matched"]), (200, "ready", 28, None, 2))
        self.assertEqual((r["before"], r["after"]), (
            {"start": (day - 28 * DAY).isoformat(), "end": (day - DAY).isoformat()},
            {"start": (day + DAY).isoformat(), "end": (day + 28 * DAY).isoformat()}))
        self.assertEqual([x["query"] for x in r["rows"]], [q, "group ride trail pass calculator"])
        self.assertEqual(r["rows"][0], {"query": q, "page": "https://mine.com/group-rides", "firm": True,
                                        "before": {"clicks": 4, "impressions": 40, "position": 7.0},
                                        "after": {"clicks": 5, "impressions": 80, "position": 7.0}})
        self.assertEqual(r["rows"][1]["after"], {"clicks": 0, "impressions": 0, "position": None})
        self.assertEqual(r["total"]["before"], {"clicks": 4, "impressions": 43, "position": 10.0})

    def test_a_search_seen_only_on_the_day(self):
        c, day = self.rival(40)
        self.query("group ride trail pass", day - DAY)
        self.query("group ride trail pass calculator", day, 5, 900)
        r = self.ask(c)[1]
        self.assertEqual((r["matched"], [x["query"] for x in r["rows"]]), (1, ["group ride trail pass"]))

    def test_few_days_still_know_the_words(self):
        c, day = self.rival(4, "Trail Pass Calculator", "", "/trail-pass-calculator")
        for n, topic in enumerate(("group ride", "edition", "rental", "refund", "snow", "spring", "weekend", "wales")):
            self.query(f"{topic} trail pass", day - (5 + n) * DAY)
        for q in ("holiday camp trail pass", "trail pass on a holiday camp", "trail pass calculator"):
            self.query(q, day - DAY)
        self.assertEqual([x["query"] for x in self.ask(c)[1]["rows"]], ["trail pass calculator"])

    def test_an_arrow_needs_enough_impressions(self):
        c, day = self.rival(40)
        for q, before, after in (("group ride trail pass", 40, 40), ("group rides trail pass", 40, 3),
                                 ("trail pass group ride", 3, 400)):
            self.query(q, day - DAY, impressions=before)
            self.query(q, day + DAY, impressions=after, position=9)
        r = self.ask(c)[1]
        self.assertEqual({x["query"]: x["firm"] for x in r["rows"]}, {
            "group ride trail pass": True, "group rides trail pass": False, "trail pass group ride": False})
        self.assertNotIn("firm", r["total"])

    def test_at_most_twenty_and_most_seen_first(self):
        c, day = self.rival(40)
        for n in range(25):
            self.query("group ride trail pass" + " in" * n, day - DAY, impressions=100 + n)
        r = self.ask(c)[1]
        self.assertEqual((r["matched"], len(r["rows"]), r["total"]["before"]["impressions"]), (25, 20, 2800))
        self.assertEqual([x["before"]["impressions"] for x in r["rows"][:3]], [124, 123, 122])

    def test_fewer_days_after(self):
        c, day = self.rival(12)
        self.query("group ride trail pass", day - 9 * DAY, 2, 10, 5)
        self.query("group ride trail pass", day - 10 * DAY, 50, 900, 1)
        self.query("group ride trail pass", self.last, 1, 10, 3)
        r = self.ask(c)[1]
        self.assertEqual((r["state"], r["days"], r["ready_on"]), ("ready", 9, (day + 31 * DAY).isoformat()))
        self.assertEqual(r["before"]["start"], (day - 9 * DAY).isoformat())
        self.assertEqual((r["rows"][0]["before"]["clicks"], r["rows"][0]["after"]["position"]), (2, 3.0))

    def test_the_ready_day_allows_for_google(self):
        c, day = self.rival(10)
        self.query("group ride trail pass", day - DAY)
        for behind, days in ((4, 32), (5, 33), (9, 35)):
            GscSiteDay.objects.filter(date__gt=self.today - behind * DAY).delete()
            GscSiteDay.objects.update_or_create(site=self.site, date=self.today - behind * DAY, defaults={
                "clicks": 1, "impressions": 9, "position": 3})
            self.assertEqual(self.ask(c)[1]["ready_on"], (day + days * DAY).isoformat(), behind)

    def test_no_day_after_yet(self):
        c, day = self.rival(1)
        self.query("group ride trail pass", self.last)
        r = self.ask(c)[1]
        self.assertEqual((r["state"], r["days"], r["after"], r["rows"][0]["after"]), ("waiting", 0, None, None))
        self.assertEqual(r["rows"][0]["before"]["impressions"], 10)
        self.assertTrue(r["message"])

    def test_nothing_to_show(self):
        c, day = self.rival(40)
        self.query("tent insurance", day - DAY)
        self.assertEqual((self.ask(c)[1]["state"], self.ask(c)[1]["rows"]), ("no_match", []))
        c.page.is_file = True
        c.page.save()
        self.query("group ride trail pass", day - DAY)
        self.assertEqual(self.ask(c)[1]["state"], "no_match")
        early, _ = self.rival(200, path="/early")
        self.assertEqual(self.ask(early)[1]["state"], "no_data")
        GscSiteDay.objects.all().delete()
        self.assertEqual(self.ask(early)[1]["state"], "no_data")

    def test_copies_gone_and_removed_pages(self):
        c, day = self.rival(40)
        Snapshot.objects.all().delete()
        self.query("group ride trail pass", day - DAY)
        self.assertEqual(self.ask(c)[1]["matched"], 1)

    def test_our_own_page_and_other_people(self):
        own = Competitor.objects.create(site=self.site, name="Mine", domain="mine.com", is_own_site=True)
        mine = self.change("/a", comp=own)
        self.assertEqual((self.ask(mine)[0], self.ask(mine)[1]["error"]["code"]), (400, "own_site"))
        c, _ = self.rival(40)
        self.assertEqual(self.api("changes/999999/searches/")[0], 404)
        self.assertEqual(self.ask(c, method="post")[0], 405)
        theirs = self.mine()
        self.assertEqual(self.ask(c)[0], 404)
        # through their own site
        self.assertEqual(self.ask(c, site=theirs)[0], 404)


# made up
OURS = {q: 100 * (1 + n % 4) for n, q in enumerate((
    "tpdt calculator", "trail pass fee calculator", "trail pass",
    "how to calculate trail pass day ticket", "trail pass refund", "how to claim trail pass refund",
    "trail pass discount", "group ride trail pass", "trail pass on group ride",
    "group ride trail pass calculator", "group ride trail pass refund",
    "trail pass on shared kayak", "shared kayak trail pass", "trail pass limited edition",
    "trail pass for ltd edition", "mtb calculator", "mtb calculator scotland",
    "boat hire fee wales", "trail pass on borrowed bicycle",
    "do you pay trail pass on borrowed bicycle", "change of date trail pass",
    "change of date calculator", "dog walking group trail pass", "trail pass calculator 2018",
    "trail pass rates 2026", "trail pass rates 2027", "trail pass rates 2019", "trail pass rates",
    "autumn season trail pass", "trail pass bundle", "trail pass on paper",
    "trail pass scotland", "trail pass news", "tent insurance", "traily trail pass calculator",
    "who pays trail pass", "when is trail pass due", "trail pass deadline", "trail pass on snow",
    "trail pass age limits", "trail pass wales", "trail pass on electric bicycle",
    "trail pass winter extension", "trail pass weekend",
))} | {"trail pass calculator": 5000}


class MatchTests(Rivals):
    def setUp(self):
        super().setUp()
        self.site.brand_keywords = "traily"
        self.site.save()
        day = self.today - 41 * DAY
        GscQueryDay.objects.bulk_create([GscQueryDay(site=self.site, date=day, query=q, clicks=0, impressions=n,
                                                     position=5) for q, n in OURS.items()])

    def found(self, path, title="", h1=""):
        c, _ = self.rival(40, title, h1, path)
        return [r["query"] for r in self.ask(c)[1]["rows"]]

    def test_extra_words_and_a_slogan(self):
        got = self.found("/calculators/tpdt", "TPDT Calculator UK - Work Out Your Trail Pass Day Ticket",
                         "Going out today?")
        self.assertLessEqual({"trail pass calculator", "tpdt calculator", "how to calculate trail pass day ticket"},
                             set(got[:6]))
        got = self.found("/advice", "Trail Pass Advice | Refunds, Discounts, Maps & Weather", "Talk to us today")
        self.assertLessEqual({"trail pass refund", "trail pass discount"}, set(got[:4]))
        got = self.found("/guides/boats/shared-kayak", "Shared Kayak: Rules and How to Save | Smith & Jones",
                         "One boat for two")
        self.assertEqual(set(got), {"trail pass on shared kayak", "shared kayak trail pass"})

    def test_the_topic_decides(self):
        for path, title, want in (
                ("/ltd", "Buying A Limited Edition", {"trail pass limited edition",
                                                              "trail pass for ltd edition"}),
                ("/mtb", "MTB Calculator Scotland", {"mtb calculator", "mtb calculator scotland",
                                                       "trail pass scotland"}),
                ("/borrowed-bicycle", "", {"trail pass on borrowed bicycle",
                                             "do you pay trail pass on borrowed bicycle"}),
                ("/change-of-date", "Change of date Explained", {"change of date trail pass",
                                                                        "change of date calculator"})):
            self.assertEqual(set(self.found(path, title)), want, title)

    def test_nothing_close(self):
        for path, title, h1 in (("/cake", "The Best Chocolate Cake Recipe", "Best chocolate cake"),
                                ("/rechner", "Kuchen Rechner: Zutaten und Backzeit", ""),
                                ("/about", "About Us | Rival", "About us"), ("/", "Home", "Welcome"),
                                ("/p/123", "", "")):
            self.assertEqual(self.found(path, title, h1), [], title)

    def test_years_must_agree(self):
        got = self.found("/trail-pass-rates-2026-27", "Trail Pass Rates 2026/27", "Trail pass rates")
        self.assertLessEqual({"trail pass rates", "trail pass rates 2026", "trail pass rates 2027"}, set(got))
        self.assertFalse({"trail pass rates 2019", "trail pass calculator 2018"} & set(got))
        year = self.today.year
        for y in (year, 2015):
            self.query(f"mtb calculator {y}", self.today - 41 * DAY)
        got = self.found("/mtb-calculator", "MTB Calculator")
        self.assertIn(f"mtb calculator {year}", got)
        self.assertNotIn("mtb calculator 2015", got)

    def test_our_own_name_is_left_out(self):
        self.assertNotIn("traily trail pass calculator", self.found("/calc", "Trail Pass Calculator"))

    def test_their_name_is_not_a_topic(self):
        names = rivals._names("Trail Pass Experts", "www.tpe.example")
        page = rivals.Page("https://www.tpe.example/rentals", "Rentals | Trail Pass Experts", "", names)
        self.assertEqual(set(page.trust), {"rental"})
        page = rivals.Page("https://www.tpe.example/trail-pass-experts", "Trail Pass Experts", "", names)
        self.assertEqual(set(page.trust), {"trail", "pass", "expert"})


class ChangesTests(Rivals):
    def setUp(self):
        super().setUp()
        self.own = Competitor.objects.create(site=self.site, name="Mine", domain="mine.com", is_own_site=True)
        now = timezone.now()
        self.check = CheckRun.objects.create(competitor=self.own, started=now, finished=now)

    def made(self, path, severity=Change.MINOR, broken=0, file=False, **kw):
        c = self.change(path, comp=self.own, run=self.check, **kw)
        Change.objects.filter(pk=c.pk).update(severity=severity, broken_links=broken)
        if file:
            c.page.is_file = True
            c.page.save()
        return c

    def test_severity_filter_and_fields(self):
        a = self.made("/a", Change.CRITICAL, broken=3)
        self.change("/b")
        rows = {x["url"]: x for x in self.api("changes/")[1]["rows"]}
        self.assertEqual([rows[u][k] for u in ("https://mine.com/a", "https://rival.com/b")
                          for k in ("severity", "broken_links", "broken_change")][:4], ["critical", 3, a.pk, "minor"])
        for value, n in (("critical", 1), ("minor", 1), ("important", 0), ("nonsense", 2)):
            self.assertEqual(self.api("changes/", data={"severity": value})[1]["total"], n, value)
        one = self.api(f"changes/{a.pk}/", data={"severity": "critical"})[1]
        self.assertEqual((one["severity"], one["broken_links"], one["file"], one["total"]), ("critical", 3, False, 1))

    def test_a_group_adds_up(self):
        first = self.made("/a", group="same", broken=1)
        most = self.made("/b", Change.IMPORTANT, group="same", broken=4)
        row = self.api("changes/")[1]["rows"][0]
        for r in (row, self.api(f"changes/{first.pk}/")[1]):
            self.assertEqual((r["id"], r["pages"], r["severity"], r["broken_links"], r["broken_change"]),
                             (first.pk, 2, "important", 5, most.pk))

    def test_the_filter_picks_the_severity_shown(self):
        crit = self.made("/a", Change.CRITICAL, group="same", broken=3)
        low = [self.made(p, group="same", broken=1) for p in ("/b", "/c")]
        for value, pk, pages, broken in (("critical", crit.pk, 1, 3), ("minor", low[0].pk, 2, 2)):
            row, = self.api("changes/", data={"severity": value})[1]["rows"]
            one = self.api(f"changes/{pk}/", data={"severity": value})[1]
            for x in (row, one):
                self.assertEqual((x["id"], x["severity"], x["pages"], x["broken_links"]), (pk, value, pages, broken))
        self.assertEqual(self.api("changes/", data={"severity": "important"})[1]["rows"], [])
        self.assertEqual(self.api("changes/")[1]["rows"][0]["severity"], "critical")
        Change.objects.filter(pk=crit.pk).update(reviewed_at=timezone.now())
        self.assertEqual(self.api("changes/")[1]["rows"][0]["severity"], "minor")
        # not in that list, whole edit
        Change.objects.update(reviewed_at=timezone.now())
        one = self.api(f"changes/{low[1].pk}/")[1]
        self.assertEqual((one["id"], one["severity"], one["pages"]), (low[1].pk, "critical", 3))

    def test_robots_txt_is_not_a_page(self):
        self.made("/a")
        self.made("/robots.txt", Change.CRITICAL, file=True)
        row = next(c for c in self.api()[1]["competitors"] if c["own"])
        self.assertEqual((row["pages"], row["month"]["updated"], sum(row["weeks"]), row["to_review"]), (1, 1, 1, 2))
        self.assertEqual(self.api(f"{self.own.pk}/")[1]["competitor"]["pages"], 1)
        files = [r["file"] for r in self.api("changes/")[1]["rows"]]
        self.assertEqual(files, [True, False])

    def test_export(self):
        self.made("/a", Change.CRITICAL, broken=2, summary="=1+1")
        self.made("/b", group="same")
        self.made("/c", group="same")
        self.change("/d")
        self.change("/seen", reviewed=True)
        url = f"/api/s/{self.site.domain}/competitors/changes.csv"
        r = self.client.get(url)
        self.assertEqual(r["Content-Type"], "text/csv; charset=utf-8")
        self.assertTrue(r.content.startswith(b"\xef\xbb\xbfDate"))
        rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
        self.assertEqual(rows[0], ["Date", "Site", "Page", "Change", "Severity", "Summary", "Broken links",
                                   "Same edit"])
        today = timezone.localdate().isoformat()
        self.assertEqual(rows[-1], [today, "mine.com", "https://mine.com/a", "Updated", "Critical", "'=1+1", "2",
                                    ""])
        self.assertEqual(rows[1], [today, "rival.com", "https://rival.com/d", "Updated", "Minor",
                                   "Page title, page content", "", ""])
        edit = Change.objects.filter(sitewide_group="same").earliest("pk")
        self.assertEqual([(x[2][-2:], x[7]) for x in rows[2:4]],
                         [(p, f"Edit {edit.pk}, 2 pages") for p in ("/c", "/b")])
        self.assertEqual(len(rows), 5)
        self.assertEqual(len(self.client.get(url, {"severity": "critical"}).content.splitlines()), 2)
        self.assertEqual(len(self.client.get(url, {"status": "all", "c": self.comp.pk}).content.splitlines()), 3)
        self.mine()
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_no_cell_runs_as_a_formula(self):
        bad = ["=1+1", "\t=1+1", "\r=1+1", "\n=1+1", "  =1+1", " @SUM(A1)", "+1", "-2+3", "\ttext", "\uff1d1+1"]
        good = ["Prices up 3-4%", "a=b", "\u00dcmlaut \u65e5\u672c"]
        for n, text in enumerate(bad + good):
            self.made(f"/p{n}", summary=text)
        r = self.client.get(f"/api/s/{self.site.domain}/competitors/changes.csv")
        rows = csv.reader(io.StringIO(r.content.decode("utf-8-sig"), newline=""))
        self.assertEqual([x[5] for x in rows][:0:-1], ["'" + x for x in bad] + good)

    @override_settings(TIME_ZONE="Asia/Tokyo")
    def test_one_day_everywhere(self):
        # late evening in London, next day here
        at = datetime(2026, 11, 10, 23, 30, tzinfo=ZoneInfo("Europe/London"))
        day = timezone.localdate(at).isoformat()
        self.assertEqual(day, "2026-11-11")
        c = self.made("/a")
        Change.objects.filter(pk=c.pk).update(detected_at=at)
        for r in (self.api("changes/")[1]["rows"][0], self.api(f"changes/{c.pk}/")[1]):
            self.assertEqual(r["at"][:16], "2026-11-11T08:30")
        r = self.client.get(f"/api/s/{self.site.domain}/competitors/changes.csv")
        self.assertEqual(r.content.decode("utf-8-sig").splitlines()[1][:10], day)

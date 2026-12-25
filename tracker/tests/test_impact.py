import collections
import json
import math
import random
import re
import statistics
from datetime import date, datetime, timedelta
from datetime import timezone as dt_timezone
from unittest import mock

from django.contrib.auth.models import User
from django.db import connection
from django.db.models import QuerySet
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.tests.fake import LoginMixin
from competitors.models import Change, CheckRun, Competitor, MonitoredPage
from tracker.analytics import chance
from tracker.analytics import impact as im
from tracker.analytics import tracking as tr
from tracker.analytics.dates import DateRange
from tracker.indexing import rotation
from tracker.models import (
    BingPageWeek, BingSiteDay, ContentGroup, Ga4PageDay, Ga4SiteDay, GoogleUpdate, GscPageDay, GscQueryPageDay,
    GscSiteDay, IndexInspection, IndexPage, IndexSetting, Note, Site,
)
from tracker.share import links

DOMAIN = "mypassdesk.example"
ROOT = f"https://{DOMAIN}"
DAY = timedelta(days=1)
FIRST, LAST = date(2026, 3, 1), date(2026, 11, 30)
EDIT = date(2026, 9, 1)
PAGE = f"{ROOT}/calculators/edited"


def at(day, hour=5):
    return datetime(day.year, day.month, day.day, hour, tzinfo=dt_timezone.utc)


def others(n):
    return f"{ROOT}/guides/{n}"


class Base(LoginMixin, TestCase):
    pages = 40

    def setUp(self):
        super().setUp()
        self.site = Site.objects.create(name="Trail", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}",
                                        bing_site_url=f"{ROOT}/", ga4_property="properties/1")
        self.user = User.objects.create_user("tester", password="pw-test-123", is_staff=True)
        self.client.force_login(self.user)
        self.own = Competitor.objects.create(site=self.site, is_own_site=True, name="Own", domain=DOMAIN)
        self.rnd = random.Random(4)
        GscSiteDay.objects.bulk_create([
            GscSiteDay(site=self.site, date=FIRST + n * DAY, clicks=200 + self.noisy(9), impressions=4000, position=6)
            for n in range((LAST - FIRST).days + 1)])

    def noisy(self, mean):
        # more swing than pure chance
        return max(0, round(self.rnd.gauss(mean, (1.6 * mean) ** .5)))

    def days(self, page, rate, start=FIRST, end=LAST, impressions=100, position=5.0):
        rows, d = [], start
        while d <= end:
            c = rate(d) if callable(rate) else rate
            rows.append(GscPageDay(site=self.site, date=d, page=page, clicks=c, impressions=max(c, impressions),
                                   position=position(d) if callable(position) else position))
            d += DAY
        GscPageDay.objects.bulk_create(rows)

    def crowd(self, tide=lambda d: 1):
        for n in range(self.pages):
            self.days(others(n), lambda d, m=3 + n % 7: self.noisy(m * tide(d)))

    def change(self, page=PAGE, on=EDIT, kind="updated", group=None, run=None, own=True, **kw):
        comp = self.own if own else Competitor.objects.get_or_create(site=self.site, name="Rival",
                                                                     domain="rival.example")[0]
        p, _ = MonitoredPage.objects.get_or_create(competitor=comp, url=page, is_file=kw.pop("is_file", False),
                                                   defaults={"first_seen": at(FIRST)})
        run = run or CheckRun.objects.create(competitor=comp, started=at(on), finished=at(on))
        return Change.objects.create(competitor=comp, page=p, check_run=run, kind=kind, detected_at=at(on),
                                     sitewide_group=group, **{"triage_label": "meaningful", **kw})

    def url(self, name, domain=DOMAIN):
        return reverse(f"rt:api:{name}", args=[domain])

    def impact(self, status=200, **params):
        r = self.client.get(self.url("tracking_impact"), params)
        self.assertEqual(r.status_code, status, r.content)
        return r.json()

    def results(self, status=200, **params):
        r = self.client.get(self.url("tracking_results"), params)
        self.assertEqual(r.status_code, status, r.content)
        return r.json()


class PeriodTests(Base):
    def test_periods_equal_the_database(self):
        self.days(PAGE, lambda d: 5 + d.day % 4, position=lambda d: 3.0 if d.day % 2 else 9.0,
                  impressions=70)
        GscPageDay.objects.filter(page=PAGE, date__day__lt=9).update(impressions=400)
        self.days(PAGE + "?x=1", 50)
        out = self.impact(change=self.change(on=date(2026, 9, 20)).pk)
        self.assertEqual((out["state"], out["detected"], out["start"], out["start_from"], out["recrawl"]),
                         ("ready", "2026-09-20", "2026-09-20", "detected", None))
        self.assertEqual([(p["key"], p["label"], p["start"], p["end"], p["days"], p["complete"])
                          for p in out["periods"]],
                         [("before", "Before", "2026-08-23", "2026-09-19", 28, True),
                          ("m1", "Month 1", "2026-09-20", "2026-10-17", 28, True),
                          ("m2", "Month 2", "2026-10-18", "2026-11-14", 28, True),
                          ("m3", "Month 3", "2026-11-15", "2026-12-12", 16, False)])
        with connection.cursor() as cur:
            for p in out["periods"]:
                cur.execute("select sum(clicks), sum(impressions), sum(position * impressions) from tracker_gscpageday "
                            "where site_id = %s and page = %s and date >= %s and date <= %s and date <= %s",
                            [self.site.pk, PAGE, p["start"], p["end"], tr._bounds(self.site, "google")[1]])
                c, i, pw = cur.fetchone()
                self.assertEqual((p["clicks"], p["impressions"], p["ctr"], p["position"]),
                                 (c, i, round(c / i, 4), round(pw / i, 1)))
        self.assertIsNone(out["last_year"])

    def test_a_month_that_has_not_begun_is_empty(self):
        self.days(PAGE, 5)
        out = self.impact(change=self.change(on=LAST - 9 * DAY).pk)
        self.assertEqual((out["state"], out["verdict"]["label"], out["verdict"]["confidence"]),
                         ("waiting", "too_early", None))
        m1, m2 = out["periods"][1:3]
        self.assertEqual((m1["days"], m1["complete"], m1["clicks"]), (10, False, 50))
        self.assertEqual((m2["days"], m2["complete"], m2["clicks"], m2["position"]), (0, False, None, None))
        self.assertEqual(out["message"], "Month 1 needs 18 more days of data.")

    def test_no_history_before_the_change(self):
        self.days(PAGE, 5)
        out = self.impact(change=self.change(on=FIRST + 10 * DAY).pk)
        self.assertEqual((out["state"], out["verdict"]["label"]), ("no_data", "too_little_data"))
        self.assertEqual(out["message"], "Google data starts on 1 Mar 2026, so 18 of the 28 days before are missing.")
        for on, text in ((FIRST + 27 * DAY, "1 of the 28 days before is missing."),
                         (FIRST - DAY, "the 28 days before are missing.")):
            self.assertEqual(self.impact(change=self.change(on=on).pk)["message"],
                             f"Google data starts on 1 Mar 2026, so {text}")

    def test_site_without_data(self):
        GscSiteDay.objects.all().delete()
        out = self.impact(change=self.change().pk)
        self.assertEqual((out["state"], out["message"], out["periods"]), ("no_data", "No Google data for this site yet.",
                                                                           []))
        Site.objects.filter(pk=self.site.pk).update(gsc_property="")
        self.assertEqual(self.impact(change=Change.objects.get().pk)["message"],
                         "Google is not connected for this site.")

    def test_note_with_an_end_date(self):
        self.days(PAGE, 5)
        note = Note.objects.create(site=self.site, title="Rebuilt", date=EDIT, end_date=EDIT + 6 * DAY, scope="pages",
                                   pages="/calculators/edited")
        out = self.impact(note=note.pk)
        self.assertEqual((out["periods"][0]["end"], out["start"]), ("2026-08-31", "2026-09-07"))
        self.assertEqual(out["periods"][0]["clicks"], 28 * 5)


class VerdictTests(Base):
    def step(self, before, after):
        return lambda d: self.noisy(after if d >= EDIT else before)

    def verdict(self, **kw):
        return self.impact(change=self.change(**kw).pk)["verdict"]

    def test_better_and_worse(self):
        self.crowd()
        self.days(PAGE, self.step(6, 30))
        out = self.impact(change=self.change().pk)
        v = out["verdict"]
        self.assertEqual((v["label"], v["confidence"]), ("better", "high"))
        self.assertGreater(v["change_pct"], 150)
        self.assertLess(abs(v["expected_pct"]), 15)
        self.assertEqual(out["controls"]["pages"], self.pages)
        self.assertIn("a typical unchanged page", v["reasons"][0])
        GscPageDay.objects.filter(page=PAGE).delete()
        self.days(PAGE, self.step(30, 6))
        v = self.impact(change=Change.objects.get().pk)["verdict"]
        self.assertEqual((v["label"], v["confidence"]), ("worse", "medium"))

    def sure_share(self, dates):
        items = [{"id": f"note:{n}{d}", "type": "note", "date": d.isoformat(), "end_date": None, "title": "",
                  "description": "", "kind": None, "change": None, "note_id": None,
                  "_scope": tr.Scope("pages", (others(n),))} for n in range(self.pages) for d in dates]
        study = im.Study(self.site, "google", items)
        out = [study.answer(it)["verdict"] for it in items]
        return out, sum(v["confidence"] in ("high", "medium") for v in out) / len(out)

    def test_a_rise_of_the_whole_site_is_not_credited(self):
        self.crowd(lambda d: 2.5 if d >= EDIT else 1)
        out, sure = self.sure_share([EDIT])
        self.assertGreater(min(v["change_pct"] for v in out), 80)
        self.assertGreater(min(v["expected_pct"] for v in out), 100)
        self.assertLessEqual(sure, 0.07)

    def test_a_page_that_misses_a_site_wide_rise_is_worse(self):
        self.crowd(lambda d: 3 if d >= EDIT else 1)
        self.days(PAGE, self.step(8, 8))
        self.assertEqual(self.verdict()["label"], "worse")

    def test_small_numbers_say_nothing(self):
        self.crowd()
        self.days(PAGE, 0)
        for start, n in ((EDIT - 28 * DAY, 10), (EDIT, 13), (EDIT + 28 * DAY, 13), (EDIT + 56 * DAY, 13)):
            GscPageDay.objects.filter(page=PAGE, date__gte=start, date__lt=start + n * DAY).update(clicks=1)
        v = self.verdict()
        self.assertEqual((v["label"], v["confidence"], v["change_pct"]), ("too_little_data", None, 30.0))
        self.assertEqual(v["reasons"], ["10 clicks in the 28 days before, about 13 in 28 days after. Under 30 together is "
                                        "too few to judge."])

    def test_changed_pages_are_no_comparison(self):
        self.crowd()
        self.days(PAGE, self.step(6, 18))
        for n in range(10):
            self.change(others(n), on=EDIT + 3 * DAY)
        Note.objects.create(site=self.site, title="x", date=EDIT, scope="pages", pages="/guides/20\n/guides/21")
        # automatic edits do not count
        self.change(others(30), on=EDIT, triage_label="automated")
        out = self.impact(change=self.change().pk)
        self.assertEqual(out["controls"]["pages"], self.pages - 12)

    def test_an_edit_of_nearly_all_pages_leaves_the_comparison(self):
        self.crowd()
        self.days(PAGE, self.step(6, 30))
        run = CheckRun.objects.create(competitor=self.own, started=at(EDIT))
        for n in range(self.pages):
            self.change(others(n), on=EDIT + 9 * DAY, group="f" * 64, run=run)
        out = self.impact(change=self.change().pk)
        self.assertEqual((out["controls"]["pages"], out["verdict"]["confidence"]), (self.pages, "high"))
        self.assertEqual([(c["title"], c["site_wide"]) for c in out["overlaps"]["changes"]], [("40 pages", True)])

    def test_without_comparison_confidence_stays_low(self):
        self.days(PAGE, self.step(6, 60))
        out = self.impact(change=self.change().pk)
        self.assertEqual((out["verdict"]["label"], out["verdict"]["confidence"], out["controls"]), ("better", "low",
                                                                                                     None))
        self.assertIn("There are too few unchanged pages with traffic to compare with.", out["verdict"]["reasons"])

    def test_doubts_lower_confidence_and_are_named(self):
        self.crowd()
        self.days(PAGE, self.step(6, 30))
        pk = self.change().pk
        GoogleUpdate.objects.create(external_id="far", name="March 2026 core update", start=date(2026, 3, 1),
                                    end=date(2026, 3, 9))
        self.assertEqual(self.impact(change=pk)["verdict"]["confidence"], "high")
        GoogleUpdate.objects.create(external_id="u", name="September 2026 spam update", start=EDIT + 5 * DAY,
                                    end=EDIT + 9 * DAY)
        out = self.impact(change=pk)
        # the site stood still, so no doubt
        self.assertEqual(out["verdict"]["confidence"], "high")
        self.assertNotIn("Google", " ".join(out["verdict"]["reasons"]))
        self.assertEqual([u["name"] for u in out["overlaps"]["updates"]], ["September 2026 spam update"])
        GscSiteDay.objects.filter(date__gte=EDIT + 5 * DAY).update(clicks=100)
        out = self.impact(change=pk)
        self.assertEqual(out["verdict"]["confidence"], "medium")
        self.assertIn("Google released the September 2026 spam update in these weeks and the whole site went down 52% "
                      "with it.", out["verdict"]["reasons"])
        GoogleUpdate.objects.filter(external_id="u").update(name="September 2026 Discover core update")
        out = self.impact(change=pk)
        self.assertEqual((out["verdict"]["confidence"], out["overlaps"]["updates"]), ("high", []))
        GoogleUpdate.objects.filter(external_id="u").update(name="September 2026 spam update")
        self.change(on=EDIT + 12 * DAY)
        out = self.impact(change=pk)
        self.assertEqual((out["verdict"]["label"], out["verdict"]["confidence"]), ("better", "low"))
        self.assertIn("This page also changed on 13 Sep.", out["verdict"]["reasons"])
        self.assertEqual([c["date"] for c in out["overlaps"]["changes"]], ["2026-09-13"])

    def test_a_note_about_the_same_edit_is_no_doubt(self):
        self.crowd()
        self.days(PAGE, self.step(6, 30))
        Note.objects.create(site=self.site, title="New title", date=EDIT, scope="pages", pages=PAGE)
        out = self.impact(change=self.change().pk)
        self.assertEqual(out["verdict"]["confidence"], "high")
        self.assertEqual([c["type"] for c in out["overlaps"]["changes"]], ["note"])

    def last_year(self, factor):
        # the same page a year before
        old = EDIT - im.YEAR
        for page, n in ((PAGE, 6), (others(1), 1)):
            self.days(page, lambda d, n=n: self.noisy(n * factor) if d >= old and page == PAGE else n,
                      start=date(2025, 7, 1), end=FIRST - DAY)
        start = date(2025, 7, 1)
        GscSiteDay.objects.bulk_create([GscSiteDay(site=self.site, date=start + n * DAY, clicks=1, impressions=99, position=1)
                                        for n in range((FIRST - start).days)])

    def test_a_season_is_not_a_result(self):
        self.crowd()
        self.days(PAGE, self.step(6, 18))
        pk = self.change().pk
        self.assertEqual(self.impact(change=pk)["verdict"]["label"], "better")
        self.last_year(2.9)
        out = self.impact(change=pk)
        self.assertEqual([p["start"] for p in out["last_year"]], ["2025-08-05", "2025-09-02", "2025-09-30", "2025-10-28"])
        # same weekdays
        self.assertEqual(date.fromisoformat(out["last_year"][0]["start"]).weekday(),
                         date.fromisoformat(out["periods"][0]["start"]).weekday())
        was, *then = (p["clicks"] for p in out["last_year"])
        self.assertEqual((out["verdict"]["label"], out["verdict"]["confidence"]), ("not_sure", None))
        self.assertIn(f"Up {(sum(then) / 3 - was) / was * 100:.0f}% in the same weeks last year too.",
                      out["verdict"]["reasons"])

    def test_more_than_the_season_is_a_result(self):
        self.crowd()
        self.days(PAGE, self.step(6, 30))
        self.last_year(1.3)
        v = self.verdict()
        self.assertEqual(v["label"], "better")
        self.assertRegex(" ".join(v["reasons"]), r"Up \d+% in the same weeks last year\.")

    def test_whole_site(self):
        self.crowd()
        robots = self.change(f"{ROOT}/robots.txt", is_file=True, severity="critical")
        out = self.impact(change=robots.pk)
        self.assertEqual((out["item"]["title"], out["item"]["scope"]["kind"], out["controls"]), ("robots.txt", "site",
                                                                                                  None))
        b = out["periods"][0]
        with connection.cursor() as cur:
            cur.execute("select sum(clicks) from tracker_gscsiteday where date between %s and %s", [b["start"], b["end"]])
            self.assertEqual(cur.fetchone()[0], b["clicks"])
        self.assertEqual(out["verdict"]["label"], "no_clear_change")
        GscSiteDay.objects.filter(date__gte=EDIT).update(clicks=80)
        v = self.impact(change=robots.pk)["verdict"]
        # never high without unchanged pages
        self.assertEqual((v["label"], v["confidence"], v["expected_pct"]), ("worse", "medium", None))
        note = Note.objects.create(site=self.site, title="Moved host", date=EDIT)
        self.assertEqual(self.impact(note=note.pk)["verdict"]["label"], "worse")

    def test_one_edit_on_many_pages(self):
        self.crowd()
        run = CheckRun.objects.create(competitor=self.own, started=at(EDIT))
        ids = []
        for n in range(4):
            page = f"{ROOT}/many/{n}"
            self.days(page, self.step(6, 18))
            ids.append(self.change(page, group="g" * 64, run=run, broken_links=n).pk)
        # half of the pages is not most
        for n in range(self.pages):
            MonitoredPage.objects.create(competitor=self.own, url=others(n), first_seen=at(FIRST))
        a, b = self.impact(change=ids[0]), self.impact(change=ids[3])
        self.assertEqual(a["periods"], b["periods"])
        self.assertEqual((a["item"]["title"], a["item"]["change"]["pages"], a["item"]["change"]["broken_links"]),
                         ("4 pages", 4, 6))
        total = sum(GscPageDay.objects.filter(page__contains="/many/", date__gte=EDIT - 28 * DAY, date__lt=EDIT)
                    .values_list("clicks", flat=True))
        self.assertEqual(a["periods"][0]["clicks"], total)
        self.assertEqual((a["verdict"]["label"], a["controls"]["pages"]), ("better", self.pages))
        self.assertEqual(self.results()["total"], 1)

    def test_a_moved_page_is_counted_at_both_addresses(self):
        self.crowd()
        target = f"{ROOT}/news/new-home"
        self.days(PAGE, lambda d: 0 if d >= EDIT else self.noisy(12))
        self.days(target, lambda d: self.noisy(12) if d >= EDIT else 0)
        moved = self.change(kind="status_change", detail={"status": [200, 301], "redirect_to": ["", target]})
        out = self.impact(change=moved.pk)
        self.assertEqual(out["verdict"]["label"], "no_clear_change")
        was, now = out["moved"]["periods"][0]["clicks"], out["moved"]["periods"][1]["clicks"]
        self.assertEqual((out["moved"]["to"], was, now), (["/news/new-home"], out["periods"][0]["clicks"], 0))
        self.assertIn(f"2 pages are counted together, this address and where it leads. This address alone went from {was} "
                      "to 0 clicks in 28 days.", out["verdict"]["reasons"])
        Change.objects.update(detail={"status": [200, 301], "redirect_to": ["", "https://elsewhere.example/"]})
        out = self.impact(change=moved.pk)
        self.assertEqual((out["verdict"]["label"], out["verdict"]["change_pct"]), ("worse", -100.0))

    def test_a_bigger_page_does_not_hide_the_loss(self):
        self.crowd()
        target = f"{ROOT}/news/big"
        self.days(PAGE, lambda d: 0 if d >= EDIT else 10)
        self.days(target, lambda d: self.noisy(300))
        moved = self.change(kind="status_change", detail={"status": [200, 301], "redirect_to": ["", target]})
        out = self.impact(change=moved.pk)
        self.assertEqual([p["clicks"] for p in out["moved"]["periods"]], [280, 0, 0, 0])
        self.assertIn("The other page is the bigger one, so a loss here hardly shows in the total.",
                      out["verdict"]["reasons"])
        self.assertIn("280 to 0 clicks", " ".join(out["verdict"]["reasons"]))

    def test_a_new_page_has_nothing_to_compare(self):
        self.crowd()
        new = "so there is no full month before to compare with."
        self.days(PAGE, lambda d: 9, start=EDIT)
        v = self.verdict(kind="new_page")
        self.assertEqual((v["label"], v["reasons"]), ("too_little_data", [
            f"Google first showed this page on 1 Sep 2026, {new}"]))
        # twelve days old and already growing
        page = f"{ROOT}/news/young"
        self.days(page, lambda d: 2 + (d - EDIT).days // 9, start=EDIT - 12 * DAY)
        v = self.verdict(page=page)
        self.assertEqual((v["label"], v["reasons"]), ("too_little_data", [
            f"Google first showed this page on 20 Aug 2026, {new}"]))

    def test_growth_from_before_is_not_a_result(self):
        self.crowd()
        n = 0
        for rate in (1.5, 1.25):
            page = f"{ROOT}/tools/riser-{rate}"
            self.days(page, lambda d, r=rate: self.noisy(5 * r ** max(0, (d - date(2026, 4, 1)).days / 28)))
            v = self.verdict(page=page)
            n += v["label"] == "better"
            if rate == 1.5:
                self.assertRegex(" ".join(v["reasons"]), r"Clicks already grew about \d+% a month before this and have")
        self.assertEqual(n, 0)

    def test_a_removed_page_is_worse(self):
        self.crowd()
        cases = {"steady": (lambda d: 0 if d >= EDIT else 5, "high"),
                 "rose": (lambda d: 0 if d >= EDIT else 6 if d >= EDIT - 28 * DAY else 1, "low"),
                 "small": (lambda d: int(d < EDIT and d.day % 7 < 4), None),
                 "slow": (lambda d: 0 if d >= EDIT + 10 * DAY else 5, None)}
        for name, (rate, sure) in cases.items():
            page = f"{ROOT}/gone/{name}"
            self.days(page, rate)
            out = self.impact(change=self.change(page, kind="removed").pk)
            v, text = out["verdict"], " ".join(out["verdict"]["reasons"])
            self.assertEqual(v["label"], "worse", name)
            self.assertRegex(text, r"^No clicks since \d+ (Aug|Sep), against \d+ in the 28 days before\.", name)
            self.assertNotIn("can be chance", text)
            if sure:
                self.assertEqual(v["confidence"], sure)

    def test_the_share_is_counted(self):
        self.crowd()
        # one page in eight falls by half
        for n in range(self.pages):
            if n % 8 == 0:
                GscPageDay.objects.filter(page=others(n), date__gte=EDIT).delete()
                self.days(others(n), lambda d: 2, start=EDIT)
        self.days(PAGE, self.step(6, 3))
        pk = self.change().pk
        study = im.Study(self.site, "google", [im.change_item(self.site, pk)])
        got = study._compare(study.items[0], *(study.items[0]["_plan"][k] for k in ("before", "after")))
        text = " ".join(self.impact(change=pk)["verdict"]["reasons"])

        def total(page, lo, days):
            return sum(GscPageDay.objects.filter(page=page, date__gte=lo, date__lt=lo + days * DAY)
                       .values_list("clicks", flat=True))

        def move(page, by):
            b, a = total(page, EDIT - 28 * DAY - by, 28), total(page, EDIT - by, 84) / 3
            return b, math.log((a + .5) / (b + .5))

        mine, rows = move(PAGE, 0 * DAY), []
        for by in range(0, 113, 14):
            if EDIT - 28 * DAY - by * DAY < FIRST:
                continue
            moves = [move(others(n), by * DAY) for n in range(self.pages)]
            mid = statistics.median(m for _, m in moves)
            usual = mid if not by else usual
            rows += [(b, m - mid) for b, m in moves]
        apart = lambda size: abs(math.log((size + 1) / (mine[0] + 1)))
        rows.sort(key=lambda r: apart(r[0]))
        # whole sizes count
        sizes = {b for b, _ in rows[:chance.LIKE]}
        near = [m for b, m in rows if b in sizes]
        far = sum(m <= mine[1] - usual for m in near)
        self.assertEqual((got["far"], got["of"]), (far, len(near)))
        self.assertGreater(far, 0)
        self.assertGreater(got["s"], far / (len(near) + chance.TRUST))
        self.assertIn(f"An estimated {100 * got['s']:.0f} in 100 pages like this one do this much worse by themselves", text)

    def test_a_late_loss_is_not_hidden_by_good_months(self):
        self.crowd()
        self.days(PAGE, lambda d: 10 if d < EDIT + 56 * DAY else 1)
        v = self.verdict()
        self.assertEqual((v["label"], v["confidence"]), ("worse", "low"))
        for text in ("Month 3 alone went down 90%.", "A fall this late often has another cause."):
            self.assertIn(text, v["reasons"])

    def test_a_rise_from_almost_nothing(self):
        self.crowd()
        per = {0: 55, 1: 127, 2: 200}
        self.days(PAGE, lambda d: round(per[min(2, (d - EDIT).days // 28)] / 28) if d >= EDIT else int(d.day % 4 == 0))
        v = self.verdict()
        self.assertEqual(v["label"], "better")

    def test_too_small_to_tell_is_said_from_the_start(self):
        self.days(PAGE, lambda d: int(d.day == 9))
        out = self.impact(change=self.change(on=LAST - 9 * DAY).pk)
        self.assertEqual((out["state"], out["verdict"]["label"]), ("waiting", "too_little_data"))
        self.assertEqual(out["verdict"]["reasons"], [
            "Only 1 click in the 28 days before, too few to see a fall. It is judged once there are 30 clicks before and after "
            "together.",
            "Month 1 needs 18 more days of data."])

    def test_section_note(self):
        self.crowd()
        group = ContentGroup.objects.create(site=self.site, name="Guides", rules=[
            {"field": "page", "op": "contains", "value": "/guides/1"}])
        note = Note.objects.create(site=self.site, title="Rewrote", date=EDIT, scope="group", content_group=group)
        out = self.impact(note=note.pk)
        self.assertEqual(out["state"], "ready")
        want = sum(GscPageDay.objects.filter(page__contains="/guides/1", date__gte=EDIT - 28 * DAY, date__lt=EDIT)
                   .values_list("clicks", flat=True))
        self.assertEqual(out["periods"][0]["clicks"], want)
        empty = ContentGroup.objects.create(site=self.site, name="None", rules=[
            {"field": "page", "op": "contains", "value": "/zzz"}])
        note = Note.objects.create(site=self.site, title="Rewrote", date=EDIT, scope="group", content_group=empty)
        self.assertEqual(self.impact(note=note.pk)["message"], "No page is in this section.")

    def test_unchanged_pages_rarely_get_a_result(self):
        self.crowd()
        _, sure = self.sure_share([EDIT - k * 21 * DAY for k in range(4)])
        self.assertLessEqual(sure, 0.07)


class CrawlTests(Base):
    def setUp(self):
        super().setUp()
        self.days(PAGE, 5)
        self.ip = IndexPage.objects.create(site=self.site, url=PAGE, first_seen=at(FIRST))

    def look(self, checked, crawl, **kw):
        self.ip.refresh_from_db()
        return rotation.record(self.ip, {"coverage_state": "Submitted and indexed", "verdict": "PASS",
                                         "last_crawl": crawl, **kw}, now=checked)

    def test_first_crawl_after_the_change(self):
        self.look(at(EDIT - DAY), at(EDIT - 5 * DAY))
        pk = self.change().pk
        self.look(at(EDIT + 2 * DAY, 9), at(EDIT - 5 * DAY))
        self.assertEqual(self.impact(change=pk)["start_from"], "detected")
        self.look(at(EDIT + 4 * DAY), at(EDIT + 3 * DAY, 2))
        out = self.impact(change=pk)
        self.assertEqual((out["recrawl"], out["start"], out["start_from"]), ("2026-09-04", "2026-09-04", "recrawl"))
        self.assertEqual([p["start"] for p in out["periods"][:2]], ["2026-08-04", "2026-09-04"])
        # later crawls overwrite the row
        for n in range(6, 60, 6):
            self.look(at(EDIT + n * DAY, 9), at(EDIT + n * DAY, 2))
        self.assertEqual(IndexInspection.objects.count(), 1)
        self.assertEqual(self.impact(change=pk)["recrawl"], "2026-09-04")
        self.assertEqual(Change.objects.get().detail["read"]["at"], at(EDIT + 3 * DAY, 2).isoformat())

    def test_a_late_look_proves_nothing(self):
        self.look(at(EDIT - 20 * DAY), at(EDIT - 25 * DAY))
        pk = self.change().pk
        self.look(at(EDIT + 40 * DAY), at(EDIT + 39 * DAY))
        out = self.impact(change=pk)
        self.assertEqual((out["recrawl"], out["start"], out["start_from"], out["read_from"], out["read_by"]),
                         (None, "2026-09-01", "detected", "2026-09-01", "2026-10-10"))

    def test_one_look_a_week_later_proves_no_day(self):
        self.look(at(EDIT - 2 * DAY), at(EDIT - 3 * DAY))
        pk = self.change().pk
        self.look(at(EDIT + 7 * DAY, 9), at(EDIT + 7 * DAY, 2))
        out = self.impact(change=pk)
        self.assertEqual((out["recrawl"], out["start"], out["read_from"], out["read_by"]),
                         (None, "2026-09-01", "2026-09-01", "2026-09-08"))

    def test_half_of_the_pages_must_be_read(self):
        self.look(at(EDIT + DAY, 9), at(EDIT + DAY, 2))
        self.days(others(1), 5)
        note = Note.objects.create(site=self.site, title="x", date=EDIT - DAY, scope="pages",
                                   pages=f"{PAGE}\n{others(1)}\n{others(2)}")
        out = self.impact(note=note.pk)
        self.assertEqual((out["recrawl"], out["read_by"], out["start"]), (None, None, "2026-08-31"))
        self.ip = IndexPage.objects.create(site=self.site, url=others(1), first_seen=at(FIRST))
        self.look(at(EDIT + DAY, 9), at(EDIT + DAY, 2))
        self.assertEqual(self.impact(note=note.pk)["recrawl"], "2026-09-02")

    def test_a_read_counts_under_any_form_of_the_address(self):
        pk = self.change().pk
        IndexPage.objects.filter(pk=self.ip.pk).update(url=PAGE + "/")
        self.look(at(EDIT + DAY, 9), at(EDIT + DAY, 2))
        self.assertEqual(self.impact(change=pk)["recrawl"], "2026-09-02")
        self.assertIn("read", Change.objects.get(pk=pk).detail)

    def test_another_write_is_not_undone(self):
        pk, update, met = self.change().pk, QuerySet.update, []

        def slow(qs, **kw):
            if qs.model is Change and "detail" in kw and not met:
                met.append(1)
                update(Change.objects.filter(pk=pk), detail={"robots": {"blocked": 3}})
            return update(qs, **kw)

        with mock.patch.object(QuerySet, "update", slow):
            self.look(at(EDIT + 2 * DAY), at(EDIT + DAY))
        detail = Change.objects.get(pk=pk).detail
        self.assertEqual((len(met), detail["robots"], detail["read"]["at"]),
                         (1, {"blocked": 3}, at(EDIT + DAY).isoformat()))

    def test_a_long_wait_that_is_proven(self):
        pk = self.change().pk
        self.look(at(EDIT + 38 * DAY), at(EDIT - 5 * DAY))
        self.look(at(EDIT + 40 * DAY), at(EDIT + 39 * DAY))
        self.assertEqual(self.impact(change=pk)["recrawl"], "2026-10-10")

    def test_rows_from_before_this_existed(self):
        pk = self.change().pk
        common = {"page": self.ip, "status": "indexed"}
        IndexInspection.objects.create(inspected_at=at(EDIT - 9 * DAY), checked_at=at(EDIT + 2 * DAY),
                                       last_crawl=at(EDIT - 9 * DAY), **common)
        IndexInspection.objects.create(inspected_at=at(EDIT + 5 * DAY), checked_at=at(EDIT + 6 * DAY),
                                       last_crawl=at(EDIT + 5 * DAY), **common)
        IndexInspection.objects.create(inspected_at=at(EDIT + 30 * DAY), checked_at=at(EDIT + 60 * DAY),
                                       last_crawl=at(EDIT + 59 * DAY), **common)
        out = self.impact(change=pk)
        self.assertEqual((out["recrawl"], out["read_from"], out["read_by"]), (None, "2026-09-03", "2026-09-06"))
        IndexInspection.objects.filter(last_crawl=at(EDIT - 9 * DAY)).update(checked_at=at(EDIT + 4 * DAY))
        self.assertEqual(self.impact(change=pk)["recrawl"], "2026-09-06")

    def test_a_crawl_earlier_the_same_day_does_not_count(self):
        pk = self.change().pk
        self.look(at(EDIT, 9), at(EDIT, 2))
        out = self.impact(change=pk)
        self.assertEqual((out["recrawl"], out["read_by"]), (None, None))

    def test_a_note_has_no_hour_so_its_own_day_does_not_count(self):
        note = Note.objects.create(site=self.site, title="x", date=EDIT, scope="pages", pages=PAGE)
        self.look(at(EDIT + DAY, 9), at(EDIT, 9))
        self.assertIsNone(self.impact(note=note.pk)["recrawl"])
        self.look(at(EDIT + 2 * DAY, 9), at(EDIT + DAY, 9))
        self.assertEqual(self.impact(note=note.pk)["recrawl"], "2026-09-02")

    def test_only_our_own_changes_are_marked(self):
        rival = self.change(own=False)
        other = Site.objects.create(name="Other", domain="other.example")
        theirs = Competitor.objects.create(site=other, is_own_site=True, name="Own", domain="other.example")
        page = MonitoredPage.objects.create(competitor=theirs, url=PAGE, first_seen=at(FIRST))
        run = CheckRun.objects.create(competitor=theirs, started=at(EDIT))
        away = Change.objects.create(competitor=theirs, page=page, check_run=run, kind="updated", detected_at=at(EDIT))
        moved = self.change(kind="status_change", detail={"status": [200, 301], "redirect_to": ["", "/b"]})
        self.look(at(EDIT + 4 * DAY), at(EDIT + 3 * DAY))
        for c in (rival, away):
            c.refresh_from_db()
            self.assertEqual(c.detail, {})
        moved.refresh_from_db()
        self.assertEqual(moved.detail["status"], [200, 301])
        self.assertIn("read", moved.detail)


class QueryTests(Base):
    def test_gained_and_lost(self):
        self.days(PAGE, 5)
        rows = []
        for q, old, new in (("new one", 0, 4), ("grew", 1, 3), ("same", 2, 2), ("fell", 5, 1), ("gone", 3, 0),
                            ("shown more", 0, 0)):
            for start, n in ((EDIT - 28 * DAY, old), (EDIT + 56 * DAY, new)):
                if n or q == "shown more":
                    rows.append(GscQueryPageDay(site=self.site, date=start, query=q, page=PAGE, clicks=n,
                                                impressions=90 if start > EDIT else 30, position=4))
        rows.append(GscQueryPageDay(site=self.site, date=EDIT + 56 * DAY, query="elsewhere", page=others(1), clicks=99,
                                    impressions=99, position=1))
        GscQueryPageDay.objects.bulk_create(rows)
        out = self.impact(change=self.change().pk)
        self.assertEqual(out["queries_period"], "m3")
        self.assertEqual([q["query"] for q in out["queries"]["gained"]], ["new one", "grew"])
        self.assertEqual([q["query"] for q in out["queries"]["lost"]], ["fell", "gone"])
        self.assertEqual(out["queries"]["gained"][0], {"query": "new one", "before": None,
                                                       "after": {"clicks": 4, "impressions": 90, "position": 4.0}})
        self.assertIsNone(out["queries"]["lost"][1]["after"])


class OtherSourceTests(Base):
    def test_analytics(self):
        rows = []
        for n in range((LAST - FIRST).days + 1):
            d = FIRST + n * DAY
            Ga4SiteDay.objects.create(site=self.site, date=d, sessions=9, engaged=4, key_events=1, users=8, views=12,
                                      revenue=0)
            rows.append(Ga4PageDay(site=self.site, date=d, page="/calculators/edited", channel="Direct", sessions=3,
                                   engaged=2, key_events=0, views=4))
        Ga4PageDay.objects.bulk_create(rows)
        out = self.impact(change=self.change().pk, src="ga4")
        self.assertEqual((out["metric"], out["state"]), ("sessions", "ready"))
        self.assertEqual((out["periods"][0]["sessions"], out["periods"][0]["eng_rate"]), (84, 0.6667))
        self.assertIn("sessions stayed the same", out["verdict"]["reasons"][0])

    def test_channels_of_unchanged_pages_add_up(self):
        rows, d = [], FIRST
        while d <= LAST:
            Ga4SiteDay.objects.create(site=self.site, date=d, sessions=90, engaged=4, key_events=1, users=8, views=12,
                                      revenue=0)
            for n in range(8):
                for channel, k in (("Organic Search", 2 if d < EDIT else 6), ("Direct", 2), ("Email", 1)):
                    rows.append(Ga4PageDay(site=self.site, date=d, page=f"/guides/{n}", channel=channel, sessions=k,
                                           engaged=1, key_events=0, views=4))
            d += DAY
        Ga4PageDay.objects.bulk_create(rows)
        self.assertEqual(self.impact(change=self.change(others(0)).pk, src="ga4")["controls"],
                         {"pages": 7, "change_pct": 79.72, "groups": False})

    def test_bing_counts_whole_weeks(self):
        for n in range((LAST - FIRST).days + 1):
            BingSiteDay.objects.create(site=self.site, date=FIRST + n * DAY, clicks=1, impressions=9)
        week = date(2026, 3, 6)
        while week <= LAST:
            BingPageWeek.objects.create(site=self.site, week=week, page=PAGE, clicks=10, impressions=100, position=4)
            week += 7 * DAY
        out = self.impact(change=self.change().pk, src="bing")
        self.assertEqual([p["clicks"] for p in out["periods"][:3]], [40, 40, 40])

    def test_not_connected(self):
        Site.objects.filter(pk=self.site.pk).update(ga4_property="")
        out = self.impact(change=self.change().pk, src="ga4")
        self.assertEqual((out["state"], out["message"]), ("no_data", "Analytics is not connected for this site."))
        self.assertEqual(self.results(src="ga4")["rows"][0]["state"], "no_data")


class ResultsTests(Base):
    def setUp(self):
        super().setUp()
        self.days(PAGE, lambda d: 9 if d >= EDIT else 3)
        self.days(others(1), 4)
        self.a = self.change(broken_links=3, triage_summary="New title")
        self.b = self.change(others(1), on=EDIT + 20 * DAY)
        self.change(others(2), on=EDIT, triage_label="automated")
        self.change(own=False)
        self.note = Note.objects.create(site=self.site, title="Wrote guides", date=EDIT + DAY, scope="pages",
                                        pages=others(1), author=self.user)

    def ids(self, **params):
        return [r["item"]["id"] for r in self.results(**params)["rows"]]

    def test_rows(self):
        out = self.results()
        self.assertEqual([r["item"]["id"] for r in out["rows"]],
                         [f"change:{self.b.pk}", f"note:{self.note.pk}", f"change:{self.a.pk}"])
        self.assertEqual((out["total"], out["pages"], out["metric"]), (3, 1, "clicks"))
        row, one = out["rows"][2], self.impact(change=self.a.pk)
        for k in ("item", "periods", "verdict", "start", "controls", "overlaps", "state", "last_year"):
            if k == "item":
                one[k]["change"]["words"] = None
            self.assertEqual(row[k], one[k], k)
        self.assertEqual(row["item"]["change"]["broken_links"], 3)

    def test_list_and_panel_agree(self):
        GscPageDay.objects.all().delete()
        self.crowd()
        for n in range(30):
            self.change(others(n), on=FIRST + (30 + n * 7) * DAY)
        rows = {r["item"]["id"]: r for r in self.results(per=200)["rows"]}
        self.assertEqual(len(rows), 33)
        for key, row in rows.items():
            kind, pk = key.split(":")
            one = self.impact(**{kind: pk})
            for k in ("verdict", "controls", "periods", "start"):
                self.assertEqual(row[k], one[k], (key, k))

    def test_many_pages_give_the_same_numbers(self):
        GscPageDay.objects.all().delete()
        self.crowd()
        group = ContentGroup.objects.create(site=self.site, name="Guides", rules=[
            {"field": "page", "op": "contains", "value": "/guides/"}])
        note = Note.objects.create(site=self.site, title="x", date=EDIT, scope="group", content_group=group)
        few = self.impact(note=note.pk)
        with mock.patch.object(tr, "FEW_PAGES", 5):
            many = self.impact(note=note.pk)
        self.assertGreater(few["periods"][0]["clicks"], 1000)
        self.assertEqual(few, many)
        with mock.patch.object(tr, "FEW_PAGES", 5):
            self.assertEqual(self.impact(note=note.pk, src="bing")["state"], "no_data")

    def test_many_pages_add_up_for_bing_and_analytics(self):
        pages = [others(n) for n in range(8)]
        for n, page in enumerate(pages):
            for w in range(4):
                BingPageWeek.objects.create(site=self.site, week=EDIT + 7 * w * DAY, page=page, clicks=n + w,
                                            impressions=10 * n + 1, position=n if n % 3 else -1)
                for channel in ("Direct", "Email"):
                    Ga4PageDay.objects.create(site=self.site, date=EDIT + w * DAY, page=f"/p{n}", channel=channel,
                                              sessions=n, engaged=w, key_events=1, revenue=.5, views=1)
        for source, names in (("bing", pages), ("ga4", [f"/p{n}" for n in range(8)])):
            scope, got = tr.Scope("pages", tuple(names)), []
            for few in (500, 5):
                with mock.patch.object(tr, "FEW_PAGES", few):
                    data = tr.WindowData(self.site, source, only=set(names))
                    data.lo, data.hi = EDIT, EDIT + 27 * DAY
                    got.append(data.scope_days(scope))
            self.assertEqual(len(got[0]), 4)
            self.assertEqual(*got)

    def test_months_sort_by_the_numbers_shown(self):
        late = self.change(others(1), on=LAST - 10 * DAY)
        out = self.results(sort="m1")
        shown = [r["periods"][1]["clicks"] for r in out["rows"]]
        self.assertEqual(out["rows"][-1]["item"]["id"], f"change:{late.pk}")
        self.assertEqual(shown, sorted(shown, reverse=True))

    def test_any_form_of_an_address(self):
        want = self.impact(change=self.a.pk)["periods"][0]["clicks"]
        self.assertEqual(want, 84)
        host = f"www.{DOMAIN}"
        for url in (PAGE + "/", PAGE.replace("https", "http"), PAGE.replace(DOMAIN, host), PAGE + "#faq",
                    PAGE.replace(DOMAIN, DOMAIN.upper()), "/calculators/edited/", "/calculators/edited"):
            note = Note.objects.create(site=self.site, title="x", date=EDIT, scope="pages", pages=url)
            self.assertEqual(self.impact(note=note.pk)["periods"][0]["clicks"], want, url)
            if "://" in url:
                self.assertEqual(self.impact(change=self.change(url).pk)["periods"][0]["clicks"], want, url)
        # Google may list one page under two addresses
        self.days(PAGE + "/", 2)
        self.days(PAGE + "#fees", 1)
        self.days(PAGE + "?x=1", 50)
        self.assertEqual(self.impact(change=self.a.pk)["periods"][0]["clicks"], want + 28 * 3)
        test = tr.seo_test(self.site, tr.Scope("pages", (PAGE + "/",)), EDIT, None, 28)
        self.assertEqual(test["after_totals"]["clicks"], 28 * (9 + 3))

    def test_order_search_and_pages(self):
        a, b, n = f"change:{self.a.pk}", f"change:{self.b.pk}", f"note:{self.note.pk}"
        self.assertEqual(self.ids(dir="asc"), [a, n, b])
        self.assertEqual(self.ids(sort="change")[0], a)
        self.assertEqual(self.ids(sort="before", dir="desc")[-1], a)
        self.assertEqual(self.ids(sort="links"), [a, b, n])
        self.assertEqual(self.ids(q="calculators/"), [a])
        self.assertEqual(self.ids(q="new TITLE"), [a])
        self.assertEqual(self.ids(kind="notes"), [n])
        self.assertEqual(self.ids(per=1, page=2), [n])
        self.assertEqual(self.ids(per=1, page=2, sort="before", m="impressions"), self.ids(sort="before", m="impressions")[1:2])
        for bad in ({"sort": "x"}, {"kind": "x"}, {"src": "x"}, {"page": "x"}):
            self.results(status=400, **bad)

    def test_the_number_of_queries_does_not_grow(self):
        def count():
            with CaptureQueriesContext(connection) as seen:
                self.results()
            return len(seen)

        few = count()
        for n in range(30):
            self.change(others(1), on=EDIT + n * DAY)
        self.assertEqual(count(), few)

    def test_bad_ids(self):
        rival = Change.objects.get(competitor__is_own_site=False)
        self.impact(status=404, change=rival.pk)
        self.impact(status=404, change=999999)
        self.impact(status=404, note=999999)
        for bad in ({}, {"change": "x"}, {"change": "1", "note": "1"}, {"change": "9" * 30}, {"change": "\u00b2"}):
            self.impact(status=400, **bad)

    def test_another_person_gets_404(self):
        other = Site.objects.create(name="Other", domain="other.example", gsc_property="sc-domain:other.example")
        # their own page, our number
        r = self.client.get(self.url("tracking_impact", "other.example"), {"change": self.a.pk})
        self.assertEqual(r.status_code, 404)
        self.client.logout()
        self.log_in_as("other@example.com")
        for name, params in (("tracking_impact", {"change": self.a.pk}), ("tracking_impact", {"note": self.note.pk}),
                             ("tracking_results", {})):
            r = self.client.get(self.url(name), params)
            self.assertEqual(r.status_code, 404, name)
            self.assertNotIn("calculators", r.content.decode())
        self.assertTrue(other.pk)

    def test_guests_with_a_shared_report_cannot_reach_it(self):
        token = links.create(self.site, self.user, "range=3m")
        token = token[1] if isinstance(token, tuple) else token
        guest = Client()
        base = reverse("rt:share", args=[token]) + "api/"
        self.assertEqual(guest.get(f"{base}s/{DOMAIN}/chart/").status_code, 200)
        for path in (f"tracking/impact/?change={self.a.pk}", "tracking/results/"):
            self.assertEqual(guest.get(f"{base}s/{DOMAIN}/{path}").status_code, 404, path)
        self.assertEqual(guest.get(self.url("tracking_impact"), {"change": self.a.pk}).status_code, 401)
        self.assertEqual(guest.get(self.url("tracking_results")).status_code, 401)


class TruthTests(Base):
    # verdicts must be true
    def of(self, src="google", **kw):
        return self.impact(change=self.change(**kw).pk, src=src)

    def said(self, out):
        return " ".join(out["verdict"]["reasons"])

    def analytics(self, rate, pages=30, start=FIRST, end=LAST, lost=None, skip=()):
        # lost: pages unnamed from then
        days, rows, d = [], [], start
        while d <= end:
            if d not in skip:
                names = [f"/guides/{n}" for n in range(pages)] + ["/calculators/edited"]
                counts = [self.noisy(3 + n % 5) for n in range(pages)] + [rate(d) if callable(rate) else rate]
                if lost and d >= lost:
                    names, counts = ["(not set)", "/guides/0"], [sum(counts), 1]
                for name, n in zip(names, counts):
                    rows.append(Ga4PageDay(site=self.site, date=d, page=name, channel="Direct", sessions=n, engaged=n,
                                           key_events=0, views=n))
                days.append(Ga4SiteDay(site=self.site, date=d, sessions=sum(counts), engaged=1, key_events=0, users=1,
                                       views=1, revenue=0))
            d += DAY
        Ga4PageDay.objects.bulk_create(rows)
        Ga4SiteDay.objects.bulk_create(days)

    def test_a_page_that_beat_the_others_is_not_worse_when_it_stops(self):
        self.crowd()
        stop = date(2026, 11, 6)
        self.days(PAGE, lambda d: 0 if d >= stop else self.noisy(20 if d >= EDIT else 6))
        out = self.of()
        self.assertGreater(out["verdict"]["change_pct"], 100)
        self.assertEqual((out["verdict"]["label"], out["verdict"]["confidence"]), ("not_sure", None))
        self.assertIn("No clicks since 6 Nov", self.said(out))
        self.assertIn("Until then it did better than similar pages.", self.said(out))

    def test_broken_counting_is_no_loss(self):
        self.analytics(6, lost=date(2026, 9, 10))
        out = self.of("ga4")
        self.assertEqual((out["verdict"]["label"], out["verdict"]["confidence"], out["uncounted_from"]),
                         ("too_little_data", None, "2026-09-10"))
        self.assertEqual(out["verdict"]["reasons"], [
            "Analytics has counted most sessions without a page since 10 Sep 2026, so this page cannot be judged."])
        robots = self.of("ga4", page=f"{ROOT}/robots.txt", is_file=True)
        self.assertIsNone(robots["uncounted_from"])

    def test_two_quiet_days_are_no_early_stop(self):
        self.crowd()
        for early, want in ((2, False), (14, True)):
            page = f"{ROOT}/stopped/{early}"
            self.days(page, lambda d, n=early: 0 if d >= EDIT - n * DAY else 3 * (d.day % 2))
            out = self.of(page=page)
            self.assertEqual(out["verdict"]["label"], "worse")
            self.assertEqual("Clicks stopped before this." in self.said(out), want, early)
            self.assertEqual(out["verdict"]["confidence"], "low" if want else "high")

    def site_days(self, rate):
        GscSiteDay.objects.all().delete()
        GscSiteDay.objects.bulk_create([
            GscSiteDay(site=self.site, date=FIRST + n * DAY, clicks=round(rate(FIRST + n * DAY)), impressions=9000,
                       position=6) for n in range((LAST - FIRST).days + 1)])

    def test_a_site_that_falls_after_it_only_ever_grew(self):
        self.site_days(lambda d: 100 * 1.3 ** ((d - FIRST).days / 28) * (.3 if d >= EDIT else 1))
        out = self.of(page=f"{ROOT}/robots.txt", is_file=True)
        self.assertIn("In none of 11 earlier spans of 84 days did the site go down this much.", self.said(out))
        self.assertEqual(out["verdict"]["label"], "worse")

    def test_earlier_moves_of_the_site_are_counted(self):
        # six weeks up, six down
        self.site_days(lambda d: 100 if (d - FIRST).days // 42 % 2 else 190)
        out = self.of(page=f"{ROOT}/robots.txt", is_file=True, on=date(2026, 10, 28))
        full, (was, now) = 1, (p["clicks"] for p in out["periods"][:2])
        self.assertEqual([p["complete"] for p in out["periods"][1:3]], [True, False])
        rows, end, same, n = dict(GscSiteDay.objects.values_list("date", "clicks")), date(2026, 10, 27), 0, 0
        total = lambda lo: sum(rows[lo + k * DAY] for k in range(28))
        while end - 55 * DAY >= FIRST and n < 26:
            b, a = total(end - 55 * DAY), total(end - 27 * DAY)
            same += (a - b) * (now - was) > 0 and abs(math.log(a / b)) >= abs(math.log(now / was)) - 1e-3
            n, end = n + 1, end - 7 * DAY
        self.assertGreater(same, 0)
        way = "up" if now > was else "down"
        self.assertIn(f"In {same} of {n} earlier spans of 28 days the site went {way} this much by itself.", self.said(out))

    def test_no_promise_of_a_rise(self):
        self.days(PAGE, lambda d: int(d.day == 9))
        out = self.of(on=LAST - 9 * DAY)
        self.assertEqual(out["verdict"]["reasons"], [
            "Only 1 click in the 28 days before, too few to see a fall. It is judged once there are 30 clicks before "
            "and after together.", "Month 1 needs 18 more days of data."])

    def test_days_before_that_have_no_data_yet(self):
        self.days(PAGE, 1)
        out = self.of(on=LAST + 22 * DAY)
        self.assertEqual((out["state"], out["verdict"]["label"], out["periods"][0]["days"]), ("waiting", "too_early", 7))
        self.assertEqual(out["verdict"]["reasons"], [
            "Google data ends on 30 Nov 2026, so only 7 of the 28 days before are known.",
            "Month 1 needs 49 more days of data."])
        out = self.of(on=LAST + 40 * DAY, page=others(1))
        self.assertEqual((out["state"], out["verdict"]["label"]), ("waiting", "too_early"))
        self.assertEqual(out["verdict"]["reasons"][0],
                         "Google data ends on 30 Nov 2026, so none of the 28 days before are known.")

    def test_bing_pages_end_before_the_site_does(self):
        BingSiteDay.objects.bulk_create([BingSiteDay(site=self.site, date=FIRST + n * DAY, clicks=9, impressions=99)
                                         for n in range((LAST - FIRST).days + 1)])
        BingPageWeek.objects.bulk_create([BingPageWeek(site=self.site, week=date(2026, 3, 6) + 7 * n * DAY, page=PAGE,
                                                       clicks=2, impressions=99, position=4) for n in range(38)])
        self.assertEqual(tr._bounds(self.site, "bing")[1], date(2026, 11, 20))
        # four weeks known, three, none
        for on, days, first in (
                (date(2026, 11, 26), 28, "Only 8 clicks in the 28 days before"),
                (date(2026, 11, 30), 25, "Bing data ends on 20 Nov 2026, so only 25 of the 28 days before are known."),
                (date(2026, 12, 25), 0, "Bing data ends on 20 Nov 2026, so none of the 28 days before are known.")):
            out = self.of("bing", on=on)
            self.assertEqual((out["state"], out["periods"][0]["days"]), ("waiting", days), on)
            self.assertTrue(out["verdict"]["reasons"][0].startswith(first), out["verdict"]["reasons"])

    def test_one_number_of_days_to_wait(self):
        self.days(PAGE, 1)
        pk = self.change(on=LAST + 22 * DAY).pk
        self.assertEqual((self.impact(change=pk)["wait_days"], self.results()["rows"][0]["wait_days"]), (49, 49))
        self.assertIsNone(self.of(on=EDIT)["wait_days"])

    def test_list_and_panel_count_the_same_pages(self):
        self.crowd()
        self.days(PAGE, lambda d: self.noisy(18 if d >= EDIT else 6))
        self.days(f"{ROOT}/old/home", lambda d: 5 if d < EDIT + 12 * DAY else 0)
        pk = self.change().pk
        self.change(f"{ROOT}/old/home", on=EDIT + 12 * DAY, kind="status_change",
                    detail={"status": [200, 301], "redirect_to": ["", PAGE]})
        one, row = self.impact(change=pk), self.results()["rows"][1]
        self.assertEqual(row["item"]["id"], f"change:{pk}")
        self.assertEqual([c["title"] for c in one["overlaps"]["changes"]], ["/old/home"])
        for k in ("verdict", "overlaps", "controls"):
            self.assertEqual(one[k], row[k], k)

    def test_a_fall_that_goes_on_is_no_result(self):
        self.crowd()
        for n in range(6):
            page = f"{ROOT}/fading/{n}"
            self.days(page, lambda d: self.noisy(60 * .7 ** ((d - FIRST).days / 28)))
            out = self.of(page=page)
            self.assertEqual(out["verdict"]["label"], "not_sure", out["verdict"])
            self.assertRegex(self.said(out), "have not clearly fallen faster since|fell like this before too|can be chance|does not prove it")

    def test_sentences_fit_what_was_compared(self):
        GscSiteDay.objects.filter(date__lt=EDIT - 40 * DAY).delete()
        text = self.said(self.of(page=f"{ROOT}/robots.txt", is_file=True))
        self.assertNotIn("unchanged pages", text)
        self.assertIn("too few earlier weeks", text)
        got = {"move": .5, "usual": 0, "peers": 0, "far": 0, "of": 200, "kind": chance.STEADY, "how": "pages", "s": .005}
        study = im.Study(self.site, "google", [])
        self.assertEqual(study._share(got), "None of the groups of similar unchanged pages did this much better by itself.")
        self.assertEqual(study._share({**got, "far": 9, "s": .05}),
                         "An estimated 5 in 100 groups of pages like these do this much better by themselves, so it can be "
                         "chance.")
        small = study._share({**got, "far": 6, "of": 160, "peers": 30, "kind": chance.SMALL, "s": .03}, 7)
        self.assertEqual(small, "An estimated 3 in 100 pages that started near 7 clicks grow this much by themselves.")

    def labels(self, out):
        return out["verdict"]["label"], out["verdict"]["confidence"]

    def test_a_big_loss_without_similar_pages(self):
        for n, (rate, want) in enumerate(((1, "worse"), (2, "not_sure"), (4, "no_clear_change"))):
            page = f"{ROOT}/alone/{n}"
            self.days(page, lambda d, r=rate: r if d >= EDIT else 5)
            out = self.of(page=page)
            self.assertEqual(self.labels(out), (want, "low" if want == "worse" else None), out["verdict"])
            self.assertIn("There are too few unchanged pages with traffic to compare with.", self.said(out))
            self.assertRegex(self.said(out), r"An estimated \d+ in 100 pages lose this much by themselves" + (
                r"\." if want == "worse" else ", so it can be chance"))

    def test_a_loss_the_whole_site_had_too(self):
        GscSiteDay.objects.filter(date__gte=EDIT).update(clicks=45)
        self.days(PAGE, lambda d: 1 if d >= EDIT else 5)
        out = self.of()
        self.assertEqual(self.labels(out), ("not_sure", None), out["verdict"])
        self.assertRegex(self.said(out), r"The rest of the site went down 7\d% in the same weeks\. An estimated \d+ in 100 pages "
                                         "fall this much more than their site by themselves, so it can be chance")

    def test_only_real_pages_are_compared(self):
        self.analytics(6, pages=30)
        Ga4PageDay.objects.bulk_create([Ga4PageDay(site=self.site, date=FIRST + n * DAY, page="(not set)", channel="Direct",
                                                   sessions=5, engaged=1, key_events=0, views=5)
                                        for n in range((LAST - FIRST).days + 1)])
        self.assertEqual(self.of("ga4")["controls"]["pages"], 30)

    def test_a_rise_below_the_usual_is_no_loss(self):
        self.pages = 5
        self.crowd(lambda d: 1.6 if d >= EDIT else 1)
        self.days(PAGE, lambda d: 6 if d >= EDIT else 5)
        for model in (GscPageDay, GscSiteDay):
            model.objects.filter(date__lt=EDIT - 30 * DAY).delete()
        text = self.said(self.of())
        self.assertRegex(text, r"clicks went up 20%, a typical unchanged page went up \d+%\.")
        self.assertRegex(text, r"Only 5 unchanged pages like this one to compare with\. An estimated \d+ in 100 pages do this much worse")

    def test_sentences_round_like_the_page(self):
        self.assertEqual([im._moved(x) for x in (-30.5, 30.5, 31.4, -70.46, .4)],
                         ["went down 31%", "went up 31%", "went up 31%", "went down 70%", "stayed the same"])
        self.assertEqual(im._went(-12.5), "Down 13%")
        self.crowd()
        # 33 to 49 is 48.48
        self.days(PAGE, lambda d: 1 + ((d - EDIT).days % 28 < (5 if d < EDIT else 21)))
        out = self.of()
        self.assertEqual([q["clicks"] for q in out["periods"]], [33, 49, 49, 49])
        self.assertIn("clicks went up 48%, a typical", self.said(out))

    def test_groups_are_called_groups(self):
        self.crowd()
        self.days(PAGE, 5)
        self.days(f"{PAGE}/two", 5)
        note = Note.objects.create(site=self.site, date=EDIT, title="x", scope="pages", pages=f"{PAGE}\n{PAGE}/two")
        out = self.impact(note=note.pk)
        self.assertRegex(self.said(out), "similar groups of unchanged pages (went|stayed)")
        self.assertNotIn("a typical unchanged page", self.said(out))
        self.assertTrue(out["controls"]["groups"])
        self.assertFalse(self.of()["controls"]["groups"])

    def stops(self, among):
        # good weeks, then nothing
        for n in range(self.pages):
            stop = among and n % 5 < 2
            self.days(others(n), lambda d, n=n, s=stop: 0 if s and d >= EDIT + (38 - n) * DAY else self.noisy(
                (3 + n % 7) * (.4 if d >= EDIT and n % 3 == 1 and not among else 1)))
        self.days(PAGE, lambda d: 6 if d < EDIT + 40 * DAY else 0)
        return self.of()

    def test_a_late_stop_is_compared_with_stops(self):
        out = self.stops(False)
        why = out["verdict"]["reasons"]
        self.assertEqual(out["verdict"]["label"], "worse")
        self.assertEqual(why[0], "No clicks since 11 Oct, against 168 in the 28 days before.")
        self.assertRegex(why[1], r"^None of \d+ similar unchanged pages went 51 days without clicks by itself\.$")
        self.assertRegex(why[2], r"^Months 1 to 3 together: clicks went down 52%, a typical unchanged page")
        self.assertNotIn("this much", self.said(out))

    def test_a_late_stop_that_others_had_too(self):
        out = self.stops(True)
        self.assertEqual(out["verdict"]["label"], "not_sure")
        got = re.search(r"An estimated (\d+) in 100 pages like this one go 51 days without clicks by themselves, so it can "
                        "be chance", out["verdict"]["reasons"][1])
        self.assertGreaterEqual(int(got[1]), 5)

    def test_a_stopped_page_is_never_no_clear_change(self):
        self.crowd()
        self.days(PAGE, lambda d: 5 if d < EDIT + 75 * DAY else 0)
        out = self.of()
        self.assertIn("No clicks since", self.said(out))
        self.assertLess(abs(out["verdict"]["change_pct"]), 50)
        self.assertEqual(out["verdict"]["label"], "not_sure")

    def test_another_cause_only_after_normal_days(self):
        # 97% gone from day one
        for n, (then, want) in enumerate(((lambda d: int((d - EDIT).days % 20 == 0), "worse"), (lambda d: 5, "not_sure"))):
            page = f"{ROOT}/late/{n}"
            self.days(page, lambda d, t=then: 5 if d < EDIT else t(d) if d < EDIT + 45 * DAY else 0)
            out = self.of(page=page)
            self.assertEqual(out["verdict"]["label"], want, out["verdict"])
            self.assertEqual("A stop this late often has another cause." in self.said(out), want == "not_sure")
        self.crowd()
        # good month, then gone
        self.days(PAGE, lambda d: 5 if d < EDIT else 9 if d < EDIT + 28 * DAY else int(d.day % 14 == 0))
        self.assertNotIn("often has another cause", self.said(self.of()))

    def test_a_big_loss_of_a_young_site(self):
        GscSiteDay.objects.filter(date__lt=EDIT - 40 * DAY).delete()
        GscSiteDay.objects.filter(date__gte=EDIT).update(clicks=60)
        out = self.of(page=f"{ROOT}/robots.txt", is_file=True)
        self.assertEqual(self.labels(out), ("worse", "low"), out["verdict"])
        GscSiteDay.objects.filter(date__gte=EDIT).update(clicks=90)
        out = self.of(page=f"{ROOT}/robots.txt", is_file=True)
        self.assertEqual(self.labels(out), ("not_sure", None), out["verdict"])
        self.assertIn("too few earlier weeks", self.said(out))

    def test_a_big_move_that_is_not_proven_is_not_sure(self):
        # pages swing all the time
        for n in range(self.pages):
            self.days(others(n), lambda d, n=n: self.noisy((3 + n % 5) * (1, 3, 9)[((d - FIRST).days // 28 + n) % 3]))
        seen = collections.Counter()
        for n in range(12):
            out = self.of(page=others(n), on=EDIT + n * DAY)
            before, m1, m2, m3 = (q["clicks"] for q in out["periods"])
            last = m3 if out["periods"][3]["complete"] else m2
            pct, label = out["verdict"]["change_pct"], out["verdict"]["label"]
            seen[label] += 1
            if label == "no_clear_change":
                self.assertTrue(abs(pct) < 50 and abs(last - before) < before / 2, (pct, before, last))
            if label == "not_sure":
                self.assertTrue(abs(pct) >= 50 or abs(last - before) >= before / 2, (pct, before, last))
                self.assertGreater(len(out["verdict"]["reasons"]), 1)
                self.assertIsNone(out["verdict"]["confidence"])
        self.assertGreater(seen["not_sure"], 2, seen)

    def test_one_month_that_moved_by_half_is_named(self):
        self.crowd()
        self.days(PAGE, lambda d: 18 if d >= EDIT + 56 * DAY else 10)
        out = self.of()
        self.assertEqual((out["verdict"]["change_pct"], self.labels(out)), (26.7, ("not_sure", None)))
        self.assertIn("Month 3 alone went up 80%.", self.said(out))
        for n, r in enumerate((.4, .5)):
            page = f"{ROOT}/last/{n}"
            self.days(page, lambda d, r=r: round(10 * r) if d >= EDIT + 56 * DAY else 10)
            out = self.of(page=page)
            self.assertNotEqual(out["verdict"]["label"], "no_clear_change")
            self.assertRegex(self.said(out), r"Month 3 alone went down \d+%")

    def test_the_share_decides(self):
        study = im.Study(self.site, "google", [])
        it = {"_scope": tr.Scope("pages", (PAGE,)), "id": "x", "_plan": {}}
        got = {"move": -1, "usual": 0, "peers": 90, "far": 4, "of": 130, "kind": chance.STEADY, "how": "pages"}
        for share, want in ((.0449, "low"), (.0451, None), (.009, "medium"), (.2, None)):
            text = study._why(it, {**got, "s": share})[0]
            self.assertEqual(study._step(it, {**got, "s": share}), want)
            self.assertEqual(text, f"An estimated {100 * share:.0f} in 100 pages like this one do this much " + (
                "worse by themselves." if want else "worse by themselves, so it can be chance."))
        self.assertEqual(study._why(it, {**got, "s": .003, "far": 0})[0],
                         "None of 90 similar unchanged pages did this much worse by itself.")

    def test_small_pages_that_grow(self):
        # most small pages stay small
        for n in range(self.pages * 3):
            self.days(others(n), lambda d, n=n: int(self.rnd.random() < (3 + n % 14) / 28))
        for n, (was, now, want) in enumerate(((5, 60, "better"), (5, 200, "better"), (14, 100, "better"),
                                              (12, 20, None), (2, 40, "not_sure"))):
            page = f"{ROOT}/grown/{n}"
            days = [EDIT - (k + 1) * DAY for k in range(28)]
            self.days(page, lambda d, w=was, r=now: int(d in days[:w]) if d < EDIT else self.even(d, r))
            out = self.of(page=page)
            self.assertEqual(out["periods"][0]["clicks"], was)
            if want:
                self.assertEqual(out["verdict"]["label"], want, (was, now, out["verdict"]))
            else:
                self.assertNotEqual(out["verdict"]["label"], "better", out["verdict"])
            if want == "better":
                self.assertRegex(self.said(out), rf"pages that started near {was} clicks (grow|grew) this much by")
        self.assertIn("It started from 2 clicks, too few to tell a rise from chance.", self.said(out))

    def test_small_groups_are_not_judged(self):
        # the whole site takes off
        for n in range(self.pages * 3):
            self.days(others(n), lambda d, n=n: int(self.rnd.random() < 1 / 28) if d < EDIT else self.noisy(1.5))
        days = [EDIT - (k + 1) * DAY for k in range(28)]
        for was, now, judged in ((1, 8, False), (3, 9, False), (5, 9, True)):
            pages = [f"{ROOT}/guides-{was}/{n}" for n in range(4)]
            for page in pages:
                self.days(page, lambda d, w=was, r=now: int(d in days[:w]) if d < EDIT else self.even(d, r))
            note = Note.objects.create(site=self.site, title="x", date=EDIT, scope="pages", pages="\n".join(pages))
            out = self.impact(note=note.pk)
            self.assertEqual(out["periods"][0]["clicks"], 4 * was)
            if judged:
                self.assertEqual(out["verdict"]["label"], "worse", self.said(out))
                self.assertNotIn("It started from", self.said(out))
            else:
                self.assertIn(out["verdict"]["label"], ("not_sure", "no_clear_change"), self.said(out))
                self.assertIn(f"It started from {4 * was} clicks, too few to compare with other groups.", self.said(out))

    def even(self, d, per):
        # that many in 28 days
        k = (d - EDIT).days % 28
        return per * (k + 1) // 28 - per * k // 28

    def test_missing_days_are_counted(self):
        gap = {date(2026, 9, 3) + n * DAY for n in range(20)}
        self.analytics(6, skip=gap)
        out = self.of("ga4")
        m1 = out["periods"][1]
        self.assertEqual((m1["days"], m1["missing"], m1["complete"]), (8, 20, False))
        self.assertEqual((out["state"], out["verdict"]["label"], out["verdict"]["confidence"]),
                         ("ready", "too_little_data", None))
        self.assertEqual(self.said(out), "Analytics has no data for 20 of the 28 days of Month 1, so this cannot be judged.")
        late = self.of("ga4", on=date(2026, 7, 20), page=others(1))
        self.assertEqual([p["missing"] for p in late["periods"]], [0, 0, 11, 9])
        self.assertIn("Month 1:", self.said(late))
        self.assertIn("Analytics has no data for 11 of the 28 days of Month 2, so only month 1 is judged.",
                      self.said(late))
        # small sites have empty days
        Ga4SiteDay.objects.update(sessions=1)
        Ga4SiteDay.objects.exclude(date__day__in=range(1, 32, 4)).delete()
        self.assertEqual(self.impact(change=Change.objects.first().pk, src="ga4")["periods"][1]["missing"], 0)


class NoteReadTests(Base):
    def setUp(self):
        super().setUp()
        self.days(PAGE, 5)
        self.ip = IndexPage.objects.create(site=self.site, url=PAGE, first_seen=at(FIRST))

    def note(self, **kw):
        return Note.objects.create(**{"site": self.site, "title": "x", "date": EDIT, "scope": "pages", "pages": PAGE, **kw})

    def look(self, checked, crawl, page=None):
        page = page or self.ip
        page.refresh_from_db()
        return rotation.record(page, {"coverage_state": "Submitted and indexed", "verdict": "PASS", "last_crawl": crawl},
                               now=checked)

    def test_a_start_that_was_proven_stays(self):
        note = self.note()
        self.look(at(EDIT + DAY, 9), at(EDIT - 3 * DAY))
        self.look(at(EDIT + 2 * DAY, 9), at(EDIT + 2 * DAY, 2))
        self.assertEqual(self.impact(note=note.pk)["start"], "2026-09-03")
        self.look(at(EDIT + 20 * DAY), at(EDIT + 19 * DAY))
        out = self.impact(note=note.pk)
        self.assertEqual((out["start"], out["recrawl"], out["read_by"]), ("2026-09-03", "2026-09-03", None))

    def test_a_note_written_after_the_read(self):
        self.look(at(EDIT + 3 * DAY), at(EDIT + DAY, 2))
        note = self.note()
        self.assertEqual(self.impact(note=note.pk)["start"], "2026-09-02")
        self.look(at(EDIT + 20 * DAY), at(EDIT + 19 * DAY))
        self.assertEqual(self.impact(note=note.pk)["start"], "2026-09-02")

    def test_only_notes_with_a_short_page_list(self):
        group = ContentGroup.objects.create(site=self.site, name="All", rules=[
            {"field": "page", "op": "contains", "value": "/"}])
        long = "\n".join([PAGE, *(others(n) for n in range(50))])
        notes = [self.note(scope="site", pages=""), self.note(scope="group", pages="", content_group=group),
                 self.note(pages=long), self.note(date=EDIT - 90 * DAY)]
        self.look(at(EDIT + 2 * DAY), at(EDIT + DAY, 2))
        for n in notes:
            n.refresh_from_db()
            self.assertEqual(n.read, {})
        for n in notes[:3]:
            out = self.impact(note=n.pk)
            self.assertEqual((out["start"], out["recrawl"], out["read_by"]), ("2026-09-01", None, None))

    def test_the_number_of_pages_costs_no_queries(self):
        for n in range(5):
            IndexPage.objects.create(site=self.site, url=others(n), first_seen=at(FIRST))
            self.note(pages=PAGE + f"?{n}")
        IndexSetting.objects.create(site=self.site, enabled=True)

        def count(limit):
            IndexPage.objects.update(last_attempt=None, latest=None)
            crawl = {"coverage_state": "Submitted and indexed", "verdict": "PASS", "last_crawl": at(EDIT + DAY)}
            with mock.patch("tracker.indexing.rotation.inspection.inspect", return_value=crawl), \
                    mock.patch.object(rotation, "_pause"), CaptureQueriesContext(connection) as seen:
                self.assertEqual(rotation.inspect_site(self.site, limit=limit)["inspected"], limit)
            return sum('FROM "tracker_note"' in q["sql"] for q in seen)

        self.assertEqual((count(1), count(6)), (1, 1))

    def test_an_edit_clears_it_only_when_the_question_changes(self):
        note = self.note()
        url = reverse("rt:api:note", args=[DOMAIN, note.pk])
        self.look(at(EDIT + 2 * DAY), at(EDIT + DAY, 2))
        kept = Note.objects.get(pk=note.pk).read
        self.assertEqual(len(kept), 1)

        def send(**data):
            Note.objects.filter(pk=note.pk).update(read=kept)
            r = self.client.patch(url, json.dumps(data), content_type="application/json")
            self.assertEqual(r.status_code, 200, r.content)
            self.assertNotIn("read", r.json()["item"])
            return Note.objects.get(pk=note.pk).read

        self.assertEqual(send(title="y", description="z"), kept)
        self.assertEqual(send(date="2026-09-01", pages=[PAGE], scope="pages"), kept)
        self.assertEqual(send(date="2026-08-30"), {})
        self.assertEqual(send(end_date="2026-09-04"), {})
        self.assertEqual(send(scope="site"), {})

    def test_pages_still_covered_keep_their_read(self):
        note = self.note(pages=f"{PAGE}\n{others(1)}")
        url = reverse("rt:api:note", args=[DOMAIN, note.pk])
        two = IndexPage.objects.create(site=self.site, url=others(1), first_seen=at(FIRST))
        for page in (self.ip, two):
            self.look(at(EDIT + DAY, 9), at(EDIT - 3 * DAY), page)
            self.look(at(EDIT + 2 * DAY, 9), at(EDIT + 2 * DAY, 2), page)
        kept = Note.objects.get(pk=note.pk).read
        one, other = tr.page_key(PAGE), tr.page_key(others(1))
        self.assertEqual(set(kept), {one, other})
        for page in (self.ip, two):
            self.look(at(EDIT + 20 * DAY), at(EDIT + 19 * DAY), page)

        def send(*pages):
            Note.objects.filter(pk=note.pk).update(read=kept, pages=f"{PAGE}\n{others(1)}", scope="pages")
            r = self.client.patch(url, json.dumps({"scope": "pages", "pages": list(pages)}), content_type="application/json")
            self.assertEqual(r.status_code, 200, r.content)
            return set(Note.objects.get(pk=note.pk).read), self.impact(note=note.pk)["start"]

        slash = f"{PAGE.rstrip('/')}/"
        self.assertEqual(send(slash, others(1)), ({one, other}, "2026-09-03"))
        self.assertEqual(send(PAGE.replace("https://", "http://www."), others(1)), ({one, other}, "2026-09-03"))
        self.assertEqual(send(PAGE), ({one}, "2026-09-03"))
        self.assertEqual(send(PAGE, others(1), others(2)), ({one, other}, "2026-09-03"))
        # half of the pages is enough
        self.assertEqual(send(PAGE, others(2)), ({one}, "2026-09-03"))
        self.assertEqual(send(others(2)), (set(), "2026-09-01"))

    def test_a_crawl_while_the_pages_are_edited(self):
        note = self.note()
        self.look(at(EDIT + 2 * DAY), at(EDIT + DAY, 2))
        kept, more, real, met = Note.objects.get(pk=note.pk).read, {"at": "2026-09-05T00:00:00+00:00", "not_by": None}, \
            tr.validate_note, []

        def crawled(*a, **kw):
            if not met:
                met.append(1)
                Note.objects.filter(pk=note.pk).update(read={**kept, tr.page_key(others(1)): more})
            return real(*a, **kw)

        with mock.patch.object(tr, "validate_note", crawled):
            r = self.client.patch(reverse("rt:api:note", args=[DOMAIN, note.pk]), json.dumps(
                {"scope": "pages", "pages": [PAGE, others(1)]}), content_type="application/json")
        self.assertEqual((r.status_code, met), (200, [1]))
        self.assertEqual(Note.objects.get(pk=note.pk).read, {**kept, tr.page_key(others(1)): more})

    def test_an_edit_and_a_crawl_at_the_same_moment(self):
        note, update, met = self.note(), QuerySet.update, []

        def edited(qs, **kw):
            if qs.model is Note and "read" in kw and not met:
                met.append(1)
                update(Note.objects.filter(pk=note.pk), date=EDIT + 5 * DAY, title="moved")
            return update(qs, **kw)

        with mock.patch.object(QuerySet, "update", edited):
            self.look(at(EDIT + 2 * DAY), at(EDIT + DAY, 2))
        note.refresh_from_db()
        self.assertEqual((len(met), note.title, note.date, note.read), (1, "moved", EDIT + 5 * DAY, {}))
        # only sent fields are saved
        note = self.note()
        real = tr.validate_note

        def crawled(*a, **kw):
            Note.objects.filter(pk=note.pk).update(read={"a": {"at": "x"}})
            return real(*a, **kw)

        with mock.patch.object(tr, "validate_note", crawled):
            self.client.patch(reverse("rt:api:note", args=[DOMAIN, note.pk]), json.dumps({"title": "y"}),
                              content_type="application/json")
        note.refresh_from_db()
        self.assertEqual((note.title, note.read), ("y", {"a": {"at": "x"}}))

    def test_it_is_not_shown_anywhere(self):
        note = self.note()
        self.look(at(EDIT + 2 * DAY), at(EDIT + DAY, 2))
        self.assertTrue(Note.objects.get(pk=note.pk).read)
        for url, params in ((reverse("rt:api:note", args=[DOMAIN, note.pk]), {}), (self.url("notes"), {}),
                            (self.url("tracking_timeline"), {"range": "12m"}), (self.url("tracking_impact"), {"note": note.pk}),
                            (self.url("tracking_results"), {}), (self.url("markers"), {"range": "12m"})):
            r = self.client.get(url, params)
            self.assertEqual(r.status_code, 200, url)
            self.assertNotIn("not_by", r.content.decode())
            self.assertNotIn('"read":', r.content.decode())
        token = links.create(self.site, self.user, "range=12m&show=chart&notes=1")
        token = token[1] if isinstance(token, tuple) else token
        r = Client().get(reverse("rt:share", args=[token]) + f"api/s/{DOMAIN}/markers/", {"range": "12m"})
        self.assertEqual([n["title"] for n in r.json()["notes"]], ["x"])
        self.assertEqual(set(r.json()["notes"][0]), {"id", "date", "end_date", "title", "description"})


class ChanceTests(TestCase):
    before, after = DateRange(date(2026, 1, 29), date(2026, 2, 25)), DateRange(date(2026, 2, 26), date(2026, 3, 25))

    def moves(self, factor, n=60, changed=None):
        rnd = random.Random(1)
        lo, rows = date(2026, 1, 1), []
        for p in range(n):
            f = factor(rnd)
            for k in range(90):
                c = max(0, round(rnd.gauss(4, 2) * (f if k >= 56 else 1)))
                rows.append((str(p), lo + k * DAY, (c,)))
        return chance.Moves(rows, lo, lo + 89 * DAY, changed)

    def p(self, moves, b, a):
        got = moves.one("clicks", (b,), (a,), self.before, self.after)
        return chance.judged(got)["p"]

    def test_the_same_rise_counts_for_less_where_pages_swing_more(self):
        self.assertLess(self.p(self.moves(lambda r: 1), 110, 220), .05)
        self.assertGreater(self.p(self.moves(lambda r: r.choice((.3, .5, 1, 2, 3))), 110, 220), .1)

    def test_few_pages_prove_nothing(self):
        self.assertIsNone(self.moves(lambda r: 1, n=2).one("clicks", (110,), (220,), self.before, self.after))

    def test_pages_edited_in_these_weeks_are_left_out(self):
        got = self.moves(lambda r: 1, changed={"3": [date(2026, 3, 1)], "4": [date(2026, 1, 2)]}).one(
            "clicks", (110,), (220,), self.before, self.after)
        self.assertEqual(got["pages"], 59)

    def test_groups_are_repeatable(self):
        m = self.moves(lambda r: 1)
        parts = [(110, 300), (90, 280), (4, 9)]
        a, b = (chance.judged(m.many("clicks", parts, (204,), (589,), self.before, self.after)) for _ in range(2))
        self.assertEqual((a["p"], a["far"]), (b["p"], b["far"]))
        self.assertLess(a["p"], .02)

    def test_levels_spread_and_tail(self):
        self.assertEqual([chance.level(p) for p in (.005, .012, .045, .046)], ["high", "medium", "low", None])
        self.assertEqual(chance.spread([4] * 28), 1.0)
        self.assertGreater(chance.spread([0, 12] * 14), 5)
        # printed tables of Student's t
        for z, p in ((2.015, .05), (2.571, .025), (4.032, .005)):
            self.assertAlmostEqual(chance.tail(z), p, 4)

    def test_steady_growth(self):
        self.assertAlmostEqual(chance.steady_growth([506, 337, 225, 150], 28), math.log(1.5), 2)
        self.assertLess(chance.steady_growth([100, 150, 225, 337], 28), -.4)
        # one jump is no trend
        self.assertIsNone(chance.steady_growth([300, 100, 98, 99], 28))
        self.assertIsNone(chance.steady_growth([300, 200], 28))

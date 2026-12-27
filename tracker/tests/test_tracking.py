import json
from datetime import date, datetime, time, timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from competitors.models import Change, CheckRun, Competitor, MonitoredPage, Snapshot
from tracker.analytics import tracking as tr
from tracker.analytics.dates import DateRange
from tracker.management.commands import fetch_google_updates as fgu
from tracker.models import (
    BingPageWeek, BingSiteDay, ContentGroup, Ga4PageDay, Ga4SiteDay, GoogleUpdate, GscPageDay, GscSiteDay, Note,
    SavedFilter, Site,
)

DOMAIN = "mypassdesk.example"
HOME = f"https://{DOMAIN}/"
CALC = f"https://{DOMAIN}/calculators/dog-walking-group"
GUIDE = f"https://{DOMAIN}/guides/rates"
DAY = timedelta(days=1)

FEED = [
    {"id": "WLxcJyC6jMWMfryxsKMc", "begin": "2026-11-10T18:06:00+00:00", "end": None,
     "external_desc": "November 2026 core update", "service_name": "Ranking",
     "uri": "incidents/WLxcJyC6jMWMfryxsKMc",
     "most_recent_update": {"text": "Released the November 2026 core update "
                                    "<https://developers.google.com/search/docs/appearance/core-updates>, which "
                                    "applies globally and to all languages.  The rollout may take up to 2 weeks."}},
    {"id": "XhUDXP7A67iHCD2kmbVu", "begin": "2026-09-24T16:15:00+00:00", "end": "2026-10-08T08:00:00+00:00",
     "external_desc": "September 2026 Spam Update", "service_name": "Ranking",
     "uri": "incidents/XhUDXP7A67iHCD2kmbVu",
     "most_recent_update": {"text": "The rollout was complete as of October 8, 2026."}},
    {"id": "mYbNTqV1ytDc2fA8hUz4", "begin": "2026-02-05T23:30:00-05:00", "end": "2026-02-27T10:00:00+00:00",
     "external_desc": "February 2026 Discover update", "service_name": "Ranking",
     "uri": "incidents/mYbNTqV1ytDc2fA8hUz4", "most_recent_update": {"text": "Done."}},
    {"id": "TZF4pLmbzFdoBPP6o3iv", "begin": "2026-02-25T03:55:00+00:00", "end": "2026-02-25T04:10:00+00:00",
     "external_desc": "Serving was experiencing an issue", "service_name": "Serving",
     "uri": "incidents/TZF4pLmbzFdoBPP6o3iv", "most_recent_update": {"text": "Fixed."}},
    {"id": "", "begin": "2026-01-01T00:00:00+00:00", "external_desc": "No id", "service_name": "Ranking"},
    "junk",
]


def span(a, b):
    d = a
    while d <= b:
        yield d
        d += DAY


class Base(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="Trail", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}",
                                        bing_site_url=HOME, ga4_property="properties/1")
        self.other = Site.objects.create(name="Tents", domain="tentdesk.example", gsc_property="sc-domain:x")
        self.user = User.objects.create_user("tester", password="pw-test-123", is_staff=True)
        self.client.force_login(self.user)
        self.today = timezone.localdate()

    def gsc_days(self, a, b, clicks=10, impressions=100, position=5.0, site=None):
        GscSiteDay.objects.bulk_create([
            GscSiteDay(site=site or self.site, date=d, clicks=clicks(d) if callable(clicks) else clicks,
                       impressions=impressions, position=position(d) if callable(position) else position)
            for d in span(a, b)])

    def gsc_pages(self, page, a, b, clicks=1, impressions=10, position=3.0):
        GscPageDay.objects.bulk_create([
            GscPageDay(site=self.site, date=d, page=page, clicks=clicks(d) if callable(clicks) else clicks,
                       impressions=impressions, position=position) for d in span(a, b)])

    def api(self, name, *args, **params):
        return self.client.get(reverse(f"rt:api:{name}", args=[DOMAIN, *args]), params)

    def send(self, method, name, data, *args):
        return getattr(self.client, method)(reverse(f"rt:api:{name}", args=[DOMAIN, *args]),
                                            json.dumps(data), content_type="application/json")


class FeedTests(TestCase):
    def test_parse_feed(self):
        rows = fgu.parse_feed(FEED)
        self.assertEqual([r["external_id"] for r in rows],
                         ["WLxcJyC6jMWMfryxsKMc", "XhUDXP7A67iHCD2kmbVu", "mYbNTqV1ytDc2fA8hUz4"])
        core, spam, other = rows
        self.assertEqual((core["kind"], core["start"], core["end"]), ("core", date(2026, 11, 10), None))
        self.assertEqual(core["description"], "Released the November 2026 core update, which applies globally and "
                                              "to all languages. The rollout may take up to 2 weeks.")
        self.assertEqual(core["url"], "https://status.search.google.com/incidents/WLxcJyC6jMWMfryxsKMc")
        self.assertEqual((spam["kind"], spam["end"]), ("spam", date(2026, 10, 8)))
        self.assertEqual(spam["description"], "The rollout was complete as of October 8, 2026.")
        # UTC date, not the local one
        self.assertEqual((other["kind"], other["start"]), ("other", date(2026, 2, 6)))
        self.assertEqual(fgu.parse_feed({"not": "a list"}), [])
        odd = fgu.parse_feed([{"service_name": "Ranking", "id": "x1", "external_desc": "March core update",
                               "begin": "2026-03-01T00:00:00Z", "most_recent_update": {"text": ["a"]},
                               "uri": "incidents/" + "x" * 400},
                              {"service_name": "Ranking", "id": ["x"], "external_desc": ["a"], "begin": ["b"]}])
        self.assertEqual([(r["external_id"], r["description"], len(r["url"])) for r in odd], [("x1", "", 300)])

    def test_a_notice_is_not_a_start(self):
        notice = {"id": "n1", "service_name": "Ranking", "external_desc": "Next spam update",
                  "begin": "2026-10-01T09:00:00Z", "end": None}

        def start(*posts, **more):
            ups = [{"when": w, "text": t, "status": "SERVICE_INFORMATION"} for w, t in posts]
            rows = fgu.parse_feed([{**notice, **more, "updates": ups[::-1], "most_recent_update": ups[-1]}])
            return rows[0]["start"] if rows else None

        early = ("2026-10-01T09:00:00Z", "Preannounced the update. It is scheduled to be released in October 2026.")
        self.assertIsNone(start(early))
        self.assertIsNone(start(("2026-10-01T09:00:00Z", "The update will begin rolling out next week.")))
        # small talk is no start
        self.assertIsNone(start(early, ("2026-10-03T09:00:00Z", "We added a help page.")))
        self.assertEqual(start(early, ("2026-10-09T09:00:00Z", "Released the update.")), date(2026, 10, 9))
        self.assertEqual(start(early, ("2026-10-20T09:00:00Z", "Released the update on October 9, 2026.")),
                         date(2026, 10, 9))
        # a date before the notice is ignored
        self.assertEqual(start(early, ("2026-10-20T09:00:00Z", "Released the update on March 9, 2026.")),
                         date(2026, 10, 20))
        self.assertEqual(start(("2026-10-01T09:00:00Z", "Released the update. It will be released to more countries "
                                                        "later.")), date(2026, 10, 1))
        self.assertEqual(start(early, end="2026-10-20T09:00:00Z"), date(2026, 10, 1))
        self.assertIsNone(start(("2026-10-01T09:00:00Z", "Core update."), begin="2090-01-01T00:00:00Z"))
        for text in ("Today we released the update.", "Today we are releasing the update.", "We're rolling out the update.",
                     "We\u2019re rolling out the update.", "The update is rolling out now.", "The update is underway."):
            self.assertEqual(start(early, ("2026-10-09T09:00:00Z", text)), date(2026, 10, 9), text)
        end = {"end": "2026-10-12T09:00:00Z"}
        for text in ("The update has been cancelled.", "We have decided not to release the update.",
                     "Rolling out the update has been postponed to November 2026.",
                     "The update will now be released in November 2026.", "We're rolling out the update next month."):
            self.assertIsNone(start(early, ("2026-10-09T09:00:00Z", text)), text)
        for text in ("The update has been cancelled.", "We have decided not to release the update."):
            self.assertIsNone(start(early, ("2026-10-12T09:00:00Z", text), **end), text)
        # stopped after it began is still real
        self.assertEqual(start(early, ("2026-10-09T09:00:00Z", "Released the update."),
                               ("2026-10-11T09:00:00Z", "The rest has been postponed.")), date(2026, 10, 9))

    def test_real_notice_and_rows_stored_too_early(self):
        feed = json.loads((Path(__file__).parent / "google_status_feed.json").read_text())
        self.assertEqual([i["external_desc"] for i in feed],
                         ["January 2027 core update", "December 2026 spam update", "December 2026 core update"])
        old = {"name": "x", "kind": "core", "url": "https://status.search.google.com/x"}
        GoogleUpdate.objects.create(external_id="fU879N8NogSGvAqh2dqp", start=date(2026, 12, 16), **old)
        GoogleUpdate.objects.create(external_id="AXrqxXXdtSjj3672ux7X", start=date(2026, 11, 24), **old)
        GoogleUpdate.objects.create(external_id="kept", start=date(2026, 1, 1), **old)
        with mock.patch.object(fgu, "fetch_feed", return_value=feed):
            call_command("fetch_google_updates", stdout=StringIO())
        self.assertEqual(sorted(GoogleUpdate.objects.values_list("name", "start", "end")), [
            ("December 2026 core update", date(2026, 12, 2), date(2026, 12, 18)),
            ("December 2026 spam update", date(2026, 12, 8), date(2026, 12, 9)), ("x", date(2026, 1, 1), None)])
        # Google releases it
        feed[0]["updates"].insert(0, {"when": "2027-01-07T17:00:00+00:00", "status": "SERVICE_INFORMATION",
                                      "text": "Released the January 2027 core update on January 6, 2027."})
        with mock.patch.object(fgu, "fetch_feed", return_value=feed):
            call_command("fetch_google_updates", stdout=StringIO())
        self.assertEqual(GoogleUpdate.objects.get(external_id="fU879N8NogSGvAqh2dqp").start, date(2027, 1, 6))

    def test_classify(self):
        self.assertEqual(fgu.classify("December 2022 link spam update"), "spam")
        self.assertEqual(fgu.classify("March 2024 Core Update"), "core")
        self.assertEqual(fgu.classify("Page experience update for desktop"), "other")

    def test_command_seeds_empty_table_then_upserts(self):
        out = StringIO()
        with mock.patch.object(fgu, "fetch_feed", return_value=FEED):
            call_command("fetch_google_updates", stdout=out)
        seeded = len(json.load(open(fgu.SEED)))
        # fixture differs from the seed in 3 rows
        self.assertEqual(GoogleUpdate.objects.count(), seeded)
        self.assertIn(f"google updates: {seeded} new, 3 updated", out.getvalue())
        spam = GoogleUpdate.objects.get(external_id="XhUDXP7A67iHCD2kmbVu")
        self.assertEqual(spam.name, "September 2026 Spam Update")
        feed = json.loads(json.dumps(FEED))
        feed[0]["end"] = "2026-11-24T10:00:00+00:00"
        out = StringIO()
        with mock.patch.object(fgu, "fetch_feed", return_value=feed[1:3] + feed[:1]):
            call_command("fetch_google_updates", stdout=out)
        self.assertIn("google updates: 0 new, 1 updated", out.getvalue())
        self.assertEqual(GoogleUpdate.objects.get(external_id="WLxcJyC6jMWMfryxsKMc").end, date(2026, 11, 24))
        self.assertEqual(GoogleUpdate.objects.count(), seeded)

    def test_command_without_seed_when_rows_exist(self):
        GoogleUpdate.objects.create(external_id="old", name="Old update", start=date(2020, 1, 1))
        out = StringIO()
        with mock.patch.object(fgu, "fetch_feed", return_value=FEED):
            call_command("fetch_google_updates", stdout=out)
        self.assertIn("google updates: 3 new, 0 updated", out.getvalue())
        self.assertEqual(GoogleUpdate.objects.count(), 4)
        with mock.patch.object(fgu, "fetch_feed", return_value=[]):
            call_command("fetch_google_updates", "--seed", stdout=StringIO())
        self.assertTrue(GoogleUpdate.objects.filter(external_id="old").exists())
        self.assertGreater(GoogleUpdate.objects.count(), 30)
        # seed never overwrites feed data
        spam = GoogleUpdate.objects.get(external_id="XhUDXP7A67iHCD2kmbVu")
        self.assertEqual(spam.name, "September 2026 Spam Update")

    def test_fetch_errors(self):
        import requests

        GoogleUpdate.objects.create(external_id="old", name="Old update", start=date(2020, 1, 1))
        with mock.patch.object(fgu.requests, "get", side_effect=requests.ConnectionError("down")) as get:
            with self.assertRaises(CommandError):
                call_command("fetch_google_updates", stdout=StringIO())
            lines = []
            self.assertFalse(fgu.fetch_safely(lines.append))
        self.assertIn("failed", lines[0])
        kw = get.call_args.kwargs
        self.assertEqual((get.call_args.args[0], kw["timeout"], kw["headers"]["User-Agent"]),
                         (fgu.FEED, 20, "RankByData/1.0"))
        with mock.patch.object(fgu, "parse_feed", side_effect=TypeError("odd")), \
                mock.patch.object(fgu, "fetch_feed", return_value=[]):
            with self.assertRaises(CommandError):
                call_command("fetch_google_updates", stdout=StringIO())

    def test_sync_calls_fetch_on_full_runs_only(self):
        with mock.patch.object(fgu, "fetch_safely") as fetch:
            call_command("sync", "--source", "gsc", stdout=StringIO())
            fetch.assert_called_once()
            call_command("sync", "--site", "none.example", "--source", "gsc", stdout=StringIO())
            fetch.assert_called_once()

    def test_seed_file(self):
        rows = json.load(open(fgu.SEED))
        ids = [r["external_id"] for r in rows]
        self.assertEqual(len(ids), len(set(ids)))
        for r in rows:
            self.assertEqual(set(r), {"external_id", "name", "kind", "start", "end", "url", "description"})
            self.assertIn(r["kind"], ("core", "spam", "other"))
            self.assertEqual(r["kind"], fgu.classify(r["name"]))
            if r["end"]:
                self.assertLessEqual(r["start"], r["end"])
            self.assertTrue(r["url"].endswith(r["external_id"]))
        self.assertIn("DsirqJ1gpPRgVQeccPRv", ids)


class StateTests(Base):
    def test_parse_and_canonical_query(self):
        qd = {"range": "custom", "start": "2026-10-01", "end": "2026-09-01", "win": "28", "kind": "notes",
              "q": "  titles  ", "src": "ga4", "m": "revenue", "changes": "own", "auto": "1", "ev": "status"}
        from django.http import QueryDict

        q = QueryDict(mutable=True)
        q.update(qd)
        q.setlist("f", ["page:contains:https://x.com/calc", "country:include:GB", "nonsense"])
        st = tr.parse_tracking(q, self.site)
        self.assertEqual((st.range_id, st.window, st.kind, st.q, st.source, st.metric), ("custom", 28, "notes",
                                                                                          "titles", "ga4", "revenue"))
        self.assertEqual([f.raw for f in st.filters], ["page:contains:/calc"])
        self.assertIn(tr.ONLY_PAGES, st.warnings)
        self.assertIn("Filter ignored: nonsense", st.warnings)
        self.assertEqual(tr.tracking_query(st, self.site),
                         "range=custom&start=2026-10-01&end=2026-09-01&win=28&kind=notes&q=titles&src=ga4&m=revenue"
                         "&f=page%3Acontains%3A%2Fcalc&changes=own&auto=1&ev=status")
        self.assertEqual(tr.tracking_range(st, date(2026, 11, 23)), DateRange(date(2026, 9, 1), date(2026, 10, 1)))

    def test_defaults_and_bad_values(self):
        st = tr.parse_tracking({"win": "56", "range": "7d", "m": "sessions", "kind": "x"}, self.site)
        self.assertEqual(tr.tracking_query(st, self.site), "")
        self.assertEqual((st.range_id, st.metric, st.kind, st.window), ("90d", "clicks", "all", 56))
        self.assertEqual(len(st.warnings), 3)
        st = tr.parse_tracking({"win": "30"}, self.site)
        self.assertIsNone(st.window)
        self.assertEqual(tr.window_of(st, self.site), 56)

    def test_ranges_end_today(self):
        t = date(2026, 11, 23)

        def rng(rid, **kw):
            return tr.tracking_range(tr.TrackingState(range_id=rid, **kw), t)

        self.assertEqual(rng("90d"), DateRange(date(2026, 8, 26), t))
        self.assertEqual(rng("3m"), DateRange(date(2026, 8, 24), t))
        self.assertEqual(rng("12m"), DateRange(date(2025, 11, 24), t))
        self.assertEqual(rng("tm"), DateRange(date(2026, 11, 1), t))
        self.assertEqual(rng("lm"), DateRange(date(2026, 10, 1), date(2026, 10, 31)))
        self.assertEqual(rng("tq"), DateRange(date(2026, 10, 1), t))
        self.assertEqual(rng("lq"), DateRange(date(2026, 7, 1), date(2026, 9, 30)))
        self.assertEqual(rng("custom", start=date(2026, 11, 1), end=date(2027, 1, 1)), DateRange(date(2026, 11, 1), t))
        st = tr.parse_tracking({"range": "custom", "start": "0001-01-01", "end": "2026-11-20"}, self.site)
        self.assertEqual((st.start, st.end), (tr.MIN_DATE, date(2026, 11, 20)))
        self.assertIn("Dates before 1 Jan 2000 are not available. Showing from 1 Jan 2000.", st.warnings)
        r = self.api("tracking_timeline", range="custom", start="0001-01-01", end="2026-11-20")
        self.assertEqual(r.status_code, 200)

    def test_windows(self):
        b, a = tr.test_windows(date(2026, 11, 10), None, 56)
        self.assertEqual((b, a), (DateRange(date(2026, 9, 16), date(2026, 11, 10)),
                                  DateRange(date(2026, 11, 11), date(2027, 1, 5))))
        b, a = tr.test_windows(date(2026, 9, 24), date(2026, 9, 30), 7)
        self.assertEqual((b, a), (DateRange(date(2026, 9, 18), date(2026, 9, 24)),
                                  DateRange(date(2026, 10, 1), date(2026, 10, 7))))

    def test_verdict(self):
        self.assertEqual(tr.verdict({"pct": 5.0, "better": True}), "positive")
        self.assertEqual(tr.verdict({"pct": None, "better": True}), "positive")
        self.assertEqual(tr.verdict({"pct": -5.0, "better": False}), "negative")
        self.assertEqual(tr.verdict({"pct": 0, "better": None}), "neutral")
        # any size of change can be chance
        self.assertEqual(tr.verdict({"pct": 80.0, "better": True}, False), "neutral")
        self.assertEqual(tr.verdict({"pct": -80.0, "better": False}, False), "neutral")
        self.assertEqual(tr.verdict(None), "neutral")


class SeoTestTests(Base):
    D = date(2026, 9, 24)

    def setUp(self):
        super().setUp()
        # before 10 clicks a day, after 12
        self.gsc_days(date(2026, 6, 1), date(2026, 11, 13), clicks=lambda d: 12 if d > self.D else 10,
                      position=lambda d: 6.0 if d > self.D else 8.0)

    def test_complete(self):
        t = tr.seo_test(self.site, tr.Scope("site"), self.D, None, 7)
        self.assertEqual(t["state"], "complete")
        self.assertEqual((t["before"], t["after"]), ({"start": "2026-09-18", "end": "2026-09-24"},
                                                     {"start": "2026-09-25", "end": "2026-10-01"}))
        self.assertEqual(t["before_totals"], {"clicks": 70, "impressions": 700, "ctr": 0.1, "position": 8.0})
        self.assertEqual(t["after_totals"], {"clicks": 84, "impressions": 700, "ctr": 0.12, "position": 6.0})
        self.assertEqual(t["change"]["clicks"], {"abs": 14, "pct": 20.0, "better": True, "new": False})
        # position inverted
        self.assertEqual(t["change"]["position"], {"abs": -2.0, "pct": -25.0, "better": True, "new": False})
        # 70 clicks and then 84 is chance
        self.assertEqual(t["verdicts"], {"clicks": "neutral", "impressions": "neutral", "ctr": "neutral",
                                         "position": "positive"})
        self.assertEqual((t["verdict"], t["message"]), ("neutral", "No clear change for Clicks"))
        s = t["series"]
        self.assertEqual((s["start"], len(s["values"]), s["event_index"], s["end_index"]), ("2026-09-18", 14, 6, 6))
        self.assertEqual(s["values"][6:8], [10, 12])
        self.assertEqual(t["dashboard_url"], f"/s/{DOMAIN}/?range=custom&start=2026-09-18&end=2026-10-01&cmp=off")

    def test_more_traffic_and_a_bigger_rise(self):
        # sites often move 20%
        for rise, want in ((1, "neutral"), (1.5, "positive")):
            GscSiteDay.objects.filter(site=self.site).delete()
            self.gsc_days(date(2026, 6, 1), date(2026, 11, 13), impressions=4000, clicks=lambda d: round(
                480 * rise if d > self.D else 400))
            t = tr.seo_test(self.site, tr.Scope("site"), self.D, None, 7)
            self.assertEqual((t["verdict"], t["message"]), (want, {
                "neutral": "No clear change for Clicks", "positive": "Change positive for Clicks"}[want]))
            self.assertEqual(t["verdicts"]["ctr"], want)

    def test_small_page_is_never_called(self):
        a, b = date(2026, 6, 1), date(2026, 11, 13)
        self.gsc_pages(CALC, a, b, clicks=lambda d: d.day % (2 if d > self.D else 3) == 0)
        for n in range(30):
            self.gsc_pages(f"{GUIDE}/{n}", a, b, clicks=3)
        t = tr.seo_test(self.site, tr.Scope("pages", (CALC,)), self.D, None, 28)
        self.assertEqual((t["before_totals"]["clicks"], t["after_totals"]["clicks"]), (9, 14))
        self.assertGreater(t["change"]["clicks"]["pct"], 50)
        self.assertEqual((t["verdict"], t["verdicts"]["clicks"]), ("neutral", "neutral"))

    def test_metric_and_negative(self):
        t = tr.seo_test(self.site, tr.Scope("site"), self.D, None, 7, metric="position")
        self.assertEqual(t["message"], "Change positive for Position")
        self.assertIn("m=position", t["dashboard_url"])
        GscSiteDay.objects.filter(site=self.site, date__gt=self.D).update(clicks=3)
        t = tr.seo_test(self.site, tr.Scope("site"), self.D, None, 7)
        self.assertEqual((t["verdict"], t["message"]), ("negative", "Change negative for Clicks"))
        GscSiteDay.objects.filter(site=self.site, date__gt=self.D).update(clicks=10)
        t = tr.seo_test(self.site, tr.Scope("site"), self.D, None, 7, metric="impressions")
        self.assertEqual(t["message"], "No clear change for Impressions")

    def test_end_date_gap(self):
        t = tr.seo_test(self.site, tr.Scope("site"), self.D, self.D + 3 * DAY, 7)
        self.assertEqual(t["after"], {"start": "2026-09-28", "end": "2026-10-04"})
        self.assertEqual((len(t["series"]["values"]), t["series"]["event_index"], t["series"]["end_index"]),
                         (17, 6, 9))

    def test_waiting(self):
        t = tr.seo_test(self.site, tr.Scope("site"), date(2026, 11, 10), None, 56)
        self.assertEqual((t["state"], t["wait_days"]), ("waiting", 53))
        self.assertEqual(t["message"], "Tracking data, please wait 53 days.")
        self.assertIsNone(t["after_totals"])
        self.assertIsNone(t["verdict"])
        self.assertEqual(t["before_totals"]["clicks"], 10 * 9 + 12 * 47)
        self.assertEqual(t["series"]["values"][-1], None)
        t = tr.seo_test(self.site, tr.Scope("site"), date(2026, 11, 7), None, 7)
        self.assertEqual(t["message"], "Tracking data, please wait 1 day.")
        self.assertTrue(t["dashboard_url"].endswith("start=2026-11-01&end=2026-11-13&cmp=off"))
        # event after the last data day
        t = tr.seo_test(self.site, tr.Scope("site"), date(2026, 11, 20), None, 7)
        self.assertEqual((t["state"], t["wait_days"]), ("waiting", 14))

    def test_no_data_states(self):
        t = tr.seo_test(self.site, tr.Scope("site"), date(2026, 6, 3), None, 7)
        self.assertEqual((t["state"], t["message"]), ("no_data", "Not enough historical data."))
        self.assertIsNotNone(t["series"])
        g = ContentGroup.objects.create(site=self.site, name="Q only", rules=[{"field": "query", "op": "contains",
                                                                              "value": "calc"}])
        t = tr.seo_test(self.site, tr.Scope("group", group=g), self.D, None, 7)
        self.assertEqual(t["message"], "This group has no page rules.")
        t = tr.seo_test(self.site, tr.Scope("pages", ("/nothing",)), self.D, None, 7)
        self.assertEqual((t["state"], t["message"]), ("no_data", "Not enough data."))
        t = tr.seo_test(self.other, tr.Scope("site"), self.D, None, 7)
        self.assertEqual(t["message"], "No Google data for this site yet.")
        t = tr.seo_test(self.other, tr.Scope("site"), self.D, None, 7, source="bing")
        self.assertEqual((t["state"], t["message"]), ("no_data", "Bing is not connected for this site."))
        self.assertIsNone(t["dashboard_url"])

    def test_page_scope_exact(self):
        a, b = date(2026, 9, 18), date(2026, 10, 1)
        self.gsc_pages(CALC, a, b, clicks=lambda d: 3 if d > self.D else 2)
        self.gsc_pages(CALC + "?ref=x", a, b, clicks=50)
        self.gsc_pages(GUIDE, a, b, clicks=7)
        t = tr.seo_test(self.site, tr.Scope("pages", (CALC,)), self.D, None, 7)
        self.assertEqual((t["before_totals"]["clicks"], t["after_totals"]["clicks"]), (14, 21))
        self.assertEqual(t["dashboard_url"],
                         f"/s/{DOMAIN}/?range=custom&start=2026-09-18&end=2026-10-01&cmp=off"
                         f"&f=page%3Aequals%3Ahttps%3A%2F%2F{DOMAIN}%2Fcalculators%2Fdog-walking-group")
        t = tr.seo_test(self.site, tr.Scope("pages", ("/Calculators/Dog-walking-group", "/guides/rates")),
                        self.D, None, 7)
        self.assertEqual(t["before_totals"]["clicks"], 14 + 49)
        self.assertIn("f=page%3Aany%3A", t["dashboard_url"])

    def test_group_scope_ignores_query_rules(self):
        a, b = date(2026, 9, 18), date(2026, 10, 1)
        self.gsc_pages(CALC, a, b, clicks=2)
        self.gsc_pages(GUIDE, a, b, clicks=7)
        g = ContentGroup.objects.create(site=self.site, name="Calculators", rules=[
            {"field": "page", "op": "contains", "value": "/calculators/"},
            {"field": "query", "op": "contains", "value": "zzz"}])
        t = tr.seo_test(self.site, tr.Scope("group", group=g), self.D, None, 7)
        self.assertEqual(t["before_totals"]["clicks"], 14)
        self.assertIn(f"f=group%3A{g.id}", t["dashboard_url"])

    def test_filters_use_engine(self):
        a, b = date(2026, 9, 18), date(2026, 10, 1)
        self.gsc_pages(CALC, a, b, clicks=lambda d: 3 if d > self.D else 2)
        self.gsc_pages(GUIDE, a, b, clicks=7)
        f = tr._filter_objs("google", ["page:contains:/calculators/"])
        t = tr.seo_test(self.site, tr.Scope("site"), self.D, None, 7, filters=f)
        self.assertEqual((t["state"], t["before_totals"]["clicks"], t["after_totals"]["clicks"]), ("complete", 14, 21))
        self.assertEqual(t["series"]["values"][5:8], [2, 2, 3])
        self.assertIn("f=page%3Acontains%3A%2Fcalculators%2F", t["dashboard_url"])

    def test_ga4_pages(self):
        Ga4SiteDay.objects.bulk_create([Ga4SiteDay(site=self.site, date=d, sessions=20, engaged=10, key_events=1,
                                                   revenue=2.5, users=5, views=30)
                                        for d in span(date(2026, 9, 1), date(2026, 10, 10))])
        rows = []
        for d in span(date(2026, 9, 1), date(2026, 10, 10)):
            for ch in ("Organic Search", "Direct"):
                rows.append(Ga4PageDay(site=self.site, date=d, page="/calculators/dog-walking-group", channel=ch,
                                       sessions=3, engaged=2, key_events=0, views=4))
            rows.append(Ga4PageDay(site=self.site, date=d, page="/guides/rates", channel="Direct", sessions=1,
                                   engaged=1, key_events=0, views=1))
        Ga4PageDay.objects.bulk_create(rows)
        t = tr.seo_test(self.site, tr.Scope("pages", (CALC,)), self.D, None, 7, source="ga4")
        self.assertEqual(t["before_totals"], {"sessions": 42, "engaged": 28, "eng_rate": 0.6667, "key_events": 0,
                                              "revenue": 0})
        self.assertEqual(t["message"], "No clear change for Sessions")
        self.assertIn(f"/s/{DOMAIN}/ga4/?", t["dashboard_url"])
        self.assertIn("f=page%3Aequals%3A%2Fcalculators%2Fdog-walking-group", t["dashboard_url"])
        t = tr.seo_test(self.site, tr.Scope("site"), self.D, None, 7, source="ga4", metric="revenue")
        self.assertEqual(t["before_totals"]["revenue"], 17.5)
        g = ContentGroup.objects.create(site=self.site, name="Guides", rules=[
            {"field": "page", "op": "regex", "value": "^https://[^/]+/guides/"}])
        t = tr.seo_test(self.site, tr.Scope("group", group=g), self.D, None, 7, source="ga4")
        self.assertEqual(t["before_totals"]["sessions"], 7)

    def test_bing_weekly(self):
        BingSiteDay.objects.bulk_create([BingSiteDay(site=self.site, date=d, clicks=5, impressions=50)
                                         for d in span(date(2026, 8, 1), date(2026, 10, 9))])
        weeks = [date(2026, 9, 11) + timedelta(days=7 * k) for k in range(5)]
        BingPageWeek.objects.bulk_create(
            [BingPageWeek(site=self.site, week=w, page=CALC, clicks=4, impressions=40, position=3) for w in weeks]
            + [BingPageWeek(site=self.site, week=w, page=GUIDE, clicks=1, impressions=10, position=0)
               for w in weeks])
        t = tr.seo_test(self.site, tr.Scope("site"), self.D, None, 7, source="bing")
        self.assertEqual(t["before_totals"], {"clicks": 35, "impressions": 350, "ctr": 0.1, "position": 3.0})
        t = tr.seo_test(self.site, tr.Scope("pages", (CALC,)), self.D, None, 14, source="bing")
        self.assertEqual(t["before_totals"]["clicks"], 8)
        self.assertEqual(t["series"]["granularity"], "week")
        self.assertEqual(t["series"]["values"][7:14], [4] * 7)

    def test_bing_filters_count_weeks_in_window(self):
        # Friday weeks; W = 90 is not whole weeks
        weeks = [date(2026, 3, 6) + timedelta(days=7 * k) for k in range(36)]
        BingSiteDay.objects.bulk_create([BingSiteDay(site=self.site, date=d, clicks=5, impressions=50)
                                         for d in span(date(2026, 3, 1), date(2026, 11, 13))])
        BingPageWeek.objects.bulk_create([BingPageWeek(site=self.site, week=w, page=CALC, clicks=4 + k,
                                                       impressions=40, position=3) for k, w in enumerate(weeks)])
        f = tr._filter_objs("bing", ["page:contains:/calculators/"])
        for d, state in ((self.D, "waiting"), (date(2026, 7, 24), "complete")):
            t = tr.seo_test(self.site, tr.Scope("site"), d, None, 90, source="bing", filters=f)
            n = tr.seo_test(self.site, tr.Scope("pages", (CALC,)), d, None, 90, source="bing")
            self.assertEqual(t["state"], state)
            self.assertEqual(t["before_totals"], n["before_totals"], d)
            self.assertEqual(t["after_totals"], n["after_totals"], d)
            if d == self.D:
                self.assertEqual(t["before"]["start"], "2026-06-27")
                self.assertEqual(t["before_totals"]["clicks"], sum(4 + k for k in range(17, 29)))

class NotesApiTests(Base):
    def setUp(self):
        super().setUp()
        self.group = ContentGroup.objects.create(site=self.site, name="Calculators",
                                                 rules=[{"field": "page", "op": "contains", "value": "/calculators/"}])
        self.d = (self.today - 10 * DAY).isoformat()

    def test_create_list_patch_delete(self):
        pages = f"{CALC}\n\n/guides/rates\n{CALC}\nhttps://www.{DOMAIN}/x"
        r = self.send("post", "notes", {"date": self.d, "title": " New titles ", "description": "Rewrote titles.",
                                        "scope": "pages", "pages": pages})
        self.assertEqual(r.status_code, 201, r.content)
        item = r.json()["item"]
        self.assertEqual(item["title"], "New titles")
        self.assertEqual(item["pages"], [CALC, "/guides/rates", f"https://www.{DOMAIN}/x"])
        self.assertEqual((item["scope"], item["scope_label"], item["author"], item["group"]),
                         ("pages", "3 pages", "tester", None))
        self.assertTrue(item["created"].endswith("Z"))
        nid = item["id"]
        r = self.send("patch", "note", {"scope": "group", "group": self.group.id}, nid)
        self.assertEqual((r.json()["item"]["scope_label"], r.json()["item"]["pages"]), ("Calculators", []))
        r = self.send("patch", "note", {"end_date": self.today.isoformat()}, nid)
        self.assertEqual(r.json()["item"]["end_date"], self.today.isoformat())
        self.send("post", "notes", {"date": (self.today - 40 * DAY).isoformat(), "title": "Old one"})
        items = self.api("notes").json()["items"]
        self.assertEqual([i["title"] for i in items], ["New titles", "Old one"])
        self.assertEqual(len(self.api("notes", q="REWROTE").json()["items"]), 1)
        start = (self.today - 20 * DAY).isoformat()
        self.assertEqual(len(self.api("notes", start=start).json()["items"]), 1)
        self.assertEqual(self.api("notes", start="nope").status_code, 400)
        self.assertEqual(self.api("note", nid).json()["item"]["id"], nid)
        self.assertEqual(self.client.delete(reverse("rt:api:note", args=[DOMAIN, nid])).json(), {"ok": True})
        self.assertEqual(self.api("note", nid).status_code, 404)

    def test_validation(self):
        future = (self.today + DAY).isoformat()
        cases = [
            ({"date": self.d}, "Add a title."),
            ({"date": self.d, "title": "x" * 201}, "Title must be 200 characters or fewer."),
            ({"title": "T"}, "Pick a date."),
            ({"title": "T", "date": "0001-01-02"}, "Pick a date in 2000 or later."),
            ({"title": "T", "date": "1999-12-31"}, "Pick a date in 2000 or later."),
            ({"title": "T", "date": future}, "Pick a date on or before today."),
            ({"title": "T", "date": self.d, "end_date": self.d}, "End date must be after the start date."),
            ({"title": "T", "date": self.d, "end_date": future}, "Pick a date on or before today."),
            ({"title": "T", "date": self.d, "scope": "pages", "pages": ["/a", "", "https://other.com/x"]},
             f"Line 3 is not a page on {DOMAIN}."),
            ({"title": "T", "date": self.d, "scope": "pages", "pages": "calculators"},
             f"Line 1 is not a page on {DOMAIN}."),
            ({"title": "T", "date": self.d, "scope": "pages", "pages": []}, "Add at least one page."),
            ({"title": "T", "date": self.d, "scope": "pages", "pages": [f"/p{i}" for i in range(501)]},
             "Add 500 pages or fewer."),
            ({"title": "T", "date": self.d, "scope": "group"}, "Pick a section."),
            ({"title": "T", "date": self.d, "scope": "group",
              "group": ContentGroup.objects.create(site=self.other, name="X").id}, "Pick a section."),
        ]
        for data, msg in cases:
            r = self.send("post", "notes", data)
            self.assertEqual((r.status_code, r.json()["error"]["message"]), (400, msg), data)
        self.assertEqual(Note.objects.count(), 0)

    def test_deleted_group_note(self):
        g = ContentGroup.objects.create(site=self.site, name="Gone", rules=[])
        n = Note.objects.create(site=self.site, date=self.today, title="G", scope="group", content_group=g)
        g.delete()
        r = self.send("patch", "note", {"title": "Renamed"}, n.id)
        self.assertEqual(r.status_code, 200)
        item = r.json()["item"]
        self.assertEqual((item["scope"], item["scope_label"], item["group"]), ("group", "All pages", None))

    def test_batch(self):
        good = {"date": self.d, "title": "A"}
        r = self.send("post", "notes_batch", {"items": [good, {"date": self.d, "title": "B", "scope": "group",
                                                                "group": self.group.id}]})
        self.assertEqual((r.status_code, [i["title"] for i in r.json()["items"]]), (201, ["A", "B"]))
        r = self.send("post", "notes_batch", {"items": [good, good, {"date": self.d}]})
        self.assertEqual((r.status_code, r.json()["error"]["index"]), (400, 2))
        self.assertEqual(Note.objects.count(), 2)
        self.assertEqual(self.send("post", "notes_batch", {"items": [good] * 101}).status_code, 400)
        self.assertEqual(self.send("post", "notes_batch", {"items": []}).status_code, 400)

    def test_other_site_and_auth(self):
        n = Note.objects.create(site=self.other, date=self.today, title="Theirs")
        self.assertEqual(self.api("note", n.id).status_code, 404)
        self.assertEqual(self.send("patch", "note", {"title": "x"}, n.id).status_code, 404)
        self.client.logout()
        self.assertEqual(self.api("notes").status_code, 401)

    def test_note_test_endpoint(self):
        self.gsc_days(self.today - 100 * DAY, self.today - 3 * DAY)
        n = Note.objects.create(site=self.site, date=self.today - 40 * DAY, title="T")
        r = self.api("note_test", n.id, win="14", m="impressions")
        body = r.json()
        self.assertEqual((body["item"]["id"], body["test"]["state"], body["test"]["window"], body["test"]["metric"]),
                         (n.id, "complete", 14, "impressions"))
        r = self.api("note_test", n.id, src="ga4")
        self.assertEqual((r.json()["test"]["state"], r.json()["test"]["metric"]), ("no_data", "sessions"))


class SettingsAndUpdatesApiTests(Base):
    def test_settings(self):
        self.assertEqual(self.api("tracking_settings").json(),
                         {"ok": True, "window_days": 56, "windows": [7, 14, 28, 42, 56, 90]})
        r = self.send("put", "tracking_settings", {"window_days": 28})
        self.assertEqual(r.json()["window_days"], 28)
        self.site.refresh_from_db()
        self.assertEqual(self.site.tracking_window, 28)
        for bad in (30, "x", None, True):
            r = self.send("put", "tracking_settings", {"window_days": bad})
            self.assertEqual((r.status_code, r.json()["error"]["message"]),
                             (400, "Pick one of 7, 14, 28, 42, 56 or 90 days."))

    def test_google_updates(self):
        GoogleUpdate.objects.create(external_id="a", name="Core one", kind="core", start=self.today - 10 * DAY)
        GoogleUpdate.objects.create(external_id="b", name="Spam one", kind="spam", start=self.today - 400 * DAY)
        GoogleUpdate.objects.create(external_id="c", name="Ancient", kind="core", start=self.today - 2000 * DAY)
        url = reverse("rt:api:google_updates")
        self.assertEqual([i["external_id"] for i in self.client.get(url).json()["items"]], ["a", "b"])
        self.assertEqual([i["name"] for i in self.client.get(url, {"kind": "core"}).json()["items"]], ["Core one"])
        start = (self.today - 30 * DAY).isoformat()
        self.assertEqual(len(self.client.get(url, {"start": start}).json()["items"]), 1)
        self.assertEqual(self.client.get(url, {"kind": "bad"}).status_code, 400)
        self.assertEqual(self.client.get(url, {"end": "2026-13-01"}).status_code, 400)
        r = self.client.get(url, {"end": "0001-01-01"})
        self.assertEqual((r.status_code, r.json()["items"]), (200, []))
        item = self.client.get(url).json()["items"][0]
        self.assertEqual(set(item), {"id", "external_id", "name", "kind", "start", "end", "url", "description"})


class MarkerTests(Base):
    def setUp(self):
        super().setUp()
        t = self.today
        self.gsc_days(t - 60 * DAY, t - 3 * DAY)
        self.gsc_pages(CALC, t - 60 * DAY, t - 3 * DAY)
        self.gsc_pages(GUIDE, t - 60 * DAY, t - 3 * DAY)
        paths = [("/calculators/dog-walking-group", "Direct"), ("/guides/rates", "Direct")]
        Ga4SiteDay.objects.bulk_create([Ga4SiteDay(site=self.site, date=d, sessions=1, engaged=1, key_events=0,
                                                   revenue=0, users=1, views=1)
                                        for d in span(t - 60 * DAY, t - 2 * DAY)])
        Ga4PageDay.objects.bulk_create([Ga4PageDay(site=self.site, date=d, page=p, channel=c, sessions=1, engaged=1,
                                                   key_events=0, views=1)
                                        for d in span(t - 60 * DAY, t - 2 * DAY) for p, c in paths])
        self.calcs = ContentGroup.objects.create(site=self.site, name="Calculators",
                                                 rules=[{"field": "page", "op": "contains", "value": "/calculators/"}])
        self.guides = ContentGroup.objects.create(site=self.site, name="Guides",
                                                  rules=[{"field": "page", "op": "contains", "value": "/guides/"}])
        d = t - 10 * DAY
        mk = lambda **kw: Note.objects.create(site=self.site, date=d, **kw)  # noqa: E731
        self.n_site = mk(title="Site wide")
        self.n_calc = mk(title="Calc page", scope="pages", pages="/calculators/dog-walking-group")
        self.n_guide = mk(title="Guide page", scope="pages", pages=GUIDE)
        self.n_gcalc = mk(title="Calc group", scope="group", content_group=self.calcs)
        self.n_gguide = mk(title="Guide group", scope="group", content_group=self.guides)
        Note.objects.create(site=self.site, date=t - 200 * DAY, title="Too old")
        Note.objects.create(site=self.other, date=d, title="Other site")
        GoogleUpdate.objects.create(external_id="u1", name="Core", kind="core", start=t - 20 * DAY)
        GoogleUpdate.objects.create(external_id="u2", name="Old core", kind="core", start=t - 300 * DAY)

    def titles(self, **params):
        body = self.api("markers", **params).json()
        return sorted(n["title"] for n in body["notes"]), body["hidden_notes"]

    def test_no_filter_shows_all(self):
        body = self.api("markers").json()
        self.assertEqual(body["range"], {"start": (self.today - 30 * DAY).isoformat(),
                                         "end": (self.today - 3 * DAY).isoformat()})
        self.assertEqual([u["external_id"] for u in body["updates"]], ["u1"])
        self.assertEqual((len(body["notes"]), body["hidden_notes"], body["window"]), (5, 0, 56))
        n = next(n for n in body["notes"] if n["title"] == "Calc group")
        self.assertEqual((n["scope"], n["scope_label"]), ("group", "Calculators"))

    def test_page_filter(self):
        self.assertEqual(self.titles(f="page:equals:" + CALC), (["Calc group", "Calc page"], 3))
        self.assertEqual(self.titles(f="page:contains:/guides/"), (["Guide group", "Guide page"], 3))
        # query filters do not hide notes
        self.assertEqual(self.titles(f="query:contains:x")[1], 0)

    def test_group_filter(self):
        self.assertEqual(self.titles(f=f"group:{self.calcs.id}"), (["Calc group", "Calc page"], 3))
        both = ContentGroup.objects.create(site=self.site, name="All", rules=[
            {"field": "page", "op": "regex", "value": "/(guides|calculators)/"}])
        self.assertEqual(self.titles(f=f"group:{both.id}")[0],
                         ["Calc group", "Calc page", "Guide group", "Guide page"])

    def test_saved_filter_expands(self):
        sf = SavedFilter.objects.create(user=self.user, site=None, name="Guides",
                                        params="f=page%3Acontains%3A%2Fguides%2F&f=query%3Acontains%3Arates")
        self.assertEqual(self.titles(f=f"saved:{sf.id}")[0], ["Guide group", "Guide page"])

    def test_ga4_and_bing(self):
        self.assertEqual(self.titles(source="ga4", f="page:equals:/calculators/dog-walking-group"),
                         (["Calc group", "Calc page"], 3))
        BingSiteDay.objects.bulk_create([BingSiteDay(site=self.site, date=d, clicks=1, impressions=1)
                                         for d in span(self.today - 60 * DAY, self.today - 3 * DAY)])
        # no stored Bing pages for the group
        self.assertEqual(self.titles(source="bing", f="page:contains:/guides/"), (["Guide page"], 4))

    def test_errors(self):
        self.assertEqual(self.api("markers", f="group:999").status_code, 400)
        self.assertEqual(self.api("markers", f="group:999").json()["error"]["code"], "bad_state")
        self.assertEqual(self.api("markers", source="yahoo").status_code, 400)

    def test_note_visible_helper(self):
        rng = DateRange(self.today - 30 * DAY, self.today)
        f = tr._filter_objs("google", [f"group:{self.guides.id}"])
        self.assertTrue(tr.note_visible(self.site, self.n_guide, f, "google", rng))
        self.assertFalse(tr.note_visible(self.site, self.n_site, f, "google", rng))
        shown, hidden = tr.notes_in_range(self.site, rng.start, rng.end, f, "google")
        self.assertEqual((len(shown), hidden), (2, 3))


class TimelineTests(Base):
    def setUp(self):
        super().setUp()
        t = self.today
        self.d = t - 5 * DAY
        self.gsc_days(t - 200 * DAY, t - 3 * DAY)
        self.gsc_pages(CALC, t - 200 * DAY, t - 3 * DAY)
        self.note = Note.objects.create(site=self.site, date=self.d, title="New titles on calculators",
                                        description="Rewrote titles.", scope="pages", pages=CALC)
        self.old_note = Note.objects.create(site=self.site, date=t - 60 * DAY, title="Old note", description="")
        Note.objects.create(site=self.site, date=t - 120 * DAY, title="Out of range")
        self.upd = GoogleUpdate.objects.create(external_id="WLx", name="November core update", kind="core",
                                               start=self.d, description="Released.")
        self.own = Competitor.objects.create(site=self.site, name="Trail", domain=DOMAIN, is_own_site=True)
        self.rival = Competitor.objects.create(site=self.site, name="Rival", domain="rival.example")
        self.run = CheckRun.objects.create(competitor=self.own, started=timezone.now())
        self.rrun = CheckRun.objects.create(competitor=self.rival, started=timezone.now())

    def at(self, d, hour=12):
        return timezone.make_aware(datetime.combine(d, time(hour)))

    def change(self, comp, url, kind=Change.UPDATED, when=None, run=None, words=(10, 22), **kw):
        page, _ = MonitoredPage.objects.get_or_create(competitor=comp, url=url, defaults={"first_seen": timezone.now()})
        snaps = [Snapshot.objects.create(page=page, fetched_at=timezone.now(), http_status=200,
                                         main_text=" ".join(["w"] * n), content_hash=str(n)) for n in words]
        return Change.objects.create(competitor=comp, page=page, check_run=run or (self.run if comp.is_own_site
                                                                                    else self.rrun),
                                     kind=kind, detected_at=when or self.at(self.d), before=snaps[0], after=snaps[1],
                                     **kw)

    def get(self, **params):
        r = self.api("tracking_timeline", **params)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def ids(self, body):
        return [i["id"] for g in body["groups"] for i in g["items"]]

    def test_merge_order_and_groups(self):
        own = self.change(self.own, CALC, triage_summary="Added a note.", triage_label="meaningful")
        rival = self.change(self.rival, "https://rival.example/fees", kind=Change.STATUS_CHANGE,
                            detail={"status": [200, 301], "redirect_to": ["", "https://rival.example/new"]})
        body = self.get()
        self.assertEqual(body["counts"], {"all": 5, "notes": 2, "changes": 2, "links": 0, "updates": 1})
        self.assertEqual(self.ids(body), ["update:WLx", f"note:{self.note.id}", f"change:{rival.id}",
                                          f"change:{own.id}", f"note:{self.old_note.id}"])
        g = body["groups"][0]
        self.assertEqual((g["date"], g["count"]), (self.d.isoformat(), 4))
        upd, note, rv, ow = g["items"]
        self.assertEqual((upd["subtitle"], upd["kind"], upd["scope"]["label"]), ("Google update", "core", "All pages"))
        self.assertEqual(upd["test"]["state"], "waiting")
        self.assertEqual((note["note_id"], note["scope"]["kind"], note["scope"]["pages"]), (self.note.id, "pages",
                                                                                           [CALC]))
        self.assertEqual(note["test"]["dashboard_url"].count("page%3Aequals"), 1)
        self.assertEqual((ow["title"], ow["subtitle"], ow["description"]), ("/calculators/dog-walking-group",
                                                                            "Your site · Updated", "Added a note."))
        self.assertEqual(ow["change"]["words"], 12)
        self.assertEqual(ow["test"]["before"]["end"], self.d.isoformat())
        self.assertEqual(ow["url"], f"/s/{DOMAIN}/competitors/changes/{own.id}/")
        self.assertEqual((rv["subtitle"], rv["test"], rv["change"]["status"], rv["change"]["redirect_to"]),
                         ("Rival · Status change", None, 301, "https://rival.example/new"))
        self.assertEqual((body["window"], body["source"], body["metric"], body["query"]), (56, "google", "clicks", ""))
        self.assertEqual(body["range"]["end"], self.today.isoformat())

    def test_kind_search_and_counts(self):
        self.change(self.rival, "https://rival.example/fees", triage_summary="New fee table")
        self.assertEqual(self.ids(self.get(kind="updates")), ["update:WLx"])
        self.assertEqual(len(self.ids(self.get(kind="notes"))), 2)
        body = self.get(kind="changes", q="FEE")
        self.assertEqual((len(self.ids(body)), body["counts"]), (1, {"all": 1, "notes": 0, "changes": 1, "links": 0, "updates": 0}))
        self.assertEqual(self.get(q="rival.example")["counts"]["changes"], 1)
        self.assertEqual(self.get(q="dog-walking-group")["counts"]["notes"], 1)
        self.assertEqual(self.get(q="released")["counts"]["updates"], 1)
        self.assertEqual(self.get(range="custom", start=(self.today - 70 * DAY).isoformat(),
                                  end=(self.today - 50 * DAY).isoformat())["counts"]["all"], 1)
        self.assertEqual(self.get(range="12m")["counts"]["notes"], 3)

    def test_change_filters(self):
        self.change(self.rival, "https://rival.example/a", triage_label=Change.AUTOMATED)
        self.change(self.rival, "https://rival.example/b", kind=Change.NEW_PAGE, words=(0, 5))
        self.change(self.own, CALC, kind=Change.REMOVED)
        self.assertEqual(self.get()["counts"]["changes"], 2)
        self.assertEqual(self.get(auto="1")["counts"]["changes"], 3)
        self.assertEqual(self.get(changes="own")["counts"]["changes"], 1)
        self.assertEqual(self.get(ev="pages")["counts"]["changes"], 2)
        self.assertEqual(self.get(ev="content", auto="1")["counts"]["changes"], 1)
        self.assertEqual(self.get(ev="status")["counts"]["changes"], 0)

    def test_sitewide_group_once(self):
        for n in range(5):
            self.change(self.rival, f"https://rival.example/p{n}", sitewide_group="abc", triage_summary="Footer")
        later = self.change(self.rival, "https://rival.example/p9", sitewide_group="abc",
                            run=CheckRun.objects.create(competitor=self.rival, started=timezone.now()))
        body = self.get(kind="changes")
        items = [i for g in body["groups"] for i in g["items"]]
        self.assertEqual(len(items), 2)
        grp = next(i for i in items if i["change"]["pages"] == 5)
        self.assertEqual((grp["title"], len(grp["change"]["urls"]), grp["scope"]["label"], grp["change"]["words"]),
                         ("5 pages", 3, "5 pages", None))
        self.assertTrue(any(i["id"] == f"change:{later.id}" for i in items))
        self.assertEqual(self.get(q="p4")["counts"]["changes"], 1)

    def test_detected_local_date(self):
        tz_day = self.today - 20 * DAY
        c = self.change(self.rival, "https://rival.example/late", when=self.at(tz_day, 23))
        body = self.get(kind="changes")
        item = next(i for g in body["groups"] for i in g["items"] if i["id"] == f"change:{c.id}")
        self.assertEqual(item["date"], tz_day.isoformat())

    def test_page_filter_hides_notes_and_scopes_updates(self):
        body = self.get(f="page:contains:/guides/")
        self.assertEqual(body["counts"]["notes"], 0)
        upd = body["groups"][0]["items"][0]
        self.assertEqual((upd["scope"]["kind"], upd["scope"]["label"]), ("filter", "Page contains /guides/"))
        self.assertIn("f=page%3Acontains%3A%2Fguides%2F", upd["test"]["dashboard_url"])
        body = self.get(f="page:equals:" + CALC, win="7")
        self.assertEqual(body["counts"]["notes"], 1)
        g = ContentGroup.objects.create(site=self.site, name="Calcs", rules=[
            {"field": "page", "op": "contains", "value": "/calculators/"}])
        upd = self.get(f=f"group:{g.id}")["groups"][0]["items"][0]
        self.assertEqual(upd["scope"], {"kind": "group", "label": "Calcs", "pages": [], "group": {"id": g.id,
                                                                                                "name": "Calcs"}})
        self.assertEqual(self.api("tracking_timeline", f="group:999").status_code, 400)

    def test_tests_follow_src_m_win(self):
        Note.objects.create(site=self.site, date=self.today - 40 * DAY, title="Complete one")
        body = self.get(win="14", m="impressions", kind="notes")
        test = next(i["test"] for g in body["groups"] for i in g["items"] if i["title"] == "Complete one")
        self.assertEqual((test["state"], test["window"], test["metric"]), ("complete", 14, "impressions"))
        body = self.get(src="bing", kind="notes")
        self.assertEqual({i["test"]["message"] for g in body["groups"] for i in g["items"]},
                         {"No Bing data for this site yet."})

    def test_paging(self):
        for n in range(7):
            Note.objects.create(site=self.site, date=self.today - (n + 1) * DAY, title=f"N{n}")
        body = self.get(per="3", page="2")
        self.assertEqual((body["page"], body["pages"], len(self.ids(body))), (2, 4, 3))
        self.assertEqual(self.get(per="3", page="99")["page"], 4)
        self.assertEqual(sum(len(g["items"]) for g in self.get(per="500")["groups"]), 10)

    def test_empty_site(self):
        Note.objects.all().delete()
        GoogleUpdate.objects.all().delete()
        body = self.client.get(reverse("rt:api:tracking_timeline", args=["tentdesk.example"])).json()
        self.assertEqual((body["counts"]["all"], body["groups"], body["through"]), (0, [], None))


class MetaTests(Base):
    def test_meta(self):
        g = ContentGroup.objects.create(site=self.site, name="Calcs", priority=True, rules=[
            {"field": "page", "op": "contains", "value": "/calculators/"}])
        Competitor.objects.create(site=self.site, name="Trail", domain=DOMAIN, is_own_site=True)
        SavedFilter.objects.create(user=self.user, name="Pages", params="f=page%3Acontains%3A%2Fx")
        SavedFilter.objects.create(user=self.user, name="Queries", params="f=query%3Acontains%3Ax")
        self.gsc_days(self.today - 30 * DAY, self.today - 3 * DAY)
        body = self.api("tracking_meta", f=[f"group:{g.id}", "group:999", "query:contains:x"], win="28").json()
        self.assertEqual(body["query"], f"win=28&f=group%3A{g.id}&f=group%3A999")
        self.assertEqual([p["id"] for p in body["presets"]], list(tr.RANGES))
        self.assertEqual(body["presets"][1], {"id": "90d", "label": "90 days",
                                              "start": (self.today - 89 * DAY).isoformat(),
                                              "end": self.today.isoformat()})
        self.assertEqual((body["window"], body["site_window"], body["windows"]), (28, 56, [7, 14, 28, 42, 56, 90]))
        google = body["sources"][0]
        self.assertEqual((google["id"], google["connected"], google["through"], google["metrics"]),
                         ("google", True, (self.today - 3 * DAY).isoformat(), ["clicks", "impressions", "ctr",
                                                                               "position"]))
        self.assertEqual(body["sources"][1]["through"], None)
        self.assertEqual(body["groups"], [{"id": g.id, "name": "Calcs", "priority": True}])
        self.assertEqual(body["competitors"][0]["own_site"], True)
        self.assertEqual([(c["label"], c["error"]) for c in body["chips"]],
                         [("Calcs", None), ("Section 999", "Section not found.")])
        self.assertEqual([s["name"] for s in body["saved_filters"]], ["Pages"])
        self.assertIn(tr.ONLY_PAGES, body["warnings"])
        self.assertEqual(body["state"]["f"], [f"group:{g.id}", "group:999"])

from datetime import datetime, timedelta, timezone as dt_timezone
from io import StringIO
from unittest import mock

import requests
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from measure import crux, speed
from measure.models import SpeedRecord, SpeedSite

from .base import HOST, SiteMixin, wave

URL = "/api/s/shop.example/speed/"
KEY = "stand-in-key"
# from developer.chrome.com/docs/crux/history-api
PERIODS = [{"firstDate": {"year": 2022, "month": m, "day": d}, "lastDate": {"year": 2022, "month": n, "day": e}}
           for m, d, n, e in ((7, 10, 8, 6), (7, 17, 8, 13), (7, 24, 8, 20), (7, 31, 8, 27), (8, 7, 9, 3), (8, 14, 9, 10))]
HISTORY = {"record": {
    "key": {"origin": "https://web.dev"},
    "metrics": {
        "largest_contentful_paint": {
            "histogramTimeseries": [
                {"start": 0, "end": 2500, "densities": [0.9190, "NaN", 0.9194, 0.9195, 0.9183, 0.9187]},
                {"start": 2500, "end": 4000, "densities": [0.0521, "NaN", 0.0518, 0.0518, 0.0526, 0.0527]},
                {"start": 4000, "densities": [0.0288, "NaN", 0.0286, 0.0285, 0.0290, 0.0285]}],
            "percentilesTimeseries": {"p75s": [1362, None, 1344, 1356, 1366, 1377]}},
        "cumulative_layout_shift": {
            "histogramTimeseries": [
                {"start": "0.00", "end": "0.10", "densities": [0.6, "NaN", 0.6, 0.6, 0.6, 0.6]},
                {"start": "0.10", "end": "0.25", "densities": [0.3, "NaN", 0.3, 0.3, 0.3, 0.3]},
                {"start": "0.25", "densities": [0.1, "NaN", 0.1, 0.1, 0.1, 0.1]}],
            "percentilesTimeseries": {"p75s": ["0.12", None, "0.12", "0.12", "0.12", "0.12"]}}},
    "collectionPeriods": PERIODS}}
# from developer.chrome.com/docs/crux/api
DEVICES = {"record": {"metrics": {"form_factors": {"fractions": {"desktop": 0.0377, "tablet": 0.0288, "phone": 0.9335}}}}}
NONE = {"error": {"code": 404, "message": "chrome ux report data not found", "status": "NOT_FOUND"}}
BAD_KEY = {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.", "status": "INVALID_ARGUMENT"}}
BUSY = {"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}}


class Answer:
    def __init__(self, code, data):
        self.status_code, self.data = code, data

    def json(self):
        return self.data


class Google:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def __call__(self, url, json=None, headers=None, **kwargs):
        self.asked.append((url, json, headers))
        if self.answers:
            return self.answers.pop(0)
        if url.endswith("queryRecord"):
            return Answer(200, DEVICES)
        return Answer(404, NONE) if json.get("url", "").endswith("/quiet") else Answer(200, HISTORY)


class GoogleMixin:
    def setUp(self):
        super().setUp()
        self.google = Google()
        self.sleep = mock.Mock()
        for name, new in (("measure.crux.requests.post", lambda *a, **k: self.google(*a, **k)),
                          ("measure.crux.time.sleep", self.sleep), ("measure.speed.service.spawn", mock.Mock())):
            patch = mock.patch(name, new)
            patch.start()
            self.addCleanup(patch.stop)


@override_settings(CRUX_API_KEY=KEY)
class ClientTests(GoogleMixin, SimpleTestCase):
    def test_reads_the_documented_answer(self):
        weeks = crux.history({"origin": "https://web.dev"}, "PHONE")
        self.assertEqual([w["end"] for w in weeks], ["2022-08-06", "2022-08-20", "2022-08-27", "2022-09-03", "2022-09-10"])
        self.assertEqual(weeks[0]["lcp"], [1362, 0.919, 0.0521, 0.0288])
        self.assertEqual(weeks[0]["cls"], [0.12, 0.6, 0.3, 0.1])
        self.assertNotIn("inp", weeks[0])
        url, body, headers = self.google.asked[0]
        self.assertEqual(url, "https://chromeuxreport.googleapis.com/v1/records:queryHistoryRecord")
        self.assertEqual((body["origin"], body["formFactor"], body["collectionPeriodCount"]), ("https://web.dev", "PHONE", 40))
        self.assertNotIn(KEY, url)
        self.assertEqual(headers["X-Goog-Api-Key"], KEY)

    def test_share_of_devices(self):
        self.assertEqual(crux.split("https://web.dev"), {"phone": 0.9335, "desktop": 0.0377, "tablet": 0.0288})

    def test_no_data_is_not_a_failure(self):
        self.google = Google(Answer(404, NONE))
        self.assertEqual(crux.history({"url": f"{HOST}/quiet"}, "PHONE"), [])

    def test_wrong_key_stops_and_never_shows_it(self):
        self.google = Google(Answer(400, BAD_KEY))
        with self.assertRaises(crux.Refused) as caught:
            crux.history({"origin": HOST}, "PHONE")
        self.assertNotIn(KEY, str(caught.exception))

    def test_waits_when_google_is_busy(self):
        self.google = Google(Answer(429, BUSY), Answer(200, HISTORY))
        self.assertEqual(len(crux.history({"origin": HOST}, "PHONE")), 5)
        self.assertIn(mock.call(crux.WAIT), self.sleep.mock_calls)

    def test_no_answer_hides_the_address_and_key(self):
        def broken(*args, **kwargs):
            raise requests.ConnectionError(f"https://x/?key={KEY}")

        self.google = broken
        with self.assertLogs("measure.crux", "WARNING") as logs, self.assertRaises(crux.CruxError) as caught:
            crux.history({"origin": HOST}, "PHONE")
        self.assertNotIn(KEY, "".join(logs.output) + str(caught.exception))

    def test_stays_under_the_limit(self):
        with mock.patch("measure.crux.time.monotonic", return_value=100.0):
            pace = crux.Pace(120)
            for _ in range(4):
                pace.wait()
        self.assertEqual([c.args[0] for c in self.sleep.mock_calls], [0.5, 1.0, 1.5])
        self.assertLess(crux.PER_MINUTE, 150)

    def test_google_rules_for_passing(self):
        good, slow = [1000, 0.9, 0.05, 0.05], [5000, 0.2, 0.2, 0.6]
        self.assertTrue(crux.passes({"lcp": good, "cls": [0.1, 0.8, 0.1, 0.1]}))
        self.assertFalse(crux.passes({"lcp": slow, "cls": [0.1, 0.8, 0.1, 0.1]}))
        self.assertFalse(crux.passes({"lcp": good, "cls": [0.1, 0.8, 0.1, 0.1], "inp": [201, 0.7, 0.2, 0.1]}))
        self.assertIsNone(crux.passes({"lcp": good}))


@override_settings(CRUX_API_KEY=KEY)
class SpeedTests(GoogleMixin, SiteMixin, TestCase):
    def setUp(self):
        super().setUp()
        last = self.history(90, wave)
        self.page("/shoes", 28, last, clicks=2)
        self.page("/shoes", 28, last - timedelta(days=28), clicks=9)
        self.page("/hats", 56, last, clicks=5)
        self.page("/quiet", 56, last, clicks=1)

    def get(self, path="", **qs):
        return self.client.get(URL + path, qs)

    def test_check_keeps_site_and_pages(self):
        self.assertEqual(speed.check(self.site), 3)
        self.assertEqual(SpeedRecord.objects.count(), 8)
        # one split, eight histories
        self.assertEqual(len(self.google.asked), 9)
        got = self.get().json()
        self.assertEqual((got["origin"], got["split"]["phone"]), (HOST, 0.9335))
        self.assertEqual(got["site"]["now"]["lcp"]["p75"], 1377)
        self.assertEqual(got["site"]["now"]["cls"]["rate"], "middling")
        self.assertFalse(got["site"]["pass"])
        self.assertEqual(got["site"]["until"], "2022-09-10")

    def test_slow_pages_that_lose_clicks_come_first(self):
        speed.check(self.site)
        got = self.get().json()
        self.assertEqual([(p["label"], p["both"]) for p in got["pages"]], [("/shoes", True), ("/hats", False)])
        self.assertEqual([p["label"] for p in got["none"]], ["/quiet"])

    def test_desktop_is_its_own_list(self):
        speed.check(self.site)
        SpeedRecord.objects.filter(url=f"{HOST}/hats", device="DESKTOP").update(has_data=False, weeks=[])
        got = self.get(device="desktop").json()
        self.assertEqual({p["label"]: p["other"] for p in got["none"]}, {"/hats": True, "/quiet": False})
        self.assertEqual(self.get(device="tablet").status_code, 400)

    def test_one_page(self):
        speed.check(self.site)
        got = self.get("page/", url=f"{HOST}/shoes").json()
        self.assertEqual(got["devices"]["phone"]["series"]["lcp"][0][0], 1362)
        self.assertEqual(self.get("page/", url="https://other.example/").status_code, 404)

    def test_history_grows(self):
        speed.check(self.site)
        row = SpeedRecord.objects.get(url="", device="PHONE")
        row.weeks = [{"end": "2021-01-02", "lcp": [900, 1, 0, 0]}] + row.weeks[:2]
        row.save()
        speed.check(self.site)
        row.refresh_from_db()
        self.assertEqual([w["end"] for w in row.weeks][:2], ["2021-01-02", "2022-08-06"])
        self.assertEqual(len(row.weeks), 6)

    def test_pages_without_data_are_asked_less(self):
        speed.check(self.site)
        self.google = Google()
        speed.check(self.site)
        self.assertNotIn(f"{HOST}/quiet", [b.get("url") for _, b, _ in self.google.asked])

    def test_only_asked_sites_run(self):
        call_command("check_speed", stdout=StringIO())
        self.assertEqual(self.google.asked, [])
        self.client.post(f"{URL}check/")
        out = StringIO()
        call_command("check_speed", stdout=out)
        self.assertIn("shop.example: 3 pages", out.getvalue())
        asked = len(self.google.asked)
        SpeedSite.objects.update(checked=timezone.now() - timedelta(days=30))
        call_command("check_speed", stdout=StringIO())
        self.assertEqual(len(self.google.asked), asked)

    def test_new_numbers_after_monday(self):
        # 21 Dec 2026 is a Monday
        def new(now, checked):
            with mock.patch("measure.speed.timezone.now", return_value=now):
                return speed.has_new(checked)

        day = datetime(2026, 12, 21, tzinfo=dt_timezone.utc)
        self.assertTrue(new(day + timedelta(hours=7), day - timedelta(hours=1)))
        self.assertFalse(new(day + timedelta(hours=3), day - timedelta(hours=1)))
        self.assertFalse(new(day + timedelta(days=5), day + timedelta(hours=7)))
        self.assertTrue(new(day + timedelta(days=5), day - timedelta(days=5)))

    def test_the_button_comes_back(self):
        speed.check(self.site)
        self.assertFalse(self.get().json()["again"])
        SpeedSite.objects.update(checked=timezone.now() - timedelta(days=8))
        self.assertTrue(self.get().json()["again"])
        self.assertEqual(self.client.post(f"{URL}check/").status_code, 200)

    def test_wrong_key_keeps_old_numbers(self):
        speed.check(self.site)
        SpeedSite.objects.update(checked=timezone.now() - timedelta(days=8), asked=timezone.now())
        self.google = Google(Answer(400, BAD_KEY))
        with self.assertLogs("measure.speed", "WARNING"):
            call_command("check_speed", stdout=StringIO())
        got = self.get().json()
        self.assertEqual((got["error"], got["problem"], len(got["pages"])), (True, "", 2))

    def test_ask_now(self):
        self.assertTrue(self.client.post(f"{URL}check/").json()["waiting"])
        speed.service.spawn.assert_called_once_with(["check_speed"])
        self.assertTrue(self.get().json()["waiting"])
        speed.run()
        self.assertFalse(self.get().json()["waiting"])
        self.assertEqual(self.client.post(f"{URL}check/").status_code, 429)

    def test_viewer_cannot_ask(self):
        with mock.patch("tracker.access.can_edit", return_value=False):
            self.assertEqual(self.client.post(f"{URL}check/").status_code, 403)
        self.assertFalse(SpeedSite.objects.exists())

    @override_settings(CRUX_API_KEY="")
    def test_without_a_key(self):
        out = StringIO()
        call_command("check_speed", stdout=out)
        self.assertIn("nothing to do", out.getvalue())
        self.assertFalse(self.get().json()["on"])
        self.assertEqual(self.client.post(f"{URL}check/").status_code, 409)

    def test_someone_else_gets_nothing(self):
        speed.check(self.site)
        other = self.client_class()
        other.force_login(User.objects.create_user("stranger"))
        self.assertEqual(other.get(URL).status_code, 404)
        self.assertEqual(other.get(f"{URL}page/", {"url": f"{HOST}/shoes"}).status_code, 404)
        self.assertEqual(other.post(f"{URL}check/").status_code, 404)

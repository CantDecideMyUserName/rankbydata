import json
from datetime import date, timedelta
from unittest import mock

import requests
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from tracker import sync_clarity
from tracker.clarity import api as clarity_api
from tracker.mcp import auth
from tracker.models import BingConnection, ClarityConnection, ClarityDay, Portfolio, Site, SyncRun
from tracker.sources import clarity

User = get_user_model()
TOKEN = "eyJhbGciOi.clarity-secret.token123"
DOMAIN = "example.com"
DAY = date(2026, 12, 20)


def friction(percent, count, sessions, **echo):
    return {"sessionsCount": str(sessions), "sessionsWithMetricPercentage": percent,
            "sessionsWithoutMetricPercentage": 100 - percent, "pagesViews": "9", "subTotal": str(count), **echo}


def payload(rows, echo=None):
    # rows: key, sessions, rage percent, rage count
    def e(key):
        return {echo: key} if echo else {}

    return [
        {"metricName": "DeadClickCount", "information": [friction(10, 4, s, **e(k)) for k, s, _, _ in rows]},
        {"metricName": "RageClickCount", "information": [friction(p, c, s, **e(k)) for k, s, p, c in rows]},
        {"metricName": "ScrollDepth", "information": [{"averageScrollDepth": 50, **e(k)} for k, *_ in rows]},
        {"metricName": "Traffic", "information": [
            {"totalSessionCount": str(s), "totalBotSessionCount": "1", "distinctUserCount": str(s - 1),
             "pagesPerSessionPercentage": 1.5, **e(k)} for k, s, _, _ in rows]},
        {"metricName": "EngagementTime", "information": [
            {"totalTime": str(s * 60), "activeTime": str(s * 20), **e(k)} for k, s, _, _ in rows]},
        {"metricName": "PageTitle", "information": [{"name": "Home", "sessionsCount": "3"}]},
    ]


ANSWERS = {
    None: payload([("", 40, 5, 3)]),
    "URL": payload([(f"https://{DOMAIN}/a?gclid=1", 10, 0, 0), (f"https://{DOMAIN}/a", 20, 30, 9),
                    (f"https://{DOMAIN}/b", 10, 0, 0)], "Url"),
    "Device": payload([("Mobile", 30, 5, 3), ("PC", 10, 0, 0)], "Device"),
    "Country/Region": payload([("United Kingdom", 40, 5, 3)], "Country/Region"),
    "Source": payload([(None, 25, 5, 3), ("google", 15, 0, 0)], "Source"),
}


def reply(data, status=200):
    resp = mock.Mock(status_code=status)
    resp.json.return_value = data
    return resp


def fake_get(url, params=None, headers=None, **kwargs):
    return reply(ANSWERS[params.get("dimension1")])


def patched(**kwargs):
    return mock.patch("tracker.sources.clarity.requests.get", **(kwargs or {"side_effect": fake_get}))


class SourceTests(SimpleTestCase):
    def test_request(self):
        with patched() as get:
            clarity.fetch(TOKEN, "country")
        args, kwargs = get.call_args
        self.assertEqual(args, (clarity.URL,))
        self.assertEqual(kwargs["params"], {"numOfDays": 1, "dimension1": "Country/Region"})
        self.assertEqual(kwargs["headers"]["Authorization"], f"Bearer {TOKEN}")
        self.assertFalse(kwargs["allow_redirects"])

    def test_errors_never_show_the_token(self):
        cases = [(401, "did not accept"), (403, "did not accept"), (429, "limit of 10"), (500, "(500)")]
        for status, text in cases:
            with patched(return_value=reply({"detail": TOKEN}, status)), self.assertRaises(clarity.ClarityError) as c:
                clarity.fetch(TOKEN, "site")
            self.assertIn(text, str(c.exception))
            self.assertNotIn(TOKEN, str(c.exception))
        with patched(side_effect=requests.ConnectionError(TOKEN)), self.assertRaises(clarity.ClarityError) as c:
            clarity.fetch(TOKEN, "site")
        self.assertEqual(str(c.exception), "Could not reach Clarity (ConnectionError).")
        with patched(return_value=reply({"a": 1})), self.assertRaises(clarity.ClarityError):
            clarity.fetch(TOKEN, "site")

    def test_parse(self):
        row = clarity.parse(ANSWERS[None], "site")[""]
        self.assertEqual((row["sessions"], row["bots"], row["users"], row["scroll"]), (40, 1, 39, 50))
        self.assertEqual((row["total_time"], row["active_time"]), (2400, 800))
        self.assertEqual(row["friction"]["rage_clicks"], [5, 3, 40])
        for dim, key in (("url", f"https://{DOMAIN}/b"), ("device", "PC"), ("country", "United Kingdom"),
                         ("source", "")):
            self.assertIn(key, clarity.parse(ANSWERS[clarity.DIMS[dim]], dim))

    def test_parse_documented_names(self):
        data = [{"metricName": "Traffic", "information": [
            {"totalSessionCount": "9554", "totalBotSessionCount": "8369", "distantUserCount": "189733",
             "PagesPerSessionPercentage": 1.0931, "OS": "Other"}]},
                {"metricName": "Rage Click Count", "information": [friction(2.5, 7, 9554, OS="Other")]}]
        row = clarity.parse(data, "device")["Other"]
        self.assertEqual((row["users"], row["pages_per_session"]), (189733, 1.0931))
        self.assertEqual(row["friction"]["rage_clicks"], [2.5, 7, 9554])

    def test_unreadable_is_not_zero(self):
        with self.assertRaises(clarity.ClarityError):
            clarity.parse([{"metricName": "Renamed", "information": []}], "site")
        self.assertEqual(clarity.parse([], "site"), {"": {"friction": {}}})
        self.assertEqual(clarity.parse([], "url"), {})


class Base(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="Example", domain=DOMAIN)
        self.admin = User.objects.create_user("boss", password="pw-test-123", is_staff=True)
        self.client.force_login(self.admin)
        self.url = reverse("rt:api:clarity", args=[DOMAIN])
        self.conn_url = reverse("rt:api:clarity_connection", args=[DOMAIN])

    def connect(self, project="abc123xyz", token=TOKEN):
        return self.client.post(self.conn_url, json.dumps({"project_id": project, "token": token}),
                                content_type="application/json")

    def saved(self):
        from tracker.crypto import encrypt
        return ClarityConnection.objects.create(site=self.site, owner=self.admin, project_id="abc123xyz",
                                                secret=encrypt(TOKEN))


class ConnectTests(Base):
    def test_connect_checks_then_saves(self):
        with patched() as get, mock.patch.object(clarity_api, "_launch") as launch, \
                self.captureOnCommitCallbacks(execute=True):
            r = self.connect("https://clarity.microsoft.com/projects/view/ABC123xyz/dashboard?date=Last")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertNotIn(TOKEN, r.content.decode())
        self.assertEqual((get.call_count, launch.call_count), (1, 1))
        conn = ClarityConnection.objects.get()
        self.assertEqual((conn.project_id, conn.calls, conn.last_error), ("abc123xyz", 1, ""))
        self.assertNotIn(TOKEN, conn.secret)
        self.assertEqual(r.json()["connection"]["requests_left"], 9)
        with patched() as get, mock.patch.object(clarity_api.db, "close"):
            clarity_api._rest(self.site)
        self.assertEqual(get.call_count, 4)
        self.assertEqual(set(ClarityDay.objects.values_list("dim", flat=True)), set(clarity.DIMS))

    def test_bad_token_keeps_the_old_one(self):
        old = self.saved().secret
        with patched(return_value=reply(None, 403)):
            r = self.connect(token="wrong-token")
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (400, "clarity"))
        self.assertEqual(ClarityConnection.objects.get().secret, old)

    def test_bad_input_never_calls_clarity(self):
        with patched() as get:
            for project, token in (("", TOKEN), ("a b", TOKEN), (None, TOKEN), ("abc123", ""), ("abc123", "a b"),
                                   ("abc123", "x" * 5000), ("abc123", 5)):
                self.assertEqual(self.connect(project, token).status_code, 400)
        get.assert_not_called()

    def test_who_can_connect(self):
        owner = User.objects.create_user("owner", password="pw-test-123")
        viewer = User.objects.create_user("viewer", password="pw-test-123")
        stranger = User.objects.create_user("stranger", password="pw-test-123")
        self.site.bing_conn = BingConnection.objects.create(owner=owner, secret="x")
        self.site.save()
        shared = Portfolio.objects.create(name="Shared", owner=self.admin)
        shared.sites.add(self.site)
        shared.shared_with.add(viewer)
        self.saved()
        self.client.force_login(viewer)
        seen = self.client.get(self.url).json()
        self.assertFalse(seen["can_manage"])
        self.assertNotIn("requests_left", seen["connection"])
        self.assertEqual(self.connect().status_code, 403)
        self.assertEqual(self.client.delete(self.conn_url).status_code, 403)
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.delete(self.conn_url).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.client.force_login(owner)
        with patched(), mock.patch.object(clarity_api, "_launch"):
            self.assertEqual(self.connect().status_code, 201)
        self.assertEqual(self.client.delete(self.conn_url).status_code, 200)
        self.assertFalse(ClarityConnection.objects.exists())


class SyncTests(Base):
    def test_daily_sync_replaces_the_day(self):
        conn = self.saved()
        for _ in range(2):
            with patched() as get, mock.patch.object(sync_clarity, "snapshot_day", return_value=DAY):
                runs = sync_clarity.sync(self.site, log=lambda *a: None)
            self.assertEqual((get.call_count, [r.ok for r in runs]), (5, [True] * 5))
        self.assertEqual(ClarityDay.objects.filter(dim="site").count(), 1)
        self.assertEqual(ClarityDay.objects.count(), 1 + 3 + 2 + 1 + 2)
        conn.refresh_from_db()
        self.assertEqual((conn.calls, conn.last_error), (10, ""))
        with patched() as get:
            runs = sync_clarity.sync(self.site, log=lambda *a: None)
        get.assert_not_called()
        self.assertEqual((len(runs), runs[0].ok), (1, False))
        conn.refresh_from_db()
        self.assertIn("limit of 10", conn.last_error)

    def test_limit_starts_again_next_day(self):
        conn = self.saved()
        ClarityConnection.objects.update(calls=10, calls_day=sync_clarity.utc_today() - timedelta(days=1))
        with patched():
            sync_clarity.pull(conn, "site")
        conn.refresh_from_db()
        self.assertEqual((conn.calls, conn.calls_day), (1, sync_clarity.utc_today()))

    def test_the_timer_stops_before_the_daily_limit(self):
        # it runs 4 times a day
        conn = self.saved()
        with patched() as get:
            for _ in range(4):
                call_command("sync", site=[DOMAIN], source=["clarity"], stdout=mock.Mock())
        self.assertEqual(get.call_count, 10)
        self.assertFalse(SyncRun.objects.filter(source="clarity", ok=False).exists())
        conn.refresh_from_db()
        self.assertEqual((conn.calls, conn.last_error), (10, ""))

    def test_command(self):
        with mock.patch("tracker.management.commands.sync.fetch_google_updates.fetch_safely"):
            call_command("sync", source=["clarity"], stdout=mock.Mock())
        self.assertFalse(SyncRun.objects.exists())
        self.saved()
        with patched():
            call_command("sync", site=[DOMAIN], source=["clarity"], stdout=mock.Mock())
        self.assertEqual(SyncRun.objects.filter(source="clarity", ok=True).count(), 5)
        with patched(return_value=reply(None, 401)), self.assertRaises(SystemExit):
            call_command("sync", site=[DOMAIN], source=["clarity"], stdout=mock.Mock())
        self.assertIn("did not accept", ClarityConnection.objects.get().last_error)


class ReportTests(Base):
    def fill(self, day, conn, rows=None):
        for dim, name in clarity.DIMS.items():
            sync_clarity.store(conn, dim, clarity.parse(rows if rows and dim == "site" else ANSWERS[name], dim), day)

    def test_empty(self):
        data = self.client.get(self.url).json()
        self.assertEqual((data["has_data"], data["connection"], data["totals"], data["days"]), (False, None, None, []))

    def test_impossible_dates_do_not_crash(self):
        for start, end in (("0001-01-01", "9999-12-31"), ("0001-01-01", "0001-01-02")):
            r = self.client.get(self.url, {"start": start, "end": end})
            self.assertEqual(r.status_code, 200, start)

    def test_numbers(self):
        conn = self.saved()
        self.fill(DAY, conn)
        self.fill(DAY - timedelta(days=1), conn, payload([("", 60, 10, 12)]))
        data = self.client.get(self.url, {"range": "7d"}).json()
        t = data["totals"]
        self.assertEqual((t["sessions"], t["bots"], t["scroll_depth"], t["pages_per_session"]), (100, 2, 50.0, 1.5))
        # 40 at 5 percent, 60 at 10
        self.assertEqual(t["rage_clicks"], {"percent": 8.0, "count": 15})
        self.assertEqual((t["active_seconds"], t["total_seconds"]), (20.0, 60.0))
        self.assertEqual([d["date"] for d in data["days"]], ["2026-12-19", "2026-12-20"])
        pages = data["pages"]
        self.assertEqual(pages["count"], 2)
        self.assertEqual((pages["rows"][0]["label"], pages["rows"][0]["sessions"]), (f"https://{DOMAIN}/a", 60))
        self.assertEqual(pages["rows"][0]["rage_clicks"], {"percent": 20.0, "count": 18})
        self.assertEqual({r["label"]: r["sessions"] for r in data["devices"]["rows"]}, {"Mobile": 60, "PC": 20})
        self.assertIsNone(data["previous"])

    def test_compare_needs_the_same_number_of_days(self):
        conn = self.saved()
        for n in range(3):
            self.fill(DAY - timedelta(days=n), conn)
        one = self.client.get(self.url, {"range": "1d"}).json()
        self.assertEqual(one["previous"]["sessions"], 40)
        two = self.client.get(self.url, {"start": "2026-12-19", "end": "2026-12-20"}).json()
        self.assertEqual((two["range"]["stored_days"], two["compare"]["stored_days"], two["previous"]), (2, 1, None))

    def test_other_project_is_kept_apart(self):
        conn = self.saved()
        self.fill(DAY, conn)
        ClarityConnection.objects.update(project_id="other999")
        self.assertFalse(self.client.get(self.url).json()["has_data"])
        ClarityConnection.objects.all().delete()
        self.assertEqual(self.client.get(self.url).json()["totals"]["sessions"], 40)

    def test_bad_params(self):
        for params in ({"range": "custom"}, {"range": "9z"}, {"start": "x", "end": "2026-12-20"}):
            self.assertEqual(self.client.get(self.url, params).status_code, 400)

    def test_tool(self):
        self.fill(DAY, self.saved())
        _, raw = auth.new_key(self.admin, "k")
        msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "get_clarity_report", "arguments": {"domain": DOMAIN, "limit": 1}}}
        r = self.client.post(reverse("rt:mcp"), json.dumps(msg), content_type="application/json",
                             HTTP_AUTHORIZATION=f"Bearer {raw}")
        out = r.json()["result"]
        self.assertFalse(out["isError"], out)
        self.assertEqual(out["structuredContent"]["totals"]["sessions"], 40)
        self.assertEqual(len(out["structuredContent"]["devices"]["rows"]), 1)
        self.assertNotIn(TOKEN, r.content.decode())

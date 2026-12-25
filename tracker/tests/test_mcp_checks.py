import json
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from audit.models import Audit, Ignored
from audit.tests.base import HOME, AuditCase
from competitors.models import Competitor
from measure import speed
from measure.models import SpeedRecord, SpeedSite
from measure.tests.base import HOST, SiteMixin, wave
from measure.tests.test_speed import KEY, GoogleMixin
from tracker.mcp import auth, tools
from tracker.models import BingConnection, EmailPref, GscSiteDay, Site
from uptime import look
from uptime.models import Watch, WatchPerson
from uptime.tests.test_uptime import HOUR, MINUTE, Base as UptimeCase

READ = {"get_site_audit": {}, "list_audit_problems": {}, "get_page_speed": {}, "get_uptime": {}}
CHANGE = {"start_site_audit": {}, "set_audit_ignored": {"kind": "h1_none", "ignored": True}, "start_speed_check": {},
          "update_uptime_settings": {"on": True}}


class ToolMixin:
    def key(self, user, level="change", sites=()):
        self.raw = auth.new_key(user, "k", level=level, sites=sites)[1]

    def tool(self, name, **args):
        r = Client().post("/mcp/", json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                               "params": {"name": name, "arguments": args}}),
                          content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {self.raw}")
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["result"]

    def ok(self, name, **args):
        res = self.tool(name, **args)
        self.assertFalse(res["isError"], res)
        return res["structuredContent"]

    def err(self, name, **args):
        res = self.tool(name, **args)
        self.assertTrue(res["isError"], res)
        return res["content"][0]["text"]


class AuditToolTests(ToolMixin, AuditCase):
    def setUp(self):
        super().setUp()
        self.ann = User.objects.create_user("ann")
        self.site.bing_conn = BingConnection.objects.create(owner=self.ann, secret="x")
        self.site.save()
        self.key(self.ann)

    def audited(self):
        for path in ("/a", "/b"):
            self.page(path, headings=[["h2", "x"]])
        self.page("/c", title="")
        self.clicks("/b", clicks=7)
        self.audit()

    def test_not_watched_and_waiting(self):
        self.own.runs.all().delete()
        out = self.ok("get_site_audit", domain="mine.com")
        self.assertEqual((out["state"], out["running"]), ("waiting", None))
        self.own.delete()
        out = self.ok("get_site_audit", domain="mine.com")
        self.assertEqual(out["state"], "off")
        self.assertIn("monitor_own_site", out["next"])
        # an empty list would look good
        self.assertIn("no audit", self.err("list_audit_problems", domain="mine.com"))
        self.assertEqual(self.err("start_site_audit", domain="mine.com"), "Watch your site first.")
        self.spawn.assert_not_called()

    def test_the_audit(self):
        self.audited()
        out = self.ok("get_site_audit", domain="https://www.mine.com/")
        self.assertEqual((out["state"], out["pages"], out["pages_in_order"]), ("ready", 4, 3))
        self.assertEqual(out["problems"], {"critical": 0, "important": 1, "minor": 2})
        first = out["open"][0]
        self.assertEqual((first["kind"], first["pages"], first["clicks"]), ("h1_none", 2, 7))
        self.assertTrue(first["why"] and first["fix"] and first["title"])
        self.assertIn("alt_none", out["nothing_wrong"])
        self.assertTrue(all(c["reason"] for c in out["not_checked"]))
        self.assertEqual(out["ai_bots"], {"robots_txt": "unread"})
        self.assertEqual(out["clicks_from"]["end"], "2026-12-20")

    def test_bots_that_robots_txt_keeps_out(self):
        self.robots("User-agent: GPTBot\nDisallow: /\n")
        self.audit()
        bots = self.ok("get_site_audit", domain="mine.com")["ai_bots"]
        self.assertEqual([(b["name"], b["pages"], b["of"]) for b in bots["kept_out"]], [("GPTBot", 1, 1)])
        self.assertIn("ClaudeBot", bots["let_in"])

    def test_the_pages(self):
        self.audited()
        out = self.ok("list_audit_problems", domain="mine.com", kind="h1_none")
        self.assertEqual([r["page"] for r in out["rows"]], [f"{HOME}/b", f"{HOME}/a"])
        self.assertEqual(out["rows"][0]["found"], {"text": "1 smaller heading, no H1"})
        self.assertEqual((out["total_rows"], list(out["kinds"])), (2, ["h1_none"]))
        self.assertEqual(self.ok("list_audit_problems", domain="mine.com", level="important")["total_rows"], 1)
        self.assertEqual(self.ok("list_audit_problems", domain="mine.com", search="/c")["rows"][0]["kind"], "title_none")
        self.assertEqual(self.ok("list_audit_problems", domain="mine.com", show="fixed")["rows"], [])
        self.assertEqual(self.err("list_audit_problems", domain="mine.com", kind="x"), "Unknown check.")

    def test_more_rows_than_one_page(self):
        for n in range(60):
            self.page(f"/p{n}", headings=[["h2", "x"]])
        self.audit()
        ask = {"domain": "mine.com", "kind": "h1_none"}
        every = [r["page"] for r in self.ok("list_audit_problems", **ask)["rows"]]
        self.assertEqual((len(every), len(set(every))), (60, 60))
        cut = self.ok("list_audit_problems", **ask, limit=15, offset=45)
        self.assertEqual(([r["page"] for r in cut["rows"]], cut["total_rows"]), (every[45:], 60))
        self.assertEqual(self.ok("list_audit_problems", **ask, offset=100)["rows"], [])

    def test_no_clicks_is_not_zero_clicks(self):
        GscSiteDay.objects.all().delete()
        self.page("/a", headings=[["h2", "x"]])
        self.audit()
        for name, rows in (("get_site_audit", "open"), ("list_audit_problems", "rows")):
            out = self.ok(name, domain="mine.com")
            self.assertNotIn("clicks", out[rows][0], name)
            self.assertIn("no Google clicks", out["notes"][0], name)

    def test_ignore_and_undo(self):
        self.audited()
        ask, page = {"domain": "mine.com", "kind": "h1_none"}, f"{HOME}/a"
        count = lambda **a: self.ok("list_audit_problems", **ask, **a)["total_rows"]  # noqa: E731
        self.assertTrue(self.ok("set_audit_ignored", **ask, page=page, ignored=True)["ignored"])
        self.assertEqual((count(), count(show="ignored"), Ignored.objects.get().by), (1, 1, self.ann))
        self.assertFalse(self.ok("set_audit_ignored", **ask, page=page, ignored=False)["ignored"])
        self.assertEqual(count(), 2)
        self.ok("set_audit_ignored", **ask, ignored=True)
        self.assertEqual(self.ok("get_site_audit", domain="mine.com")["ignored_for_the_whole_site"], ["h1_none"])
        self.assertIn("whole site", self.ok("list_audit_problems", **ask)["notes"][0])
        still = self.ok("set_audit_ignored", **ask, page=page, ignored=False)
        self.assertTrue(still["ignored"])
        self.assertIn("without page", still["note"])
        self.ok("set_audit_ignored", **ask, ignored=False)
        self.assertEqual(count(), 2)
        self.assertEqual(self.err("set_audit_ignored", **ask, page=f"{HOME}/zz", ignored=True), "Page not found.")
        self.assertEqual(self.err("set_audit_ignored", domain="mine.com", kind="x", ignored=True), "Unknown check.")
        self.assertFalse(Ignored.objects.exists())

    def test_check_now(self):
        with mock.patch("competitors.jobs.check_competitor") as go:
            self.assertTrue(self.ok("start_site_audit", domain="mine.com")["started"])
        go.assert_called_once_with(self.own)
        with mock.patch("competitors.jobs.is_pending", return_value=True):
            self.assertEqual(self.err("start_site_audit", domain="mine.com"), "A check is already running.")


@override_settings(CRUX_API_KEY=KEY)
class SpeedToolTests(ToolMixin, GoogleMixin, SiteMixin, TestCase):
    def setUp(self):
        super().setUp()
        last = self.history(90, wave)
        self.page("/shoes", 28, last, clicks=2)
        self.page("/shoes", 28, last - timedelta(days=28), clicks=9)
        self.page("/hats", 56, last, clicks=5)
        self.page("/quiet", 56, last, clicks=1)
        self.key(self.me)

    def speed(self, **args):
        return self.ok("get_page_speed", domain="shop.example", **args)

    def test_before_the_first_check(self):
        out = self.speed()
        self.assertEqual((out["checked"], out["site"]["numbers"], out["pages"]), (None, None, []))
        self.assertIn("start_speed_check", out["notes"][0])

    def test_site_and_pages(self):
        speed.check(self.site)
        out = self.speed(weeks=2)
        site = out["site"]
        self.assertEqual((site["until"], site["passes"]), ("2022-09-10", False))
        self.assertEqual(site["numbers"]["lcp"], {"p75": 1377, "rate": "good", "before": 1362, "good": 0.9187,
                                                  "middling": 0.0527, "slow": 0.0285})
        self.assertEqual(site["weeks"], [{"end": "2022-09-03", "lcp": 1366, "cls": 0.12},
                                         {"end": "2022-09-10", "lcp": 1377, "cls": 0.12}])
        self.assertEqual(out["limits"]["cls"], {"good_up_to": 0.1, "slow_above": 0.25})
        self.assertEqual([(p["page"], p["slow_and_losing_clicks"]) for p in out["pages"]],
                         [(f"{HOST}/shoes", True), (f"{HOST}/hats", False)])
        self.assertEqual(out["pages"][0]["numbers"]["cls"], {"p75": 0.12, "rate": "middling", "before": 0.12})
        self.assertEqual([p["page"] for p in out["pages_without_numbers"]], [f"{HOST}/quiet"])
        few = self.speed(limit=1, weeks=0)
        self.assertEqual((len(few["pages"]), few["total_pages"], few["site"]["weeks"]), (1, 2, []))

    def test_one_page_on_both_devices(self):
        speed.check(self.site)
        SpeedRecord.objects.filter(url=f"{HOST}/hats", device="DESKTOP").update(has_data=False, weeks=[])
        out = self.speed(page=f"{HOST}/hats")
        self.assertEqual(out["devices"]["phone"]["numbers"]["lcp"]["p75"], 1377)
        self.assertEqual(out["devices"]["desktop"], {"until": None, "passes": None, "numbers": None, "weeks": []})
        self.assertEqual(self.speed(device="desktop")["pages_without_numbers"][0],
                         {"page": f"{HOST}/hats", "clicks": 140, "on_the_other_device": True})
        self.assertEqual(self.err("get_page_speed", domain="shop.example", page=f"{HOST}/other"),
                         "This page was not checked.")

    def test_a_failed_check_hides_why(self):
        speed.check(self.site)
        SpeedSite.objects.update(error="Google refused the key (400).")
        out = self.speed()
        self.assertIn("did not finish", out["notes"][0])
        self.assertNotIn("refused", json.dumps(out))

    def test_ask_now_once_a_day(self):
        ask = lambda: self.tool("start_speed_check", domain="shop.example")  # noqa: E731
        self.assertTrue(ask()["structuredContent"]["waiting"])
        speed.service.spawn.assert_called_once_with(["check_speed"])
        self.assertIn("being asked now", self.speed()["notes"][0])
        speed.run()
        self.assertIn("Checked in the last day.", ask()["content"][0]["text"])
        self.assertEqual(speed.service.spawn.call_count, 1)

    @override_settings(CRUX_API_KEY="")
    def test_switched_off_here(self):
        self.assertEqual(self.speed()["notes"], ["Speed numbers are not switched on here."])
        self.assertEqual(self.err("start_speed_check", domain="shop.example"), "Speed numbers are not switched on here.")
        self.assertFalse(SpeedSite.objects.exists())


class UptimeToolTests(ToolMixin, UptimeCase):
    def setUp(self):
        super().setUp()
        self.owner = User.objects.create_user("walker@example.com", email="walker@example.com")
        self.site.bing_conn = BingConnection.objects.create(owner=self.owner, secret="x")
        self.site.save()
        self.key(self.owner)

    def up(self):
        return self.ok("get_uptime", domain="mine.com")

    def put(self, **args):
        return self.ok("update_uptime_settings", domain="mine.com", **args)

    def test_whole_way(self):
        out = self.up()
        self.assertEqual((out["on"], out["emails_to_me"], Watch.objects.count()), (False, False, 0))
        self.assertIn("update_uptime_settings", out["next"])
        out = self.put(on=True)
        self.assertEqual((out["on"], out["emails_to_me"], out["state"]), (True, True, None))
        self.assertEqual(out["notes"], ["The first check can take a few minutes."])
        self.spawn.assert_called_with(["watch_sites", "--site", "mine.com"])
        self.run_all()
        out = self.up()
        self.assertEqual((out["state"], out["last_30_days"], out["times_down"]), ("up", {"checks": 1, "answered": 1}, 0))
        self.assertEqual((out["certificate"]["days_left"], out["certificate"]["from"]), (60, "A maker"))
        self.assertEqual((out["registration"]["name"], out["registration"]["days_left"]), ("mine.com", 158))
        self.assertNotIn("walker@example.com", json.dumps(out))
        self.now += 6 * HOUR
        self.assertIn("not checked lately", self.up()["notes"][0])
        self.lost()
        self.run_all()
        out = self.up()
        self.assertEqual((out["state"], out["reason"], out["checks"]), ("down", look.NO_CONNECTION, "every 15 minutes"))
        self.assertEqual((out["times_down"], out["last_times_down"][0]["end"]), (1, None))
        self.assertFalse(self.put(on=False)["on"])

    def test_emails_only(self):
        self.put(on=True)
        self.assertFalse(self.put(emails_to_me=False)["emails_to_me"])
        self.assertTrue(Watch.objects.get().on)
        EmailPref.objects.create(user=self.owner, mode="none")
        self.assertTrue(self.put(emails_to_me=True)["emails_to_me"])
        self.assertFalse(EmailPref.objects.get(user=self.owner).wants("drop_alerts"))
        self.assertEqual([p.user for p in WatchPerson.objects.all()], [self.owner])

    def test_one_failed_check_is_not_down(self):
        self.put(on=True)
        self.run_all()
        Watch.objects.update(failed=self.now, checked=self.now)
        out = self.up()
        self.assertEqual(out["state"], "up")
        self.assertIn("A second check decides", out["notes"][0])

    def test_bad_input_and_too_often(self):
        self.assertIn("Send on", self.err("update_uptime_settings", domain="mine.com"))
        self.assertIn("must be boolean", self.err("update_uptime_settings", domain="mine.com", on="yes"))
        with mock.patch("dash.api.uptime.too_many", return_value=True):
            self.assertIn("many times", self.err("update_uptime_settings", domain="mine.com", on=True))
        self.assertFalse(Watch.objects.exists())


class WhoMayTests(ToolMixin, TestCase):
    def setUp(self):
        spawn = mock.patch("tracker.connections.service.spawn")
        self.spawn = spawn.start()
        self.addCleanup(spawn.stop)
        self.ann, self.bob = (User.objects.create_user(name) for name in ("ann", "bob"))
        self.one, self.two = self.site("one.com", self.ann), self.site("two.com", self.ann)
        self.site("other.com", self.bob)

    def site(self, domain, user):
        conn, _ = BingConnection.objects.get_or_create(owner=user, defaults={"secret": "x"})
        site = Site.objects.create(name=domain, domain=domain, bing_conn=conn)
        Competitor.objects.create(site=site, name=domain, domain=domain, is_own_site=True)
        Audit.objects.create(site=site, check_run=1, pages_read=timezone.now(), finished=timezone.now())
        return site

    def assertNothingDone(self):
        self.spawn.assert_not_called()
        self.assertEqual([m.objects.count() for m in (Ignored, SpeedSite, Watch, WatchPerson)], [0, 0, 0, 0])

    def test_someone_elses_site(self):
        self.key(self.ann)
        for name, args in {**READ, **CHANGE}.items():
            for domain in ("other.com", "nowhere.com"):
                self.assertEqual(self.err(name, domain=domain, **args),
                                 f"Site not found: {domain}. Call get_sites for domains.", name)
        self.assertNothingDone()

    def test_a_key_for_another_site(self):
        self.key(self.ann, sites=[self.two])
        for name, args in {**READ, **CHANGE}.items():
            self.assertIn("Site not found: one.com.", self.err(name, domain="one.com", **args), name)
        for name, args in READ.items():
            self.ok(name, domain="two.com", **args)
        self.assertNothingDone()

    def test_a_read_key_changes_nothing(self):
        self.key(self.ann, "read")
        for name, args in CHANGE.items():
            self.assertEqual(self.err(name, domain="one.com", **args), tools.READ_ONLY, name)
        for name, args in READ.items():
            self.ok(name, domain="one.com", **args)
        self.assertNothingDone()

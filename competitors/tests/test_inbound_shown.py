import csv
import io
import json
from datetime import timedelta

from django.contrib.auth.models import User
from django.core import mail
from django.test import Client, override_settings
from django.utils import timezone

from competitors.models import Change
from indexnow import engine
from indexnow.models import IndexNow
from tracker.analytics.tracking import that_count
from tracker.mcp import auth
from tracker.models import GscPageDay, GscSiteDay
from tracker.notify import page_alerts
from tracker.notify.models import PageAlert, PageAlertSetting
from tracker.tests.test_page_alerts import APP

from .test_inbound import HOME, Nights, page


class Shown(Nights):
    def setUp(self):
        super().setUp()
        self.site_of(6, "/pricing")
        self.pages["/pricing"] = page("Pricing", "/")
        self.read()

    def lose(self, n, first=0):
        for i in range(first, first + n):
            self.pages[f"/p{i}"] = page(f"Page /p{i}", "/")
        self.next_day()
        return self.told()["/pricing"]

    def get(self, path, code=200, **data):
        r = self.client.get(f"/api/s/mine.com/{path}", data)
        self.assertEqual(r.status_code, code, r.content[:300])
        return r.json()


class FeedTests(Shown):
    def test_list_and_detail(self):
        change = self.lose(2)
        got = self.get("competitors/changes/", type="links", status="all")
        self.assertEqual((got["total"], got["rows"][0]["summary"], got["rows"][0]["links"], got["rows"][0]["what"]),
                         (1, "Lost 2 internal links (7 to 5)", {"lost": 2, "gained": 0, "before": 7, "after": 5}, []))
        self.assertNotIn("links", {r["kind"] for r in self.get("competitors/changes/", type="updated", status="all")["rows"]})
        one = self.get(f"competitors/changes/{change.pk}/")
        self.assertEqual([(f["name"], f["minus"], f["plus"], [(r["t"], r["text"]) for r in f["rows"]]) for f in one["fields"]],
                         [("inbound", 2, 0, [("del", f"To /pricing -> {HOME}/p0"), ("del", f"To /pricing -> {HOME}/p1")])])

    def test_download(self):
        self.lose(2)
        r = self.client.get("/api/s/mine.com/competitors/changes.csv", {"type": "links", "status": "all"})
        rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
        self.assertEqual([(x["Page"], x["Change"], x["Links before"], x["Links after"], x["Links lost"], x["Links gained"],
                           x["Lost on"], x["Gained on"]) for x in rows],
                         [(f"{HOME}/pricing", "Internal links", "7", "5", "2", "0", f"{HOME}/p0\n{HOME}/p1", "")])

    def test_strangers_see_nothing(self):
        change = self.lose(2)
        self.client.logout()
        self.client.force_login(User.objects.create_user("stranger"))
        for path in (f"changes/{change.pk}/", "changes/", "changes.csv", "changes/999999/"):
            with self.subTest(path):
                r = self.client.get(f"/api/s/mine.com/competitors/{path}")
                self.assertEqual((r.status_code, r.json()), (404, self.client.get("/api/s/nobody.com/competitors/").json()))


class EffectTests(Shown):
    def test_timeline_has_its_own_filter(self):
        change = self.lose(2)
        body = self.get("tracking/timeline/")
        # two pages edited, one lost links
        self.assertEqual((body["counts"]["changes"], body["counts"]["links"]), (2, 1))
        (item,) = [i for g in self.get("tracking/timeline/", kind="links")["groups"] for i in g["items"]]
        self.assertEqual((item["id"], item["kind"], item["title"], item["description"], item["change"]["links"]),
                         (f"change:{change.pk}", "links", "/pricing", "Lost 2 internal links (7 to 5)",
                          {"lost": 2, "gained": 0, "before": 7, "after": 5}))
        self.assertIsNotNone(item["test"])
        kinds = {i["kind"] for g in self.get("tracking/timeline/", kind="changes")["groups"] for i in g["items"]}
        self.assertNotIn("links", kinds)

    def test_results_by_month_start_when_seen(self):
        change = self.lose(2)
        day = timezone.localdate(change.detected_at)
        GscSiteDay.objects.create(site=self.site, date=day, clicks=5, impressions=50, position=4)
        for n in range(-30, 1):
            GscPageDay.objects.create(site=self.site, date=day + timedelta(days=n), page=f"{HOME}/pricing", clicks=9,
                                      impressions=90, position=4)
        rows = self.get("tracking/results/", kind="links")["rows"]
        self.assertEqual([(r["item"]["id"], r["start"], r["recrawl"]) for r in rows], [(f"change:{change.pk}", day.isoformat(), None)])
        self.assertNotIn(f"change:{change.pk}", [r["item"]["id"] for r in self.get("tracking/results/", kind="changes")["rows"]])
        self.assertEqual(self.get("tracking/impact/", change=change.pk)["start"], day.isoformat())

    def test_only_big_ones_count_beside_other_changes(self):
        small, big = self.lose(2), self.lose(3, first=2)
        self.assertEqual((small.severity, big.severity), (Change.MINOR, Change.IMPORTANT))
        self.assertEqual(list(that_count(Change.objects.filter(kind=Change.LINKS))), [big])

    def test_not_sent_to_search_engines(self):
        row = IndexNow.objects.create(site=self.site, key="k" * 32, on=True, since=self.begin)
        self.lose(2)
        self.assertEqual(sorted(engine._news(row, self.begin)), [f"{HOME}/p0", f"{HOME}/p1"])


@override_settings(**APP)
class AlertTests(Shown):
    def on(self, level):
        user = User.objects.get(username="owner")
        user.email = "owner@example.com"
        user.save()
        s = page_alerts.save_setting(user, self.site, {"enabled": True, "level": level})
        PageAlertSetting.objects.filter(pk=s.pk).update(since=self.begin)

    def test_small_loss_is_never_an_email(self):
        self.on("all")
        self.pages["/other"] = page("Other", "/", "/pricing")
        self.pages["/"] = page("Home", *(f"/p{i}" for i in range(6)), "/pricing", "/other")
        self.next_day()
        PageAlert.objects.all().delete()
        mail.outbox.clear()
        change = self.told()["/pricing"]
        Change.objects.exclude(pk=change.pk).delete()
        page_alerts.after_run(change.check_run)
        alert = PageAlert.objects.get()
        self.assertEqual((alert.title, alert.by_email, alert.emailed_at, mail.outbox),
                         ("Internal links to 1 page of mine.com changed", False, None, []))
        self.assertTrue(page_alerts.quiet(alert))

    def test_small_loss_is_left_out_of_important_alerts(self):
        self.on("important")
        change = self.lose(2)
        self.assertFalse(PageAlert.objects.filter(items__change=change).exists())

    def test_big_loss_is_told(self):
        self.on("important")
        mail.outbox.clear()
        change = self.lose(4)
        self.assertEqual(change.severity, Change.IMPORTANT)
        PageAlert.objects.all().delete()
        mail.outbox.clear()
        Change.objects.exclude(pk=change.pk).delete()
        page_alerts.after_run(change.check_run)
        (sent,) = mail.outbox
        self.assertEqual(sent.subject, "1 page of mine.com lost internal links")
        self.assertIn("/pricing: Lost 4 internal links (7 to 3)", sent.body)
        self.assertFalse(page_alerts.quiet(PageAlert.objects.get()))


class McpTests(Shown):
    def setUp(self):
        super().setUp()
        _, self.key = auth.new_key(User.objects.get(username="owner"), "Reader")

    def tool(self, name, **args):
        r = Client().post("/mcp/", json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                               "params": {"name": name, "arguments": {"domain": "mine.com", **args}}}),
                          content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {self.key}")
        result = r.json()["result"]
        self.assertFalse(result["isError"], result)
        return result["structuredContent"]

    def test_lists_and_opens_them(self):
        change, numbers = self.lose(2), {"lost": 2, "gained": 0, "before": 7, "after": 5}
        got = self.tool("list_competitor_changes", type="links", status="all")
        self.assertEqual([(c["id"], c["links"], c["summary"]) for c in got["changes"]],
                         [(change.pk, numbers, "Lost 2 internal links (7 to 5)")])
        one = self.tool("get_competitor_change", change_id=change.pk)
        self.assertEqual([r["text"] for r in one["fields"][0]["rows"]], [f"To /pricing -> {HOME}/p0", f"To /pricing -> {HOME}/p1"])
        line = self.tool("get_site_timeline", kinds=["internal_links"])
        self.assertEqual([(i["id"], i["change"]["links"]) for i in line["items"]], [(f"change:{change.pk}", numbers)])
        edits = self.tool("get_site_timeline", kinds=["content_changes", "notes"])
        self.assertEqual({i["kind"] for i in edits["items"]}, {"updated"})

import json
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.test import Client, TestCase, override_settings

from editor.models import Draft, Version
from editor.tests.base import HOME, EditorCase
from reports import schedules
from reports.models import ReportDelivery, ReportHold, ReportReader, ReportSchedule
from reports.tests.base import SHOP, TEA, Base as ReportCase
from tracker.mcp import auth, tools
from tracker.models import BingConnection, McpCall, Site

ON = {"EMAIL_HOST": "mail.example", "DEFAULT_FROM_EMAIL": "Rank by Data <hello@rankbydata.example>",
      "REPORTS_FROM_EMAIL": "reports@send.example"}
ANNA, BEN = "anna@client.example", "ben@client.example"
OTHERS = "mine-too.example"


class Calls:
    # raw keys: read, change, elsewhere
    def keys(self, user, elsewhere):
        self.read = auth.new_key(user, "r")[1]
        self.change = auth.new_key(user, "c", level="change")[1]
        self.elsewhere = auth.new_key(user, "e", level="change", sites=[elsewhere])[1]

    def no_jobs(self):
        spawn = mock.patch.object(schedules.service, "spawn")
        self.spawn = spawn.start()
        self.addCleanup(spawn.stop)

    def call(self, name, /, raw=None, **args):
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
        res = Client().post("/mcp/", json.dumps(body), content_type="application/json",
                            HTTP_AUTHORIZATION=f"Bearer {raw or self.change}")
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()["result"]

    def ok(self, name, /, **args):
        out = self.call(name, **args)
        self.assertFalse(out["isError"], out)
        return out["structuredContent"]

    def err(self, name, /, **args):
        out = self.call(name, **args)
        self.assertTrue(out["isError"], out)
        return out["content"][0]["text"]

    def shut(self, domain, asks, theirs):
        for name, args in asks.items():
            for raw, where in ((self.elsewhere, domain), (self.change, theirs), (self.change, "nowhere.example")):
                self.assertIn("Site not found", self.err(name, raw=raw, domain=where, **args), name)
            if tools.TOOLS[name]["write"]:
                self.assertEqual(self.err(name, raw=self.read, domain=domain, **args), tools.READ_ONLY, name)


class EditorToolTests(Calls, EditorCase):
    def setUp(self):
        super().setUp()
        self.ann = User.objects.create_user("ann", password="not-used-123")
        conn = BingConnection.objects.create(owner=self.ann, secret="x")
        self.site.bing_conn = conn
        self.site.save()
        second = Site.objects.create(domain=OTHERS, bing_conn=conn, bing_site_url="x")
        Site.objects.create(domain="bobs.example", bing_site_url="x",
                            bing_conn=BingConnection.objects.create(owner=User.objects.create_user("bob"), secret="x"))
        self.keys(self.ann, second)
        self.where = {"domain": "mine.com"}
        self.sheds = f"{HOME}/sheds"

    def test_who_may_call_them(self):
        self.shut("mine.com", {
            "list_editor_pages": {}, "get_editor_page": {"page": self.sheds}, "create_draft": {"query": "x"},
            "update_draft": {"id": 1, "rev": 1, "title": "x"}, "restore_draft": {"id": 1, "version": "1"},
            "delete_draft": {"id": 1}}, "bobs.example")
        self.assertFalse(Draft.objects.exists())

    def test_list(self):
        out = self.ok("list_editor_pages", raw=self.read, **self.where)
        web = self.client
        web.force_login(self.ann)
        page = web.get("/api/s/mine.com/editor/").json()
        self.assertEqual([r["page"] for r in out["rows"]], [r["page"] for r in page["rows"]])
        self.assertEqual((out["rows"][0]["page"], out["rows"][0]["queries_missed"]), (f"{HOME}/roofs", 1))
        self.assertEqual((out["drafts"], out["total_rows"]), ([], page["total"]))
        self.assertNotIn("notes", out)
        self.assertEqual([r["page"] for r in self.ok("list_editor_pages", search="SHEDS IN", **self.where)["rows"]], [self.sheds])
        made = self.ok("create_draft", page=self.sheds, **self.where)["draft"]
        self.assertEqual([d["id"] for d in self.ok("list_editor_pages", **self.where)["drafts"]], [made["id"]])
        self.own.delete()
        out = self.ok("list_editor_pages", **self.where)
        self.assertEqual((out["rows"], out["notes"]), ([], ["The pages of this site are not read yet. monitor_own_site "
                                                            "starts that, then they are read once a day."]))

    def test_the_facts_of_a_page(self):
        out = self.ok("get_editor_page", raw=self.read, page=self.sheds, **self.where)
        self.assertEqual((out["title"], out["draft"], out["live"]["title"]), ("Sheds in the rain", None, "Sheds in the rain"))
        self.assertIn("<h2>Which size</h2>", out["html"])
        rows = {r["query"]: r for r in out["queries"]}
        self.assertEqual((rows["dry shed"]["missing"], rows["metal shed"]["missing"]), ([], ["metal"]))
        self.assertEqual((rows["metal shed"]["impressions"], rows["metal shed"]["position"]), (500, 9))
        asked = {r["query"]: r["answered_in"] for r in out["questions"]}
        self.assertEqual(asked["how to anchor a shed"], "")
        self.assertEqual([r["page"] for r in out["other_pages"]], [f"{HOME}/roofs"])
        self.assertEqual(out["counts"]["queries"], len(out["queries"]))
        self.assertNotIn("html", self.ok("get_editor_page", page=self.sheds, text=False, **self.where))
        self.assertFalse(Draft.objects.exists())

    def test_a_page_that_does_not_exist_yet(self):
        out = self.ok("get_editor_page", query="metal shed", **self.where)
        self.assertEqual((out["query"], out["page"], out["html"]), ("metal shed", "", ""))
        self.assertIn(f"{HOME}/roofs", [r["page"] for r in out["other_pages"]])
        self.assertNotIn("live", out)

    def test_what_to_open(self):
        self.assertEqual(self.err("get_editor_page", page="https://other.com/", **self.where), "Page not found.")
        self.assertEqual(self.err("get_editor_page", draft_id=999, **self.where), "Draft not found.")
        for args in ({}, {"page": self.sheds, "query": "x"}):
            self.assertEqual(self.err("get_editor_page", **args, **self.where), "Send one of draft_id, page, query.")
            self.assertEqual(self.err("create_draft", **args, **self.where), "Send one of page, query.")

    def test_create(self):
        out = self.ok("create_draft", page=self.sheds, title="New title", **self.where)
        draft = Draft.objects.get()
        self.assertEqual((draft.pk, draft.by, draft.title, draft.description),
                         (out["draft"]["id"], self.ann, "New title", "All about dry sheds."))
        self.assertIn("<h2>Which size</h2>", draft.html)
        self.assertEqual(out["missing"]["metal shed"], ["metal"])
        self.assertIn(f"has a draft already, id {draft.pk}.", self.err("create_draft", page=self.sheds, **self.where))
        self.assertEqual(self.ok("get_editor_page", page=self.sheds, **self.where)["saved_draft_id"], draft.pk)
        out = self.ok("create_draft", query="metal shed", html="<h1 onclick=x>Metal</h1><script>x</script><p>[ADD: price]</p>",
                      **self.where)
        self.assertEqual(Draft.objects.get(pk=out["draft"]["id"]).html, "<h1>Metal</h1>\n<p>[ADD: price]</p>")
        self.assertEqual(out["counts"]["add_marks_left"], 1)
        self.assertIn("under 300", self.err("create_draft", query="a", title="x" * 301, **self.where))

    def test_update_keeps_a_way_back(self):
        made = self.ok("create_draft", query="metal shed", html="<p>First</p>", **self.where)["draft"]
        where = {**self.where, "id": made["id"]}
        out = self.ok("update_draft", rev=made["rev"], html="<p>A metal shed</p>", **where)
        self.assertEqual((out["draft"]["rev"], out["missing"].get("metal shed")), (made["rev"] + 1, None))
        self.assertEqual([v.html for v in Version.objects.all()], ["<p>First</p>"])
        # read before somebody else saved
        self.assertIn("changed in another window", self.err("update_draft", rev=made["rev"], html="<p>Old</p>", **where))
        self.assertEqual((Draft.objects.get().html, Version.objects.count()), ("<p>A metal shed</p>", 1))
        self.assertEqual(self.err("update_draft", rev=out["draft"]["rev"], **where), "Send a title, description or html.")
        page = self.ok("get_editor_page", draft_id=made["id"], **self.where)
        self.assertEqual((page["draft"]["rev"], [v["number"] for v in page["draft"]["versions"]]), (out["draft"]["rev"], [1]))
        self.ok("restore_draft", version="1", **where)
        self.assertEqual(Draft.objects.get().html, "<p>First</p>")
        self.assertEqual(Version.objects.get(number=2).html, "<p>A metal shed</p>")
        self.assertEqual(self.err("restore_draft", version="9", **where), "Version not found.")

    def test_an_empty_draft_has_nothing_to_keep(self):
        made = self.ok("create_draft", query="metal shed", **self.where)["draft"]
        self.ok("update_draft", id=made["id"], rev=made["rev"], title="Metal sheds", **self.where)
        self.assertEqual((Draft.objects.get().title, Version.objects.count()), ("Metal sheds", 0))

    def test_delete(self):
        made = self.ok("create_draft", page=self.sheds, **self.where)["draft"]
        self.assertEqual(self.ok("delete_draft", id=made["id"], **self.where), {"deleted": True})
        self.assertFalse(Draft.objects.exists())
        self.assertEqual(self.err("delete_draft", id=made["id"], **self.where), "Draft not found.")


@override_settings(**ON)
class ReportToolTests(Calls, ReportCase):
    def setUp(self):
        super().setUp()
        self.no_jobs()
        self.keys(self.pat, self.site(self.pat, OTHERS))
        self.where = {"domain": SHOP}

    def make(self, **args):
        out = self.ok("create_client_report", emails=[ANNA, BEN], confirm=True, **self.where, **args)
        return ReportSchedule.objects.get(pk=out["report"]["id"])

    def hold(self, row, **over):
        period = date(2026, 12, 21)
        return ReportHold.objects.create(schedule=row, period=period, start=date(2026, 11, 7), end=date(2026, 11, 13), **over)

    def one(self):
        return self.ok("list_client_reports", raw=self.read, **self.where)["reports"][0]

    def test_who_may_call_them(self):
        self.shut(SHOP, {
            "list_client_reports": {}, "create_client_report": {"emails": [ANNA], "confirm": True},
            "update_client_report": {"id": 1, "on": False}, "delete_client_report": {"id": 1},
            "send_client_report": {"id": 1, "confirm": True}, "skip_client_report": {"id": 1, "period": "x"}}, TEA)
        self.assertFalse(ReportSchedule.objects.exists())
        theirs = ReportSchedule.objects.create(site=self.tea, created_by=self.sam, since=self.sam.date_joined)
        for name, args in (("update_client_report", {"on": False}), ("delete_client_report", {}),
                           ("send_client_report", {}), ("skip_client_report", {"period": "x"})):
            self.assertEqual(self.err(name, id=theirs.pk, **self.where, **args), "Report not found.", name)

    def test_create_says_first_who_gets_what(self):
        out = self.ok("create_client_report", emails=[ANNA, BEN], day=2, range="lw", **self.where)
        self.assertTrue(out["needs_confirm"])
        for part in (SHOP, "every Wednesday", f"2 people: {ANNA}, {BEN}.", "last week", "compared with the period before",
                     schedules.next_day(ReportSchedule.objects.create(
                         site=self.shop, created_by=self.pat, day=2, since=self.pat.date_joined)).isoformat()):
            self.assertIn(part, out["would"])
        self.assertFalse(ReportReader.objects.exists())
        self.assertEqual((ReportSchedule.objects.count(), mail.outbox, self.spawn.called), (1, [], False))

    def test_create(self):
        row = self.make(message="Hi Anna")
        self.assertEqual((row.created_by, row.every, row.day, row.message, row.on), (self.pat, "weekly", 0, "Hi Anna", True))
        shown = self.one()
        # the page leaves tracked keywords out
        self.assertNotIn("tracked", shown["cards"])
        self.assertIn("queries", shown["cards"])
        self.assertEqual((shown["next"], shown["goes_out"], shown["emails"], shown["range"], shown["compare"]),
                         (schedules.next_day(row).isoformat(), "every Monday", [ANNA, BEN], "28d", "prev"))
        self.assertEqual((mail.outbox, self.spawn.called), ([], False))
        # addresses stay out of the log
        self.assertNotIn(ANNA, json.dumps([c.args for c in McpCall.objects.all()]))

    def test_an_off_report_needs_no_confirm(self):
        out = self.ok("create_client_report", emails=[ANNA], on=False, **self.where)["report"]
        self.assertEqual((out["on"], out["next"]), (False, None))
        out = self.ok("update_client_report", id=out["id"], on=True, **self.where)
        self.assertTrue(out["needs_confirm"])
        self.assertFalse(ReportSchedule.objects.get().on)

    def test_wrong_values_get_the_answer_of_the_page(self):
        for args, said in (({"emails": ["x"]}, "x is not an email address."), ({"emails": []}, "at least one person"),
                           ({"emails": [ANNA], "subject": "see www.x.com"}, "without a web address"),
                           ({"emails": [ANNA], "every": "monthly", "day": 0}, "Pick a day."),
                           ({"emails": [ANNA], "message": "x" * 601}, "600 letters")):
            for more in ({}, {"confirm": True}):
                self.assertIn(said, self.err("create_client_report", **args, **more, **self.where))
        self.assertFalse(ReportSchedule.objects.exists())

    def test_update_changes_only_what_is_sent(self):
        row = self.make(message="Hi", attach_pdf=False, cards=["queries"], fixed_dates=True, compare="off")
        before = self.one()
        out = self.ok("update_client_report", id=row.pk, message="Hello", **self.where)
        self.assertIn(f"{ANNA}, {BEN}", out["would"])
        self.assertNotIn("compared", out["would"])
        self.assertEqual(self.one(), before)
        self.ok("update_client_report", id=row.pk, message="Hello", confirm=True, **self.where)
        self.assertEqual(self.one(), {**before, "message": "Hello"})
        self.ok("update_client_report", id=row.pk, show_notes=True, every="monthly", confirm=True, **self.where)
        now = self.one()
        self.assertEqual({k for k in now if now[k] != {**before, "message": "Hello"}[k]},
                         {"show_notes", "every", "day", "goes_out", "next"})
        self.assertEqual(now["day"], 1)
        self.assertFalse(self.ok("update_client_report", id=row.pk, on=False, **self.where)["report"]["on"])
        self.assertEqual(self.err("update_client_report", id=row.pk, **self.where), "Send something to change.")

    def test_delete(self):
        row = self.make()
        self.assertEqual(self.ok("delete_client_report", id=row.pk, **self.where), {"deleted": True})
        self.assertFalse(ReportSchedule.objects.exists() or ReportReader.objects.exists())

    def test_the_list_has_no_open_link(self):
        self.hold(self.make(ask_first=True))
        got = json.dumps(self.ok("list_client_reports", **self.where))
        self.assertIn('"ready_to_send": {"period": "2026-12-21"', got)
        self.assertNotIn("/share/", got)
        self.assertNotIn("test-", got)

    def test_send(self):
        row = self.make(ask_first=True)
        ask = {"id": row.pk, **self.where}
        self.assertIn(f"The next one is due on {schedules.next_day(row)}", self.err("send_client_report", confirm=True, **ask))
        hold = self.hold(row)
        self.assertIn("Send period 2026-12-21", self.err("send_client_report", **ask))
        self.assertIn("not waiting any more", self.err("send_client_report", period="2026-12-14", confirm=True, **ask))
        self.assertIn("600 letters", self.err("send_client_report", period="2026-12-21", note="x" * 601, **ask))
        ReportReader.objects.filter(email=BEN).update(stopped_at=self.pat.date_joined)
        ask["period"] = "2026-12-21"
        would = self.ok("send_client_report", **ask)["would"]
        for part in (SHOP, "2026-11-07 to 2026-11-13", f"1 person: {ANNA}.", f"{BEN} stopped these emails", "Subject: Shop"):
            self.assertIn(part, would)
        hold.refresh_from_db()
        self.assertEqual((hold.state, ReportDelivery.objects.count(), mail.outbox, self.spawn.called),
                         ("waiting", 0, [], False))
        out = self.ok("send_client_report", note="Good month", confirm=True, **ask)
        self.assertEqual(out["sending_to"], [ANNA])
        hold.refresh_from_db()
        self.assertEqual((hold.state, hold.note), ("send", "Good month"))
        self.assertEqual([d.reader.email for d in ReportDelivery.objects.all()], [ANNA])
        self.spawn.assert_called_once_with(["send_reports", "--site", SHOP])
        self.assertIn("No finished report", self.err("send_client_report", confirm=True, **ask))
        self.assertEqual(self.spawn.call_count, 1)

    def test_send_says_early_what_is_in_the_way(self):
        row = self.make(ask_first=True)
        self.hold(row)
        ask = {"id": row.pk, "period": "2026-12-21", **self.where}
        with override_settings(EMAIL_HOST=""):
            self.assertEqual(self.err("send_client_report", **ask), "Emails are off")
        ReportReader.objects.update(stopped_at=self.pat.date_joined)
        self.assertIn("Everyone on this report", self.err("send_client_report", **ask))
        ReportSchedule.objects.update(on=False)
        for more in ({}, {"confirm": True}):
            self.assertEqual(self.err("send_client_report", **ask, **more), "Turn this report on first.")
        self.assertFalse(self.spawn.called)

    def test_skip(self):
        row = self.make(ask_first=True)
        hold = self.hold(row)
        ask = {"id": row.pk, **self.where}
        self.assertIn("not waiting any more", self.err("skip_client_report", period="2026-12-14", **ask))
        out = self.ok("skip_client_report", period="2026-12-21", **ask)
        self.assertEqual((out["skipped"], out["end"]), (True, "2026-11-13"))
        hold.refresh_from_db()
        self.assertEqual((hold.state, self.spawn.called, mail.outbox), ("skip", False, []))
        self.assertEqual(self.one()["last_not_sent"]["state"], "skipped")

    def test_a_test_goes_only_to_the_owner_of_the_key(self):
        row = self.make(subject="Your numbers")
        out = self.ok("send_client_report", id=row.pk, test=True, **self.where)
        self.assertEqual(out, {"test_sent_to": "pat@mail.example"})
        self.assertEqual([(m.to, m.subject) for m in mail.outbox], [(["pat@mail.example"], "Test: Your numbers")])
        self.assertFalse(ReportDelivery.objects.exists())

    def test_it_says_when_emails_are_off(self):
        with override_settings(EMAIL_HOST=""):
            self.assertEqual(self.ok("list_client_reports", **self.where)["notes"], ["Emails are off"])

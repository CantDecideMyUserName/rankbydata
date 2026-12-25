from datetime import date, timedelta
from unittest import mock

from django.core import mail
from django.test import TestCase
from django.utils import timezone

from accounts import exports, removal
from accounts.models import Removal
from competitors.models import Change, CheckRun, Competitor, LinkTarget, MonitoredPage, PageLink
from teams.models import Member, Task, TeamSite
from tracker.models import EmailPref, GscPageDay, GscQueryDay, GscSiteDay, OppAction, Portfolio

from .base import TeamMixin

PAGE = "https://one.example/pricing/"


class TaskCase(TeamMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.ann = self.member("ann@work.example", role="contributor")

    def add(self, by=None, ok=201, site="one.example", **data):
        return self.send(by or self.ann, "POST", f"s/{site}/tasks/", data, ok).json()

    def patch(self, pk, by=None, ok=200, **data):
        return self.send(by or self.ann, "PATCH", f"s/one.example/tasks/{pk}/", data, ok).json()

    def rows(self, user=None, query="", path="s/one.example/tasks/"):
        return self.get(user or self.ann, f"{path}?{query}")["items"]

    def numbers(self, days=60, clicks=2, until=2, after=None, cut=None):
        for n in range(until, days):
            day = timezone.localdate() - timedelta(days=n)
            c = after if after is not None and day > cut else clicks
            GscSiteDay.objects.create(site=self.one, date=day, clicks=c, impressions=c * 10, position=5)
            GscPageDay.objects.create(site=self.one, date=day, page=PAGE, clicks=c, impressions=c * 10, position=5)
            GscQueryDay.objects.create(site=self.one, date=day, query="price list", clicks=c, impressions=c * 10,
                                       position=5)


class HandTests(TaskCase):
    def test_add_change_finish_delete(self):
        item = self.add(title=" Rewrite the title ", note="Shorter", page="/pricing/", due="2027-01-05",
                        person=self.boss.pk)["item"]
        self.assertEqual((item["title"], item["page"]["key"], item["due"], item["state"], item["person"]["name"]),
                         ("Rewrite the title", "https://one.example/pricing/", "2027-01-05", "todo", "boss@agency.example"))
        self.assertEqual(self.patch(item["id"], state="doing", title="New title")["item"]["state"], "doing")
        done = self.patch(item["id"], state="done")["item"]
        self.assertEqual((done["state"], done["done_on"]), ("done", timezone.localdate().isoformat()))
        self.assertIsNone(self.patch(item["id"], state="todo")["item"]["done_on"])
        self.send(self.ann, "DELETE", f"s/one.example/tasks/{item['id']}/", ok=200)
        self.assertFalse(Task.objects.exists())

    def test_what_is_refused(self):
        for data in ({}, {"title": " "}, {"title": "x" * 201}, {"title": "a", "due": "soon"},
                     {"title": "a", "page": "https://foreign.example/"}, {"title": "a", "page": "javascript:alert(1)"},
                     {"title": "a", "page": "https://evilone.example/"}, {"title": "a", "state": "skipped"},
                     {"title": "a", "done_on": (timezone.localdate() + timedelta(days=2)).isoformat()}):
            self.add(ok=400, **data)
        self.assertFalse(Task.objects.exists())

    def test_a_path_finds_the_address_google_knows(self):
        GscPageDay.objects.create(site=self.one, date=date(2026, 12, 1), page="https://www.one.example/a/", clicks=1,
                                  impressions=1, position=1)
        self.assertEqual(self.add(title="a", page="/a/")["item"]["page"]["key"], "https://www.one.example/a/")

    def test_only_to_someone_who_works_on_the_site(self):
        eve, sam = self.member("eve@work.example", role="viewer"), self.member("sam@work.example", sites=[self.two])
        texts = set()
        for pk in (eve.pk, sam.pk, self.stranger.pk, 999999):
            self.add(ok=400, title="a", person=pk)
            texts.add(self.send(self.ann, "POST", "s/one.example/tasks/", {"title": "a", "person": pk}).content)
        # no hint who exists
        self.assertEqual(len(texts), 1)
        self.assertEqual({p["name"] for p in self.get(self.ann, "s/one.example/tasks/")["people"]},
                         {"ann@work.example", "boss@agency.example"})

    def test_a_viewer_reads_only(self):
        pk = self.add(title="a")["item"]["id"]
        eve = self.member("eve@work.example", role="viewer")
        got = self.get(eve, "s/one.example/tasks/")
        self.assertEqual((len(got["items"]), got["can_change"]), (1, False))
        self.add(by=eve, ok=403, title="b")
        self.patch(pk, by=eve, ok=403, state="done")
        self.send(eve, "DELETE", f"s/one.example/tasks/{pk}/", ok=403)
        self.send(self.stranger, "GET", f"s/one.example/tasks/{pk}/", ok=404)

    def test_lists(self):
        old = (timezone.localdate() - timedelta(days=1)).isoformat()
        self.add(title="late", due=old)
        self.add(title="mine", person=self.ann.pk)
        self.add(by=self.boss, title="other site", site="two.example")
        self.send(self.stranger, "POST", "s/foreign.example/tasks/", {"title": "secret"}, 201)
        names = lambda q="", path="tasks/": [t["title"] for t in self.rows(query=q, path=path)]  # noqa: E731
        self.assertEqual(names(), ["late", "other site", "mine"])
        self.assertEqual((names("show=late"), names("person=me"), names("q=OTHER")), (["late"], ["mine"], ["other site"]))
        self.assertEqual(names(path="s/one.example/tasks/"), ["late", "mine"])
        self.assertEqual(self.get(self.ann, "tasks/")["counts"], {"open": 3, "mine": 1, "late": 1, "nobody": 2, "done": 0})
        self.assertEqual(self.client.get("/api/tasks/").status_code, 401)


class FromTests(TaskCase):
    OPP = {"opportunity": {"kind": "decay", "key": PAGE}}

    def test_an_opportunity_has_one_finished_mark(self):
        pk = self.add(**self.OPP, person=self.boss.pk)["item"]["id"]
        self.assertEqual(self.add(ok=409, **self.OPP)["error"]["id"], pk)
        # finished here
        self.patch(pk, state="done", note="Added a table")
        row = OppAction.objects.get()
        self.assertEqual((row.status, row.key, row.note), ("done", PAGE, "Added a table"))
        self.assertEqual(self.get(self.ann, "s/one.example/opps/results/")["counts"]["total"], 1)
        # opened again there
        self.send(self.ann, "DELETE", f"s/one.example/opps/action/items/{row.pk}/", ok=200)
        self.assertEqual(Task.objects.get().state, "todo")
        # finished there
        self.send(self.ann, "POST", "s/one.example/opps/action/items/",
                  {"kind": "decay", "key": PAGE, "status": "done", "note": "Done by hand"}, 201)
        task = Task.objects.get()
        self.assertEqual((task.state, task.done_on, task.note), ("done", timezone.localdate(), "Done by hand"))
        # opened again here
        self.patch(pk, state="todo")
        self.assertFalse(OppAction.objects.exists())
        # skipped there, off the list
        self.send(self.ann, "POST", "s/one.example/opps/action/items/",
                  {"kind": "decay", "key": PAGE, "status": "dismissed"}, 201)
        self.assertEqual((self.rows(), self.rows(query="show=done")), ([], []))

    def test_finished_opportunities_without_a_task_are_in_the_list(self):
        OppAction.objects.create(site=self.one, kind="striking", key="price list", status="done", user=self.boss)
        got = self.get(self.ann, "s/one.example/tasks/?show=done")
        self.assertEqual((got["counts"]["done"], got["items"][0]["id"], got["items"][0]["query"]), (1, None, "price list"))
        self.add(ok=409, opportunity={"kind": "striking", "key": "price list"})

    def test_deleting_a_task_keeps_the_opportunity(self):
        pk = self.add(**self.OPP)["item"]["id"]
        self.patch(pk, state="done")
        self.send(self.ann, "DELETE", f"s/one.example/tasks/{pk}/", ok=200)
        self.assertEqual(OppAction.objects.get().status, "done")

    def own(self, site, url=PAGE):
        comp = Competitor.objects.create(site=site, name=site.domain, domain=site.domain, is_own_site=True)
        page = MonitoredPage.objects.create(competitor=comp, url=url, first_seen=timezone.now(), last_seen=timezone.now())
        return comp, page

    def test_a_broken_link(self):
        comp, page = self.own(self.one)
        target = LinkTarget.objects.create(competitor=comp, url="https://one.example/gone/", url_hash="a", internal=True,
                                           state=LinkTarget.BROKEN)
        PageLink.objects.create(page=page, target=target, first_seen=timezone.now())
        item = self.add(link=target.pk)["item"]
        self.assertEqual((item["title"], item["page"]["key"], item["link"], item["source"]),
                         ("Fix the link to /gone/", PAGE, "https://one.example/gone/", "link"))
        self.add(ok=409, link=target.pk)
        # broken again later
        self.patch(item["id"], state="done")
        self.add(link=target.pk)
        comp, _ = self.own(self.foreign, "https://foreign.example/")
        other = LinkTarget.objects.create(competitor=comp, url="https://foreign.example/x", url_hash="b")
        self.assertEqual(self.add(ok=404, link=other.pk), self.add(ok=404, link=999999))

    def test_a_page_change(self):
        comp, page = self.own(self.one)
        run = CheckRun.objects.create(competitor=comp, started=timezone.now())
        change = Change.objects.create(competitor=comp, page=page, check_run=run, kind=Change.UPDATED,
                                       detected_at=timezone.now())
        item = self.add(change=change.pk, title="Undo the new title")["item"]
        self.assertEqual((item["title"], item["page"]["key"], item["source"]), ("Undo the new title", PAGE, "change"))
        self.patch(item["id"], ok=400, page="/other/")


class TodayTests(TaskCase):
    def idea(self, key="price list", impact=9):
        return {"kind": "striking", "key": key, "impact": impact, "score": 1, "status": "todo", "steps": []}

    def today(self, user, *ideas, fresh=None, query=""):
        plan = lambda who, site, *args: {"items": list(ideas) if site == self.one else []}
        with mock.patch("dash.api.today.action_data", plan), \
                mock.patch("dash.api.today._fresh", return_value=fresh or [self.one, self.two]):
            return self.get(user, f"today/tasks/{query}")

    def test_one_list_for_ideas_and_tasks(self):
        self.add(title="Call the client", person=self.ann.pk, due="2027-01-05")
        self.add(opportunity={"kind": "striking", "key": "price list"}, person=self.boss.pk)
        out = self.today(self.ann, self.idea("other"), self.idea())
        rows = [(i["kind"], i["key"], i["task"] and i["task"]["title"], i["can"]) for i in out["items"]]
        self.assertEqual((out["total"], rows), (3, [
            (None, None, "Call the client", True), ("striking", "other", None, True),
            ("striking", "price list", "Close to the top: price list", True)]))
        # done there is done here
        self.send(self.ann, "POST", "s/one.example/opps/action/items/", {"kind": "striking", "key": "price list", "status": "done"}, 201)
        self.assertEqual([i["title"] for i in self.rows(query="show=done")], ["Close to the top: price list"])

    def test_a_task_the_plan_no_longer_has_stays(self):
        self.add(opportunity={"kind": "striking", "key": "price list"})
        self.assertEqual([i["task"]["source"] for i in self.today(self.ann)["items"]], ["opportunity"])

    def test_tasks_of_a_site_without_fresh_numbers(self):
        self.add(title="Call the client", site="two.example")
        out = self.today(self.ann, self.idea(), fresh=[self.one])
        self.assertEqual([(i["domain"], i["kind"]) for i in out["items"]], [("two.example", None), ("one.example", "striking")])
        self.assertEqual({s["domain"]: s["total"] for s in out["sites"]}, {"one.example": 1, "two.example": 1})
        out = self.today(self.ann, self.idea(), fresh=[self.one], query="?site=two.example")
        self.assertEqual([i["domain"] for i in out["items"]], ["two.example"])

    def test_one_portfolio_shows_its_own_tasks(self):
        folder = Portfolio.objects.create(owner=self.boss, name="Shops")
        folder.sites.set([self.one])
        for domain in ("one.example", "two.example"):
            self.add(title=f"Look at {domain}", site=domain)
        titles = lambda q: [i["task"]["title"] for i in self.today(self.boss, query=q)["items"]]  # noqa: E731
        self.assertEqual(titles(f"?portfolio={folder.pk}"), ["Look at one.example"])
        self.assertEqual(len(titles("?portfolio=all")), 2)

    def test_only_sites_they_can_open(self):
        self.add(title="Hidden", site="two.example")
        eve = self.member("eve@client.example", role="viewer", sites=[self.one])
        self.add(title="Seen")
        self.assertEqual([(i["task"]["title"], i["can"]) for i in self.today(eve)["items"]], [("Seen", False)])


class ResultTests(TaskCase):
    def test_before_and_after(self):
        done = timezone.localdate() - timedelta(days=32)
        self.numbers(days=70, clicks=2, after=5, cut=done)
        for data, key in (({"title": "a", "page": "/pricing/"}, "page"), ({"title": "b", "query": "price list"}, "query"),
                          ({"title": "c", **FromTests.OPP}, "page")):
            pk = self.add(**data)["item"]["id"]
            result = self.patch(pk, state="done", done_on=done.isoformat())["item"]["result"]
            self.assertEqual((result["state"], result["before"]["clicks"], result["after"]["clicks"]),
                             ("complete", 56, 140), data)
        self.assertEqual({t["result"]["after"]["clicks"] for t in self.rows(query="show=done")}, {140})
        # the same numbers as the Opportunities page
        there = self.get(self.ann, "s/one.example/opps/results/")["items"][0]
        self.assertEqual((there["before"]["clicks"], there["after"]["clicks"]), (56, 140))

    def test_a_fresh_one_waits(self):
        self.numbers()
        pk = self.add(title="a", page="/pricing/")["item"]["id"]
        self.assertEqual(self.patch(pk, state="done")["item"]["result"]["state"], "waiting")
        pk = self.add(title="no page")["item"]["id"]
        self.assertIsNone(self.patch(pk, state="done")["item"]["result"])


class MailTests(TaskCase):
    def give(self, by=None, **data):
        with self.captureOnCommitCallbacks(execute=True):
            return self.add(by=by, title="Fix the menu", person=self.boss.pk, **data)["mail"]

    def test_the_person_is_told_once(self):
        self.assertEqual(self.give(note="Before Friday", page="/pricing/", due="2027-01-05"), "sent")
        msg = mail.outbox[0]
        self.assertEqual((msg.to, msg.subject), (["boss@agency.example"], "A task for you on one.example"))
        for text in ("ann@work.example gave you a task", "Fix the menu", "/pricing/", "5 Jan 2027", "Before Friday",
                     "https://app.example/one.example/tasks/?task="):
            self.assertIn(text, msg.body)
        pk = Task.objects.get().pk
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.patch(pk, title="Other", person=self.boss.pk)["mail"], "")
            self.assertEqual(self.patch(pk, person=self.ann.pk)["mail"], "")
        self.assertEqual(len(mail.outbox), 1)

    def test_email_choices_are_followed(self):
        for mode, tasks, sent in (("none", True, False), ("custom", False, False), ("custom", True, True), ("all", False, True)):
            EmailPref.objects.all().delete()
            mail.outbox.clear()
            self.send(self.boss, "PUT", "email/prefs/", {"mode": mode, "tasks": tasks}, 200)
            self.assertEqual(self.give(), "sent" if sent else "off", (mode, tasks))
            self.assertEqual(len(mail.outbox), sent)

    def test_the_alerts_page_does_not_switch_it_off(self):
        self.send(self.boss, "PUT", "alerts/", {"email": {"weekly": False, "drops": False, "pages": False}}, 200)
        self.assertEqual(self.give(), "sent")

    def test_no_flood(self):
        from unittest import mock

        with mock.patch("teams.tasks.MAILS_A_DAY", 1):
            self.assertEqual([self.give(), self.give()], ["sent", "not_sent"])

    def test_the_preview(self):
        res = self.ann.client.get("/api/email/preview/tasks/")
        self.assertContains(res, "This email was not sent")


class LeaveTests(TaskCase):
    def test_open_tasks_lose_the_person_and_stay(self):
        for end in ("remove", "viewer", "sites", "close"):
            Task.objects.all().delete()
            Member.objects.all().delete()
            ann = self.ann = self.member(role="member")
            a, b = (self.add(by=self.boss, title=t, person=ann.pk)["item"]["id"] for t in ("open", "finished"))
            self.patch(b, by=self.boss, state="done")
            path = f"team/people/{ann.place.pk}/"
            if end == "remove":
                self.send(self.boss, "DELETE", path, ok=200)
            elif end == "viewer":
                self.send(self.boss, "PATCH", path, {"role": "viewer"}, 200)
            elif end == "sites":
                self.send(self.boss, "PATCH", path, {"all_sites": False, "sites": ["two.example"]}, 200)
            else:
                removal.close(Removal.objects.create(user=ann))
            self.assertIsNone(Task.objects.get(pk=a).person, end)
            # a viewer can still open it
            self.assertEqual(Task.objects.get(pk=b).person_id, ann.pk if end == "viewer" else None, end)

    def test_a_viewer_of_one_team_keeps_tasks_of_another(self):
        other = self.member("ann@work.example", role="member", owner=self.stranger)
        self.send(self.stranger, "POST", "s/foreign.example/tasks/", {"title": "a", "person": self.ann.pk}, 201)
        mine = Member.objects.get(user=self.ann, team__owner=self.boss)
        self.send(self.boss, "PATCH", f"team/people/{mine.pk}/", {"role": "viewer"}, 200)
        self.assertEqual(Task.objects.get().person_id, other.pk)

    def test_a_site_that_goes_back_takes_its_tasks(self):
        ann = self.member("pam@work.example", role="member")
        own = self.site("pam.example", ann)
        TeamSite.objects.create(site=own, team=ann.place.team, added_by=ann)
        self.send(self.boss, "POST", "s/pam.example/tasks/", {"title": "a", "person": self.boss.pk}, 201)
        self.send(ann, "DELETE", "team/sites/pam.example/", ok=200)
        task = Task.objects.get()
        self.assertIsNone(task.person)
        self.assertEqual(self.rows(self.boss, path="tasks/"), [])

    def test_download_and_removal(self):
        self.add(title="Fix the menu", person=self.ann.pk)
        self.assertIn(Task, [m for m, _ in exports.tables()])
        self.assertEqual([t["title"] for t in exports.account_json(self.ann)["tasks_given_to_me"]], ["Fix the menu"])
        self.send(self.ann, "PUT", "email/prefs/", {"mode": "custom", "tasks": False}, 200)
        self.assertFalse(exports.account_json(self.ann)["task_emails"])
        self.one.delete()
        self.assertFalse(Task.objects.exists())

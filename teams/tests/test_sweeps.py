import json
import tempfile
import zipfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from django.core import mail
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts import exports
from accounts.models import DataExport
from accounts.tests import test_isolation as iso
from accounts.tests.fake import PASSWORD
from accounts.tests.world import OTHER, SECRET
from teams.models import Invite, Member, Task, Team
from tracker import access
from tracker.mcp import auth, member, tools
from tracker.models import AlertSetting, GoogleConnection, GscSiteDay, Note, Portfolio, Site
from tracker.notify import alerts, page_alerts, weekly
from tracker.notify.models import PageAlertSetting
from tracker.share import links

from .base import TeamMixin, User


class SweepTests(iso.ToolMixin, TestCase):
    ask = iso.AddressTests.ask

    def place(self, role):
        self.join(role)
        self.hidden = [self.theirs[1]["twin"], f"bot@{OTHER}", f"{SECRET} folder", f"{SECRET} key", f"{SECRET} filter"]

    def test_reading_changes_nothing(self):
        self.place("viewer")
        before = self.rows()
        with mock.patch("subprocess.Popen") as started:
            for route in iso.SITE:
                path = iso.path_for(route, OTHER, self.theirs[1].get)
                for method in ("GET", "HEAD", "OPTIONS"):
                    self.client.generic(method, path)
                self.assertFalse(started.called, path)
        self.assertUntouched(before)

    def test_all_sites_pages_after_the_owner_warmed_them(self):
        boss = Client()
        boss.force_login(self.other)
        extra = ("", "?range=all", f"?site={self.theirs[1]['twin']}", f"?portfolio={self.theirs[1]['portfolio']}",
                 f"?migration={self.theirs[1]['migration']}", f"?person={self.other.pk}")
        self.place("viewer")
        # the words are really there
        self.assertIn(self.theirs[1]["twin"], boss.get("/api/sites/").content.decode())
        for role in ("viewer", "admin"):
            self.place(role)
            for route in [*iso.OWN, *iso.SITE]:
                if "<int:" in route:
                    continue
                for q in extra if route in iso.OWN else ("",):
                    path = iso.path_for(route, OTHER, self.theirs[1].get) + q
                    boss.get(path)
                    text = self.ask("GET", path)[1].replace(q, "")
                    for word in self.hidden:
                        self.assertNotIn(word, text.replace(f"site={self.theirs[1]['twin']}", ""), f"{role} {path}")

    def test_agent_reads_without_a_site(self):
        self.place("admin")
        for name in sorted(member.TOOLS):
            if tools.TOOLS[name]["write"]:
                continue
            text = json.dumps(self.tool(name, self.args(name, self.theirs[1], OTHER)[0]))
            for word in self.hidden:
                self.assertNotIn(word, text, name)

    def test_disguised_methods_and_domains(self):
        self.place("viewer")
        before = self.rows()
        note = self.theirs[1]["note"]
        for head in ("HTTP_X_HTTP_METHOD_OVERRIDE", "HTTP_X_HTTP_METHOD", "HTTP_X_METHOD_OVERRIDE"):
            for method in ("DELETE", "PATCH"):
                self.client.get(f"/api/s/{OTHER}/notes/{note}/?_method={method}", **{head: method})
                self.client.post(f"/api/s/{OTHER}/settings/preview/", {"_method": method}, **{head: method})
        for name in (OTHER.upper(), OTHER.title(), f"{OTHER}.", f"www.{OTHER}", f"%20{OTHER}", f"{OTHER}%00",
                     f"{OTHER}%2F", f"x@{OTHER}", f"https:%2F%2F{OTHER}"):
            for tail in ("notes/", "notes", f"notes/{note}/", f"notes/{note}", "settings/tracking/", "share/"):
                for method in ("POST", "PUT", "PATCH", "DELETE"):
                    code = self.ask(method, f"/api/s/{name}/{tail}", {"title": "x", "date": "2026-12-01"})[0]
                    self.assertIn(code, (301, 400, 403, 404, 405), f"{method} {name} {tail}")
        for name in (OTHER.upper(), f"https://{OTHER}/", f" {OTHER} ", f"www.{OTHER}"):
            got = json.dumps(self.tool("delete_note", {"domain": name, "id": note}))
            self.assertIn("ask the owner", got.lower(), name)
        self.assertUntouched(before)

    def test_a_mixed_request_is_refused_whole(self):
        made = self.theirs[1]
        place = self.join("viewer")
        team = Team.objects.create(owner=User.objects.create_user("second", "second@x.example"))
        site = Site.objects.create(name="s", domain="free.example", google_conn=GoogleConnection.objects.create(
            owner=team.owner, client_email="s@x.example", secret="x"))
        Member.objects.create(team=team, user=self.me, role="admin", all_sites=True)
        self.assertEqual((access.role_on(self.me, site), place.role), ("admin", "viewer"))
        before = self.rows()
        for data, path in (({"sites": {"free.example": {"brand": True}, OTHER: {"brand": True}}}, "setup/apply/"),
                           ({"domains": ["free.example", OTHER]}, "setup/ai/"),
                           ({"domains": ["free.example", made["twin"]]}, "setup/ai/")):
            with mock.patch("tracker.ai.gate.status", return_value={"ready": True}), \
                    mock.patch("tracker.ai.setup.start_many") as many:
                self.assertIn(self.ask("POST", f"/api/{path}", data)[0], (403, 404), data)
            self.assertFalse(many.called)
        self.assertUntouched(before)
        # roles do not add up across teams
        self.assertEqual(self.ask("POST", f"/api/s/{OTHER}/notes/", {"title": "x", "date": "2026-12-01"})[0], 403)

    def test_ids_of_the_hidden_site_through_the_open_one(self):
        self.place("admin")
        twin = Site.objects.get(domain=self.theirs[1]["twin"])
        note = Note.objects.create(site=twin, author=self.other, date=date(2026, 12, 1), title="hidden")
        task = Task.objects.create(site=twin, title="hidden", made_by=self.other)
        for path in (f"notes/{note.pk}/", f"tasks/{task.pk}/"):
            for method in ("GET", "PATCH", "DELETE"):
                code, text = self.ask(method, f"/api/s/{OTHER}/{path}", {"title": "x"})
                self.assertNotIn("hidden", text)
                self.assertIn(code, (404, 405), f"{method} {path}")
        self.assertTrue(Task.objects.filter(pk=task.pk, title="hidden").exists())


class PowerTests(TeamMixin, TestCase):
    def test_totals_leave_the_hidden_site_out(self):
        for n in range(3, 40):
            day = timezone.localdate() - timedelta(days=n)
            GscSiteDay.objects.create(site=self.one, date=day, clicks=3, impressions=30, position=5)
            GscSiteDay.objects.create(site=self.two, date=day, clicks=700001, impressions=9000001, position=5)
        ann = self.member(role="admin", sites=[self.one])
        seen = 0
        for path in ("overview/cards/", "overview/meta/", "today/", "sites/", "alerts/", "tasks/", "portfolios/",
                     "overview/cards/?range=3m", "overview/cards/?range=28d&compare=prev"):
            boss = self.boss.client.get(f"/api/{path}").content.decode()
            text = ann.client.get(f"/api/{path}").content.decode()
            seen += "two.example" in boss
            self.assertNotIn("two.example", text, path)
            for big in ("70000", "9000001", "19600", "25900"):
                self.assertNotIn(big, text, path)
        self.assertGreater(seen, 2)

    def test_an_admin_cannot_climb(self):
        ann = self.member("ann@work.example", role="admin", sites=[self.one])
        cat = self.member("cat@work.example", role="admin")
        me, other = f"team/people/{ann.place.pk}/", f"team/people/{cat.place.pk}/"
        for data in ({"all_sites": True}, {"sites": ["one.example", "two.example"]}, {"role": "owner"}, {"role": "admin"}):
            self.send(ann, "PATCH", me, data, 403)
        self.send(ann, "PATCH", other, {"role": "viewer"}, 404)
        self.send(ann, "DELETE", other, ok=404)
        team = ann.place.team_id
        for data, code in (({"all_sites": True}, 403), ({"sites": ["two.example"]}, 404), ({"sites": ["foreign.example"]}, 404),
                           ({"role": "owner", "sites": ["one.example"]}, 400), ({"sites": []}, 400),
                           ({"all_sites": 1, "sites": ["one.example"]}, 400)):
            self.send(ann, "POST", "team/invites/", {"email": "x@y.example", "role": "admin", "team": team, **data}, code)
        self.assertEqual((Invite.objects.count(), len(mail.outbox)), (0, 0))
        # even with all sites, the owner stays
        for pk in (self.boss.pk, team):
            self.assertIn(self.send(cat, "DELETE", f"team/people/{pk + 5000}/").status_code, (404,))
        self.send(cat, "POST", "team/invites/", {"email": "boss@agency.example", "role": "viewer", "all_sites": True, "team": team}, 409)
        self.send(cat, "PATCH", "team/", {"name": "Taken"}, 200)
        self.assertEqual(Team.objects.get(pk=team).name, "")

    def test_an_admin_is_not_the_holder_or_the_owner(self):
        ann = self.member(role="admin")
        conn = self.one.google_conn_id
        for method, path in (("GET", f"account/connections/google/{conn}/properties/"), ("DELETE", f"account/connections/google/{conn}/"),
                             ("GET", f"account/connections/google/{conn}/sites/"), ("DELETE", "account/sites/one.example/"),
                             ("PATCH", "account/sites/one.example/"), ("PUT", "s/one.example/clarity/connection/")):
            self.assertIn(self.send(ann, method, path).status_code, (400, 403, 404, 405), f"{method} {path}")
        self.assertTrue(Site.objects.filter(domain="one.example", google_conn=conn).exists())
        for path in ("account/", "account/connections/", "api-keys/", "ai-key/", "account/sites/"):
            res = ann.client.get(f"/api/{path}")
            self.assertNotIn(f'"client_email": "{self.boss.email}"', res.content.decode(), path)


class InviteTests(TeamMixin, TestCase):
    def test_only_the_same_address(self):
        self.invite("ann@work.example")
        token = self.token()
        for email in ("ann+x@work.example", "a.nn@work.example", "ann@work.example.evil.example", "ann@work.examp1e"):
            person = self.person(email)
            self.join(person.client, token)
            self.assertFalse(Member.objects.exists(), email)
        for raw in ("", "x", token[:-1], token + "x", Invite.objects.get().token_hash, " " + token):
            self.join(self.person(f"p{User.objects.count()}@work.example").client, raw)
            self.assertFalse(Member.objects.exists(), raw)

    def test_letter_case_joins_once(self):
        self.invite("Ann@Work.example")
        token = self.token()
        ann = self.person("ann@work.example")
        self.join(ann.client, token)
        self.assertEqual(Member.objects.get().user, ann)
        self.join(self.person("late@work.example").client, token)
        self.assertEqual(Member.objects.count(), 1)

    def test_what_a_stranger_learns(self):
        self.invite("ann@work.example", all_sites=False, sites=["one.example"])
        page = self.join(Client(), self.token()).content.decode()
        for word in ("ann@work.example", "one.example", self.token()):
            self.assertNotIn(word, page)
        blank = Client().get("/join/").content.decode()
        self.assertNotIn("agency", blank)

    def test_a_link_kept_by_one_login_is_not_used_by_the_next(self):
        self.invite("ann@work.example")
        both = Client()
        self.join(both, self.token())
        self.person("bob@work.example")
        self.log_in("bob@work.example", client=both)
        both.get("/join/")
        self.assertFalse(Member.objects.exists())
        self.assertTrue(Invite.objects.exists())

    def test_ends(self):
        self.invite("ann@work.example")
        token = self.token()
        User.objects.filter(pk=self.boss.pk).update(is_active=False)
        ann = self.person("ann@work.example")
        self.join(ann.client, token)
        self.assertFalse(Member.objects.exists())
        User.objects.filter(pk=self.boss.pk).update(is_active=True)
        Invite.objects.update(expires=timezone.now() - timedelta(seconds=1))
        self.join(ann.client, token)
        self.assertFalse(Member.objects.exists())


class AfterTests(TeamMixin, TestCase):
    def test_scheduled_emails_stop(self):
        ann = self.member()
        monday, about = weekly.week_of(date(2026, 12, 1)), [{"domain": "one.example"}]
        with mock.patch("tracker.notify.weekly._site_ctx"), mock.patch("tracker.notify.weekly.subject_for"), \
                mock.patch("tracker.notify.weekly.render", return_value={}):
            self.assertIsNotNone(weekly.build(ann, monday, ds=about))
        self.send(self.boss, "DELETE", f"team/people/{ann.place.pk}/", ok=200)
        ann = self.fresh(ann)
        # as if clearing had failed
        AlertSetting.objects.create(user=ann, site=self.one, enabled=True)
        PageAlertSetting.objects.create(user=ann, site=self.one, enabled=True)
        self.assertEqual(alerts.run()["checked"], 0)
        self.assertEqual(page_alerts.watching(), [])
        self.assertIsNone(weekly.build(ann, monday, ds=about))

    def test_a_download_holds_only_her_own(self):
        ann = self.member(role="admin")
        self.site("ann.example", ann)
        row = DataExport.objects.create(user=ann)
        with tempfile.TemporaryDirectory() as folder, override_settings(EXPORT_DIR=Path(folder)):
            exports.build(row)
            with zipfile.ZipFile(next(Path(folder).rglob("*.zip"))) as zf:
                names = zf.namelist()
        self.assertTrue([n for n in names if "ann.example" in n], names)
        self.assertFalse([n for n in names if "one.example" in n], names)

    def reach(self, user, raw):
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_sites", "arguments": {}}}
        res = Client().post("/mcp/", json.dumps(body), content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {raw}")
        return res.content.decode() + user.client.get("/api/sites/").content.decode() + \
            user.client.get("/api/tasks/").content.decode() + user.client.get("/api/portfolios/").content.decode()

    def tools(self):
        ann = self.member()
        _, raw = auth.new_key(ann, "k", level="change")
        _, token = links.create(self.one, ann, "")
        folder = Portfolio.objects.create(owner=ann, name="f")
        folder.sites.set([self.one])
        Task.objects.create(site=self.one, title="one.example job", person=ann, made_by=self.boss)
        self.assertIn("one.example", self.reach(ann, raw))
        return ann, raw, token

    def shut(self, ann, raw, token):
        self.assertNotIn("one.example", self.reach(ann, raw))
        self.assertIsNone(links.resolve(token))
        self.assertEqual(ann.client.get("/api/s/one.example/meta/").status_code, 404)
        self.assertFalse(access.can_access(self.fresh(ann), self.one))

    def test_removed(self):
        ann, raw, token = self.tools()
        self.send(self.boss, "DELETE", f"team/people/{ann.place.pk}/", ok=200)
        self.shut(ann, raw, token)

    def test_the_owner_is_suspended(self):
        ann, raw, token = self.tools()
        User.objects.filter(pk=self.boss.pk).update(is_active=False)
        self.shut(ann, raw, token)

    def test_the_site_is_in_the_trash(self):
        ann, raw, token = self.tools()
        Site.objects.filter(pk=self.one.pk).update(trashed_at=timezone.now())
        self.shut(ann, raw, token)

    def test_the_site_moves_to_another_account(self):
        ann, raw, token = self.tools()
        self.one.google_conn = self.foreign.google_conn
        self.one.save()
        self.shut(ann, raw, token)
        self.assertEqual(access.role_on(self.boss, self.one), None)

    def test_the_person_is_suspended(self):
        ann, raw, token = self.tools()
        User.objects.filter(pk=ann.pk).update(is_active=False)
        self.assertNotIn("one.example", self.reach(ann, raw))
        self.assertIsNone(links.resolve(token))

    def test_a_lower_role_counts_at_once(self):
        ann, raw, token = self.tools()
        self.send(self.boss, "PATCH", f"team/people/{ann.place.pk}/", {"role": "viewer"}, 200)
        self.send(ann, "POST", "s/one.example/notes/", {"title": "x", "date": "2026-12-01"}, 403)
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "create_note", "arguments": {"domain": "one.example", "title": "x", "date": "2026-12-01"}}}
        Client().post("/mcp/", json.dumps(body), content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertEqual(Note.objects.count(), 0)
        self.assertIsNone(Task.objects.get().person)

    def test_staff_and_people(self):
        staff = User.objects.create_user("root", "root@server.example", password=PASSWORD, is_staff=True)
        help_ = self.person("help@server.example")
        Member.objects.create(team=Team.objects.create(owner=staff), user=help_, role="admin", all_sites=True)
        self.assertEqual(list(access.sites_for(self.fresh(help_))), [])
        # a person who invites staff gets nothing back
        Member.objects.create(team=Team.objects.get_or_create(owner=self.stranger)[0], user=staff, role="viewer", all_sites=True)
        self.assertEqual({s.domain for s in access.sites_for(self.stranger)}, {"foreign.example"})
        self.assertNotIn("one.example", self.stranger.client.get("/api/team/").content.decode())


class TextTests(TeamMixin, TestCase):
    def test_names_and_notes_in_emails(self):
        ann = self.member(role="contributor")
        bad = '<img src=x onerror=alert(1)>"\'</td>'
        with self.captureOnCommitCallbacks(execute=True):
            self.send(ann, "POST", "s/one.example/tasks/", {
                "title": f"{bad}\r\nBcc: all@x.example", "note": f"{bad}\nhttps://evil.example", "query": bad,
                "person": self.boss.pk}, 201)
        sent = mail.outbox[-1]
        html = sent.alternatives[0][0]
        self.assertNotIn("<img", html)
        self.assertNotIn("\n", sent.subject)
        self.assertEqual((sent.to, sent.cc, sent.bcc, set(sent.extra_headers)), ([self.boss.email], [], [], {"Auto-Submitted"}))
        self.assertNotIn("Bcc: all", sent.message().as_string().split("\n\n", 1)[0])
        for name in ("evil.example", "<b>x</b>", "a@b.example", "http://x", "x" * 61):
            self.send(self.boss, "PATCH", "team/", {"name": name}, 400)
        self.send(self.boss, "PATCH", "team/", {"name": "A\r\nBcc: b"}, 200)
        self.invite("new@work.example")
        self.assertNotIn("\n", mail.outbox[-1].subject)
        self.assertNotIn("\nBcc", mail.outbox[-1].body)

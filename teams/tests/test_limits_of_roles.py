import json
from unittest import mock

from django.core import mail
from django.test import Client, TestCase
from django.utils import timezone

from accounts import exports
from accounts.tests.fake import PASSWORD
from teams.models import Member, Task
from tracker import access
from tracker.mcp import auth

from .base import TeamMixin, User

JS = "javascript:fetch('/api/account/delete/')"


class RoleLimitTests(TeamMixin, TestCase):
    def staff_made(self, name, email=""):
        user = User.objects.create_user(name, email, password=PASSWORD)
        user.client = Client()
        user.client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
        return user

    def trash(self, site, on=True):
        type(site).all_objects.filter(pk=site.pk).update(trashed_at=timezone.now() if on else None)

    def test_a_contributor_plants_a_script_address(self):
        ann = self.member(role="contributor")
        for kind in ("decay", "lowvalue"):
            self.send(ann, "POST", "s/one.example/opps/action/items/", {"kind": kind, "key": JS, "status": "done"})
        for item in self.get(self.boss, "s/one.example/opps/results/")["items"]:
            self.assertTrue(item["page"] is None or item["page"]["key"].startswith("http"), item["page"])

    def test_a_task_keeps_a_page_of_another_place(self):
        ann = self.member(role="contributor")
        for key in (JS, "https://evil.example/login"):
            self.send(ann, "POST", "s/one.example/tasks/",
                      {"opportunity": {"kind": "decay", "key": key}, "title": "Look", "person": self.boss.pk})
        for item in self.get(self.boss, "s/one.example/tasks/")["items"]:
            self.assertIn("one.example", item["page"]["key"])

    def test_the_other_teams_owner_stays_unknown(self):
        # ann is in O's team and has her own
        ann = self.member("ann@work.example")
        own = self.site("ann.example", ann)
        pal = self.member("pal@home.example", role="viewer", owner=ann)
        self.send(ann, "PUT", "team/sites/ann.example/", {"team": ann.place.team_id}, 200)
        self.assertEqual(access.role_on(pal, own), "viewer")
        seen = json.dumps(self.get(pal, "sites/")) + pal.client.get("/ann.example/", follow=True).content.decode()
        self.assertNotIn("boss@agency.example", seen)

    def test_an_address_nobody_confirmed_cannot_join(self):
        self.invite("ceo@big.example")
        token = self.token()
        thief = self.staff_made("thief")
        self.send(thief, "PUT", "email/prefs/", {"email": "ceo@big.example"}, 200)
        self.join(thief.client, token)
        self.assertEqual(Member.objects.filter(user=thief).count(), 0)
        self.assertFalse(access.can_access(self.fresh(thief), self.one))

    def test_an_invite_cannot_borrow_a_name(self):
        thief = self.staff_made("thief")
        self.site("thief.example", thief)
        self.send(thief, "PUT", "email/prefs/", {"email": "security@bank.example"}, 200)
        self.invite("victim@home.example", by=thief)
        self.assertNotIn("security@bank.example", mail.outbox[-1].subject)

    def test_a_suspended_admins_invite_is_dead(self):
        ann = self.member(role="admin")
        self.invite("second@login.example", by=ann, role="admin", team=ann.place.team_id)
        token = self.token()
        User.objects.filter(pk=ann.pk).update(is_active=False)
        second = self.person("second@login.example")
        self.join(second.client, token)
        self.assertFalse(access.can_access(self.fresh(second), self.one))

    def test_a_site_in_the_trash_still_counts(self):
        ann = self.member("ann@work.example", role="admin", sites=[self.one])
        cat = self.member("cat@work.example", role="viewer", sites=[self.one, self.two])
        self.assertEqual(self.send(ann, "PATCH", f"team/people/{cat.place.pk}/", {"role": "admin"}).status_code, 404)
        self.trash(self.two)
        res = self.send(ann, "PATCH", f"team/people/{cat.place.pk}/", {"role": "admin"})
        self.trash(self.two, False)
        self.assertEqual((res.status_code, access.role_on(self.fresh(cat), self.two)), (404, "viewer"))

    def test_a_site_taken_away_in_the_trash_stays_away(self):
        cat = self.member("cat@work.example", role="viewer", sites=[self.one, self.two])
        self.trash(self.two)
        self.send(self.boss, "PATCH", f"team/people/{cat.place.pk}/", {"sites": ["one.example"]}, 200)
        self.trash(self.two, False)
        self.assertFalse(access.can_access(self.fresh(cat), self.two))

    def test_someone_without_sites_is_not_under_every_admin(self):
        # email of a person never shown to ann
        ann = self.member("ann@work.example", role="admin", sites=[self.one])
        cat = self.member("client@secret.example", role="viewer", sites=[self.two])
        self.assertNotIn("client@secret.example", json.dumps(self.get(ann, "team/")))
        self.two.google_conn = None
        self.two.save()
        self.two.delete()
        res = self.send(ann, "PATCH", f"team/people/{cat.place.pk}/", {"role": "viewer", "sites": ["one.example"]})
        self.assertNotIn("client@secret.example", res.content.decode())

    def test_finished_tasks_leave_with_the_person(self):
        ann = self.member()
        task = self.send(self.boss, "POST", "s/one.example/tasks/",
                         {"title": "First", "state": "done", "person": ann.pk}, 201).json()["item"]["id"]
        self.send(self.boss, "DELETE", f"team/people/{ann.place.pk}/", ok=200)
        self.send(self.boss, "PATCH", f"s/one.example/tasks/{task}/", {"note": "secret plan"}, 200)
        self.assertNotIn("secret plan", str(exports.team_json(self.fresh(ann))))

    def test_reopening_does_not_give_it_back_to_someone_gone(self):
        ann = self.member()
        task = self.send(self.boss, "POST", "s/one.example/tasks/",
                         {"title": "First", "state": "done", "person": ann.pk}, 201).json()["item"]["id"]
        self.send(self.boss, "DELETE", f"team/people/{ann.place.pk}/", ok=200)
        self.send(self.boss, "PATCH", f"s/one.example/tasks/{task}/", {"state": "todo"}, 200)
        self.assertIsNone(Task.objects.get(pk=task).person)

    def test_an_admin_of_one_site_cannot_ask_who_else_is_in(self):
        ann = self.member("ann@work.example", role="admin", sites=[self.one])
        self.member("client@secret.example", role="viewer", sites=[self.two])
        self.invite("waiting@secret.example", role="viewer", all_sites=False, sites=["two.example"])
        ask = lambda email: self.send(ann, "POST", "team/invites/", {  # noqa: E731
            "email": email, "role": "viewer", "sites": ["one.example"], "team": ann.place.team_id}, 409).json()["error"]
        first, second = ask("client@secret.example"), ask("waiting@secret.example")
        # in the team or only invited, not said
        self.assertEqual(first, second)
        self.assertIn("already in the team or invited", first["message"])
        self.assertNotIn("two.example", str(first))

    # settings through an agent
    def test_an_agent_key_of_a_viewer_hides_the_properties(self):
        self.one.ga4_property, self.one.gsc_property = "properties/987654", "https://one.example/hidden-part/"
        self.one.save()
        ann = self.member(role="viewer")
        _, raw = auth.new_key(ann, "k", level="read")
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "get_site_settings", "arguments": {"domain": "one.example"}}}
        text = Client().post("/mcp/", json.dumps(body), content_type="application/json",
                             HTTP_AUTHORIZATION=f"Bearer {raw}").content.decode()
        self.assertIn("one.example", text)
        self.assertNotIn("987654", text)

    def test_a_role_that_is_a_list(self):
        cat = self.member("cat@work.example")
        self.boss.client.raise_request_exception = False
        self.send(self.boss, "PATCH", f"team/people/{cat.place.pk}/", {"role": []}, 400)

    def test_a_viewer_reading_starts_no_import(self):
        self.one.backfill_pending = True
        self.one.save()
        ann = self.member(role="viewer")
        with mock.patch("subprocess.Popen") as started:
            for path in ("setup/status/", "setup/sites/", "sites/", "today/"):
                ann.client.get(f"/api/{path}")
        self.assertFalse(started.called, started.call_args)

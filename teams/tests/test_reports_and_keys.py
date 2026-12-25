import json
from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from hooks.models import Channel
from reports import schedules
from reports.models import Portal, ReportDelivery, ReportReader, ReportSchedule
from teams import actions
from teams.models import Member
from tracker.mcp import auth, grants
from tracker.models import ApiKey, OAuthClient, OAuthCode, OAuthToken, ShareLink, hash_secret

from .base import TeamMixin

# (method, address) that costs the owner money or reaches a client
MEMBER_AND_UP = (
    ("POST", "data-quote/"), ("POST", "data-jobs/"), ("DELETE", "data-jobs/1/"), ("PUT", "live-positions/"),
    ("POST", "ai-answers/questions/"), ("DELETE", "ai-answers/questions/1/"), ("POST", "ai-answers/ask/"),
    ("POST", "speed/check/"), ("PUT", "report-design/"), ("DELETE", "report-design/"), ("POST", "portals/"),
    ("POST", "portals/preview/"), ("PATCH", "portals/1/"), ("DELETE", "portals/1/"), ("POST", "portals/1/link/"),
    ("POST", "report-emails/"), ("POST", "report-emails/preview/"), ("POST", "report-emails/test/"),
    ("PATCH", "report-emails/1/"), ("DELETE", "report-emails/1/"), ("POST", "report-emails/1/answer/"),
    ("POST", "share/preview/"),
)


class RoleTests(TeamMixin, TestCase):
    def test_spending_and_clients_need_a_member(self):
        ann = self.member()
        for role, low in (("viewer", True), ("contributor", True), ("member", False), ("admin", False)):
            Member.objects.filter(user=ann).update(role=role)
            for method, path in MEMBER_AND_UP:
                res = self.send(ann, method, f"s/one.example/{path}")
                code = res.json().get("error", {}).get("code")
                self.assertEqual(code in ("forbidden", "read_only", "not_allowed"), low, f"{role} {method} {path}: {code}")
                self.assertNotEqual(res.status_code, 500, path)

    def test_keys_limits_and_the_switch_stay_with_the_owner(self):
        ann = self.member(role="admin")
        for method, path in (("POST", "setup/"), ("POST", "key/"), ("DELETE", "key/")):
            self.send(ann, method, f"s/one.example/ai-answers/{path}", {"company": "openai", "limit": 5, "on": True}, 403)
        self.assertFalse(self.get(ann, "s/one.example/ai-answers/")["setup"]["manage"])
        self.assertTrue(self.get(self.boss, "s/one.example/ai-answers/")["setup"]["manage"])


class LeaveTests(TeamMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.ann = self.member()
        self.portal = self.make_portal("both", self.one, self.two)
        self.make_portal("one", self.one)
        for site in (self.one, self.two):
            row = ReportSchedule.objects.create(site=site, created_by=self.ann, since=timezone.now())
            row.readers.add(ReportReader.objects.create(site=site, email="client@c.example"))

    def make_portal(self, name, *sites):
        row = Portal.objects.create(created_by=self.ann, name=name, token_hash=ShareLink.hash_token(name))
        row.sites.set(sites)
        return row

    def app(self, limited):
        key = ApiKey.objects.create(user=self.ann, name="App", prefix="rta_x", key_hash=f"h{limited}", level="change",
                                    via="app", limited=limited)
        if limited:
            key.sites.set([self.one, self.two])
        token, later = f"{auth.ACCESS_PREFIX}{limited}", timezone.now() + timedelta(hours=1)
        OAuthToken.objects.create(key=key, access_hash=ApiKey.hash_key(token), access_until=later,
                                  refresh_hash=f"r{limited}", refresh_until=later)
        return token

    def opens(self, token):
        ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_sites", "arguments": {}}}
        res = Client().post(reverse("rt:mcp"), json.dumps(ask), content_type="application/json",
                            HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(res.status_code, 200, res.content)
        return {d for d in ("one.example", "two.example") if d in res.content.decode()}

    def shorter(self):
        self.send(self.boss, "PATCH", f"team/people/{self.ann.place.pk}/", {"all_sites": False, "sites": ["two.example"]}, 200)

    def test_portals_and_reports_end_for_the_lost_site(self):
        self.shorter()
        self.assertEqual([(p.name, [s.domain for s in p.sites.all()]) for p in Portal.objects.all()],
                         [("both", ["two.example"])])
        self.assertEqual(list(ReportSchedule.objects.values_list("site__domain", flat=True)), ["two.example"])
        # nobody's address stays behind
        self.assertEqual(list(ReportReader.objects.values_list("site__domain", flat=True)), ["two.example"])
        # nothing comes back by itself
        self.send(self.boss, "PATCH", f"team/people/{self.ann.place.pk}/", {"all_sites": True}, 200)
        self.assertEqual((Portal.objects.count(), self.portal.sites.count(), ReportSchedule.objects.count()), (1, 1, 1))

    def test_slack_channels_forget_the_lost_site(self):
        row = Channel.objects.create(user=self.ann, kind=Channel.SLACK, name="Slack", secret="x", hint="x", limited=True)
        row.sites.set([self.one, self.two])
        self.shorter()
        self.assertEqual([s.domain for s in row.sites.all()], ["two.example"])

    def test_all_of_it_ends_with_the_person(self):
        self.send(self.boss, "DELETE", f"team/people/{self.ann.place.pk}/", ok=200)
        for model in (Portal, ReportSchedule, ReportReader):
            self.assertFalse(model.objects.exists(), model)

    def test_a_site_in_the_trash_is_let_go_too(self):
        type(self.one).all_objects.filter(pk=self.one.pk).update(trashed_at=timezone.now())
        actions.remove(self.ann.place)
        type(self.one).all_objects.update(trashed_at=None)
        self.assertFalse(Portal.objects.exists() or ReportSchedule.objects.exists())

    def test_a_viewer_keeps_what_clients_use(self):
        self.send(self.boss, "PATCH", f"team/people/{self.ann.place.pk}/", {"role": "viewer"}, 200)
        self.assertEqual((Portal.objects.count(), ReportSchedule.objects.count()), (2, 2))

    def make_one(self, user, **over):
        data = {"name": "Client", "sites": ["one.example"], "params": "range=28d", **over}
        made = self.send(user, "POST", "s/one.example/portals/", data, 201).json()
        return f"s/one.example/portals/{made['portal']['id']}/", made["url"].replace("https://app.example", "")

    def test_a_viewers_portals_stay_open_and_locked_to_them(self):
        one, url = self.make_one(self.ann)
        self.send(self.boss, "PATCH", f"team/people/{self.ann.place.pk}/", {"role": "viewer"}, 200)
        self.assertEqual(Client().get(f"{url}api/sites/").status_code, 200)
        self.send(self.ann, "POST", f"{one}link/", ok=403)
        self.send(self.boss, "POST", f"{one}link/", ok=200)

    def test_only_its_maker_or_the_owner_changes_a_portals_link(self):
        same = {"name": "Client", "sites": ["one.example"], "params": "range=28d"}
        one, url = self.make_one(self.boss, password="client-Only-1")
        listed = {p["id"]: p for p in self.get(self.ann, "s/one.example/portals/")["portals"]}
        self.assertFalse(listed[int(one.split("/")[-2])]["owns"])
        self.send(self.ann, "POST", f"{one}link/", ok=403)
        for password in ("", "ann-knows-this"):
            res = self.send(self.ann, "PATCH", one, {**same, "password": password}, 403)
            self.assertIn("Ask one of them", res.json()["error"]["message"])
        self.send(self.ann, "PATCH", one, {**same, "name": "Client B"}, 200)
        self.assertEqual(Client().get(f"{url}api/sites/").status_code, 401)
        self.send(self.boss, "POST", f"{one}link/", ok=200)
        # hers: herself and the owner
        hers, _ = self.make_one(self.ann)
        cat = self.member("cat@work.example", role="admin")
        self.send(cat, "POST", f"{hers}link/", ok=403)
        self.send(cat, "PATCH", hers, {**same, "password": ""}, 200)
        self.send(cat, "PATCH", hers, {**same, "password": "cat-knows-this"}, 403)
        for user in (self.ann, self.boss):
            self.send(user, "POST", f"{hers}link/", ok=200)
            self.send(user, "PATCH", hers, {**same, "password": "client-Only-2"}, 200)

    def test_no_new_link_by_taking_a_site_out_and_back(self):
        mine = self.site("mine.example", self.ann)
        actions.share_site(self.ann, mine, self.ann.place.team)
        one, _ = self.make_one(self.boss, sites=["one.example", "mine.example"])
        path = one.replace("one.example", "mine.example")
        self.send(self.ann, "PATCH", path, {"name": "Client", "sites": ["mine.example"]}, 200)
        actions.unshare_site(self.ann, mine)
        self.send(self.ann, "POST", f"{path}link/", ok=404)

    def test_a_person_leaves_every_report(self):
        reader = ReportReader.objects.get(site=self.one)
        row = ReportSchedule.objects.create(site=self.one, created_by=self.boss, since=timezone.now())
        hers, stopped = (ReportReader.objects.create(site=s, email=self.ann.email.lower()) for s in (self.one, self.two))
        row.readers.set([reader, hers])
        both = ReportSchedule.objects.create(site=self.two, created_by=self.boss, since=timezone.now())
        both.readers.set([stopped])
        ReportReader.objects.filter(pk=stopped.pk).update(stopped_at=timezone.now())
        day = timezone.localdate()
        sent = ReportDelivery.objects.create(schedule=row, reader=hers, period=day, start=day, end=day)
        path = f"/share/{schedules.token_of(sent)}/"
        self.assertEqual(Client().get(path).status_code, 200)
        self.send(self.boss, "DELETE", f"team/people/{self.ann.place.pk}/", ok=200)
        self.assertEqual([r.email for r in row.readers.all()], ["client@c.example"])
        self.assertEqual(Client().get(path).status_code, 404)
        # still unsubscribed, on no report
        self.assertEqual(list(ReportReader.objects.filter(email=self.ann.email)), [stopped])
        self.assertFalse(both.readers.exists())

    def test_app_sign_ins_lose_the_site(self):
        some, every = self.app(True), self.app(False)
        self.assertEqual((self.opens(some), self.opens(every)), ({"one.example", "two.example"},) * 2)
        self.shorter()
        self.assertEqual((self.opens(some), self.opens(every)), ({"two.example"},) * 2)
        actions.remove(Member.objects.get(user=self.ann))
        self.assertEqual((self.opens(some), self.opens(every)), (set(), set()))
        # one limited to sites gets nothing back
        self.member()
        self.assertEqual((self.opens(some), self.opens(every)), (set(), {"one.example", "two.example"}))

    def test_a_sign_in_under_way_opens_only_what_is_left(self):
        client = OAuthClient.objects.create(client_id="c", kind="registered", name="App")
        raw = grants.open_code(self.ann, client, "https://app.example/back", "x" * 43, "read", [self.one, self.two])
        self.shorter()
        code = OAuthCode.objects.get(code_hash=hash_secret(raw))
        self.assertEqual([s.domain for s in grants._connect(code).sites.all()], ["two.example"])

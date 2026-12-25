from datetime import date

from django.test import TestCase

from teams.models import Invite, Member
from tracker import access
from tracker.models import AlertEvent, AlertSetting, Portfolio, UserSitePref
from tracker.notify.models import PageAlertSetting

from .base import TeamMixin


class ManageTests(TeamMixin, TestCase):
    def path(self, user):
        return f"team/people/{user.place.pk}/"

    def test_change_role_and_sites(self):
        ann = self.member()
        self.send(self.boss, "PATCH", self.path(ann), {"role": "viewer"}, 200)
        self.assertEqual((access.role_on(ann, self.one), access.role_on(ann, self.two)), ("viewer", "viewer"))
        self.send(self.boss, "PATCH", self.path(ann), {"all_sites": False, "sites": ["two.example"]}, 200)
        self.assertEqual((access.role_on(ann, self.one), access.role_on(ann, self.two)), (None, "viewer"))
        for data, code in (({"all_sites": False, "sites": []}, 400), ({"role": "owner"}, 400),
                           ({"sites": ["foreign.example"]}, 404)):
            self.send(self.boss, "PATCH", self.path(ann), data, code)

    def test_nobody_below_admin_manages_people(self):
        bob = self.member("bob@work.example")
        self.invite("new@work.example")
        invite = Invite.objects.get()
        for role in ("viewer", "contributor", "member"):
            Member.objects.filter(user__email="ann@work.example").delete()
            ann = self.member(role=role)
            self.invite("x@work.example", by=ann, ok=404, team=ann.place.team_id)
            self.send(ann, "PATCH", self.path(bob), {"role": "viewer"}, 404)
            self.send(ann, "DELETE", self.path(bob), ok=404)
            self.send(ann, "DELETE", f"team/invites/{invite.pk}/", ok=404)
            self.assertNotIn("bob@work.example", str(self.get(ann, "team/")))
        self.assertEqual(Member.objects.get(user=bob).role, "member")

    def test_an_admin_manages_people_but_not_the_owner_or_himself(self):
        ann, bob = self.member(role="admin"), self.member("bob@work.example")
        self.send(ann, "PATCH", self.path(bob), {"role": "viewer"}, 200)
        self.send(ann, "PATCH", self.path(ann), {"role": "viewer"}, 403)
        self.invite("boss@agency.example", by=ann, ok=409, team=ann.place.team_id)
        self.invite("new@work.example", by=ann, team=ann.place.team_id)
        self.send(ann, "PATCH", "team/", {"name": "Mine"}, 200)
        self.assertEqual(self.boss.own_team.name, "")

    def test_an_admin_of_some_sites_gives_no_more(self):
        ann = self.member(role="admin", sites=[self.one])
        bob, eve = self.member("bob@work.example"), self.member("eve@work.example", sites=[self.one])
        sam = self.member("sam@client.example", sites=[self.two])
        team = {"team": ann.place.team_id}
        self.invite("n@work.example", by=ann, ok=403, **team)
        self.invite("n@work.example", by=ann, ok=404, all_sites=False, sites=["two.example"], **team)
        self.invite("n@work.example", by=ann, all_sites=False, sites=["one.example"], **team)
        for user in (bob, sam):
            self.send(ann, "PATCH", self.path(user), {"role": "viewer"}, 404)
            self.send(ann, "DELETE", self.path(user), ok=404)
        self.send(ann, "PATCH", self.path(eve), {"sites": ["one.example", "two.example"]}, 404)
        self.send(ann, "PATCH", self.path(eve), {"all_sites": True}, 403)
        text = str(self.get(ann, "team/"))
        self.assertIn("bob@work.example", text)
        # a client of the other site stays unseen
        for word in ("sam@client.example", "two.example"):
            self.assertNotIn(word, text)

    def test_invites_end_with_the_power_to_invite(self):
        for data in ({"role": "member"}, {"all_sites": False, "sites": ["one.example"]}, None):
            Member.objects.all().delete()
            ann = self.member(role="admin")
            self.invite("new@work.example", by=ann, team=ann.place.team_id)
            self.send(self.boss, "PATCH" if data else "DELETE", self.path(ann), data, 200)
            self.assertFalse(Invite.objects.exists(), data)

    def test_leave(self):
        ann, bob = self.member(), self.member("bob@work.example")
        self.assertEqual([t["owner"] for t in self.get(ann, "team/")["joined"]], ["boss@agency.example"])
        self.send(ann, "DELETE", self.path(ann), ok=200)
        self.assertIsNone(access.role_on(self.fresh(ann), self.one))
        self.assertEqual(access.role_on(bob, self.one), "member")

    def test_removal_clears_what_is_left_behind(self):
        ann = self.member()
        own = self.site("ann.example", ann)
        folder = Portfolio.objects.create(owner=ann, name="p", color="#3b6fe8")
        folder.sites.set([self.one, own])
        for site in (self.one, own):
            AlertSetting.objects.create(user=ann, site=site, enabled=True)
            PageAlertSetting.objects.create(user=ann, site=site, enabled=True)
            UserSitePref.objects.create(user=ann, site=site, favourite=True)
            AlertEvent.objects.create(user=ann, site=site, kind="site", label="x", metric="clicks", before=9, after=1,
                                      window_start=date(2026, 12, 1), window_end=date(2026, 12, 7))
        AlertSetting.objects.create(user=self.boss, site=self.one, enabled=True)
        self.send(self.boss, "DELETE", self.path(ann), ok=200)
        self.assertEqual([s.domain for s in folder.sites.all()], ["ann.example"])
        for model in (AlertSetting, PageAlertSetting, UserSitePref, AlertEvent):
            self.assertEqual([r.site.domain for r in model.objects.filter(user=ann)], ["ann.example"], model)
        self.assertTrue(AlertSetting.objects.filter(user=self.boss, site=self.one).exists())

    def test_losing_one_of_two_sites(self):
        ann = self.member()
        for site in (self.one, self.two):
            AlertSetting.objects.create(user=ann, site=site, enabled=True)
        self.send(self.boss, "PATCH", self.path(ann), {"all_sites": False, "sites": ["two.example"]}, 200)
        self.assertEqual([r.site.domain for r in AlertSetting.objects.filter(user=ann)], ["two.example"])

    def test_the_other_team_still_opens_it(self):
        ann = self.member(sites=[self.one])
        AlertSetting.objects.create(user=ann, site=self.one, enabled=True)
        self.member("bob@work.example")
        self.send(self.stranger, "DELETE", self.path(ann), ok=404)
        self.assertEqual(access.role_on(ann, self.one), "member")


class WhoseSiteTests(TeamMixin, TestCase):
    def test_the_list_says_whose_site_it_is(self):
        ann = self.member(role="viewer")
        self.site("ann.example", ann)
        got = {s["domain"]: (s["team"], s["role"]) for s in self.get(ann, "sites/")["sites"]}
        self.assertEqual(got, {"ann.example": ("", "owner"), "one.example": ("boss@agency.example", "viewer"),
                               "two.example": ("boss@agency.example", "viewer")})
        self.send(self.boss, "PATCH", "team/", {"name": "Acme"}, 200)
        self.assertIn(("Acme", "viewer"), {(s["team"], s["role"]) for s in self.get(ann, "sites/")["sites"]})
        self.assertEqual({s["team"] for s in self.get(self.boss, "sites/")["sites"]}, {""})

    def test_the_main_button_is_only_there_for_who_may_use_it(self):
        ann = self.member(role="viewer")
        for role, shown in (("viewer", ()), ("contributor", ("notes", "keywords", "topics")),
                            ("member", ("notes", "keywords", "topics", "competitors", "links", "settings"))):
            Member.objects.filter(pk=ann.place.pk).update(role=role)
            for page in ("notes", "keywords", "topics", "competitors", "links", "settings"):
                html = ann.client.get(f"/one.example/{page}/", follow=True).content.decode()
                self.assertIn('id="cta"', html, page)
                self.assertEqual('id="cta" style="display:none"' not in html, page in shown, (role, page))

    def test_pages_know_the_role(self):
        ann = self.member(role="contributor")
        html = ann.client.get("/one.example/notes/").content.decode()
        self.assertIn('"role": "contributor"', html)
        self.assertIn('"team": "boss@agency.example"', html)

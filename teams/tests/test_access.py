from django.test import RequestFactory, TestCase

from teams.models import Member, TeamSite
from tracker import access
from tracker.mcp import auth
from tracker.models import BingConnection, GoogleConnection, Portfolio, ShareLink, Site

from .base import TeamMixin, User


def names(sites):
    return sorted(s.domain for s in sites)


class RuleTests(TeamMixin, TestCase):
    def test_all_sites_means_later_ones_too(self):
        ann = self.member()
        self.assertEqual(names(access.sites_for(ann)), ["one.example", "two.example"])
        self.site("three.example", self.boss)
        self.assertEqual(names(access.sites_for(ann)), ["one.example", "three.example", "two.example"])

    def test_chosen_sites_only(self):
        ann = self.member(sites=[self.one])
        self.site("three.example", self.boss)
        self.assertEqual(names(access.sites_for(ann)), ["one.example"])
        self.assertIsNone(access.role_on(ann, self.two))
        self.assertFalse(access.can_access(ann, self.foreign))

    def test_a_chosen_site_that_changes_hands_is_shut(self):
        ann = self.member(sites=[self.one])
        Site.objects.filter(pk=self.one.pk).update(google_conn=self.foreign.google_conn)
        self.assertEqual(names(access.sites_for(ann)), [])
        self.assertIsNone(access.role_on(ann, Site.objects.get(pk=self.one.pk)))

    def test_the_levels(self):
        for role, level in (("viewer", 0), ("contributor", 1), ("member", 2), ("admin", 3)):
            Member.objects.all().delete()
            ann = self.member(role=role)
            got = (access.can_contribute, access.can_edit, access.can_manage)
            self.assertEqual([f(ann, self.one) for f in got], [level > n for n in range(3)], role)
            self.assertFalse(access.owns_site(ann, self.one))
        self.assertTrue(access.can_manage(self.boss, self.one))
        self.assertEqual(access.role_on(self.boss, self.one), "owner")

    def test_several_teams_and_own_sites(self):
        ann = self.member(role="viewer")
        own = self.site("ann.example", ann)
        self.member(role="admin", owner=self.stranger)
        roles = access.roles_on(ann, Site.objects.select_related("google_conn", "bing_conn"))
        self.assertEqual({s.domain: roles[s.pk] for s in Site.objects.all()},
                         {"ann.example": "owner", "one.example": "viewer", "two.example": "viewer",
                          "foreign.example": "admin"})
        # and nobody sees hers
        for user in (self.boss, self.stranger):
            self.assertFalse(access.can_access(user, own))

    def test_the_best_role_wins(self):
        ann = self.member(role="viewer", sites=[self.one])
        BingConnection.objects.create(owner=self.stranger, secret="x")
        Site.objects.filter(pk=self.one.pk).update(bing_conn=BingConnection.objects.get())
        self.member(role="member", owner=self.stranger)
        self.assertEqual(access.role_on(ann, Site.objects.get(pk=self.one.pk)), "member")

    def test_a_closed_owner_shares_nothing(self):
        ann = self.member()
        User.objects.filter(pk=self.boss.pk).update(is_active=False)
        self.assertEqual(names(access.sites_for(ann)), [])
        self.assertIsNone(access.role_on(ann, self.one))

    def test_members_do_not_see_each_others_sites(self):
        ann, bob = self.member(), self.member("bob@work.example")
        own = self.site("ann.example", ann)
        self.assertFalse(access.can_access(bob, own))
        self.assertFalse(access.can_access(self.boss, own))

    def test_the_servers_team_never_gets_person_sites(self):
        root = User.objects.create_user("root", "root@x.example", is_superuser=True, is_staff=True)
        loose = self.site("loose.example", None)
        ann = self.member(owner=root)
        self.assertEqual(names(access.sites_for(ann)), ["loose.example"])
        self.assertEqual(access.role_on(ann, loose), "member")
        self.assertIsNone(access.owner_of(loose))
        # no longer an admin, nothing left to share
        User.objects.filter(pk=root.pk).update(is_superuser=False, is_staff=False)
        self.assertEqual(names(access.sites_for(ann)), [])

    def test_a_shared_portfolio_still_edits(self):
        root = User.objects.create_user("root", "root@x.example", is_superuser=True, is_staff=True)
        ann = self.member(role="viewer", sites=[self.one])
        loose = self.site("loose.example", None)
        folder = Portfolio.objects.create(owner=root, name="p", color="#3b6fe8")
        folder.sites.set([loose])
        folder.shared_with.add(ann)
        self.assertEqual((access.role_on(ann, loose), access.role_on(ann, self.one)), ("member", "viewer"))

    def test_a_limited_key_limits_the_role(self):
        ann = self.member()
        ann.key_sites = frozenset([self.two.pk])
        self.assertIsNone(access.role_on(ann, self.one))
        self.assertEqual(access.role_on(ann, self.two), "member")
        self.assertEqual(names(access.sites_for(ann)), ["two.example"])


class PeopleTests(TeamMixin, TestCase):
    def test_who_a_task_can_go_to(self):
        ann, bob = self.member(sites=[self.one]), self.member("bob@work.example", role="contributor")
        self.member("eve@work.example", role="viewer")
        got = lambda user, site: [u.email for u in access.people_for(user, site)]  # noqa: E731
        everyone = ["ann@work.example", "bob@work.example", "boss@agency.example"]
        self.assertEqual(got(self.boss, self.one), everyone)
        self.assertEqual(got(ann, self.one), everyone)
        self.assertEqual(got(bob, self.two), ["bob@work.example", "boss@agency.example"])
        self.assertEqual(got(ann, self.two), [])
        self.assertEqual(got(self.stranger, self.one), [])

    def test_names_only_between_people_on_the_same_site(self):
        ann, bob = self.member(sites=[self.one]), self.member("bob@client.example", sites=[self.two])
        eve = self.member("eve@work.example")
        self.assertEqual(access.name_for(ann, bob), "another user")
        for viewer, seen in ((ann, eve), (ann, self.boss), (self.boss, bob), (eve, bob)):
            self.assertEqual(access.name_for(self.fresh(viewer), seen), seen.get_username())
        self.assertEqual(access.name_for(self.stranger, ann), "another user")


class OwnSiteTests(TeamMixin, TestCase):
    def test_a_member_adds_their_own(self):
        ann = self.member()
        eve = self.member("eve@work.example", role="viewer")
        limited = self.member("lim@work.example", sites=[self.one])
        own = self.site("ann.example", ann)
        self.send(ann, "PUT", "team/sites/ann.example/", {"team": ann.place.team_id}, 200)
        self.assertEqual({u.email: access.role_on(u, own) for u in (ann, self.boss, eve, limited)},
                         {"ann@work.example": "owner", "boss@agency.example": "admin", "eve@work.example": "viewer",
                          "lim@work.example": None})
        self.assertEqual(access.owner_of(own), self.boss)
        # her Google login stays hers
        self.assertFalse(access.owns_site(self.boss, own))
        row = next(s for s in self.get(self.boss, "account/site-connections/")["sites"] if s["domain"] == "ann.example")
        self.assertEqual((row["can_edit"], row["account"], row["search"]), (False, None, None))

    def test_who_may_not_add(self):
        for role in ("viewer", "contributor"):
            Member.objects.all().delete()
            ann = self.member(role=role)
            own = Site.objects.filter(domain="ann.example").first() or self.site("ann.example", ann)
            self.send(ann, "PUT", "team/sites/ann.example/", {"team": ann.place.team_id}, 404)
        Member.objects.all().delete()
        ann = self.member()
        self.send(ann, "PUT", "team/sites/one.example/", {"team": ann.place.team_id}, 403)
        self.send(self.stranger, "PUT", "team/sites/foreign.example/", {"team": ann.place.team_id}, 404)
        self.assertFalse(TeamSite.objects.exists())
        self.assertFalse(access.can_access(self.boss, own))

    def test_it_goes_back(self):
        ann = self.member()
        own = self.site("ann.example", ann)
        put = lambda: self.send(ann, "PUT", "team/sites/ann.example/", {"team": ann.place.team_id}, 200)  # noqa: E731
        put()
        self.send(self.boss, "DELETE", "team/sites/ann.example/", ok=200)
        self.assertFalse(access.can_access(self.boss, own))
        put()
        self.send(ann, "DELETE", "team/sites/ann.example/", ok=200)
        self.assertFalse(access.can_access(self.boss, own))
        put()
        self.send(self.boss, "DELETE", f"team/people/{ann.place.pk}/", ok=200)
        self.assertFalse(access.can_access(self.boss, own))
        self.assertEqual(names(access.sites_for(self.fresh(ann))), ["ann.example"])

    def test_nobody_keeps_a_link_to_a_site_that_went_back(self):
        from accounts import removal
        from accounts.models import Removal
        from tracker.share import links

        for end in ("remove", "close"):
            Member.objects.all().delete()
            ann, bob = self.member(), self.member("bob@work.example")
            own = Site.objects.filter(domain="ann.example").first() or self.site("ann.example", ann)
            TeamSite.objects.create(site=own, team=ann.place.team, added_by=ann)
            links.create(own, bob, "")
            if end == "remove":
                self.send(self.boss, "DELETE", f"team/people/{ann.place.pk}/", ok=200)
            else:
                removal.close(Removal.objects.create(user=self.boss))
            self.assertFalse(ShareLink.objects.filter(site=own, revoked__isnull=True).exists(), end)
            self.assertFalse(TeamSite.objects.exists())

    def test_a_site_that_changes_hands_leaves_the_team(self):
        ann = self.member()
        own = self.site("ann.example", ann)
        TeamSite.objects.create(site=own, team=ann.place.team, added_by=ann)
        Site.objects.filter(pk=own.pk).update(google_conn=self.foreign.google_conn)
        self.assertFalse(access.can_access(self.boss, own))
        self.assertEqual(access.owner_of(Site.objects.get(pk=own.pk)), self.stranger)


class SecretTests(TeamMixin, TestCase):
    def test_the_owners_connections_do_nothing_for_an_admin_of_the_team(self):
        ann = self.member(role="admin")
        conn = self.one.google_conn
        for method, path in (("GET", f"account/connections/google/{conn.pk}/sites/"),
                             ("POST", f"account/connections/google/{conn.pk}/sites/"),
                             ("GET", f"account/connections/google/{conn.pk}/properties/"),
                             ("POST", f"account/connections/google/{conn.pk}/"),
                             ("DELETE", f"account/connections/google/{conn.pk}/")):
            self.assertEqual(self.send(ann, method, path, {"sites": ["two.example"]}).status_code, 404, path)
        self.assertEqual(self.get(ann, "account/properties/")["accounts"], [])
        self.assertEqual(self.get(ann, "account/connections/")["google"], [])
        self.send(ann, "PATCH", "account/sites/one.example/", {"google_account": conn.pk, "search_console": "x"}, 403)
        self.send(ann, "DELETE", "account/sites/one.example/", {"confirm": "one.example"}, 403)
        self.assertTrue(GoogleConnection.objects.filter(pk=conn.pk, secret="x").exists())
        text = str(self.get(ann, "account/site-connections/"))
        self.assertNotIn("sc-domain", text)
        self.assertNotIn("boss@agency.example", text)

    def test_a_share_link_dies_with_the_access_of_its_maker(self):
        from tracker.share import links

        ann = self.member()
        _, token = links.create(self.one, ann, "")
        self.assertIsNotNone(links.resolve(token))
        self.send(self.boss, "DELETE", f"team/people/{ann.place.pk}/", ok=200)
        self.assertIsNone(links.resolve(token))
        self.assertIsNotNone(ShareLink.objects.get().revoked)
        # coming back does not reopen it
        self.member()
        self.assertIsNone(links.resolve(token))

    def test_an_agent_key_dies_with_the_access(self):
        ann = self.member()
        _, raw = auth.new_key(ann, "k", level="change")
        key, limited = auth.new_key(ann, "k", level="read", sites=[self.one])
        seen = lambda raw: names(access.sites_for(auth.authenticate(  # noqa: E731
            RequestFactory().post("/mcp/", HTTP_AUTHORIZATION=f"Bearer {raw}")).user))
        self.assertEqual((seen(raw), seen(limited)), (["one.example", "two.example"], ["one.example"]))
        self.send(self.boss, "DELETE", f"team/people/{ann.place.pk}/", ok=200)
        self.assertEqual((seen(raw), seen(limited)), ([], []))
        self.assertEqual(key.sites.count(), 0)

    def test_caches_do_not_outlive_access(self):
        ann = self.member()
        path = "/api/s/one.example/meta/"
        self.assertEqual(self.boss.client.get(path).status_code, 200)
        self.assertEqual(ann.client.get(path).status_code, 200)
        self.send(self.boss, "DELETE", f"team/people/{ann.place.pk}/", ok=200)
        self.assertEqual(ann.client.get(path).status_code, 404)
        self.assertNotIn("one.example", str(self.get(ann, "sites/")) + str(self.get(ann, "today/")))

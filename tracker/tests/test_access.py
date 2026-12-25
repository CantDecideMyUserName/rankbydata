import json
from datetime import date

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from competitors.models import Competitor
from tracker import access
from tracker.mcp import auth
from tracker.models import (
    AiSetupRun, ApiKey, ContentGroup, GoogleConnection, IndexSitemap, Note, OppAction, Portfolio, ShareLink, Site,
    SiteMigration, TopicCluster,
)
from tracker.sitechoice import visible_sites

User = get_user_model()
MINE, THEIRS = "mine.example", "theirs.example"


def api(name, *args):
    return reverse(f"rt:api:{name}", args=args)


def page(name, domain):
    return reverse(f"dash:{name}", args=[domain])


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_user("boss", password="pw-test-123", is_staff=True)
        self.owner = User.objects.create_user("owner", password="pw-test-123", is_staff=True)
        self.member = User.objects.create_user("member", password="pw-test-123")
        self.mine = Site.objects.create(name="Mine", domain=MINE, gsc_property=f"sc-domain:{MINE}")
        self.theirs = Site.objects.create(name="Theirs", domain=THEIRS, gsc_property=f"sc-domain:{THEIRS}")
        self.shared = Portfolio.objects.create(owner=self.owner, name="Shared")
        self.shared.sites.add(self.mine)
        self.shared.shared_with.add(self.member)
        self.hidden = Portfolio.objects.create(owner=self.admin, name="Hidden")
        self.hidden.sites.add(self.theirs)
        self.client.force_login(self.member)

    def assert_gone(self, res):
        self.assertEqual(res.status_code, 404, res.content[:200])

    def send(self, method, url, data=None):
        return getattr(self.client, method)(url, json.dumps(data or {}), content_type="application/json")


class AccessRuleTests(Base):
    def domains(self, user):
        return sorted(access.sites_for(user).values_list("domain", flat=True))

    def test_rules(self):
        self.assertEqual(self.domains(self.admin), [MINE, THEIRS])
        self.assertEqual(self.domains(self.member), [MINE])
        self.assertEqual(self.domains(self.owner), [MINE, THEIRS])
        self.assertEqual(self.domains(User.objects.create_user("nobody")), [])
        self.assertTrue(access.can_access(self.member, self.mine))
        self.assertFalse(access.can_access(self.member, self.theirs))

    def test_superuser_is_admin(self):
        boss = User.objects.create_user("root", is_superuser=True)
        self.assertEqual(self.domains(boss), [MINE, THEIRS])

    def test_portfolio_shared_flag_grants_no_site(self):
        self.hidden.shared = True
        self.hidden.save()
        self.assertEqual(self.domains(self.member), [MINE])
        self.assertNotIn(self.hidden, access.portfolios_for(self.member))

    def test_connection_owner_sees_its_sites(self):
        conn = GoogleConnection.objects.create(owner=self.member, client_email="b@x.iam", secret="x")
        self.theirs.google_conn = conn
        self.theirs.save()
        self.assertEqual(self.domains(self.member), [MINE, THEIRS])
        self.assertEqual(self.client.get(page("keywords", THEIRS)).status_code, 200)

    def test_inactive_user_sees_nothing_new(self):
        self.assertEqual(self.domains(User.objects.create_user("x", is_active=False)), [])


class PageTests(Base):
    def test_member_pages(self):
        for name in ("performance", "keywords", "settings", "settings_brand", "topics", "settings_sharing", "alerts",
                     "indexing", "notes", "opportunities", "competitors"):
            self.assertEqual(self.client.get(page(name, MINE)).status_code, 200, name)
            self.assert_gone(self.client.get(page(name, THEIRS)))

    def test_admin_sees_all(self):
        self.client.force_login(self.admin)
        for domain in (MINE, THEIRS):
            self.assertEqual(self.client.get(page("keywords", domain)).status_code, 200)

    def test_unknown_site_same_as_forbidden(self):
        a = self.client.get(page("keywords", THEIRS))
        b = self.client.get(page("keywords", "nope.example"))
        self.assertEqual((a.status_code, a.content), (b.status_code, b.content))

    def test_switcher_and_choose_sites(self):
        self.assertNotIn(THEIRS, self.client.get(page("keywords", MINE)).content.decode())
        self.assertNotIn(THEIRS, self.client.get(reverse("dash:sites")).content.decode())
        self.assertEqual([s.domain for s in visible_sites(self.member)], [MINE])

    def test_set_up_all_sites(self):
        data = self.client.get(api("setup_sites")).json()
        self.assertNotIn(THEIRS, json.dumps(data))
        r = self.send("post", api("setup_apply"), {"sites": {THEIRS: {}}})
        self.assert_gone(r)
        r = self.send("post", api("setup_ai"), {"domains": [THEIRS]})
        missing = self.send("post", api("setup_ai"), {"domains": ["missing.example"]})
        self.assertIn(r.status_code, (404, 409))
        self.assertEqual((r.status_code, r.content.decode().replace(THEIRS, "")),
                         (missing.status_code, missing.content.decode().replace("missing.example", "")))

    def test_users_page_hidden_from_members(self):
        self.assert_gone(self.client.get(reverse("dash:account_users")))
        self.assert_gone(self.client.get("/api/account/users/"))
        self.assert_gone(self.send("post", "/api/account/users/", {"name": "z", "password": "x"}))


class ApiTests(Base):
    def test_section_and_export(self):
        self.assert_gone(self.client.get(api("queries", THEIRS)))
        self.assert_gone(self.client.get(api("export", THEIRS, "queries")))
        self.assert_gone(self.client.get(api("expand", THEIRS, "queries")))
        self.assert_gone(self.client.get(api("compare", THEIRS)))
        self.assert_gone(self.client.get(api("opps_striking_export", THEIRS)))
        self.assert_gone(self.client.get(api("indexing_export", THEIRS)))
        r = self.client.get(api("queries", THEIRS))
        self.assertEqual(r.json()["error"]["message"], "Site not found.")
        self.assertNotEqual(self.client.get(api("queries", MINE)).status_code, 404)

    def test_writes_blocked(self):
        for name, method in (("notes", "post"), ("settings_clusters", "post"), ("share_link", "post"),
                             ("alert_settings", "put"), ("indexing_inspect", "post"), ("ai_quick", "post"),
                             ("prefs", "put")):
            self.assert_gone(self.send(method, api(name, THEIRS), {}))
        self.assert_gone(self.client.get(api("markers", THEIRS)))

    def test_object_ids_from_other_site(self):
        note = Note.objects.create(site=self.theirs, date=date(2026, 11, 1), title="t")
        mine_note = Note.objects.create(site=self.mine, date=date(2026, 11, 1), title="m")
        cluster = TopicCluster.objects.create(site=self.theirs, name="c", rules=[])
        group = ContentGroup.objects.create(site=self.theirs, name="g", rules=[])
        action = OppAction.objects.create(site=self.theirs, kind="striking", key_hash="a" * 40, status="todo")
        sitemap = IndexSitemap.objects.create(site=self.theirs, url="https://theirs.example/s.xml", origin="manual")
        run = AiSetupRun.objects.create(site=self.theirs)
        for dom in (THEIRS, MINE):
            self.assert_gone(self.client.get(api("note", dom, note.pk)))
            self.assert_gone(self.send("patch", api("note", dom, note.pk), {"title": "x"}))
            self.assert_gone(self.send("delete", api("note", dom, note.pk)))
            self.assert_gone(self.client.get(api("settings_cluster", dom, cluster.pk)))
            self.assert_gone(self.send("delete", api("settings_cluster", dom, cluster.pk)))
            self.assert_gone(self.client.get(api("settings_group", dom, group.pk)))
            self.assert_gone(self.send("patch", api("opps_action_item", dom, action.pk), {"status": "done"}))
            self.assert_gone(self.send("delete", api("indexing_sitemap", dom, sitemap.pk)))
            self.assert_gone(self.client.get(api("ai_run", dom, run.pk)))
            self.assert_gone(self.send("post", api("ai_apply", dom, run.pk), {}))
        self.assertEqual(self.client.get(api("note", MINE, mine_note.pk)).status_code, 200)
        self.assertTrue(Note.objects.filter(pk=note.pk).exists())
        self.assertTrue(TopicCluster.objects.filter(pk=cluster.pk).exists())

    def test_api_keys_are_their_own(self):
        key, _ = auth.new_key(self.admin, "Admin key")
        self.assert_gone(self.send("delete", api("api_key", key.pk)))
        self.assertEqual(self.client.get(api("api_keys")).json()["items"], [])
        self.assertIsNone(ApiKey.objects.get(pk=key.pk).revoked)

    def test_competitors_by_id(self):
        theirs = Competitor.objects.create(site=self.theirs, name="R", domain="r.com")
        mine = Competitor.objects.create(site=self.mine, name="Q", domain="q.com")
        for dom in (THEIRS, MINE):
            self.assert_gone(self.client.get(f"/api/s/{dom}/competitors/{theirs.pk}/"))
            self.assert_gone(self.send("delete", f"/api/s/{dom}/competitors/{theirs.pk}/"))
        self.assertEqual(self.client.get(f"/api/s/{MINE}/competitors/{mine.pk}/").status_code, 200)
        self.assertTrue(Competitor.objects.filter(pk=theirs.pk).exists())

    def test_saved_filter_scope(self):
        r = self.send("post", api("saved_filters"), {"name": "x", "site": THEIRS, "filters": ["query:contains:a"]})
        self.assertEqual(r.status_code, 400)
        r = self.client.get(api("saved_filters") + f"?site={THEIRS}")
        self.assert_gone(r)

    def test_share_link_public_still_works(self):
        link, token = __import__("tracker.share.links", fromlist=["create"]).create(self.mine, self.owner, "")
        res = Client().get(reverse("rt:share", args=[token]))
        self.assertEqual(res.status_code, 200)
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(reverse("rt:share", args=[token])).status_code, 200)
        self.assertTrue(ShareLink.objects.filter(pk=link.pk).exists())


class OverviewTests(Base):
    def test_cards_and_meta(self):
        cards = self.client.get(api("overview_cards") + "?range=7d").json()
        self.assertEqual([c["domain"] for c in cards["cards"]], [MINE])
        self.assertEqual(cards["counts"]["sites"], 1)
        meta = self.client.get(api("overview_meta") + "?range=7d").json()
        self.assertNotIn(THEIRS, json.dumps(meta))
        self.client.force_login(self.admin)
        cards = self.client.get(api("overview_cards") + "?range=7d").json()
        self.assertEqual(sorted(c["domain"] for c in cards["cards"]), [MINE, THEIRS])

    def test_portfolio_pages_and_api(self):
        self.assert_gone(self.client.get(api("portfolio", self.hidden.pk)))
        self.assert_gone(self.client.get(api("portfolio_view", self.hidden.pk)))
        self.assert_gone(self.client.get(api("overview_meta") + f"?portfolio={self.hidden.pk}"))
        self.assertEqual(self.client.get(api("portfolio_view", self.shared.pk) + "?range=7d").status_code, 200)
        items = self.client.get(api("portfolios")).json()["items"]
        self.assertEqual([i["name"] for i in items], ["Shared"])
        self.assertEqual(items[0]["can_edit"], False)

    def test_member_cannot_edit_shared_portfolio(self):
        url = api("portfolio", self.shared.pk)
        self.assertEqual(self.send("patch", url, {"name": "Mine now"}).status_code, 403)
        self.assertEqual(self.send("delete", url).status_code, 403)
        self.assertEqual(self.send("put", api("portfolio_site", self.shared.pk, MINE)).status_code, 403)
        self.assertEqual(self.send("patch", url, {"shared_with": []}).status_code, 403)
        self.assertEqual(list(self.shared.shared_with.all()), [self.member])

    def test_cannot_add_inaccessible_site(self):
        r = self.send("post", api("portfolios"), {"name": "Sneak", "sites": [THEIRS]})
        self.assertEqual(r.status_code, 400)
        r = self.send("post", api("migrations"), {"name": "Move", "from": MINE, "to": THEIRS})
        self.assertEqual(r.status_code, 400)

    def test_migrations(self):
        mig = SiteMigration.objects.create(owner=self.admin, name="Move", from_site=self.mine, to_site=self.theirs,
                                           shared=True)
        self.assert_gone(self.client.get(api("migration", mig.pk)))
        self.assert_gone(self.client.get(api("migration_view", mig.pk)))
        self.assertEqual(self.client.get(api("migrations")).json()["items"], [])


class SharingTests(Base):
    def test_owner_shares_with_users(self):
        self.client.force_login(self.owner)
        url = api("portfolio", self.shared.pk)
        r = self.send("patch", url, {"shared_with": [self.member.pk, self.admin.pk, self.owner.pk]})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["item"]["shared_with"], sorted([self.member.pk, self.admin.pk]))
        self.assertEqual(self.send("patch", url, {"shared_with": [99999]}).status_code, 400)
        self.assertEqual(self.send("patch", url, {"shared_with": ["a"]}).status_code, 400)
        gone = User.objects.create_user("gone", is_active=False)
        self.assertEqual(self.send("patch", url, {"shared_with": [gone.pk]}).status_code, 400)
        self.assertEqual(self.send("patch", url, {"shared_with": []}).json()["item"]["shared_with"], [])

    def test_create_with_share(self):
        self.client.force_login(self.owner)
        r = self.send("post", api("portfolios"), {"name": "New", "sites": [MINE], "shared_with": [self.member.pk]})
        self.assertEqual(r.status_code, 201, r.content)
        p = Portfolio.objects.get(name="New")
        self.assertEqual(list(p.shared_with.all()), [self.member])

    def test_share_grants_site(self):
        other = User.objects.create_user("late", password="pw-test-123")
        self.client.force_login(other)
        self.assert_gone(self.client.get(page("keywords", MINE)))
        self.shared.shared_with.add(other)
        self.assertEqual(self.client.get(page("keywords", MINE)).status_code, 200)

    def test_shared_user_can_edit_site_data(self):
        r = self.send("post", api("notes", MINE), {"date": "2026-11-01", "title": "Edited H1s"})
        self.assertEqual(r.status_code, 201, r.content)

    def test_admin_edits_others_portfolio(self):
        self.client.force_login(self.admin)
        self.assert_gone(self.client.get(api("portfolio", self.shared.pk)))
        self.shared.shared = True
        self.shared.save()
        self.assertEqual(self.send("patch", api("portfolio", self.shared.pk), {"name": "Renamed"}).status_code, 200)

    def test_meta_lists_users_for_dialog(self):
        self.client.force_login(self.owner)
        users = self.client.get(api("overview_meta") + "?range=7d").json()["share_users"]
        self.assertEqual({u["username"] for u in users}, {"boss", "member"})


class McpTests(Base):
    def test_member_full_keys_are_refused(self):
        _, raw = auth.new_key(self.member, "Old admin key", level="full")
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_sites", "arguments": {}}}
        r = Client().post("/mcp/", data=json.dumps(body), content_type="application/json",
                          HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertEqual(r.status_code, 401)


class UsersPageTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self.url = "/api/account/users/"

    def change(self, user, action, **more):
        return self.send("post", f"{self.url}{user.pk}/", {"action": action, **more})

    def test_lists_users(self):
        body = self.client.get(self.url).content.decode()
        for name in ("boss", "owner", "member"):
            self.assertIn(name, body)
        self.assertEqual(next(u["shared"] for u in self.client.get(self.url).json()["users"] if u["name"] == "member"), ["Shared"])

    def test_create_user(self):
        r = self.send("post", self.url, {"name": "newbie", "password": "Str0ng-pass-91"})
        self.assertEqual(r.status_code, 201)
        user = User.objects.get(username="newbie")
        self.assertTrue(user.check_password("Str0ng-pass-91"))
        self.assertFalse(user.is_staff)
        self.send("post", self.url, {"name": "chief", "password": "Str0ng-pass-91", "admin": True})
        self.assertTrue(User.objects.get(username="chief").is_staff)

    def test_create_rejects_bad_input(self):
        for data in ({"name": "", "password": "Str0ng-pass-91"}, {"name": "x1", "password": "123"},
                     {"name": "Member", "password": "Str0ng-pass-91"}):
            self.assertEqual(self.send("post", self.url, data).status_code, 400)
        self.assertEqual(User.objects.count(), 3)

    def test_reset_password(self):
        self.change(self.member, "reset", password="Another-pass-77")
        self.member.refresh_from_db()
        self.assertTrue(self.member.check_password("Another-pass-77"))
        self.change(self.owner, "reset", password="short")
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.check_password("pw-test-123"))

    def test_deactivate_and_reactivate(self):
        self.change(self.member, "deactivate")
        self.member.refresh_from_db()
        self.assertFalse(self.member.is_active)
        self.change(self.member, "reactivate")
        self.member.refresh_from_db()
        self.assertTrue(self.member.is_active)

    def test_cannot_change_self(self):
        self.change(self.admin, "deactivate")
        self.change(self.admin, "demote")
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active and self.admin.is_staff)

    def test_promote_and_demote(self):
        self.change(self.member, "promote")
        self.member.refresh_from_db()
        self.assertTrue(access.is_admin(self.member))
        self.change(self.member, "demote")
        self.member.refresh_from_db()
        self.assertFalse(access.is_admin(self.member))

    def test_csrf_and_login(self):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.admin)
        self.assertEqual(strict.post(self.url, {"name": "z"}, content_type="application/json").status_code, 403)
        self.assertEqual(Client().get(self.url).status_code, 401)

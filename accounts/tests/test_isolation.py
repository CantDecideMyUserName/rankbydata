import json
import re
from unittest import mock

from django.core.cache import cache
from django.db import transaction
from django.test import Client, TestCase
from django.urls import get_resolver

from teams import rules
from teams.models import ROLES, Member
from tracker import access
from tracker.mcp import auth, member, tools
from tracker.models import BingConnection, ShareLink, Site

from .world import MINE, MISSING, NOWHERE, OTHER, OWNER, SECRET, WorldMixin, patterns

WRITES = ("POST", "PUT", "PATCH", "DELETE")
METHODS = ("GET", *WRITES)

# A new address without a domain in it must be added to one of these, or the test below fails.
PUBLIC = {"healthz/", "login/", "logout/", "join/", ".well-known/oauth-authorization-server",
          ".well-known/oauth-protected-resource", ".well-known/oauth-protected-resource/mcp",
          ".well-known/oauth-protected-resource/mcp/"}
# these check a key or signature themselves
KEYED = {"mcp", "mcp/", "api/extension/sites/", "api/extension/summary/", "api/extension/notes/", "oauth/register/", "oauth/revoke/", "oauth/token/"}
ADMIN = {"account/users/", "account/trash/", "api/account/users/", "api/account/users/<int:pk>/", "api/account/trash/",
         "api/account/trash/<int:pk>/", "api/account/google-key/", "api/account/use-my-access/", "api/account/find-sites/",
         "settings/users/", "settings/trash/"}
# Answers about the caller. Values are requests that name someone else's things.
OWN = {
    "": [("GET", {"portfolio": "portfolio"})],
    "account/": [], "account/ai/": [], "account/branding/": [], "account/channels/": [], "account/data/": [], "account/team/": [], "account/connections/": [], "account/emails/": [],
    "account/keys/": [], "account/profile/": [], "alerts/": [], "portfolios/": [("GET", {"p": "portfolio"})],
    "sites/": [], "tasks/": [], "today/": [], "api/sites/": [], "api/today/": [],
    "api/today/tasks/": [("GET", {"site": "domain"}), ("GET", {"portfolio": "portfolio"})],
    "api/account/": [], "api/account/connections/": [],
    "api/account/connections/bing/": [], "api/account/delete/": [], "api/account/export/": [],
    "api/account/export/file/": [], "api/account/password/": [], "api/account/properties/": [],
    "api/account/site-connections/": [], "api/account/sites/": [],
    "api/account/data-keys/": [("DELETE", {"tool": "dataforseo", "user": "user"}), ("PATCH", {"tool": "dataforseo", "limit": 1, "user": "user"})],
    "api/account/data-keys/check/": [],
    "api/alerts/": [("PUT", {"email": {"weekly": True}, "user": "user"})], "api/alerts/more/": [],
    "api/alerts/new/": [("POST", {"id": "alert"})],
    "api/alerts/preview/<str:kind>/": [("GET", {"site": "domain"})],
    "api/ai-key/": [], "api/ai-key/agree/": [],
    "api/api-keys/": [("POST", {"name": "k", "sites": ["domain"]})],
    "api/channels/": [("POST", {"kind": "slack", "name": "c", "alerts": ["drops"], "sites": ["domain"],
                                "address": "https://hooks.slack.com/services/T1/B1/abc"})],
    "api/channels/deliveries/": [("GET", {"channel": "channel"})],
    "api/channels/telegram/": [("POST", {"channel": "channel"})],
    "api/email/prefs/": [("GET", {"user": "user"}), ("PUT", {"mode": "none", "user": "user"})],
    "api/email/preview/<str:kind>/": [("GET", {"site": "domain"})],
    "api/email/test/": [],
    "api/google-updates/": [("GET", {"site": "domain"})],
    "api/migrations/": [("POST", {"name": "m", "from": "domain", "to": "twin"})],
    "api/overview/cards/": [("GET", {"portfolio": "portfolio"})],
    "api/overview/meta/": [("GET", {"portfolio": "portfolio"}), ("GET", {"migration": "migration"})],
    "api/portfolios/": [("POST", {"name": "p", "sites": ["domain"]}), ("POST", {"name": "q", "shared_with": ["user"]})],
    "api/report-design/": [("PUT", {"name": "n", "color": "#112233", "owner": "user", "site": "domain"})],
    "api/report-design/colors/": [],
    "api/saved-filters/": [("GET", {"site": "domain"}),
                           ("POST", {"name": "f", "filters": ["query:contains:a"], "site": "domain"})],
    "api/setup/ai/": [("POST", {"domains": ["domain"]})],
    "api/setup/apply/": [("POST", {"sites": {"domain": {"brand": True}}})],
    "api/setup/first-sync/": [("POST", {"source": "google", "sites": ["domain"]})],
    "api/setup/retry/": [("POST", {"sites": ["domain"]})], "api/setup/sites/": [], "api/setup/status/": [],
    "api/tasks/": [("GET", {"person": "user"})], "api/team/": [],
    "api/team/invites/": [("POST", {"email": "a@example.com", "role": "admin", "all_sites": True, "team": "team"}),
                          ("POST", {"email": "a@example.com", "role": "viewer", "sites": ["domain"]})],
    "confirm-address/": [], "how-it-works/": [], "oauth/authorize/": [], "settings/connections/": [],
    "settings/connections/bing/callback/": [], "settings/connections/bing/start/": [],
    "settings/connections/cloudflare/callback/": [], "settings/connections/cloudflare/start/": [("GET", {"site": "domain"})],
    "settings/connections/google/callback/": [], "settings/connections/google/start/": [], "setup/": [],
    "sites/choose/": [],
}
# Whose id goes in <int:...>. The longest match wins.
IDS = {
    "google/<int:pk>/": "google", "api/account/connections/<str:kind>/<int:pk>/": "google",
    "api/channels/<int:pk>/": "channel",
    "api/api-keys/<int:pk>/": "key", "api/migrations/<int:pk>/": "migration", "m/<int:pk>/": "migration",
    "api/portfolios/<int:pk>/": "portfolio", "p/<int:pk>/": "portfolio", "api/saved-filters/<int:pk>/": "filter",
    "api/account/trash/<int:pk>/": "site", "api/account/users/<int:pk>/": "user",
    "ai/runs/<int:pk>/": "run", "indexing/sitemaps/<int:pk>/": "sitemap", "notes/<int:pk>/": "note",
    "opps/action/items/<int:pk>/": "item", "settings/clusters/<int:pk>/": "cluster",
    "settings/groups/<int:pk>/": "group", "competitors/c/<int:pk>/": "rival", "checks/<int:run_id>/": "check",
    "checks/<int:run>/": "check",
    "competitors/changes/<int:pk>/": "change", "competitors/exclusions/<int:pk>/": "rule",
    "ai-answers/questions/<int:question>/": "question",
    "portals/<int:pk>/": "portal", "report-emails/<int:pk>/": "report",
    "report-emails/<int:pk>/answer/": "report",
    "keyword-groups/<int:pk>/": "kwgroup", "tracked-keywords/<int:pk>/": "keyword", "links/<int:pk>/": "link",
    "tasks/<int:pk>/": "task", "team/invites/<int:pk>/": "invite", "team/people/<int:pk>/": "member",
    "data-jobs/<int:pk>/": "data_job", "live-positions/<int:pk>/": "live",
    "editor/drafts/<int:pk>/": "draft",
    # old addresses that move
    "competitors/<int:pk>/": "rival", "competitors/c/<int:c>/": "rival", "checks/<int:check>/": "check",
    "competitors/changes/<int:change>/": "change",
}
WORDS = {"token": "not-a-token", "rest": "x", "section": "queries", "split": "page", "kind": "weekly_indexing"}
PART = re.compile(r"<(\w+):(\w+)>")

NOT_FOR_MEMBERS = set("""
start_ai_setup rank_groups_with_ai set_up_all_sites send_test_email list_sync_runs
list_audit_log list_users create_user reset_user_password set_user_active set_user_admin share_portfolio
list_connections add_google_bot add_bing_key connect_clarity test_connection delete_connection find_my_sites attach_server_sites
update_site delete_site start_sync run_job list_api_keys create_api_key update_api_key revoke_api_key
""".split())
# tool argument: whose id it is
ARGS = {"portfolio_id": "portfolio", "migration_id": "migration", "competitor_id": "rival", "change_id": "change",
        "person_id": "user", "link_id": "link", "draft_id": "draft", "question_id": "question", "answer_id": "answer"}
ID_OF = {
    "_note": "note", "_section": "group", "_topic": "cluster", "sitemap": "sitemap",
    "action_item": "item", "saved_filter": "filter", "keyword_volume": "keyword", "keyword_group": "kwgroup",
    "competitor_exclusion": "rule", "tracked_keywords": "keyword", "ai_run": "run", "competitor_check": "check",
    "task": "task", "live_position": "live", "position_check": "keyword", "client_report": "report", "_draft": "draft",
    "_redirects": "redirect",
}
FILL = {
    "rules": [{"field": "query", "op": "contains", "value": "a"}], "filters": ["query:contains:a"],
    "notes": [{"title": "x", "date": "2026-12-01"}], "date": "2026-12-01", "scope": "group", "color": "#3b6fe8",
    "keywords": ["blue shoes"], "queries": ["blue shoes"], "position_drop": 3, "drop_pct": 30, "min_clicks": 20,
    "competitor_domain": "rival.example", "volume": 5, "redirects": [{"old": "/a", "new": "/b"}],
}


def things(route):
    # (parameter, whose id) in order
    out = []
    for m in PART.finditer(route):
        if m[1] == "int":
            seen = route[:m.end()] + "/"
            found = [k for k in IDS if seen.endswith(k)]
            out.append((m[0], IDS[max(found, key=len)] if found else None))
    return out


def path_for(route, domain, ids):
    path = "/" + route.replace("connections/<str:kind>", "connections/google").replace("report.<str:kind>", "report.pdf")
    for part, thing in things(route):
        path = path.replace(part, str(ids(thing)), 1)
    return PART.sub(lambda m: domain if m[2] == "domain" else WORDS[m[2]], path)


def fill_in(value, made):
    if isinstance(value, dict):
        return {made.get(k, k) if k == "domain" else k: fill_in(v, made) for k, v in value.items()}
    if isinstance(value, list):
        return [fill_in(v, made) for v in value]
    return made.get(value, value) if isinstance(value, str) else value


def book():
    every = sorted({route for route, _ in patterns(get_resolver()) if not route.startswith("static")})
    share = [r for r in every if r.startswith("share/")]
    site = [r for r in every if ":domain>" in r and r not in share]
    objects = [r for r in every if "<int:" in r and r not in site and r not in share and r not in ADMIN]
    return every, share, site, objects


ROUTES, SHARE, SITE, OBJECT = book()
GONE = {**{k: MISSING for k in ("user", "site", "google", "bing", "kwgroup", "sitemap", "rival", "check", "change",
                                "rule", "link", "portfolio", "key", "keyword", "note", "cluster", "group", "item", "run",
                                "filter", "migration", "draft", "channel", "alert", "data_job", "live", "portal", "report", "question", "answer",
                                 "team", "member", "invite", "task", "redirect")}, "domain": NOWHERE, "twin": f"twin.{NOWHERE}"}


class ListTests(TestCase):
    def test_every_address_is_listed(self):
        known = PUBLIC | KEYED | ADMIN | set(OWN) | set(SITE) | set(OBJECT) | set(SHARE)
        self.assertEqual(set(ROUTES) - known, set(), "Say in accounts/tests/test_isolation.py who may open these")
        self.assertEqual((PUBLIC | KEYED | ADMIN | set(OWN)) - set(ROUTES), set(), "These are gone")

    def test_every_id_has_an_example(self):
        self.assertEqual([r for r in ROUTES if r not in SHARE and any(t is None for _, t in things(r))], [],
                         "Add these to IDS")
        words = {m[2] for r in ROUTES for m in PART.finditer(r) if m[1] != "int" and m[2] != "domain"}
        self.assertEqual(words - set(WORDS), set(), "Add these to WORDS")

    def test_every_tool_is_listed(self):
        self.assertEqual(set(tools.TOOLS) - member.TOOLS - NOT_FOR_MEMBERS, set(),
                         "Offer these to members in tracker/mcp/member.py, or list them here")
        self.assertEqual((member.TOOLS | NOT_FOR_MEMBERS) - set(tools.TOOLS), set())
        self.assertEqual(member.TOOLS & NOT_FOR_MEMBERS, set())
        self.assertEqual([n for n in member.TOOLS if tools.TOOLS[n]["level"] == "full"], [])


class AddressTests(WorldMixin, TestCase):
    def lands(self, client, where):
        # old addresses move once first
        while where and not where.startswith("/login/"):
            res = client.get(where)
            where = res.get("Location", "") if res.status_code in (301, 302) else ""
        return where

    def ask(self, method, path, data=None, client=None):
        client = client or self.client
        # no notice from the last call
        client.cookies.pop("messages", None)
        if method == "FORM":
            res = client.post(path, data)
        elif method == "GET":
            res = client.get(path, data or {})
        else:
            res = client.generic(method, path, json.dumps(data or {}), content_type="application/json")
        body = b"".join(res.streaming_content) if res.streaming else res.content
        return res.status_code, body.decode("utf-8", "replace") + "\n" + res.get("Location", "")

    def check(self, method, path, asked, missing_path, data=None, missing=None):
        # someone else's thing looks like nothing
        code, text = self.ask(method, path, data)
        text = self.plain(text, *asked)
        self.assertNotIn(SECRET, text, f"{method} {path}")
        gone_code, gone_text = self.ask(method, missing_path, missing)
        self.assertEqual((code, text), (gone_code, self.plain(gone_text, NOWHERE, MISSING)), f"{method} {path}")
        return code

    def test_someone_elses_site(self):
        before, seen = self.rows(), 0
        for made in self.theirs:
            for route in SITE:
                path = path_for(route, made["domain"], made.get)
                gone = path_for(route, NOWHERE, GONE.get)
                for method in METHODS:
                    code = self.check(method, path, [made[t] for _, t in things(route)] + [made["domain"]], gone)
                    self.assertEqual(code, 404, f"{method} {path}")
                    seen += 1
        self.assertGreater(seen, 1000)
        self.assertUntouched(before)

    def test_someone_elses_ids_in_my_site(self):
        before = self.rows()
        self.own_site()
        for made in self.theirs:
            for route in [r for r in SITE if "<int:" in r]:
                path = path_for(route, MINE, made.get)
                gone = path_for(route, MINE, GONE.get)
                for method in METHODS:
                    code = self.check(method, path, [made[t] for _, t in things(route)], gone)
                    self.assertGreaterEqual(code, 302, f"{method} {path}")
        self.assertUntouched(before)

    def test_someone_elses_objects(self):
        before = self.rows()
        self.own_site()
        for made in self.theirs:
            for route in OBJECT:
                path = path_for(route, made["domain"], made.get)
                gone = path_for(route, NOWHERE, GONE.get)
                for method in METHODS:
                    code = self.check(method, path, [made[t] for _, t in things(route)] + [made["domain"]], gone)
                    self.assertGreaterEqual(code, 302, f"{method} {path}")
        self.assertUntouched(before)

    def test_naming_someone_elses_things(self):
        self.own_site()
        before = self.rows()
        for made in self.theirs:
            for route, asks in OWN.items():
                path = path_for(route, MINE, made.get)
                for method, data in asks:
                    named = [v for k, v in made.items() if k in json.dumps(data)]
                    target = path + (f"?user={made['user']}" if method == "PUT" else "")
                    gone = path + (f"?user={MISSING}" if method == "PUT" else "")
                    self.check(method, target, named, gone, fill_in(data, made), fill_in(data, GONE))
        self.assertUntouched(before)

    def test_my_pages_never_show_others(self):
        # their visit fills the caches
        cache.clear()
        boss = Client()
        boss.force_login(self.owner)
        for route in OWN:
            self.ask("GET", path_for(route, OWNER, self.theirs[0].get), client=boss)
        self.own_site()
        before = self.rows()
        for route in [*OWN, *PUBLIC - {"logout/"}, *ADMIN, *SITE]:
            if "<int:" in route and route not in ADMIN:
                continue
            path = path_for(route, MINE, GONE.get)
            for method in METHODS if route in OWN or route in ADMIN else ("GET",):
                code, text = self.ask(method, path)
                self.assertNotIn(SECRET, text, f"{method} {path}")
                self.assertNotEqual(code, 500, f"{method} {path}")
                if route in ADMIN:
                    # old addresses move first
                    code = self.client.get(path, follow=True).status_code if code == 302 else code
                    self.assertIn(code, (404, 405), f"{method} {path}")
        self.assertUntouched(before)

    def test_nobody_gets_in_without_a_login(self):
        before = self.rows()
        nobody = Client()
        for made in self.theirs:
            for route in [*OWN, *OBJECT, *SITE, *ADMIN]:
                path = path_for(route, made["domain"], made.get)
                for method in METHODS:
                    code, text = self.ask(method, path, client=nobody)
                    where = text.rsplit("\n", 1)[1]
                    self.assertTrue(code in (401, 405) or (code == 302 and self.lands(nobody, where)),
                                    f"{method} {path}: {code} {where}")
                    self.assertNotIn(SECRET, self.plain(text, made["domain"], path), f"{method} {path}")
        for path in ("/mcp", "/mcp/"):
            self.assertEqual(self.ask("POST", path, client=nobody)[0], 401, path)
        for name, method in (("sites", "GET"), ("summary", "GET"), ("notes", "POST")):
            code, text = self.ask(method, f"/api/extension/{name}/", {"site": OTHER}, client=nobody)
            self.assertEqual(code, 401, name)
            self.assertNotIn(SECRET, text, name)
        self.assertUntouched(before)

    def test_share_links_open_one_site(self):
        nobody = Client()
        made, before = self.theirs[1], self.rows()
        ShareLink.objects.create(site=Site.objects.get(domain=made["twin"]), created_by=self.other, prefix="t",
                                 token_hash=ShareLink.hash_token("twin-token"))
        for token, domain in (("not-a-token", OTHER), ("twin-token", OTHER), ("twin-token", OWNER)):
            for route in SHARE:
                if ":domain>" not in route and token == "twin-token":
                    continue
                path = path_for(route.replace("<str:token>", token), domain, lambda thing: made["note"])
                for method in METHODS:
                    code, text = self.ask(method, path, client=nobody)
                    self.assertIn(code, (404, 405), f"{method} {path}")
                    self.assertNotIn(SECRET, self.plain(text, domain), f"{method} {path}")
        self.assertUntouched(before)

    def test_nothing_is_kept_by_a_shared_cache(self):
        self.own_site()
        for route in [*OWN, *SITE]:
            if "<int:" in route:
                continue
            res = self.client.get(path_for(route, MINE, GONE.get))
            self.assertRegex(res.get("Cache-Control", ""), "private|no-store", route)
        csv = self.client.get(f"/api/s/{MINE}/export/queries.csv")
        self.assertIn("no-store", csv["Cache-Control"])

    def test_new_person_starts_empty(self):
        self.assertEqual(list(access.sites_for(self.me)), [])
        self.assertEqual(list(access.portfolios_for(self.me)), [])
        for name in ("portfolios", "migrations", "saved-filters"):
            self.assertEqual(self.client.get(f"/api/{name}/").json()["items"], [], name)
        self.assertEqual(self.client.get("/api/setup/sites/").json()["sites"], [])
        keys = self.client.get("/api/api-keys/").json()
        self.assertEqual((keys["items"], keys["log"], keys["levels"]), ([], [], ["read", "change"]))

    def test_finding_sites_never_links_someone_elses(self):
        Site.objects.filter(domain=OTHER).update(bing_conn=None, bing_site_url="")
        BingConnection.objects.create(owner=self.me, secret="x")
        with mock.patch("tracker.sources.bing.list_sites", return_value=[f"https://{OTHER}/", f"https://{OWNER}/"]):
            self.client.post("/api/account/find-sites/")
        self.assertEqual(list(access.sites_for(self.me)), [])
        self.assertEqual(self.client.get(f"/s/{OTHER}/").status_code, 404)

    def test_no_server_details(self):
        self.own_site()
        from tracker.models import SyncRun
        SyncRun.objects.create(site=Site.objects.get(domain=MINE), source="bing", error="/srv/app/key.json broke")
        for route in [*OWN, *SITE]:
            if "<int:" in route:
                continue
            path = path_for(route, MINE, GONE.get)
            text = self.ask("GET", path)[1]
            for word in ("/srv/", ".env", "DEEPSEEK", "gserviceaccount.com"):
                self.assertNotIn(word, text, path)


# only the owner may use these
OWNER_ONLY = {"api/account/sites/<str:domain>/", "api/s/<str:domain>/clarity/connection/", "api/s/<str:domain>/our-key/",
              "api/s/<str:domain>/settings/trash/", "api/team/sites/<str:domain>/"}


class RoleMixin(WorldMixin):
    # one site of the person, not the twin
    def join(self, role):
        Member.objects.filter(user=self.me).delete()
        made = self.theirs[1]
        place = Member.objects.create(team_id=made["team"], user=self.me, role=role)
        place.sites.set([made["site"]])
        return place


class RoleAddressTests(RoleMixin, AddressTests):
    # the parent's tests ran already
    test_someone_elses_site = test_someone_elses_ids_in_my_site = test_someone_elses_objects = None
    test_naming_someone_elses_things = test_my_pages_never_show_others = test_nobody_gets_in_without_a_login = None
    test_share_links_open_one_site = test_nothing_is_kept_by_a_shared_cache = test_new_person_starts_empty = None
    test_finding_sites_never_links_someone_elses = test_no_server_details = None

    def try_it(self, *args, **kwargs):
        with transaction.atomic():
            try:
                out = self.ask(*args, **kwargs)
            except OSError:
                # it got as far as starting work
                out = 202, ""
            transaction.set_rollback(True)
        return out

    def test_what_each_role_may_change(self):
        made, before, seen = self.theirs[1], self.rows(), {}
        for role, _ in ROLES:
            self.join(role)
            for route in SITE:
                path = path_for(route, OTHER, made.get)
                for method in WRITES:
                    low = access.RANK[role] < access.RANK[rules.for_address(route, method)]
                    code, text = (self.ask if low or route in OWNER_ONLY else self.try_it)(method, path)
                    seen[(role, low)] = seen.get((role, low), 0) + 1
                    if low and path.startswith("/api/"):
                        self.assertEqual((code, json.loads(text)["error"]["code"]), (403, "forbidden"), f"{role} {method} {path}")
                    elif low:
                        self.assertEqual(code, 403, f"{role} {method} {path}")
                    else:
                        self.assertNotIn(rules.TOO_LOW, text, f"{role} {method} {path}")
                        self.assertNotEqual(code, 500, f"{role} {method} {path}")
                    if route in OWNER_ONLY:
                        self.assertIn(code, (400, 403, 404, 405), f"{role} {method} {path}")
                        self.assertUntouched(before)
        self.assertGreater(seen[("viewer", True)], 700)
        self.assertNotIn(("admin", True), seen)
        self.assertUntouched(before)

    def test_every_role_reads_the_site(self):
        made = self.theirs[1]
        for role in ("viewer", "admin"):
            self.join(role)
            for route in SITE:
                if route in OWNER_ONLY or route.endswith("settings/trash/"):
                    continue
                code, text = self.ask("GET", path_for(route, OTHER, made.get))
                self.assertNotIn(code, (403, 500), f"{role} {route}")
                self.assertNotIn("Site not found", text, f"{role} {route}")

    def test_the_other_site_stays_shut(self):
        made = self.theirs[1]
        for role in ("viewer", "admin"):
            self.join(role)
            for route in SITE:
                path, gone = path_for(route, made["twin"], made.get), path_for(route, NOWHERE, GONE.get)
                asked = [made[t] for _, t in things(route)] + [made["twin"]]
                for method in METHODS:
                    code, text = self.ask(method, path)
                    gone_code, gone_text = self.ask(method, gone)
                    self.assertEqual((code, self.plain(text, *asked)), (gone_code, self.plain(gone_text, NOWHERE, MISSING)),
                                     f"{role} {method} {path}")
                    self.assertEqual(code, 404, f"{role} {method} {path}")

    def test_the_owners_things_stay_theirs(self):
        # keys, connections, portfolios
        made, before = self.theirs[1], self.rows()
        self.join("admin")
        for route in OBJECT:
            path, gone = path_for(route, OTHER, made.get), path_for(route, OTHER, GONE.get)
            for method in METHODS:
                self.check(method, path, [made[t] for _, t in things(route)], gone)
        self.assertUntouched(before)
        for route in [*OWN, *SITE]:
            if "<int:" in route:
                continue
            text = self.ask("GET", path_for(route, OTHER, made.get))[1]
            secrets = [f"bot@{OTHER}", made["twin"], f"{SECRET} folder", f"{SECRET} key", f"{SECRET} filter",
                       f"sc-domain:{OTHER}"]
            for secret in secrets:
                self.assertNotIn(secret, text, f"{route}: {secret}")

    def test_named_in_the_request(self):
        made = self.theirs[1]
        for route, data in (("setup/ai/", {"domains": [OTHER]}), ("setup/apply/", {"sites": {OTHER: {"brand": True}}})):
            for role, low in (("viewer", True), ("contributor", True), ("member", False)):
                self.join(role)
                with mock.patch("tracker.ai.gate.status", return_value={"ready": True}), \
                        mock.patch("tracker.ai.setup.start_many"):
                    code, text = self.try_it("POST", f"/api/{route}", data)
                self.assertEqual(code == 403 and rules.TOO_LOW in text, low, f"{role} {route}: {code}")
            for name in (made["twin"], NOWHERE):
                with mock.patch("tracker.ai.gate.status", return_value={"ready": True}):
                    code, text = self.ask("POST", f"/api/{route}", json.loads(json.dumps(data).replace(OTHER, name)))
                self.assertEqual((code, self.plain(text, name)), (404, self.plain(text, name)), route)

    def test_no_rule_for_a_gone_address(self):
        every = set(SITE)
        self.assertEqual(set(rules.ADDRESSES) - every, set())
        self.assertEqual(set(rules.TOOLS) - member.TOOLS, set())
        self.assertEqual(OWNER_ONLY - every, set())


class ToolMixin(RoleMixin):
    def setUp(self):
        super().setUp()
        self.own_site()
        self.key, self.raw = auth.new_key(self.me, "k", level="change")

    def rpc(self, method, params=None, raw=None):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
        return Client().post("/mcp/", body, content_type="application/json",
                             HTTP_AUTHORIZATION=f"Bearer {raw or self.raw}")

    def tool(self, name, args):
        # each call starts from the same place
        with transaction.atomic():
            res = self.rpc("tools/call", {"name": name, "arguments": args})
            transaction.set_rollback(True)
        self.assertEqual(res.status_code, 200, name)
        return res.json()

    def thing(self, name, arg):
        if arg in ARGS:
            return ARGS[arg]
        if arg == "group_id":
            return "group" if "_note" in name else "kwgroup"
        if arg in ("id", "ids", "run_id"):
            return next((v for k, v in ID_OF.items() if k in name), None)
        return None

    def args(self, name, made, domain):
        schema, out, named = tools.TOOLS[name]["inputSchema"], {}, False
        for arg, spec in schema["properties"].items():
            thing = self.thing(name, arg)
            if thing:
                out[arg], named = [made[thing]] if arg == "ids" else made[thing], True
            elif arg.endswith("_id") or arg in ("id", "ids"):
                if name.startswith("reorder_"):
                    out[arg], named = [made["group" if "section" in name else "cluster"]], True
                else:
                    self.fail(f"{name}.{arg}: say whose id this is in ID_OF")
            elif arg == "domain":
                out[arg] = domain
            elif arg == "domains":
                out[arg], named = [made["domain"]], True
            elif arg in ("from_domain", "to_domain"):
                continue
            elif arg in schema["required"]:
                out[arg] = FILL.get(arg) or self.example(spec)
        if name.startswith("create_note") and "group_id" in out:
            out["scope"] = "group"
        return out, named

    def example(self, spec):
        kind = spec.get("type")
        return spec["enum"][0] if "enum" in spec else {
            "string": "x", "boolean": True, "integer": spec.get("minimum", 1), "array": ["x"]}[kind]

    def said(self, name, args):
        got = self.tool(name, args)
        return json.dumps(got.get("result", got))

    def same(self, name, args, gone, made):
        got = self.plain(json.dumps(self.tool(name, args)), *made.values())
        want = self.plain(json.dumps(self.tool(name, gone)), *GONE.values())
        self.assertNotIn(SECRET, got, name)
        self.assertEqual(got, want, name)
        return json.loads(got)


class RoleToolTests(ToolMixin, TestCase):
    def test_what_each_role_may_change(self):
        made, before, seen = self.theirs[1], self.rows(), 0
        for role, _ in ROLES:
            self.join(role)
            for name in sorted(member.TOOLS):
                tool = tools.TOOLS[name]
                if "domain" not in tool["inputSchema"]["properties"]:
                    continue
                low = access.RANK[role] < access.RANK[rules.for_tool(name, tool["write"])]
                text = self.said(name, self.args(name, made, OTHER)[0])
                self.assertEqual(rules.TOO_LOW in text, low, f"{role} {name}")
                self.assertNotIn("Site not found", text, f"{role} {name}")
                seen += low
        self.assertGreater(seen, 60)
        self.assertUntouched(before)

    def test_the_other_site_stays_shut(self):
        made = self.theirs[1]
        self.join("admin")
        for name in sorted(member.TOOLS):
            if "domain" in tools.TOOLS[name]["inputSchema"]["properties"]:
                self.same(name, self.args(name, made, made["twin"])[0], self.args(name, GONE, NOWHERE)[0], made)

    def test_a_write_without_a_site_is_personal(self):
        # these never reach another person's site
        self.assertEqual({n for n in member.TOOLS if tools.TOOLS[n]["write"]
                          and "domain" not in tools.TOOLS[n]["inputSchema"]["required"]},
                         {"add_to_portfolio", "choose_sites", "add_portfolio", "create_saved_filter",
                          "remove_portfolio", "delete_saved_filter", "take_from_portfolio", "update_email_prefs",
                          "update_migration", "update_portfolio", "update_saved_filter"})


class ToolTests(ToolMixin, TestCase):
    def test_someone_elses_site(self):
        before = self.rows()
        for made in self.theirs:
            for name in sorted(member.TOOLS):
                if "domain" not in tools.TOOLS[name]["inputSchema"]["properties"]:
                    continue
                out = self.same(name, self.args(name, made, made["domain"])[0], self.args(name, GONE, NOWHERE)[0], made)
                self.assertTrue(out["result"]["isError"], name)
                self.assertIn("Site not found", out["result"]["content"][0]["text"], name)
        self.assertUntouched(before)

    def test_someone_elses_ids(self):
        before, seen = self.rows(), 0
        for made in self.theirs:
            for name in sorted(member.TOOLS):
                args, named = self.args(name, made, MINE)
                if named:
                    self.same(name, args, self.args(name, GONE, MINE)[0], made)
                    seen += 1
        self.assertGreater(seen, 60)
        self.assertUntouched(before)

    def test_migrations_and_portfolios_by_domain(self):
        for name, args in (("add_portfolio", {"name": "n", "kind": "migration"}),
                           ("add_portfolio", {"name": "n", "domains": ["domain"]})):
            for made in self.theirs:
                extra = {"from_domain": "domain", "to_domain": "twin"} if "kind" in args else {}
                self.same(name, fill_in({**args, **extra}, made) | {k: made[v] for k, v in extra.items()},
                          fill_in(args, GONE) | {k: GONE[v] for k, v in extra.items()}, made)

    def test_lists_hold_only_mine(self):
        for name in sorted(member.TOOLS):
            if tools.TOOLS[name]["write"]:
                continue
            args, _ = self.args(name, GONE, MINE)
            self.assertNotIn(SECRET, json.dumps(self.tool(name, args)), name)

    def test_the_rest_do_not_exist(self):
        listed = {t["name"] for t in self.rpc("tools/list").json()["result"]["tools"]}
        self.assertEqual(listed, member.TOOLS)
        want = self.tool("no_such_tool", {})["error"]["message"].replace("no_such_tool", "X")
        for name in sorted(NOT_FOR_MEMBERS):
            got = self.tool(name, {"confirm": True})["error"]["message"].replace(name, "X")
            self.assertEqual(got, want, name)

    def extension(self, name, method="GET", **data):
        head = {"Authorization": f"Bearer {self.raw}"}
        if method == "GET":
            return Client().get(f"/api/extension/{name}/", data, headers=head)
        return Client().post(f"/api/extension/{name}/", json.dumps(data), content_type="application/json", headers=head)

    def test_the_chrome_extension(self):
        self.assertEqual([s["domain"] for s in self.extension("sites").json()["sites"]], [MINE])
        self.assertNotIn(SECRET, self.extension("summary", site=MINE).content.decode())
        before = self.rows()
        for made in self.theirs:
            for extra in ({}, {"page": f"https://{made['domain']}/"}):
                for name, method, more in (("summary", "GET", {}), ("notes", "POST", {"title": "x", "date": "2026-11-01"})):
                    got = self.extension(name, method, site=made["domain"], **extra, **more)
                    gone = self.extension(name, method, site=NOWHERE, **extra, **more)
                    self.assertEqual((got.status_code, got.content), (404, gone.content), name)
            page = self.extension("summary", site=MINE, page=f"https://{made['domain']}/")
            self.assertEqual(page.status_code, 400)
            self.assertNotIn(SECRET, page.content.decode())
        self.assertUntouched(before)

    def test_full_key_of_a_person_is_refused(self):
        _, raw = auth.new_key(self.me, "k", level="full")
        self.assertEqual(self.rpc("tools/list", raw=raw).status_code, 401)

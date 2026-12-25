import json
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from reports import portals
from reports.models import Portal
from tracker.connections import service
from tracker.models import (
    ContentGroup, GoogleConnection, GscPageDay, GscQueryDay, GscSiteDay, Keyword, KeywordGroup, Note, SavedFilter,
    ShareLink, Site, TopicCluster,
)
from tracker.share import links, options

DOMAIN = "mypassdesk.example"
OTHER = "tentdesk.example"
END = date(2026, 11, 13)


def seed(site, days=60):
    rows_s, rows_q, rows_p = [], [], []
    for n in range(days):
        d = END - timedelta(days=n)
        rows_s.append(GscSiteDay(site=site, date=d, clicks=40 + n % 5, impressions=900, position=8.0))
        for q, c in (("trail pass calculator", 20), ("dog walking group trail pass", 10)):
            rows_q.append(GscQueryDay(site=site, date=d, query=q, clicks=c, impressions=300, position=5.0))
        for p, c in (("/", 25), ("/calculators/a", 15)):
            rows_p.append(GscPageDay(site=site, date=d, page=f"https://{site.domain}{p}", clicks=c, impressions=400,
                                     position=6.0))
    GscSiteDay.objects.bulk_create(rows_s)
    GscQueryDay.objects.bulk_create(rows_q)
    GscPageDay.objects.bulk_create(rows_p)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.site = Site.objects.create(name="Trail Pass", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}",
                                        bing_site_url=f"https://{DOMAIN}/", ga4_property="123")
        self.other = Site.objects.create(name="Tents", domain=OTHER, gsc_property=f"sc-domain:{OTHER}")
        seed(self.site)
        seed(self.other, days=10)
        self.user = User.objects.create_user("owner", password="pw-test-123", is_staff=True)
        self.client.force_login(self.user)
        self.anon = Client()

    def make(self, params="range=3m&cmp=yoy", site=None):
        return links.create(site or self.site, self.user, params)

    def root(self, token):
        return reverse("rt:share", args=[token])


class LinkTests(Base):
    def test_token_stored_hashed(self):
        link, token = self.make()
        self.assertGreaterEqual(len(token), 32)
        self.assertEqual(link.prefix, token[:6])
        self.assertEqual(link.token_hash, ShareLink.hash_token(token))
        row = ShareLink.objects.filter(pk=link.pk).values().get()
        self.assertNotIn(token, json.dumps(row, default=str))
        self.assertEqual(links.resolve(token).pk, link.pk)

    def test_one_live_link_per_site(self):
        first, t1 = self.make()
        second, t2 = self.make("range=7d")
        self.assertIsNone(links.resolve(t1))
        self.assertEqual(links.resolve(t2).pk, second.pk)
        self.assertEqual(ShareLink.objects.filter(site=self.site, revoked__isnull=True).count(), 1)
        self.assertIsNotNone(ShareLink.objects.get(pk=first.pk).revoked)

    def test_revoke_and_inactive_site(self):
        _, token = self.make()
        self.assertEqual(links.revoke(self.site), 1)
        self.assertIsNone(links.resolve(token))
        _, token = self.make()
        Site.objects.filter(pk=self.site.pk).update(active=False)
        self.assertIsNone(links.resolve(token))
        self.assertIsNone(links.resolve(""))
        self.assertIsNone(links.resolve("x" * 500))

    def test_clean_params(self):
        q, state, dropped = links.clean_params("https://rank.example/s/x/?cmp=prev&range=3m&embed=1#top")
        self.assertEqual(q, "range=3m")
        self.assertEqual(dropped, [])
        sf = SavedFilter.objects.create(user=self.user, site=self.site, name="Calc",
                                        params="f=page%3Acontains%3A%2Fcalculators%2F")
        mine = User.objects.create_user("someone")
        theirs = SavedFilter.objects.create(user=mine, name="Theirs", params="f=query%3Acontains%3Ax")
        q, state, dropped = links.clean_params(f"f=saved:{sf.pk}&f=saved:{theirs.pk}&m=clicks,position",
                                               self.site, self.user)
        self.assertEqual([f.raw for f in state.filters], ["page:contains:/calculators/"])
        self.assertEqual(dropped, [f"saved:{theirs.pk}"])
        self.assertIn("m=clicks%2Cposition", q)
        with self.assertRaises(ValueError):
            links.clean_params("f=" + "a" * 5000)

    @override_settings(SITE_URL="https://rank.example.com")
    def test_url_for(self):
        self.assertEqual(links.url_for("tok", "range=3m"), "https://rank.example.com/share/tok/?range=3m")
        self.assertEqual(links.url_for("tok", ""), "https://rank.example.com/share/tok/")


@override_settings(SITE_URL="https://rank.example.com")
class LinkApiTests(Base):
    def url(self, domain=DOMAIN):
        return reverse("rt:api:share_link", args=[domain])

    def post(self, data):
        return self.client.post(self.url(), data=json.dumps(data), content_type="application/json")

    def test_get_empty(self):
        body = self.client.get(self.url()).json()
        self.assertTrue(body["ok"])
        self.assertIsNone(body["link"])
        self.assertTrue(body["setup"]["ready"])

    def test_create_show_once_and_revoke(self):
        r = self.post({"params": "?range=3m&cmp=prev&f=query:contains:trail"})
        self.assertEqual(r.status_code, 201)
        body = r.json()
        self.assertTrue(body["url"].startswith("https://rank.example.com/share/"))
        token = body["url"].split("/share/")[1].split("/")[0]
        self.assertEqual(body["link"]["prefix"], token[:6])
        self.assertEqual(body["link"]["params"], "range=3m&f=query%3Acontains%3Atrail")
        self.assertEqual(body["link"]["created_by"], "owner")
        listed = self.client.get(self.url()).json()
        self.assertNotIn(token, json.dumps(listed))
        self.assertEqual(listed["link"]["prefix"], token[:6])
        again = self.post({"params": "range=7d"}).json()
        self.assertNotEqual(again["url"], body["url"])
        self.assertIsNone(links.resolve(token))
        r = self.client.delete(self.url())
        self.assertEqual(r.json(), {"ok": True, "link": None})
        self.assertFalse(ShareLink.objects.filter(revoked__isnull=True).exists())

    def test_bad_state(self):
        r = self.post({"params": "f=cluster:999"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"]["code"], "bad_state")
        self.assertEqual(self.post({"params": 5}).status_code, 400)
        self.assertFalse(ShareLink.objects.exists())

    @override_settings(SITE_URL="", DEBUG=False)
    def test_not_configured(self):
        r = self.post({"params": ""})
        self.assertEqual(r.status_code, 503)
        err = r.json()["error"]
        self.assertEqual(err["code"], "not_configured")
        self.assertEqual(err["setup"]["key"], "share")
        self.assertFalse(ShareLink.objects.exists())

    @override_settings(SITE_URL="", DEBUG=False)
    def test_existing_link_still_works_when_not_configured(self):
        _, token = self.make()
        self.assertEqual(self.anon.get(self.root(token) + "?range=3m").status_code, 200)

    def test_logged_out(self):
        self.client.logout()
        for method in ("get", "post", "delete"):
            self.assertEqual(getattr(self.client, method)(self.url()).status_code, 401)

    def test_unknown_site(self):
        self.assertEqual(self.client.get(self.url("nope.example")).status_code, 404)


class ViewerTests(Base):
    def test_unknown_or_revoked_token(self):
        _, token = self.make()
        links.revoke(self.site)
        for t in ("nope", token):
            with self.assertNoLogs("django.request", level="WARNING"):
                r = self.anon.get(self.root(t))
            self.assertEqual(r.status_code, 404)
            html = r.content.decode()
            self.assertIn("This link does not work", html)
            self.assertNotIn("login", html.lower())
            self.assertEqual(r["X-Robots-Tag"], "noindex, nofollow")

    def test_inactive_creator(self):
        _, token = self.make()
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.anon.get(self.root(token) + "?range=3m").status_code, 404)

    def boot(self, html):
        return json.loads(html.split('id="boot" type="application/json">')[1].split("</script>")[0])

    def test_page(self):
        link, token = self.make()
        r = self.anon.get(self.root(token))
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r["Referrer-Policy"], r["X-Robots-Tag"]), ("no-referrer", "noindex, nofollow"))
        self.assertNotIn("X-Frame-Options", r)
        html = r.content.decode()
        for word in ("Log out", "Rank by Data", OTHER, "sc-domain:", "properties/", "owner", "/account/", "/login/",
                     f"/{DOMAIN}/"):
            self.assertNotIn(word, html)
        self.assertEqual(html.count("<h1"), 1)
        boot = self.boot(html)
        root = self.root(token)
        self.assertEqual((boot["base"], boot["login"], boot["csrf"], boot["admin"]), (root, root, "", False))
        self.assertEqual(boot["show"], list(options.KEYS))
        self.assertFalse(boot["embed"] or boot["fixed"] or boot["preview"])
        link.refresh_from_db()
        self.assertEqual(link.views, 1)
        self.assertIsNotNone(link.last_viewed)
        self.assertEqual(self.anon.get(f"{root}icon/").status_code, 200)

    def test_embed_has_no_header(self):
        _, token = self.make()
        self.assertContains(self.anon.get(self.root(token)), '<header class="top">')
        r = self.anon.get(self.root(token) + "?embed=1")
        self.assertNotContains(r, '<header class="top">')
        self.assertTrue(self.boot(r.content.decode())["embed"])

    def test_page_is_read_only(self):
        _, token = self.make()
        self.assertEqual(self.anon.post(self.root(token)).status_code, 405)


class ShareApiTests(Base):
    def setUp(self):
        super().setUp()
        _, self.token = self.make()
        self.base = f"{self.root(self.token)}api/"

    def get(self, path, **params):
        return self.anon.get(self.base + path, params)

    def test_google_sections_work_logged_out(self):
        for name in ("meta", "chart", "queries", "pages", "clusters", "groups", "countries", "devices"):
            r = self.get(f"s/{DOMAIN}/{name}/", range="28d")
            self.assertEqual(r.status_code, 200, name)
            self.assertTrue(r.json()["ok"], name)
            self.assertEqual(r["Referrer-Policy"], "no-referrer")
            self.assertEqual(r["X-Robots-Tag"], "noindex, nofollow")
            self.assertNotIn("X-Frame-Options", r)
        r = self.get(f"s/{DOMAIN}/expand/queries/", per="1")
        self.assertEqual(len(r.json()["rows"]), 1)
        r = self.get(f"s/{DOMAIN}/export/queries.csv")
        self.assertEqual(r.status_code, 200)
        self.assertIn("trail pass calculator", r.content.decode())

    def test_notes_without_who_wrote_them(self):
        Note.objects.create(site=self.site, date=END, title="Launch", author=self.user)
        r = self.get(f"s/{DOMAIN}/markers/", range="28d", source="bing")
        self.assertEqual([n["title"] for n in r.json()["notes"]], ["Launch"])
        self.assertEqual(set(r.json()["notes"][0]), {"id", "date", "end_date", "title", "description"})
        self.assertNotIn("owner", r.content.decode())

    def test_no_live_google_calls(self):
        with mock.patch("tracker.sources.gsc.fetch", return_value=iter([])) as m:
            for i in range(3):
                r = self.get(f"s/{DOMAIN}/countries/", range="28d", f=f"query:contains:x{i}")
                self.assertEqual(r.status_code, 200)
                self.assertIn("Shared links show stored data only", r.content.decode())
        m.assert_not_called()
        with mock.patch("tracker.sources.gsc.fetch", return_value=iter([])) as m:
            r = self.client.get(f"/api/s/{DOMAIN}/countries/", {"range": "28d", "f": "query:contains:x0"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(m.called)

    def test_big_regex_refused(self):
        for value in ("a{90000}", "a{9999999999}", "(" * 240 + "a" + ")" * 240):
            r = self.get(f"s/{DOMAIN}/queries/", range="28d", f=f"query:regex:{value}")
            self.assertEqual(r.status_code, 400, value)
            self.assertIn("too complex", r.json()["error"]["message"])

    def test_creator_saved_filters_hidden(self):
        sf = SavedFilter.objects.create(user=self.user, site=self.site, name="Secret plan",
                                        params="f=page%3Acontains%3A%2Fcalculators%2F")
        meta = self.get(f"s/{DOMAIN}/meta/", f=f"saved:{sf.pk}").json()
        self.assertEqual(meta["saved_filters"], [])
        self.assertEqual(meta["state"]["f"], [])
        self.assertNotIn("Secret plan", json.dumps(meta))

    def test_clusters_and_groups_visible(self):
        TopicCluster.objects.create(site=self.site, name="Calc", rules=[{"field": "query", "op": "contains",
                                                                         "value": "calculator"}])
        ContentGroup.objects.create(site=self.site, name="Calcs", rules=[{"field": "page", "op": "contains",
                                                                          "value": "/calculators/"}])
        meta = self.get(f"s/{DOMAIN}/meta/").json()
        self.assertEqual([c["name"] for c in meta["clusters"]], ["Calc"])
        self.assertEqual([g["name"] for g in meta["groups"]], ["Calcs"])
        rows = self.get(f"s/{DOMAIN}/clusters/").json()["rows"]
        self.assertEqual(rows[0]["label"], "Calc")

    def test_no_keyword_group_names(self):
        group = KeywordGroup.objects.create(site=self.site, name="Drop this client")
        Keyword.objects.create(site=self.site, text="trail pass calculator", group=group, volume=100)
        text = self.get(f"s/{DOMAIN}/export/tracked.csv").content.decode()
        self.assertTrue(text.startswith("Keyword,Clicks,"), text[:80])
        self.assertIn("trail pass calculator,", text)
        self.assertNotIn("Drop", text)
        # the owner still has them
        own = self.client.get(reverse("rt:api:export", args=[DOMAIN, "tracked"])).content.decode()
        self.assertIn("trail pass calculator,Drop this client,", own)

    def test_other_site_and_bad_token(self):
        self.assertEqual(self.get(f"s/{OTHER}/chart/").status_code, 404)
        self.assertEqual(self.anon.get(f"/share/nope/api/s/{DOMAIN}/chart/").status_code, 404)
        links.revoke(self.site)
        self.assertEqual(self.get(f"s/{DOMAIN}/chart/").status_code, 404)

    def test_other_site_filters_do_not_leak(self):
        other_group = ContentGroup.objects.create(site=self.other, name="Theirs",
                                                  rules=[{"field": "page", "op": "contains", "value": "/"}])
        r = self.get(f"s/{DOMAIN}/chart/", f=f"group:{other_group.pk}")
        self.assertEqual(r.status_code, 400)
        self.assertNotIn("Theirs", r.content.decode())

    def test_blocked_endpoints(self):
        paths = [f"s/{DOMAIN}/bing/chart/", f"s/{DOMAIN}/ga4/chart/", f"s/{DOMAIN}/tracking/timeline/",
                 f"s/{DOMAIN}/tracking/impact/", f"s/{DOMAIN}/tracking/results/",
                 f"s/{DOMAIN}/opps/striking/", f"s/{DOMAIN}/opps/action/", f"s/{DOMAIN}/indexing/summary/",
                 f"s/{DOMAIN}/settings/clusters/", f"s/{DOMAIN}/settings/brand/", f"s/{DOMAIN}/notes/",
                 f"s/{DOMAIN}/share/", f"s/{DOMAIN}/ai/", f"s/{DOMAIN}/alerts/settings/", "api-keys/",
                 "overview/cards/", "portfolios/", "email/prefs/", f"s/{DOMAIN}/bing/compare/", "saved-filters/",
                 f"s/{DOMAIN}/compare/", f"s/{DOMAIN}/tracking/meta/", "google-updates/", "account/", "ai-key/",
                 f"s/{DOMAIN}/connection/", f"s/{DOMAIN}/settings/general/", f"s/{DOMAIN}/ask/"]
        for p in paths:
            r = self.get(p)
            self.assertEqual(r.status_code, 404, p)
            self.assertEqual(r.json()["error"]["code"], "not_found", p)

    def test_writes_refused(self):
        note = Note.objects.create(site=self.site, date=END, title="Keep", author=self.user)
        client = Client(enforce_csrf_checks=True)
        for method, path, status in (("post", f"s/{DOMAIN}/chart/", 405), ("put", f"s/{DOMAIN}/meta/", 405),
                                     ("delete", f"s/{DOMAIN}/markers/", 405),
                                     ("delete", f"s/{DOMAIN}/notes/{note.pk}/", 404), ("post", "saved-filters/", 404),
                                     ("patch", f"s/{DOMAIN}/share/", 404)):
            r = getattr(client, method)(self.base + path, data="{}", content_type="application/json")
            self.assertEqual(r.status_code, status, path)
        self.assertTrue(Note.objects.filter(pk=note.pk, title="Keep").exists())
        self.assertFalse(SavedFilter.objects.exists())

    def test_head(self):
        r = self.anon.head(self.base + f"s/{DOMAIN}/chart/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, b"")

    def test_viewer_session_ignored(self):
        intruder = User.objects.create_user("intruder")
        SavedFilter.objects.create(user=intruder, site=self.site, name="Intruder filter", params="f=query%3Acontains%3Ax")
        c = Client()
        c.force_login(intruder)
        meta = c.get(self.base + f"s/{DOMAIN}/meta/").json()
        self.assertEqual(meta["saved_filters"], [])

    def test_creator_gone(self):
        ShareLink.objects.update(created_by=None)
        self.assertEqual(self.get(f"s/{DOMAIN}/chart/").status_code, 404)

    def test_view_count_only_on_page(self):
        self.get(f"s/{DOMAIN}/chart/")
        self.assertEqual(ShareLink.objects.get(revoked__isnull=True).views, 0)

    def test_server_error_hidden(self):
        with mock.patch("tracker.analytics.sections.chart", side_effect=RuntimeError("boom")):
            with self.assertLogs("tracker.share.api", level="ERROR") as logs:
                r = self.get(f"s/{DOMAIN}/chart/", range="7d")
        self.assertEqual(r.status_code, 500)
        self.assertEqual(r.json()["error"]["code"], "server")
        self.assertNotIn(self.token, "".join(logs.output))


class TimeTests(Base):
    def test_last_viewed_moves(self):
        link, token = self.make()
        self.anon.get(self.root(token) + "?range=3m")
        first = ShareLink.objects.get(pk=link.pk).last_viewed
        self.assertLessEqual(first, timezone.now())


def view(params="range=28d", **chosen):
    return options.join(params, options.clean({"show": list(options.KEYS), **chosen}))


class OptionTests(Base):
    def api(self, params):
        _, token = self.make(params)
        return lambda path, **q: self.anon.get(f"{self.root(token)}api/s/{DOMAIN}/{path}", q)

    def test_only_the_chosen_cards_answer(self):
        get = self.api(view(show=["queries"]))
        for name in ("meta/", "chart/", "markers/", "queries/", "expand/queries/", "export/queries.csv"):
            self.assertEqual(get(name).status_code, 200, name)
        for name in ("pages/", "countries/", "devices/", "clusters/", "groups/", "branded/", "counting/", "tracked/",
                     "new_queries/", "new_pages/", "expand/pages/", "export/pages.csv", "expand/tracked/"):
            self.assertEqual(get(name).status_code, 404, name)

    def test_hidden_cards_cannot_be_read_with_a_filter(self):
        get = self.api(view(show=["queries"]))
        plain = get("chart/").json()
        for f in ("page:contains:/calculators/", "country:equals:gbr", "device:equals:MOBILE"):
            self.assertEqual(get("chart/", f=f).json(), plain, f)
        TopicCluster.objects.create(site=self.site, name="Secret cluster", rules=[])
        ContentGroup.objects.create(site=self.site, name="Secret group", rules=[])
        meta = get("meta/")
        self.assertNotContains(meta, "Secret")
        self.assertEqual((meta.json()["countries"], meta.json()["devices"]), ([], []))
        rows = get("queries/").json()["rows"]
        self.assertTrue(rows)
        for row in rows:
            self.assertFalse({"priority", "tracked", "group", "volume", "id"} & set(row))

    def test_the_owners_filter_always_stays(self):
        get = self.api(view("range=28d&f=query:contains:walking"))
        labels = [r["label"] for r in get("queries/").json()["rows"]]
        self.assertEqual(labels, ["dog walking group trail pass"])
        self.assertEqual(get("queries/", f="query:contains:calculator").json()["rows"], [])
        meta = get("meta/", f="page:contains:/x").json()
        self.assertEqual(meta["only"], ["Query contains walking"])
        self.assertEqual(meta["state"]["f"], ["page:contains:/x"])
        self.assertEqual(meta["query"], "")

    def test_dates(self):
        free = self.api(view())
        self.assertNotEqual(free("chart/", range="7d").json(), free("chart/").json())
        fixed = self.api(view(fixed=True))
        self.assertEqual(fixed("chart/", range="7d").json(), fixed("chart/").json())
        self.assertEqual(fixed("chart/", range="custom", start="2026-01-01", end="2026-11-01").json(),
                         fixed("chart/").json())

    def test_notes_are_off_unless_chosen(self):
        Note.objects.create(site=self.site, date=END, title="Private launch", author=self.user)
        self.assertNotContains(self.api(view())("markers/"), "Private launch")
        self.assertContains(self.api(view(notes=True))("markers/"), "Private launch")

    def test_no_property_names_or_people(self):
        get = self.api(view())
        for name in ("meta/", "chart/", "queries/", "pages/", "markers/", "devices/"):
            text = get(name).content.decode()
            for word in ("sc-domain:", "properties/", "owner", OTHER, "bing"):
                self.assertNotIn(word, text.lower(), name)

    def test_bad_options(self):
        for bad in ([], {"show": ["bing"]}, {"show": "queries"}, {"notes": 1}, {"fixed": "yes"}):
            with self.assertRaises(ValueError):
                options.clean(bad)

    def test_links_from_before_options_show_everything(self):
        self.assertEqual(options.split("range=3m")[1], options.Options())


class ChangeTests(Base):
    def setUp(self):
        super().setUp()
        self.url = f"/api/s/{DOMAIN}/share/"

    def send(self, method, data, url=None, client=None):
        return getattr(client or self.client, method)(url or self.url, json.dumps(data), content_type="application/json")

    @override_settings(SITE_URL="https://rank.example.com")
    def test_change_keeps_the_address(self):
        r = self.send("post", {"params": "range=28d", "options": {"show": ["queries"]}})
        self.assertEqual(r.status_code, 201)
        path = r.json()["url"].removeprefix("https://rank.example.com")
        self.assertEqual(self.anon.get(f"{path}api/s/{DOMAIN}/pages/").status_code, 404)
        r = self.send("patch", {"params": "range=7d", "options": {"show": ["queries", "pages"], "fixed": True}})
        self.assertEqual(r.json()["link"]["options"], {"show": ["queries", "pages"], "notes": False, "fixed": True})
        self.assertEqual(self.anon.get(f"{path}api/s/{DOMAIN}/pages/").status_code, 200)
        self.client.delete(self.url)
        self.assertEqual(self.send("patch", {"params": ""}).status_code, 404)
        self.assertEqual(self.anon.get(path).status_code, 404)

    def test_preview_is_for_the_owner_only(self):
        r = self.send("post", {"params": "range=28d", "options": {"show": ["queries"]}}, f"{self.url}preview/")
        path = r.json()["url"]
        self.assertEqual(self.client.get(path).status_code, 200)
        self.assertEqual(self.client.get(f"{path}api/s/{DOMAIN}/queries/").status_code, 200)
        self.assertEqual(self.client.get(f"{path}api/s/{DOMAIN}/pages/").status_code, 404)
        self.assertFalse(ShareLink.objects.exists())
        boss = Client()
        boss.force_login(User.objects.create_user("boss", is_staff=True))
        for other in (self.anon, boss):
            self.assertEqual(other.get(path).status_code, 404)
            self.assertEqual(other.get(f"{path}api/s/{DOMAIN}/queries/").status_code, 404)

    def test_other_persons_site(self):
        pat, sam = (User.objects.create_user(n, password="pw-test-123") for n in ("pat", "sam"))
        conn = GoogleConnection.objects.create(owner=pat, client_email="pat@example.com", secret="x")
        Site.objects.filter(pk=self.site.pk).update(google_conn=conn)
        self.site.refresh_from_db()
        self.assertTrue(service.is_theirs(pat, self.site))
        client = Client()
        client.force_login(sam)
        for method, url in (("post", self.url), ("patch", self.url), ("post", f"{self.url}preview/")):
            self.assertEqual(self.send(method, {"params": ""}, url, client).status_code, 404)
        # session text alone opens nothing
        session = client.session
        session["share_preview"] = {str(self.site.pk): "range=28d"}
        session.save()
        self.assertEqual(client.get(f"/share/preview-{self.site.pk}/").status_code, 404)
        self.assertEqual(client.get(f"/share/preview-{self.site.pk}/api/s/{DOMAIN}/queries/").status_code, 404)


@override_settings(SITE_URL="https://rank.example.com")
class PasswordTests(Base):
    SECRET = "blue-kettle-42"

    def setUp(self):
        super().setUp()
        self.api = reverse("rt:api:share_link", args=[DOMAIN])

    def send(self, method, **data):
        r = getattr(self.client, method)(self.api, {"params": "range=3m", **data}, content_type="application/json")
        self.assertIn(r.status_code, (200, 201), r.content)
        return r.json()

    def locked(self, **data):
        return self.root(self.send("post", password=self.SECRET, **data)["url"].rstrip("/").rsplit("/", 1)[1])

    def test_nothing_opens_without_it(self):
        root = self.locked()
        page = self.anon.get(root)
        self.assertContains(page, 'name="password"')
        self.assertNotContains(page, DOMAIN)
        for path in ("meta/", "chart/", "queries/", "markers/", "expand/queries/", "export/queries.csv"):
            self.assertEqual(self.anon.get(f"{root}api/s/{DOMAIN}/{path}").status_code, 401, path)
        for kind in ("pdf", "xlsx"):
            self.assertEqual(self.anon.get(f"{root}report.{kind}").status_code, 401)
        self.assertEqual(self.anon.get(f"{root}icon/").status_code, 404)
        self.assertEqual(self.anon.get(f"{root}s/{DOMAIN}/").status_code, 404)
        self.assertEqual(ShareLink.objects.get().views, 0)

    def test_the_right_one_opens_it(self):
        root = self.locked()
        self.assertEqual(self.anon.post(root, {"password": "wrong"}).status_code, 403)
        r = self.anon.post(root, {"password": self.SECRET, "next": "https://evil.example/"})
        self.assertEqual((r.status_code, r["Location"]), (303, root))
        page = self.anon.get(root)
        self.assertContains(page, DOMAIN)
        self.assertEqual(page["Cache-Control"], "private, no-store")
        self.assertEqual(page["X-Frame-Options"], "DENY")
        self.assertEqual(self.anon.get(f"{root}api/s/{DOMAIN}/queries/").status_code, 200)
        self.assertEqual(ShareLink.objects.get().views, 1)

    def test_kept_as_a_hash(self):
        self.locked()
        link = ShareLink.objects.get()
        self.assertNotIn(self.SECRET, link.password)
        got = self.client.get(self.api)
        self.assertIs(got.json()["link"]["has_password"], True)
        self.assertNotIn(link.password.encode(), got.content)

    def test_change_and_take_off(self):
        root = self.locked()
        self.anon.post(root, {"password": self.SECRET})
        self.assertIs(self.send("patch")["link"]["has_password"], True)
        self.assertContains(self.anon.get(root), DOMAIN)
        self.send("patch", password="green-kettle-43")
        self.assertNotContains(self.anon.get(root), DOMAIN)
        self.assertIs(self.send("patch", password="")["link"]["has_password"], False)
        page = self.anon.get(root)
        self.assertContains(page, DOMAIN)
        self.assertNotIn("X-Frame-Options", page)

    def test_a_new_link_keeps_it(self):
        self.locked()
        again = self.send("post")
        self.assertIs(again["link"]["has_password"], True)
        root = self.root(again["url"].rstrip("/").rsplit("/", 1)[1])
        self.assertEqual(self.anon.post(root, {"password": self.SECRET}).status_code, 303)
        self.assertIs(self.send("post", password="")["link"]["has_password"], False)

    def test_one_cookie_opens_one_link(self):
        root = self.locked()
        self.anon.post(root, {"password": self.SECRET})
        cookie = self.anon.cookies["rbd_portal"].value
        portal, token = portals.create(self.user, "Acme", [self.site], "range=3m", self.SECRET)
        Portal.objects.filter(pk=portal.pk).update(password=ShareLink.objects.get().password)
        self.assertNotContains(Client(HTTP_COOKIE=f"rbd_portal={cookie}").get(self.root(token)), DOMAIN)

    def test_guessing_is_slowed(self):
        root = self.locked()
        codes = [self.anon.post(root, {"password": f"guess-{n}"}).status_code for n in range(11)]
        self.assertEqual((codes[0], codes[-1]), (403, 429))
        self.assertEqual(self.anon.post(root, {"password": self.SECRET}).status_code, 429)

    def test_wrong_values(self):
        for bad in ("short", 5, None, "x" * 201):
            r = self.client.post(self.api, {"params": "", "password": bad}, content_type="application/json")
            self.assertEqual(r.status_code, 400)
        self.assertFalse(ShareLink.objects.exists())

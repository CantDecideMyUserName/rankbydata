import re
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import resolve

from accounts.tests.fake import LoginMixin
from dash.legacy import OLD
from dash.pages import ADMIN_ONLY, ALL, OWNER_ONLY, SITE
from tracker.models import BingConnection, Site

User = get_user_model()
D = "shop.example.co.uk"
NAMES = {"settings/sharing/": "Share with client"}


class PageTests(LoginMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.site = Site.objects.create(name="Shop", domain=D, gsc_property=f"sc-domain:{D}")
        self.boss = User.objects.create_user("boss", password="pw-test-123", is_superuser=True, is_staff=True)
        self.client.force_login(self.boss)

    def test_only_a_server_with_a_website_links_to_a_privacy_policy(self):
        for url in ("", "https://site.test/privacy-policy"):
            with override_settings(PRIVACY_URL=url):
                self.assertContains(self.client.get("/account/"), f'"privacy": "{url}"')

    def paths(self):
        for start, pages in ((f"/{D}/", SITE), ("/", ALL)):
            for key, page in pages.items():
                for tail in ("", *(f"{s}/" for s in page.sections)):
                    yield key, page, start + page.path + tail

    def test_every_page_opens_in_the_shell(self):
        for key, page, path in self.paths():
            res = self.client.get(path)
            self.assertEqual(res.status_code, 200, path)
            self.assertTemplateUsed(res, f"dash/{key}.html")
            self.assertRegex(res.content.decode(), rf"<title>{NAMES.get(path[len(D) + 2:], page.title)}(, \w+)? \| Rank by Data")
            # one name, once
            self.assertContains(res, "<h1", 1, msg_prefix=path)
            self.assertContains(res, 'aria-current="page"', msg_prefix=path)
            self.assertEqual(res["X-Robots-Tag"], "noindex, nofollow")
            self.assertIn("private", res["Cache-Control"])

    def test_menu_says_where_you_are_once(self):
        for path, name in ((f"/{D}/bing/", "Performance"), (f"/{D}/ai-traffic/", "AI traffic"),
                           (f"/{D}/keyword/", "Keywords"), (f"/{D}/settings/brand/", "Settings"),
                           (f"/{D}/settings/sharing/", "Share"), ("/account/ai/", "Account"),
                           ("/account/users/", "Account"), ("/setup/", "Sites")):
            html = self.client.get(path).content.decode()
            dock = html[html.index('id="dock"'):html.index("</nav>", html.index('id="dock"'))]
            self.assertEqual(re.findall(r'aria-current="page">.*?<span>([^<]+)</span></a>', dock), [name], path)
            side = html[html.index("<aside"):html.index("</aside>")]
            full = {"Keywords": "Tracked keywords", "Share": "Share with client"}.get(name, name)
            self.assertEqual(re.findall(r'aria-current="page">.*?<span>([^<]+)</span></a>', side), [full], path)
            self.assertIn("Close side bar", side[side.index('class="sf"'):], path)
            self.assertIn("Open side bar", dock, path)
        html = self.client.get("/account/ai/").content.decode()
        self.assertEqual(html[html.index('id="dock"'):].count('href="/account/"'), 1)

    def test_pages_need_a_login(self):
        self.client.logout()
        for _, _, path in self.paths():
            self.assertRedirects(self.client.get(path), f"/login/?next={path}", fetch_redirect_response=False)

    def test_today_is_first_after_login(self):
        self.client.logout()
        res = self.client.post("/login/", {"username": "boss", "password": "pw-test-123"}, follow=True)
        self.assertEqual(res.status_code, 200)
        self.assertTemplateUsed(res, "dash/today_all.html")

    def test_only_real_domains_match(self):
        self.assertEqual(resolve("/today/").url_name, "today_all")
        self.assertEqual(resolve(f"/{D}/").kwargs["domain"], D)
        self.assertEqual(resolve("/api/setup/sites/").namespace, "rt:api")
        for path in ("/nothing/", "/a..b/today/", "/-a.com/today/", "/a.com%0a/today/", "/unknown.example/today/"):
            self.assertEqual(self.client.get(path).status_code, 404, path)

    def test_old_addresses_move_and_keep_the_query(self):
        for old, new in (
            ("?range=3m&f=query:contains:a&f=page:equals:b",
             "google/?range=3m&f=query%3Acontains%3Aa&f=page%3Aequals%3Ab"),
            ("?tab=bing&range=3m", "bing/?range=3m"), ("?tab=ga4&period=28", "analytics/"),
            ("ga4/?m=users", "analytics/?m=users"), ("opportunities/striking/", "opportunities/close/"),
            ("keyword/?q=trail+pass", "keyword/?q=trail+pass"), ("settings/brand/", "settings/brand/"),
            ("competitors/c/7/", "competitors/?c=7"), ("tracking/", "notes/"),
        ):
            res = self.client.get(f"/s/{D}/{old}")
            self.assertEqual((res.status_code, res["Location"]), (302, f"/{D}/{new}"), old)
        self.assertEqual(self.client.get(f"/s/{D}/settings/api-keys/")["Location"], "/account/keys/")
        for old, _ in OLD:
            path = f"/s/{D}/{old}".replace("<int:c>", "1").replace("<int:check>", "2").replace("<int:change>", "3")
            self.assertEqual(self.client.get(path, follow=True).status_code, 200, old)

    def test_old_addresses_outside_a_site_move_too(self):
        for old, new in (("p/7/?range=3m", "portfolios/?range=3m&p=7"), ("m/7/", "portfolios/?m=7"), ("how-it-works/", ""),
                         ("sites/choose/", "sites/")):
            res = self.client.get(f"/{old}")
            self.assertEqual((res.status_code, res["Location"]), (302, f"/{new}"), old)

    def test_old_addresses_without_a_domain_are_not_found(self):
        for u in ("/s/x/", "/s/x/bing/", "/s/x/opportunities/"):
            self.assertEqual(self.client.get(u).status_code, 404, u)

    def test_admin_pages_are_hidden_from_people(self):
        self.client.logout()
        self.log_in_as("walker@example.com")
        for place in ADMIN_ONLY + OWNER_ONLY:
            self.assertEqual(self.client.get(f"/{place}/").status_code, 404, place)
            self.assertNotContains(self.client.get("/"), f"/{place}/")

    def test_sites_list_shows_only_my_sites(self):
        self.client.logout()
        self.log_in_as("walker@example.com")
        conn = BingConnection.objects.create(owner=User.objects.get(username="walker@example.com"), secret="x")
        Site.objects.create(name="Mine", domain="mine.example", bing_conn=conn)
        rows = self.client.get("/api/sites/").json()["sites"]
        self.assertEqual([r["domain"] for r in rows], ["mine.example"])
        self.client.logout()
        self.assertEqual(self.client.get("/api/sites/").status_code, 401)

    def test_no_fixed_addresses_in_scripts(self):
        root = Path(settings.BASE_DIR) / "dash"
        files = [*root.glob("static/dash/kit/*.js"), *root.glob("static/dash/pages/*.js"),
                 *root.glob("templates/dash/*.html")]
        self.assertGreater(len(files), 20)
        for f in files:
            for bad in ('"/api', "'/api", "`/api", "/static/", '"/s/', "`/s/"):
                self.assertNotIn(bad, f.read_text(), f.name)

    def test_a_letter_is_not_kept_but_an_icon_is(self):
        for icon, kept in ((None, "no-cache"), (("image/png", b"x"), "max-age=86400")):
            with mock.patch("competitors.favicon.get_icon", return_value=icon):
                self.assertIn(kept, self.client.get(f"/{D}/favicon/")["Cache-Control"])
        self.client.logout()
        self.assertEqual(self.client.get(f"/{D}/favicon/").status_code, 302)

    def test_look_is_one_setting(self):
        self.assertContains(self.client.get("/"), 'data-look="blue"')
        with override_settings(LOOK="purple"):
            res = self.client.get("/")
        self.assertContains(res, 'data-look="purple"')
        self.assertContains(res, "dash/icon-purple")
        self.assertIsNotNone(finders.find("dash/icon-purple.svg"))


class MovedSectionTests(LoginMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.site = Site.objects.create(name="Shop", domain=D, gsc_property=f"sc-domain:{D}")
        self.staff = User.objects.create_user("staff", password="pw-test-123", is_staff=True)
        self.client.force_login(self.staff)

    def test_old_sections_lead_to_their_new_place(self):
        for old, new in (("clusters", "topics"), ("groups", "topics"), ("ai", "topics"), ("alerts", "alerts")):
            for start in (f"/{D}/settings/", f"/s/{D}/settings/"):
                self.assertRedirects(self.client.get(f"{start}{old}/?a=1"), f"/{D}/{new}/?a=1",
                                     fetch_redirect_response=False)
        self.assertRedirects(self.client.get(f"/{D}/performance/?range=7d"), f"/{D}/google/?range=7d",
                             fetch_redirect_response=False)
        for name in ("connections", "users", "trash"):
            self.assertRedirects(self.client.get(f"/settings/{name}/"), f"/account/{name}/",
                                 fetch_redirect_response=False)

    def test_trash_is_for_full_admins(self):
        self.assertEqual(self.client.get("/account/users/").status_code, 200)
        self.assertEqual(self.client.get("/account/trash/").status_code, 404)


class BackTests(LoginMixin, TestCase):
    def setUp(self):
        super().setUp()
        Site.objects.create(name="Shop", domain=D, gsc_property=f"sc-domain:{D}")
        self.client.force_login(User.objects.create_user("staff", password="pw-test-123", is_staff=True))

    def test_every_inner_page_leads_back(self):
        for path, to in ((f"/{D}/today/", "/sites/"), (f"/{D}/google/", "/sites/"), (f"/{D}/bing/", "/sites/?src=bing"),
                         (f"/{D}/analytics/", "/sites/?src=ga4"), (f"/{D}/settings/brand/", "/sites/"),
                         (f"/{D}/competitors/?c=1", f"/{D}/competitors/"), ("/portfolios/?p=1", "/portfolios/"),
                         ("/setup/", "/sites/")):
            self.assertContains(self.client.get(path), f'id="goback" href="{to}"', msg_prefix=path)
        self.assertContains(self.client.get(f"/{D}/keyword/?q=a"), f'id="bk" href="/{D}/keywords/"')
        for path in ("/", "/sites/", "/portfolios/", "/account/"):
            self.assertNotContains(self.client.get(path), 'id="goback"', msg_prefix=path)

    def test_wrong_addresses_offer_a_way_out(self):
        for path in ("/nosuch.example/today/", f"/{D}/nosuch/", "/nosuch/"):
            self.assertContains(self.client.get(path), 'href="/sites/">Go to your sites', status_code=404, msg_prefix=path)
        self.assertIn("Go to your sites", render_to_string("500.html"))


class StyleTests(SimpleTestCase):
    def test_pages_leave_shared_names_alone(self):
        # these also style the menu
        shared = {"on", "bn", "nv", "dock", "tip", "unread", "more"}
        for page in (Path(settings.BASE_DIR) / "dash/templates/dash").glob("*.html"):
            css = "".join(re.findall(r"<style>(.*?)</style>", page.read_text(), re.S))
            for rule in re.findall(r"([^{}]+)\{", css):
                names = {n for part in rule.split(",") for n in re.findall(r"^\s*\.([\w-]+)", part)}
                self.assertFalse(names & shared, (page.name, rule.strip()))

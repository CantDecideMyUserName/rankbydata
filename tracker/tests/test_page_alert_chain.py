from unittest import mock

import requests
from django.core import mail as djmail
from django.core.management import call_command
from django.test import TestCase, override_settings

from competitors import links
from competitors.check import Checker
from competitors.fetch import Fetcher
from competitors.models import Change, Competitor, LinkTarget
from competitors.tests.helpers import HTML, TEXT, FakeAdapter, FakeClock, FakeSite, html, public_dns
from tracker.models import Site
from tracker.notify import page_alerts as pa
from tracker.notify.models import PageAlert
from tracker.tests.test_page_alerts import APP, Data, own_lock

D = "example.com"
DEAD = "https://dead.example/x"


def page(title, *urls, head="", text="Some text", foot=""):
    body = "".join(f'<a href="{u}">Read {u}</a>' for u in urls)
    return html(title=title, head=head, body=f"<main><h1>{title}</h1><p>{text}</p>{body}</main><footer>{foot}</footer>")


class Chain(Data):
    def setUp(self):
        self.make()
        self.own.runs.all().delete()
        self.clock, self.dead = FakeClock(), {}
        self.fake = FakeSite(D)
        self.fake.pages = {"/": page("Home", "/a/", "/b/", "/c/", "/old/", "/h/"), "/a/": page("A", "/old/"),
                           "/b/": page("B", "/old/"), "/c/": page("C"), "/old/": page("Old"), "/h/": page("H")}

        def session():
            s = requests.Session()
            s.trust_env = False
            s.mount("https://", FakeAdapter({**self.fake.routes(), **self.dead}, self.clock))
            return s

        for patch in (public_dns(), own_lock(), mock.patch.object(links, "make_session", session),
                      mock.patch.object(links.Asker, "sleep", staticmethod(self.clock.sleep)),
                      mock.patch.object(links.Asker, "clock", staticmethod(self.clock.clock))):
            patch.start()
            self.addCleanup(patch.stop)
        self.check()
        pa.save_setting(self.user, self.site, {"enabled": True})
        self.assertEqual(self.mails(), [])

    def check(self, competitor=None, **kw):
        if kw:
            return super().check(competitor, **kw)
        fetcher, _, _ = self.fake.fetcher(delay=0)
        return Checker(self.own, fetcher=fetcher).execute()

    def mails(self):
        out = [(m.subject, m.body.split("\n\nYou get this")[0]) for m in djmail.outbox]
        djmail.outbox.clear()
        return out

    def daily(self):
        call_command("check_alerts", stdout=mock.Mock())
        return self.mails()


@override_settings(DEEPSEEK_API_KEY="", **APP)
class ChainTests(Chain, TestCase):
    def test_one_correct_email(self):
        self.fake.pages["/h/"] = page("H", head='<meta name="robots" content="noindex">')
        del self.fake.pages["/old/"]
        self.fake.pages["/c/"] = page("C", DEAD)
        run = self.check()
        sent = djmail.outbox[0].alternatives[0][0]
        (subject, body), = self.mails()
        self.assertEqual(subject, f"Critical: 2 pages of {D} have problems")
        ids = dict(Change.objects.filter(check_run=run).values_list("page__url", "pk"))
        base = f"https://app.example.net/{D}"
        see = lambda path: (f"  See the change: {base}/competitors/?change={ids[f'https://{D}{path}']}\n",  # noqa: E731
                            f"  Month by month: {base}/notes/?impact=change:{ids[f'https://{D}{path}']}")
        for path, text, broken, note in (
                ("/h/", "Hidden from Google (noindex)", "", ""),
                ("/old/", "Page is gone (404)", "3 broken links", "Still linked from / and 2 more pages"),
                ("/c/", "Text changed, 1 link added", "1 broken link", f"Broken link: {DEAD}, not found (404)")):
            first, last = see(path)
            first = f"  {note}\n{first}" if note else first
            more = f"  {broken}: {base}/links/?change={ids[f'https://{D}{path}']}\n" if broken else ""
            self.assertIn(f"- {path}: {text}\n{first}{more}{last}", body)
        self.assertIn("2 critical, 1 minor, 4 broken links to 2 addresses.", body)
        self.assertNotIn("Broken links\n", body)
        self.assertEqual(body.count(DEAD), 1)
        self.assertIn(f"Broken link: {DEAD}, not found (404)</div>", sent)
        self.assertIn("Still linked from / and 2 more pages</div>", pa.kept(PageAlert.objects.get())["html"])
        self.assertEqual(sum(Change.objects.values_list("broken_links", flat=True)), 4)
        self.assertEqual(LinkTarget.objects.filter(state="broken").count(), 2)
        self.assertEqual(self.daily(), [])
        self.check()
        self.assertEqual((self.mails(), self.daily(), PageAlert.objects.count()), ([], [], 1))

    def test_footer_link_on_every_page(self):
        for path in self.fake.pages:
            self.fake.pages[path] = self.fake.pages[path].replace("<footer>", f'<footer><a href="{DEAD}">New</a>')
        self.check()
        (subject, body), = self.mails()
        self.assertEqual(subject, f"6 pages changed on {D}")
        self.assertIn("6 minor, 6 broken links to 1 address.", body)
        self.assertIn(f"- Same edit on 6 pages: 1 link added\n  Broken link: {DEAD}, not found (404)\n", body)
        self.assertEqual(self.daily(), [])

    def test_names_three_dead_addresses(self):
        urls = [f"https://dead.example/{n}" for n in range(5)]
        self.fake.pages["/c/"] = page("C", *urls)
        self.check()
        (subject, body), = self.mails()
        self.assertIn("1 minor, 5 broken links.", body)
        named = "".join(f"  Broken link: {u}, not found (404)\n" for u in urls[:3])
        self.assertIn(f"- /c/: Text changed, 5 links added\n{named}  And 2 more\n", body)
        self.assertNotIn(urls[3], body)

    def test_dead_link_found_a_day_later(self):
        self.fake.pages["/c/"] = page("C", DEAD)
        with mock.patch.object(links, "_online", return_value=False), self.assertLogs(links.log):
            self.check()
        self.assertEqual(self.mails(), [])
        self.check()
        (subject, body), = self.mails()
        self.assertEqual(subject, f"1 broken link found on {D}")
        self.assertIn(f"- {DEAD}: Not found (404), on /c/", body)
        self.assertEqual(self.daily(), [])
        self.check()
        self.assertEqual((self.mails(), self.daily()), ([], []))

    def test_address_dies_later_and_again(self):
        self.dead[DEAD] = (200, HTML, "ok")
        self.dead["https://dead.example/robots.txt"] = (200, TEXT, "")
        self.fake.pages["/c/"] = page("C", DEAD)
        self.check()
        self.assertEqual(self.mails(), [])

        def turn(answer):
            self.dead[DEAD] = answer
            LinkTarget.objects.update(checked_at=self.start.replace(year=2020))
            self.check()
            return [s for s, _ in self.mails() + self.daily()]
        told = [f"1 broken link found on {D}"]
        self.assertEqual([turn((404, {}, "")), turn((404, {}, "")), turn((503, {}, "")), turn((404, {}, ""))],
                         [told, [], [], []])
        self.assertEqual([turn((200, HTML, "ok")), turn((404, {}, ""))], [[], told])

    def test_site_cannot_be_read(self):
        self.fake.robots, good = None, self.fake.routes()
        with mock.patch.object(FakeSite, "routes", lambda s: {**good, s.url("/robots.txt"): (500, {}, "")}):
            for _ in range(2):
                self.check()
        (subject, body), = self.mails()
        self.assertEqual(subject, f"Critical: {D} could not be read")
        self.assertIn(f"- {D}: robots.txt could not be read. Last good check ", body)
        self.assertEqual(self.daily(), [])
        self.assertEqual(pa.tracking(self.site)["failed"]["why"], "robots.txt could not be read")

    # pages for the share of a site
    def many(self, n):
        self.fake.pages.update({f"/p{i}/": page(f"P{i}", "/") for i in range(n)})
        self.fake.pages["/"] = page("Home", "/a/", "/b/", "/c/", "/old/", "/h/", *(f"/p{i}/" for i in range(n)))
        self.check()
        self.mails()

    def test_a_part_of_the_site_refuses(self):
        self.many(34)
        for i in range(0, 34, 3):
            self.fake.pages[f"/p{i}/"] = (403, HTML, "")
        for _ in range(2):
            self.check()
        (subject, body), = self.mails()
        self.assertEqual(subject, f"Critical: 12 of 40 pages of {D} could not be read")
        self.assertIn(f"- {D}: The site refuses the checks on 12 of 40 pages. Last good check ", body)
        alert = PageAlert.objects.first()
        self.assertEqual((alert.about, alert.content["top"][0]["text"]),
                         ("The site refuses the checks on 12 of 40 pages", f"12 of 40 pages of {D} could not be read"))
        self.assertEqual(pa.tracking(self.site)["failed"]["why"], alert.about)

    def test_a_part_of_the_site_is_not_found(self):
        self.many(34)
        good = dict(self.fake.pages)
        for path in list(self.fake.pages)[:1] + list(self.fake.pages)[20:]:
            self.fake.pages[path] = (404, HTML, "")
        self.check()
        (subject, body), = self.mails()
        self.assertEqual(subject, f"Critical: 21 of 40 pages of {D} could not be read")
        self.assertIn("21 of 40 pages were not found.", body)
        self.fake.pages = good
        self.check()
        self.assertEqual((self.mails(), self.daily()), ([], []))

    def test_most_pages_give_no_answer(self):
        self.many(34)
        good = dict(self.fake.pages)
        for path in list(good)[1:]:
            self.fake.pages[path] = [requests.ConnectionError()]
        sent = []
        for _ in range(4):
            self.check()
            sent += self.mails() + self.daily()
        (subject, body), = sent
        self.assertEqual(subject, f"Critical: 39 of 40 pages of {D} could not be read")
        self.assertIn("39 of 40 pages could not be read: no connection. Last good check ", body)
        self.fake.pages = good
        self.check()
        self.assertEqual((self.mails(), self.daily()), ([], []))

    def test_a_move_to_a_new_domain(self):
        to = {"Location": "https://new.example/robots.txt"}
        self.fake.extra = {self.fake.url("/robots.txt"): (301, to, "")}
        sent = []
        for _ in range(3):
            self.check()
            sent += self.mails() + self.daily()
        (subject, body), = sent
        self.assertEqual(subject, f"Critical: {D} could not be read")
        self.assertIn("robots.txt now redirects to new.example, the site may have moved there.", body)
        self.assertEqual(pa.tracking(self.site)["failed"]["why"],
                         "robots.txt now redirects to new.example, the site may have moved there")

    def test_robots_moved_inside_the_site(self):
        with mock.patch.object(Fetcher, "load_robots", lambda f, *a: setattr(f, "moved_to", "www." + D)):
            self.check()
        self.assertIn("robots.txt could not be read", pa.tracking(self.site)["failed"]["why"])

    # one problem, one alert
    def test_broken_links_to_a_page_already_told(self):
        self.fake.pages["/old/"] = (500, HTML, "")
        sent = []
        for _ in range(4):
            self.check()
            sent += self.mails() + self.daily()
        self.assertEqual([s for s, _ in sent], [f"Critical: 1 page of {D} shows a server error"])
        self.assertEqual(LinkTarget.objects.get(url=f"https://{D}/old/").state, "broken")
        self.assertEqual(PageAlert.objects.count(), 1)
        self.fake.pages["/old/"] = page("Old")
        self.check()
        self.mails()
        del self.fake.pages["/old/"]
        self.check()
        self.assertEqual([s for s, _ in self.mails() + self.daily()], [f"Critical: 1 page of {D} was removed"])

    def test_daily_command_waits_for_links_still_being_checked(self):
        self.fake.pages["/c/"] = page("C", DEAD)
        self.fake.pages["/h/"] = page("H", head='<meta name="robots" content="noindex">')
        real, early = links.Asker.run, []

        def slow(*args, **kw):
            early.extend(self.daily())
            return real(*args, **kw)
        with mock.patch.object(links.Asker, "run", slow):
            self.check()
        self.assertEqual(early, [])
        (subject, body), = self.mails()
        self.assertIn("1 critical, 1 minor, 1 broken link.", body)
        self.assertEqual(self.daily(), [])

    def test_two_sites_do_not_mix(self):
        other = Site.objects.create(name="Two", domain="two.example")
        Competitor.objects.create(site=other, is_own_site=True, name="Two", domain="two.example")
        pa.save_setting(self.user, other, {"enabled": True})
        del self.fake.pages["/old/"]
        self.check()
        self.assertEqual([s for s, _ in self.mails() + self.daily()], [f"Critical: 1 page of {D} was removed"])

import re
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail as djmail
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from competitors.models import Change, Competitor
from tracker import access
from tracker.models import BingConnection, EmailPref, GoogleConnection, Portfolio, UserSitePref
from tracker.notify import page_alerts as pa
from tracker.notify.models import PageAlert, PageAlertSetting
from tracker.sitechoice import visible_sites
from tracker.tests.test_page_alert_chain import DEAD, Chain, page
from tracker.tests.test_page_alerts import APP, SEND, Base, D

NUMBER = re.compile(r'<b class="unread"( hidden)?><span>([^<]*)</span>')


def shown(client, path):
    found = NUMBER.findall(client.get(path).content.decode())
    return [n for hidden, n in found if not hidden], len(found)


@override_settings(DEEPSEEK_API_KEY="", **APP)
class ButtonTests(Chain, TestCase):
    def member(self, name, **kw):
        user = User.objects.create_user(name, password="pw-test-123", **kw)
        self.folder.shared_with.add(user)
        return user

    def see(self, path):
        return f"/{D}/competitors/?change={Change.objects.get(page__url=f'https://{D}{path}').pk}"

    def nightly(self):
        with mock.patch("competitors.check.Fetcher", lambda hosts: self.fake.fetcher(delay=0)[0]), \
                mock.patch("competitors.jobs.limit_self"):
            call_command("check_competitors", "--here", "--no-triage", stdout=mock.Mock())

    def test_from_the_nightly_check_to_the_number(self):
        self.folder = Portfolio.objects.create(owner=self.user, name="Team")
        self.folder.sites.add(self.site)
        dashboard, neither = self.member("dashboard"), self.member("neither", email="n@example.com")
        pa.save_setting(neither, self.site, {"dashboard": False})
        self.fake.robots = "User-agent: *\nDisallow: /b/\n"
        self.fake.pages["/h/"] = page("H", head='<meta name="robots" content="noindex">')
        self.fake.pages["/c/"] = page("C", DEAD)
        self.nightly()
        self.assertEqual([m.to for m in djmail.outbox], [["t@example.com"]])
        self.assertEqual(sorted(PageAlert.objects.values_list("user__username", "by_email", "email_note")),
                         [("dashboard", False, ""), ("tester", True, "")])
        self.assertEqual(*(PageAlert.objects.filter(user=u).values_list("content", flat=True).get()
                           for u in (dashboard, self.user)))
        site, every = reverse("dash:alerts", args=[D]), reverse("dash:alerts_all")
        for user, number in ((dashboard, "1"), (self.user, "1"), (neither, "")):
            with self.subTest(user.username):
                self.client.force_login(user)
                # side bar, dock, More
                self.assertEqual(shown(self.client, site), ([number] * 3 if number else [], 3))
                self.assertEqual(shown(self.client, every), ([number] * 2 if number else [], 2))
                got = self.client.get(f"/api/s/{D}/alerts/new/").json()
                self.assertEqual(got["total"], int(number or 0))
                if number:
                    self.assertEqual(got["items"][0]["lead"], {
                        "tag": "critical", "text": "robots.txt now blocks 1 page for Google and Bing", "note": "",
                        "file": True, "more": 2, "href": self.see("/robots.txt")})
                    self.assertEqual([(x["tag"], x["text"], x["note"], x["href"]) for x in got["items"][0]["top"]], [
                        ("critical", "robots.txt now blocks 1 page for Google and Bing", "", self.see("/robots.txt")),
                        ("critical", "noindex added on /h/", "", self.see("/h/")),
                        ("minor", "/c/: Text changed, 1 link added", f"Broken link: {DEAD}, not found (404)",
                         self.see("/c/"))])
                    self.assertEqual(got["items"][0]["more"], 0)
                    r = self.client.post(f"/api/s/{D}/alerts/new/", {"upto": got["last"]},
                                         content_type="application/json")
                    self.assertEqual((r.json()["total"], shown(self.client, site)[0]), (0, []))
        self.nightly()
        call_command("check_alerts", stdout=mock.Mock())
        self.assertEqual((len(djmail.outbox), PageAlert.objects.count()), (1, 2))

    def test_edit_with_a_dead_link_names_it_in_the_dashboard(self):
        pa.save_setting(self.user, self.site, {"level": "all"})
        self.fake.pages["/c/"] = page("C", DEAD, "https://dead.example/y")
        self.check()
        lead = PageAlert.objects.get().content["lead"]
        self.assertEqual((lead["text"], lead["note"]),
                         ("/c/: Text changed, 2 links added", f"Broken link: {DEAD}, not found (404) and 1 more"))


class RecordTests(Base):
    def one(self, path="/a/"):
        run = self.check()
        self.noindex(run, path)
        pa.after_run(run)
        return run

    def state(self):
        return list(PageAlert.objects.order_by("pk").values_list("by_email", "email_note"))

    def test_old_news_never_shows(self):
        old = self.check(at=timezone.now() - timedelta(days=2))
        self.noindex(old, "/old/")
        self.broken(old)
        pa.run()
        # the daily command settles nothing
        self.assertFalse(PageAlertSetting.objects.exists())
        self.one("/new/")
        self.assertEqual([a.about for a in PageAlert.objects.all()], ["/new/"])

    def test_daily_command_between_check_and_hook(self):
        run = self.check()
        self.noindex(run)
        pa.run()
        pa.after_run(run)
        pa.run()
        self.assertEqual(pa.unseen(self.user).count(), 1)

    def test_not_a_failed_email(self):
        User.objects.update(email="")
        self.one()
        pa.run()
        alert = PageAlert.objects.get()
        self.assertEqual((self.state(), pa.email_state(alert, False), alert.read_at), ([(False, "")], "", None))
        html = pa.kept(alert, "https://app.example.net")["html"]
        self.assertNotIn("not sent", html)
        self.assertIn("You see this because page alerts are on for example.com.", html)
        self.assertNotIn("Account, Emails", html)

    def test_email_on_later_sends_nothing_old(self):
        self.one("/a/")
        pa.save_setting(self.user, self.site, {"enabled": True})
        pa.run()
        self.assertEqual(self.subjects, [])
        self.one("/b/")
        self.assertEqual((len(self.subjects), self.state()), (1, [(False, ""), (True, "")]))

    def test_waiting_email_is_dropped_when_email_goes_off(self):
        self.on()
        with mock.patch(SEND, side_effect=OSError):
            self.one()
        pa.save_setting(self.user, self.site, {"enabled": False})
        pa.save_setting(self.user, self.site, {"enabled": True})
        pa.run()
        self.assertEqual((self.subjects, self.state(), pa.unseen(self.user).count()), ([], [(False, "")], 1))

    def test_no_emails_for_the_account(self):
        self.on()
        EmailPref.objects.create(user=self.user, mode="none")
        self.one()
        self.assertEqual((self.subjects, self.state(), pa.unseen(self.user).count()), ([], [(False, "")], 1))
        EmailPref.objects.update(mode="all")
        pa.run()
        self.assertEqual(self.subjects, [])

    def test_both_off(self):
        pa.save_setting(self.user, self.site, {"dashboard": False})
        self.one()
        pa.save_setting(self.user, self.site, {"dashboard": True})
        pa.run()
        self.assertEqual(PageAlert.objects.count(), 0)
        # email off for the account
        pa.save_setting(self.user, self.site, {"dashboard": False, "enabled": True})
        EmailPref.objects.create(user=self.user, mode="none")
        self.one("/b/")
        EmailPref.objects.update(mode="all")
        pa.run()
        self.assertEqual((self.subjects, PageAlert.objects.count()), ([], 0))

    def test_email_only(self):
        self.on(dashboard=False)
        self.one()
        self.assertEqual((len(self.subjects), pa.unseen(self.user).count(), self.state()), (1, 0, [(True, "")]))

    def test_dashboard_off_clears_the_number(self):
        self.one()
        self.assertEqual(pa.unseen(self.user).count(), 1)
        pa.save_setting(self.user, self.site, {"level": "all"})
        self.assertEqual(pa.unseen(self.user).count(), 1)
        pa.save_setting(self.user, self.site, {"dashboard": False})
        self.assertEqual(pa.unseen(self.user).count(), 0)

    def test_rivals_stay_a_choice(self):
        rival = Competitor.objects.create(site=self.site, name="Rival", domain="rival.example")
        pa.after_run(self.check())
        self.change(self.check(rival), "/x/", diff={"title": [["+", None, 1, "Big sale"]]})
        pa.run()
        self.assertEqual(PageAlert.objects.count(), 0)
        pa.save_setting(self.user, self.site, {"competitors": True})
        pa.run()
        alert = PageAlert.objects.get()
        self.assertEqual((alert.own, alert.by_email, alert.rank, alert.content["lead"]["text"]),
                         (False, False, 1, "rival.example/x/: New title: Big sale"))

    def test_sentences(self):
        files = ("robots.txt changed", "robots.txt changed, 7 pages no longer blocked",
                 "robots.txt now blocks 2 pages for Googlebot")
        for text in files:
            level = Change.CRITICAL if "blocks" in text else Change.IMPORTANT
            run = self.check()
            self.change(run, "/robots.txt", level, is_file=True, triage_summary=text)
            pa.after_run(run)
            alert = PageAlert.objects.first()
            self.assertEqual((alert.content["lead"]["text"], alert.rank), (text, pa.RANK[level]))
        rows = [a.content["sections"][0]["rows"][0]["text"] for a in PageAlert.objects.order_by("pk")]
        self.assertEqual(rows, ["Rules changed", "Changed, 7 pages no longer blocked",
                                "Now blocks 2 pages for Googlebot"])
        run = self.check()
        self.broken(run, on=("/a/", "/b/"))
        pa.after_run(run)
        lead = PageAlert.objects.first().content["lead"]
        self.assertEqual((lead["tag"], lead["text"], lead["note"], lead["href"]),
                         ("links", "Broken link to /gone/", "Not found (404), on /a/ and 1 more page", f"/{D}/links/"))
        for kind, kw, text in (
                (Change.REMOVED, {"detail": {"status": [200, 404]}}, "/k/ was removed"),
                (Change.STATUS_CHANGE, {"detail": {"status": [200, 503]}}, "Server error on /k/"),
                (Change.UPDATED, {"diff": {"canonical": [["+", None, 1, f"https://{D}/z/"]]}},
                 "/k/ now sends Google to another page"),
                (Change.UPDATED, {"diff": {"robots": [["+", None, 1, "noindex"]]}}, "noindex added on /k/")):
            run = self.check()
            self.change(run, "/k/", Change.CRITICAL, kind, **kw)
            pa.after_run(run)
            self.assertEqual(PageAlert.objects.first().content["lead"]["text"], text)

    def test_many_pages_in_one_line(self):
        run = self.check()
        for n in range(4):
            self.noindex(run, f"/p{n}/", sitewide_group="g")
        self.change(run, "/t/")
        pa.after_run(run)
        lead = PageAlert.objects.get().content["lead"]
        self.assertEqual((lead["text"], lead["more"]), ("noindex added on 4 pages", 1))
        self.assertEqual(self.lines(PageAlert.objects.get()), (["noindex added on 4 pages", "/t/: Page changed"], 0))

    def lines(self, alert, *most):
        got = pa.top(alert, *most)
        return [x["text"] for x in got["top"]], got["more"]

    def test_robots_always_has_a_line(self):
        self.on(level="all")
        run = self.check()
        for n in range(5):
            self.change(run, f"/p{n}/", Change.CRITICAL, Change.REMOVED)
        for n in range(3):
            self.change(run, f"/i{n}/")
        self.change(run, "/m/", Change.MINOR)
        said = "robots.txt changed, 7 pages no longer blocked"
        self.change(run, "/robots.txt", is_file=True, triage_summary=said)
        self.broken(run)
        pa.after_run(run)
        alert = PageAlert.objects.get()
        self.assertEqual(self.lines(alert), (["/p0/ was removed", "/p1/ was removed", said], 8))
        self.assertEqual(self.lines(alert, 2), (["/p0/ was removed", said], 9))
        self.assertEqual([x["tag"] for x in alert.content["top"]], ["critical", "critical", "important"])
        self.assertEqual(len({x["href"] for x in alert.content["top"]}), 3)
        # first of the important ones
        rows = {s["key"]: [r["label"] for r in s["rows"]] for s in alert.content["sections"]}
        self.assertEqual(rows["important"], ["robots.txt", "/i0/", "/i1/", "/i2/"])
        body = self.body()
        self.assertLess(body.index("- /p4/"), body.index("- robots.txt: Changed, 7 pages no longer blocked"))
        self.assertLess(body.index("- robots.txt"), body.index("- /i0/"))

    def test_lines_worst_first(self):
        self.on(level="all")
        run = self.check()
        self.change(run, "/m/", Change.MINOR)
        self.change(run, "/i/")
        self.broken(run)
        self.noindex(run, "/h/")
        pa.after_run(run)
        alert = PageAlert.objects.get()
        self.assertEqual(self.lines(alert), (["noindex added on /h/", "/i/: Page changed", "Broken link to /gone/"], 1))
        self.assertEqual([x["tag"] for x in alert.content["top"]], ["critical", "important", "links"])

    def test_site_that_cannot_be_read(self):
        from competitors import check
        self.check()
        run = self.check(note=check.SITE_DOWN, pages_checked=0, partial=True)
        pa.after_run(run)
        alert = PageAlert.objects.get()
        self.assertEqual((alert.rank, alert.content["lead"]["text"]), (0, "example.com could not be read"))


class PeopleTests(Base):
    def test_same_people_as_can_access(self):
        somebody = User.objects.create_user("somebody")
        names = ("google", "bing", "shared", "wrong", "stranger", "gone", "staff", "boss")
        who = {n: User.objects.create_user(n, is_active=n != "gone", is_staff=n == "staff", is_superuser=n == "boss")
               for n in names}
        self.site.google_conn = GoogleConnection.objects.create(owner=who["google"])
        self.site.bing_conn = BingConnection.objects.create(owner=who["bing"], secret="x")
        self.site.save()
        for owner, member in ((self.user, "shared"), (self.user, "gone"), (somebody, "wrong")):
            folder = Portfolio.objects.create(owner=owner, name=member)
            folder.sites.add(self.site)
            folder.shared_with.add(who[member])
        got = set(access.people(self.site))
        self.assertEqual(got, {u for u in User.objects.filter(is_active=True) if access.can_access(u, self.site)})
        self.assertEqual({u.username for u in got}, {"tester", "google", "bing", "shared", "staff", "boss"})

    def test_admins_choose_for_persons_sites(self):
        somebody = User.objects.create_user("somebody")
        self.site.google_conn = GoogleConnection.objects.create(owner=somebody)
        self.site.save()
        PageAlertSetting.objects.all().delete()
        self.client.force_login(self.user)
        path = f"/api/s/{D}/alerts/"
        for n, (there, number) in enumerate(((False, 0), (True, 1))):
            run = self.check()
            self.noindex(run, f"/p{n}/")
            pa.after_run(run)
            self.assertEqual((pa.unseen(self.user).count(), pa.unseen(somebody).count()), (number, n + 1))
            self.assertEqual(self.client.get(path).json()["pages"]["setting"]["dashboard"], there)
            pa.save_setting(self.user, self.site, {"broken_links": True})
            self.assertEqual(PageAlertSetting.objects.get(user=self.user).dashboard, there)
            pa.save_setting(self.user, self.site, {"dashboard": True})

    def test_number_follows_access_and_hidden_sites(self):
        member = User.objects.create_user("member")
        folder = Portfolio.objects.create(owner=self.user, name="Team")
        folder.sites.add(self.site)
        folder.shared_with.add(member)
        run = self.check()
        self.noindex(run)
        pa.after_run(run)
        for user in (member, self.user):
            self.assertEqual((pa.unseen(user).count(), pa.unseen(user, self.site).count()), (1, 1))
            hide = UserSitePref.objects.create(user=user, site=self.site, hidden=True)
            self.assertEqual((pa.unseen(user).count(), pa.unseen(user, self.site).count()), (0, 1))
            self.assertFalse(visible_sites(user).exists())
            hide.delete()
        self.client.force_login(member)
        path = f"/api/s/{D}/alerts/new/"
        self.assertEqual(self.client.get(path).json()["total"], 1)
        folder.shared_with.remove(member)
        self.assertEqual(pa.unseen(member).count(), 0)
        self.assertEqual([self.client.get(p).status_code for p in (path, f"/{D}/today/", f"/{D}/alerts/")], [404] * 3)
        self.assertEqual(self.client.get("/api/alerts/new/").json()["total"], 0)
        # nothing new for them either
        run = self.check()
        self.noindex(run, "/b/")
        pa.after_run(run)
        self.assertEqual(PageAlert.objects.filter(user=member).count(), 1)

    def test_one_query_by_index(self):
        for user in (self.user, User.objects.create_user("guest")):
            for site in (None, self.site):
                with self.assertNumQueries(1):
                    pa.unseen(user, site).count()
                if connection.vendor == "sqlite":
                    self.assertIn("page_alert_new", pa.unseen(user, site).order_by().explain())

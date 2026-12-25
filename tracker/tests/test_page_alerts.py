import io
import os
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail as djmail
from django.core.mail import get_connection
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from competitors import check as checks, links
from competitors.models import Change, CheckRun, Competitor, LinkTarget, MonitoredPage, PageLink, Snapshot
from tracker.models import BingConnection, EmailPref, Site
from tracker.notify import page_alerts as pa
from tracker.notify.models import PageAlert, PageAlertItem, PageAlertPref, PageAlertSetting
from tracker.tests.test_notify import LOCMEM, OFF, ON

D = "example.com"
APP = {**ON, "SITE_URL": "https://app.example.net"}
SEND = "django.core.mail.EmailMultiAlternatives.send"


# test runs share this file
def own_lock():
    return mock.patch.object(links, "_lock_name", lambda c: f"links-test-{os.getpid()}-{c.pk}")


class Data:
    def make(self):
        self.site = Site.objects.create(name="Example", domain=D)
        self.user = User.objects.create_user("tester", email="t@example.com", password="pw-test-123", is_staff=True)
        self.own = Competitor.objects.create(site=self.site, is_own_site=True, name="Mine", domain=D)
        self.start = timezone.now() - timedelta(hours=5)
        self.check(baseline=True, at=self.start - timedelta(days=30))

    def on(self, user=None, site=None, **values):
        s = pa.save_setting(user or self.user, site or self.site, {"enabled": True, **values})
        PageAlertSetting.objects.filter(pk=s.pk).update(since=self.start)
        s.refresh_from_db()
        return s

    def check(self, competitor=None, baseline=False, at=None, done=True, **kw):
        at = at or timezone.now() - timedelta(minutes=5)
        kw = {"finished": at + timedelta(minutes=5) if done else None, "pages_checked": 10, **kw}
        return CheckRun.objects.create(competitor=competitor or self.own, started=at, baseline=baseline, **kw)

    def change(self, run, path="/a/", severity=Change.IMPORTANT, kind=Change.UPDATED, is_file=False, **kw):
        c = run.competitor
        page, _ = MonitoredPage.objects.get_or_create(competitor=c, url=f"https://{c.domain}{path}",
                                                      defaults={"first_seen": self.start, "is_file": is_file})
        return Change.objects.create(competitor=c, page=page, check_run=run, kind=kind, severity=severity,
                                     detected_at=run.started, **{"triage_label": Change.MEANINGFUL, **kw})

    def noindex(self, run, path="/a/", **kw):
        return self.change(run, path, Change.CRITICAL, diff={"robots": [["+", None, 1, "noindex, follow"]]},
                           field_stats={"robots": [0, 1]}, **kw)

    def broken(self, run, url=f"https://{D}/gone/", on=("/a/",), by=None, **kw):
        kw = {"state": LinkTarget.BROKEN, "status": 404, "state_since": run.finished, "internal": D in url, **kw}
        target = LinkTarget.objects.create(competitor=run.competitor, url=url, **kw)
        for path in on:
            page, _ = MonitoredPage.objects.get_or_create(competitor=run.competitor, url=f"https://{D}{path}",
                                                          defaults={"first_seen": self.start})
            PageLink.objects.create(page=page, target=target, first_seen=self.start, added_by=by)
        links.recount(run.competitor)
        return target


@override_settings(**APP)
class Base(Data, TestCase):
    def setUp(self):
        lock = own_lock()
        lock.start()
        self.addCleanup(lock.stop)
        self.make()

    @property
    def subjects(self):
        return [m.subject for m in djmail.outbox]

    def body(self, n=0):
        return djmail.outbox[n].body


class GatherTests(Base):
    def test_off_until_turned_on(self):
        self.assertEqual(pa.setting_json(None),
                         {"dashboard": True, "enabled": False, "level": "important", "broken_links": True,
                          "competitors": False})
        run = self.check()
        self.noindex(run)
        pa.after_run(run)
        alert = PageAlert.objects.get()
        self.assertEqual((self.subjects, alert.by_email, alert.read_at), ([], False, None))

    def test_one_email_for_a_check(self):
        self.on()
        run = self.check()
        for n in range(5):
            self.change(run, f"/p{n}/", field_stats={"title": [-1, 1], "headings": [-1, 1]})
        self.noindex(run, "/hidden/")
        pa.after_run(run)
        self.assertEqual(self.subjects, [f"Critical: 1 page of {D} is hidden from Google"])
        text = self.body()
        self.assertLess(text.index("/hidden/: Hidden from Google (noindex)"),
                        text.index("/p0/: Page title and headings changed"))
        self.assertIn("1 critical, 5 important.", text)
        alert = PageAlert.objects.get()
        self.assertEqual((alert.run, alert.about, alert.items.count()), (run, "/hidden/ and 5 more", 6))
        self.assertIsNotNone(alert.emailed_at)

    def test_level(self):
        for level, want in (("critical", 1), ("important", 2), ("all", 3)):
            with self.subTest(level):
                PageAlert.objects.all().delete()
                self.on(level=level)
                run = self.check()
                self.noindex(run)
                self.change(run, "/b/")
                self.change(run, "/c/", Change.MINOR)
                pa.after_run(run)
                self.assertEqual(PageAlertItem.objects.count(), want)

    def test_nothing_to_say(self):
        self.on()
        run = self.check()
        self.change(run, severity=Change.MINOR)
        pa.after_run(run)
        self.assertEqual((self.subjects, PageAlert.objects.count()), ([], 0))

    def test_automated_left_out(self):
        self.on(level="all")
        run = self.check()
        self.noindex(run, triage_label=Change.AUTOMATED)
        pa.after_run(run)
        self.assertEqual(self.subjects, [])

    def test_unlabelled_change_counts(self):
        self.on()
        run = self.check()
        self.noindex(run, triage_label=Change.UNKNOWN)
        pa.after_run(run)
        self.assertEqual(len(self.subjects), 1)

    def test_sitewide_edit_is_one_line(self):
        self.on()
        run = self.check()
        for n in range(30):
            self.change(run, f"/p{n:02}/", sitewide_group="g" * 64, triage_summary="New footer")
        self.change(run, "/one/")
        pa.after_run(run)
        self.assertEqual(self.subjects, [f"31 pages changed on {D}"])
        self.assertIn("- Same edit on 30 pages: New footer\n", self.body())
        self.assertEqual(self.body().count("See the change"), 2)

    def test_baseline_sends_nothing(self):
        self.on(level="all")
        first = self.check(baseline=True)
        self.broken(first)
        self.noindex(first)
        pa.after_run(first)
        pa.run()
        self.assertEqual((self.subjects, PageAlert.objects.count()), ([], 0))
        # nor later as new
        CheckRun.objects.filter(pk=first.pk).update(finished=first.started)
        LinkTarget.objects.update(state_since=first.started)
        later = self.check(at=timezone.now() - timedelta(minutes=5))
        self.change(later, "/b/")
        pa.after_run(later)
        self.assertNotIn("Broken links", self.body())

    def test_older_checks_are_not_news(self):
        run = self.check()
        self.noindex(run)
        pa.save_setting(self.user, self.site, {"enabled": True})
        pa.after_run(run)
        pa.run()
        self.assertEqual(self.subjects, [])

    def test_only_switching_on_starts_fresh(self):
        since = lambda: PageAlertSetting.objects.get().since  # noqa: E731
        first = self.on().since
        for values in ({"level": "all"}, {"broken_links": False}, {"competitors": True}, {"enabled": True},
                       {"enabled": False}, {"enabled": True}, {"dashboard": False}, {"dashboard": True}):
            pa.save_setting(self.user, self.site, values)
            self.assertEqual(since(), first, values)
        for one in ("enabled", "dashboard"):
            pa.save_setting(self.user, self.site, {"enabled": False, "dashboard": False})
            PageAlertSetting.objects.update(since=first)
            pa.save_setting(self.user, self.site, {one: True})
            self.assertGreater(since(), first)

    def test_saving_a_choice_keeps_news_waiting(self):
        rival = Competitor.objects.create(site=self.site, name="Rival", domain="rival.example")
        self.on(competitors=True)
        self.change(self.check(rival), "/x/", triage_summary="New prices")
        self.noindex(self.check())
        pa.save_setting(self.user, self.site, {"broken_links": False})
        pa.save_setting(self.user, self.site, {"level": "all"})
        pa.run()
        self.assertEqual(self.subjects,
                         [f"Critical: 1 page of {D} is hidden from Google", "1 page changed on rival.example"])

    def test_a_wider_choice_brings_no_old_edits(self):
        self.on()
        for n in range(3):
            run = self.check()
            self.change(run, f"/m{n}/", Change.MINOR)
            pa.after_run(run)
        pa.save_setting(self.user, self.site, {"level": "all"})
        pa.run()
        self.assertEqual(self.subjects, [])
        run = self.check()
        self.change(run, "/new/", Change.MINOR)
        pa.after_run(run)
        self.assertEqual(self.subjects, [f"1 page changed on {D}"])

    def test_competitors_are_a_choice(self):
        rival = Competitor.objects.create(site=self.site, name="Rival", domain="rival.example")
        other = Competitor.objects.create(site=self.site, name="Other", domain="other.example")
        run, second = self.check(rival), self.check(other)
        self.change(run, "/x/", triage_summary="New prices")
        self.on()
        pa.after_run(run)
        pa.run()
        self.assertEqual(self.subjects, [])
        self.on(competitors=True)
        pa.after_run(run)
        self.assertEqual(self.subjects, [])
        self.change(second, "/y/")
        pa.run()
        pa.run()
        self.assertEqual(self.subjects, ["2 pages changed on 2 competitors"])
        self.assertIn("- /x/: New prices", self.body())
        self.assertNotIn("Month by month", self.body())

    def test_rows_of_another_site_stay_out(self):
        site = Site.objects.create(name="Two", domain="two.example")
        own = Competitor.objects.create(site=site, is_own_site=True, name="Two", domain="two.example")
        self.on()
        pa.save_setting(self.user, site, {"dashboard": False})
        run = self.check(own)
        self.noindex(run)
        pa.after_run(run)
        pa.run()
        self.assertEqual((self.subjects, PageAlert.objects.count()), ([], 0))


class LinkTests(Base):
    def moved(self, run, path="/moved/", severity=Change.IMPORTANT, **kw):
        return self.change(run, path, severity, Change.STATUS_CHANGE,
                           detail={"status": [200, 301], "redirect_to": ["", f"https://{D}/new/"]}, **kw)

    def mend(self, target):
        LinkTarget.objects.filter(pk=target.pk).update(state=LinkTarget.OK, status=200, state_since=timezone.now())
        links.recount(target.competitor)

    def test_links_of_a_change(self):
        self.on(level="critical")
        run = self.check()
        self.broken(run, broken_by=self.moved(run), on=("/a/", "/b/", "/c/"))
        pa.after_run(run)
        self.assertEqual(self.subjects, [f"1 page changed on {D}"])
        self.assertIn("Now redirects to /new/", self.body())
        self.assertIn("3 broken links: https://app.example.net", self.body())
        self.assertIn("1 important, 3 broken links to 1 address.", self.body())
        self.assertNotIn("Broken links\n", self.body())

    def test_link_added_by_an_edit_counts_once(self):
        self.on()
        run = self.check()
        c = self.change(run, "/a/", Change.MINOR)
        PageLink.objects.all().delete()
        self.broken(run, "https://dead.example/x", by=c)
        PageLink.objects.update(first_seen=run.finished)
        links.recount(self.own)
        pa.after_run(run)
        self.assertEqual(Change.objects.get().broken_links, 1)
        self.assertIn("1 minor, 1 broken link.", self.body())
        self.assertNotIn("Broken links\n", self.body())
        self.assertEqual(PageAlert.objects.get().counts["links"], 1)

    def test_links_with_no_change(self):
        self.on()
        run = self.check()
        self.broken(run, on=("/a/", "/b/", "/c/"))
        self.broken(run, "https://elsewhere.example/x", status=None)
        pa.after_run(run)
        self.assertEqual(self.subjects, [f"4 broken links found on {D}"])
        self.assertIn("4 broken links to 2 addresses.", self.body())
        self.assertIn("- /gone/: Not found (404), on /a/ and 2 more pages", self.body())
        self.assertIn("- https://elsewhere.example/x: Does not open, on /a/\n", self.body())
        self.assertEqual(PageAlert.objects.get().run, run)

    def test_only_live_links_count(self):
        self.on()
        run = self.check()
        self.broken(run, on=("/a/", "/b/", "/c/"))
        MonitoredPage.objects.filter(url__in=[f"https://{D}/a/", f"https://{D}/b/"]).update(removed_at=self.start)
        self.broken(run, "https://nobody.example/", on=())
        pa.after_run(run)
        self.assertEqual(self.subjects, [f"1 broken link found on {D}"])
        self.assertIn("- /gone/: Not found (404), on /c/\n", self.body())

    def test_link_broken_by_an_automated_change_is_told(self):
        self.on()
        run = self.check()
        self.broken(run, broken_by=self.change(run, triage_label=Change.AUTOMATED))
        pa.after_run(run)
        self.assertEqual(self.subjects, [f"1 broken link found on {D}"])

    def test_link_of_an_edit_confirmed_a_check_later(self):
        self.on()
        first = self.check()
        c = self.change(first, "/a/", Change.MINOR)
        t = self.broken(first, "https://dead.example/x", by=c, state=LinkTarget.UNSURE, state_since=self.start)
        PageLink.objects.update(first_seen=first.finished)
        pa.after_run(first)
        self.assertEqual(self.subjects, [])
        LinkTarget.objects.filter(pk=t.pk).update(state=LinkTarget.BROKEN)
        links.recount(self.own)
        pa.after_run(self.check())
        self.assertEqual(self.subjects, [f"1 broken link found on {D}"])
        self.assertIn("- https://dead.example/x: Not found (404), on /a/", self.body())
        for _ in range(2):
            pa.run()
            pa.after_run(self.check())
        self.assertEqual(len(self.subjects), 1)

    def test_links_confirmed_after_their_page_was_told(self):
        self.on()
        run = self.check()
        c = self.change(run, "/old/", Change.CRITICAL, Change.STATUS_CHANGE, detail={"status": [200, 500]})
        pa.after_run(run)
        self.broken(run, f"https://{D}/old/", broken_by=c, status=500, on=("/a/", "/b/"))
        pa.after_run(self.check())
        pa.run()
        self.assertEqual(self.subjects, [f"Critical: 1 page of {D} shows a server error"])

    def test_choice_off(self):
        self.on(broken_links=False)
        run = self.check()
        self.broken(run)
        self.broken(run, f"https://{D}/x/", broken_by=self.change(run, "/minor/", Change.MINOR))
        pa.after_run(run)
        self.assertEqual(self.subjects, [])
        self.broken(run, f"https://{D}/y/", broken_by=self.change(run, "/b/"))
        pa.after_run(run)
        self.assertNotIn("broken link", self.body())

    def test_ignored_unsure_and_old_links(self):
        self.on()
        run = self.check()
        self.broken(run, ignored=True)
        self.broken(run, f"https://{D}/b", state=LinkTarget.UNSURE)
        self.broken(run, f"https://{D}/c", state_since=self.start - timedelta(days=1))
        pa.after_run(run)
        self.assertEqual(self.subjects, [])

    def test_only_a_repaired_link_is_news_again(self):
        self.on()
        run = self.check()
        t = self.broken(run)
        pa.after_run(run)
        # no answer for a day
        for state in (LinkTarget.UNSURE, LinkTarget.BROKEN):
            LinkTarget.objects.filter(pk=t.pk).update(state=state, state_since=timezone.now())
            pa.after_run(self.check())
        self.assertEqual(len(self.subjects), 1)
        self.mend(t)
        pa.after_run(self.check())
        LinkTarget.objects.filter(pk=t.pk).update(state=LinkTarget.BROKEN, status=404, state_since=timezone.now())
        pa.after_run(self.check())
        pa.run()
        self.assertEqual(self.subjects, [f"1 broken link found on {D}"] * 2)

    def test_link_taken_out_and_put_back(self):
        self.on()
        run = self.check()
        self.broken(run)
        pa.after_run(run)
        PageLink.objects.update(removed_at=timezone.now())
        pa.after_run(self.check())
        run = self.check()
        c = self.change(run, "/a/", Change.MINOR)
        PageLink.objects.update(removed_at=None, first_seen=timezone.now(), added_by=c)
        links.recount(self.own)
        pa.after_run(run)
        self.assertEqual(self.subjects, [f"1 broken link found on {D}", f"1 page changed on {D}"])

    def test_retry_leaves_out_repaired_links(self):
        self.on()
        run = self.check()
        one, two = self.broken(run), self.broken(run, "https://other.example/", on=("/a/", "/b/"))
        with mock.patch(SEND, side_effect=OSError):
            pa.after_run(run)
        self.assertEqual(PageAlert.objects.get().title, f"3 broken links found on {D}")
        self.mend(two)
        pa.run()
        self.assertEqual(self.subjects, [f"1 broken link found on {D}"])
        self.assertNotIn("other.example", self.body())
        self.assertEqual(PageAlert.objects.get().title, f"1 broken link found on {D}")
        self.mend(one)
        LinkTarget.objects.filter(pk=two.pk).update(state=LinkTarget.BROKEN, state_since=timezone.now())
        pa.after_run(self.check())
        self.assertEqual(len(self.subjects), 2)

    def test_retry_with_nothing_left_sends_nothing(self):
        for shown in (False, True):
            with self.subTest(dashboard=shown):
                self.on(dashboard=shown)
                run = self.check()
                t = self.broken(run, f"https://{D}/gone-{shown}/")
                with mock.patch(SEND, side_effect=OSError):
                    pa.after_run(run)
                self.mend(t)
                pa.run()
                pa.run()
                self.assertEqual((self.subjects, list(PageAlert.objects.values_list("by_email", "email_note"))),
                                 ([], [(False, "")] if shown else []))

    def test_past_email_stays_as_sent(self):
        self.on()
        run = self.check()
        c = self.change(run, "/old/", Change.CRITICAL, Change.REMOVED, detail={"status": [200, 404]})
        self.broken(run, f"https://{D}/old/", broken_by=c, on=("/a/", "/b/", "/c/"))
        self.broken(run)
        pa.after_run(run)
        sent = djmail.outbox[0].alternatives[0][0]
        base = "https://app.example.net"
        self.assertIn("4 broken links to 2 addresses", sent)
        for undo in (lambda: [self.mend(t) for t in LinkTarget.objects.all()], Change.objects.all().delete,
                     LinkTarget.objects.all().delete, self.own.delete):
            undo()
            self.assertEqual(pa.kept(PageAlert.objects.get(), base)["html"], sent)
        self.assertNotIn("Preview", sent)


class UnreadTests(Base):
    def failed(self, note=None, **kw):
        return self.check(partial=True, note=note or checks.NO_ROBOTS, **{"pages_checked": 0, **kw})

    def test_told_once_until_a_check_works(self):
        self.on(level="critical")
        for note in (checks.NO_ROBOTS, checks.NO_ROBOTS, checks.NO_LOCK):
            pa.after_run(self.failed(note))
            pa.run()
        self.assertEqual(self.subjects, [f"Critical: {D} could not be read"])
        self.assertIn("robots.txt could not be read. Last good check ", self.body())
        pa.after_run(self.check())
        pa.after_run(self.failed(checks.SITE_DOWN))
        self.assertEqual(self.subjects, [f"Critical: {D} could not be read"] * 2)
        self.assertIn("The site was down.", self.body(1))
        self.assertEqual(PageAlert.objects.first().about, "The site was down")

    def test_one_email_with_what_was_read(self):
        self.on()
        run = self.failed(checks.STOPPED, pages_checked=3)
        self.noindex(run)
        pa.after_run(run)
        self.assertEqual(self.subjects, [f"Critical: {D} could not be read"])
        self.assertIn("/a/: Hidden from Google (noindex)", self.body())

    def test_daily_command_tells_it_too(self):
        self.on()
        self.failed()
        pa.run()
        pa.run()
        self.assertEqual(self.subjects, [f"Critical: {D} could not be read"])

    def test_no_email_when_it_works_again_before_the_retry(self):
        self.on()
        with mock.patch(SEND, side_effect=OSError):
            pa.after_run(self.failed())
        pa.after_run(self.check())
        self.assertEqual((self.subjects, PageAlert.objects.get().by_email), ([], False))

    def test_other_notes_and_competitors_say_nothing(self):
        self.on(competitors=True)
        rival = Competitor.objects.create(site=self.site, name="Rival", domain="rival.example")
        pa.after_run(self.failed("Time limit reached", pages_checked=5))
        self.check(rival, partial=True, note=checks.SITE_DOWN)
        pa.run()
        self.assertEqual(self.subjects, [])

    def test_page_says_so(self):
        good = self.check(at=timezone.now() - timedelta(days=6))
        self.assertEqual((pa.tracking(self.site)["failed"], pa.tracking(self.site)["last_check"][:10]),
                         (None, timezone.localtime(good.finished).isoformat()[:10]))
        run = self.failed(checks.SITE_DOWN, pages_checked=4)
        r = pa.tracking(self.site)
        self.assertEqual(r["failed"], {"at": timezone.localtime(run.finished).isoformat(), "why": "The site was down"})
        self.assertEqual(r["last_check"], timezone.localtime(good.finished).isoformat())
        self.check(at=timezone.now(), note=checks.INTERRUPTED)
        self.assertEqual(pa.tracking(self.site)["failed"], r["failed"])
        self.check(at=timezone.now())
        self.assertIsNone(pa.tracking(self.site)["failed"])


class SendTests(Base):
    def one(self, **kw):
        self.on(**kw)
        run = self.check()
        self.noindex(run)
        return run

    def note(self):
        return PageAlert.objects.get().email_note

    def test_never_twice(self):
        run = self.one()
        for _ in range(2):
            pa.after_run(run)
            pa.run()
        self.assertEqual((len(self.subjects), PageAlert.objects.count()), (1, 1))

    def test_second_process_gets_nothing(self):
        run = self.one()
        s = PageAlertSetting.objects.select_related("user", "site").get()
        pa.gather(s, run)
        stale = list(pa._pending(s))
        pa.deliver(s)
        self.assertEqual([pa._send(s, a, "", None) for a in stale], [None])
        self.assertEqual((pa.gather(s, run), pa.gather(s)), ([], []))
        self.assertEqual(len(self.subjects), 1)

    def test_cut_off_send_is_not_repeated(self):
        run = self.one()
        with mock.patch(SEND, side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            pa.after_run(run)
        pa.run()
        self.assertEqual(self.subjects, [])
        PageAlert.objects.update(claimed_at=timezone.now() - timedelta(hours=1))
        self.assertEqual(pa.email_state(PageAlert.objects.get()), "unsure")

    def test_failed_send_is_tried_again(self):
        run = self.one()
        with mock.patch(SEND, side_effect=OSError("secret")):
            pa.after_run(run)
        self.assertEqual((self.note(), pa.email_state(PageAlert.objects.get())), ("failed: OSError", "retry"))
        pa.run()
        self.assertEqual((len(self.subjects), self.note()), (1, ""))
        pa.run()
        self.assertEqual(len(self.subjects), 1)

    def test_next_check_retries_too(self):
        run = self.one()
        with mock.patch(SEND, side_effect=OSError):
            pa.after_run(run)
        pa.after_run(self.check())
        self.assertEqual(len(self.subjects), 1)

    def test_no_retry_after_a_week_or_turned_off(self):
        run = self.one()
        with mock.patch(SEND, side_effect=OSError):
            pa.after_run(run)
        PageAlert.objects.update(created=timezone.now() - timedelta(days=8))
        pa.run()
        self.assertEqual((self.subjects, pa.email_state(PageAlert.objects.get())), ([], "failed"))
        PageAlert.objects.update(created=timezone.now())
        pa.save_setting(self.user, self.site, {"enabled": False})
        pa.run()
        self.assertEqual(self.subjects, [])

    def test_daily_run_picks_up_a_missed_check(self):
        self.one()
        r = pa.run()
        self.assertEqual((r["checked"], r["fired"], r["emails"], len(self.subjects)), (1, 1, 1, 1))

    def test_unfinished_check_waits(self):
        self.on()
        run = self.check(done=False)
        self.noindex(run)
        pa.after_run(run)
        self.assertEqual(self.subjects, [])
        CheckRun.objects.filter(pk=run.pk).update(finished=timezone.now())
        pa.run()
        self.assertEqual(len(self.subjects), 1)

    def test_interrupted_check_is_still_told(self):
        self.on()
        run = self.check(done=False)
        self.noindex(run)
        pa.run()
        CheckRun.objects.filter(pk=run.pk).update(finished=timezone.now(), partial=True, note=checks.INTERRUPTED)
        pa.save_setting(self.user, self.site, {"broken_links": False})
        pa.run()
        pa.run()
        self.assertEqual(self.subjects, [f"Critical: 1 page of {D} is hidden from Google"])

    def test_each_person_once(self):
        self.on(User.objects.create_user("two", email="two@example.com", is_staff=True))
        pa.after_run(self.one())
        self.assertEqual(sorted(m.to[0] for m in djmail.outbox), ["t@example.com", "two@example.com"])

    def test_people_who_get_nothing(self):
        run = self.one()
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        pa.after_run(run)
        self.assertEqual(PageAlert.objects.count(), 0)
        User.objects.filter(pk=self.user.pk).update(is_active=True, is_staff=False)
        pa.after_run(run)
        self.assertEqual(PageAlert.objects.count(), 0)
        User.objects.filter(pk=self.user.pk).update(is_staff=True)
        Site.objects.filter(pk=self.site.pk).update(active=False)
        run.refresh_from_db()
        pa.after_run(run)
        self.assertEqual((self.subjects, PageAlert.objects.count()), ([], 0))

    def test_access_lost_before_the_retry(self):
        run = self.one()
        with mock.patch(SEND, side_effect=OSError):
            pa.after_run(run)
        User.objects.filter(pk=self.user.pk).update(is_staff=False)
        pa.run()
        self.assertEqual(self.subjects, [])

    def test_emails_off(self):
        for pref, own in (({"mode": "none"}, True), ({"mode": "custom"}, False)):
            with self.subTest(pref):
                EmailPref.objects.update_or_create(user=self.user, defaults=pref)
                PageAlertPref.objects.update_or_create(user=self.user, defaults={"page_changes": own})
                pa.after_run(self.one())
                alert = PageAlert.objects.first()
                self.assertEqual((self.subjects, alert.by_email, alert.email_note), ([], False, ""))
        EmailPref.objects.update(mode="all")
        pa.run()
        self.assertEqual(self.subjects, [])

    def test_no_address(self):
        for address in ("", "  "):
            User.objects.filter(pk=self.user.pk).update(email=address)
            PageAlert.objects.all().delete()
            pa.after_run(self.one())
            self.assertEqual((self.subjects, PageAlert.objects.first().email_note), ([], "no_address"))

    @override_settings(**OFF)
    def test_not_configured(self):
        pa.after_run(self.one())
        self.assertEqual((self.subjects, self.note()), ([], "not_configured"))

    def test_error_never_reaches_the_check(self):
        run = self.one()
        for name in ("gather", "watching", "deliver", "compose"):
            with self.subTest(name), mock.patch.object(pa, name, side_effect=RuntimeError), self.assertLogs(pa.log):
                self.assertIsNone(pa.after_run(run))
        pa.run()
        self.assertEqual(len(self.subjects), 1)

    def test_one_person_failing_does_not_stop_the_next(self):
        run = self.one()
        self.on(User.objects.create_user("two", email="two@example.com", is_staff=True))
        real, seen = pa.gather, []

        def first_fails(s, r=None):
            seen.append(s)
            if len(seen) == 1:
                raise RuntimeError
            return real(s, r)
        with mock.patch.object(pa, "gather", first_fails), self.assertLogs(pa.log):
            pa.after_run(run)
        self.assertEqual(len(self.subjects), 1)

    def test_links_carry_prefix_and_address(self):
        from django.urls import set_script_prefix
        run = self.one()
        c = Change.objects.get()
        self.broken(run, broken_by=c, on=("/b/", "/c/"))
        set_script_prefix("/dashboard/")
        self.addCleanup(set_script_prefix, "/")
        pa.after_run(run)
        html = djmail.outbox[0].alternatives[0][0]
        base = f"https://app.example.net/dashboard/{D}"
        for link in (f"{base}/competitors/?change={c.pk}", f"{base}/links/?change={c.pk}",
                     f"{base}/notes/?impact=change:{c.pk}", f"{base}/alerts/",
                     "https://app.example.net/dashboard/account/emails/"):
            self.assertIn(f'href="{link}"', html)
            self.assertIn(link, self.body())
        self.assertNotIn("<img", html)

    @override_settings(**ON)
    def test_no_address_of_the_app_no_links(self):
        pa.after_run(self.one())
        html = djmail.outbox[0].alternatives[0][0]
        self.assertNotIn("href=", html)
        self.assertNotIn("See the change", html + self.body())

    def test_text_from_pages_is_escaped(self):
        self.on()
        run = self.check()
        self.change(run, triage_summary="<script>x</script> & more")
        pa.after_run(run)
        self.assertIn("&lt;script&gt;", djmail.outbox[0].alternatives[0][0])
        self.assertIn("<script>x</script> & more", self.body())


class WordsTests(Base):
    def said(self, *rows, alone=()):
        changes = pa._load(Change.objects.filter(pk__in=[r.pk for r in rows]))
        return pa.build(self.site, changes, alone, rows[0].competitor.is_own_site if rows else True)

    def subject(self, *rows, **kw):
        return self.said(*rows, **kw)["title"]

    def test_subjects(self):
        run = self.check()
        hidden = [self.noindex(run, f"/h{n}/") for n in range(2)]
        gone = self.change(run, "/g/", Change.CRITICAL, Change.REMOVED, detail={"status": [200, 410]})
        down = self.change(run, "/e/", Change.CRITICAL, Change.STATUS_CHANGE, detail={"status": [200, 503]})
        away = self.change(run, "/c/", Change.CRITICAL, diff={"canonical": [["+", None, 1, f"https://{D}/z/"]]})
        file = self.change(run, "/robots.txt", Change.CRITICAL, is_file=True)
        odd = self.change(run, "/o/", Change.CRITICAL)
        plain = self.change(run, "/p/")
        for rows, want in (
                (hidden, f"Critical: 2 pages of {D} are hidden from Google"),
                ([gone, plain], f"Critical: 1 page of {D} was removed"),
                ([down], f"Critical: 1 page of {D} shows a server error"),
                ([away], f"Critical: 1 page of {D} sends Google to another page"),
                ([file, plain], f"Critical: robots.txt of {D} now blocks pages"),
                ([odd], f"Critical: 1 page of {D} has a problem"),
                ([*hidden, gone], f"Critical: 3 pages of {D} have problems"),
                ([plain], f"1 page changed on {D}")):
            self.assertEqual(self.subject(*rows), want)
            self.assertLess(len(want), 70)
        alone = [(LinkTarget(url=f"https://{D}/x", internal=True), ["https://x/"] * 4)]
        self.assertEqual(self.subject(alone=alone), f"4 broken links found on {D}")

    def test_robots_is_not_a_page(self):
        self.on(competitors=True)
        run = self.check()
        self.noindex(run, "/h/")
        self.change(run, "/robots.txt", Change.CRITICAL, is_file=True)
        pa.after_run(run)
        self.change(self.check(Competitor.objects.create(site=self.site, name="Two", domain="two.example")),
                    "/robots.txt", is_file=True)
        pa.run()
        self.assertEqual(self.subjects, [f"Critical: robots.txt and 1 page of {D} have problems",
                                         "robots.txt changed on two.example"])
        self.assertIn("1 critical, robots.txt.", self.body())

    def test_robots_keeps_its_line_after_many(self):
        self.on()
        run = self.check()
        for i in range(pa.MAX_LINES + 5):
            self.noindex(run, f"/p{i}/")
        self.change(run, "/robots.txt", Change.IMPORTANT, triage_summary="robots.txt changed", is_file=True)
        pa.after_run(run)
        content = PageAlert.objects.get().content
        rows = [r["label"] for part in content["sections"] for r in part["rows"]]
        self.assertEqual((len(rows), rows[-1], content["more"]), (pa.MAX_LINES, "robots.txt", 6))
        self.assertIn("And 6 more.", self.body())

    def test_robots_in_words(self):
        run = self.check()
        hidden, plain = self.noindex(run, "/h/"), self.change(run, "/p/")
        file = self.change(run, "/robots.txt", Change.CRITICAL, is_file=True)
        r = self.said(file, hidden, plain)
        self.assertEqual(r["title"], f"Critical: robots.txt and 1 page of {D} have problems")
        self.assertEqual(r["content"]["said"], "1 critical, 1 important, robots.txt")
        self.assertEqual((r["counts"]["critical"], r["counts"]["file"]), (1, "critical"))
        self.assertEqual(self.said(file, plain)["about"], "robots.txt and 1 page")
        file.kind, file.detail = Change.STATUS_CHANGE, {"status": [200, 503]}
        file.save()
        self.assertEqual(self.subject(file), f"Critical: robots.txt of {D} shows a server error")
        file.severity, file.kind, file.detail = Change.MINOR, Change.UPDATED, {}
        file.save()
        self.assertEqual(self.subject(file), f"robots.txt of {D} changed")
        self.assertEqual((self.subject(file, plain), self.said(file, plain)["about"]),
                         (f"1 page changed on {D}", "/p/ and robots.txt"))
        rival = self.check(Competitor.objects.create(site=self.site, name="Rival", domain="rival.example"))
        theirs = self.change(rival, "/robots.txt", is_file=True)
        self.assertEqual(self.subject(theirs), "robots.txt changed on rival.example")
        self.assertEqual(self.subject(theirs, self.change(rival, "/x/")), "1 page changed on rival.example")

    def test_sitewide_edit_with_mixed_importance(self):
        self.on()
        run = self.check()
        for n in range(30):
            self.change(run, f"/a{n:02}/", Change.CRITICAL if n else Change.IMPORTANT, sitewide_group="c",
                        diff={"canonical": [["+", None, 1, f"https://{D}/a00/"]]})
        pa.after_run(run)
        self.assertEqual(self.subjects, [f"Critical: 29 pages of {D} send Google to another page"])
        self.assertIn("29 critical, 1 important.", self.body())
        self.assertIn("- Same edit on 30 pages: Sends Google to another page: "
                      f"https://{D}/a00/. Critical on 29 of them\n", self.body())

    def test_mixed_importance_in_words(self):
        run = self.check()
        rows = [self.change(run, f"/s{n:02}/", Change.IMPORTANT if n < 4 else Change.MINOR, sitewide_group="g",
                            field_stats={"main_text": [0, 40]}) for n in range(30)]
        r = self.said(*rows[:4])
        self.assertEqual((r["title"], r["content"]["said"]), (f"4 pages changed on {D}", "4 important"))
        line = {"label": "Same edit on 30 pages", "text": "Page content changed. Important on 4 of them"}
        self.assertLessEqual(line.items(), r["content"]["sections"][0]["rows"][0].items())
        r = self.said(*rows)
        self.assertEqual((r["title"], r["content"]["said"], len(r["content"]["sections"])),
                         (f"30 pages changed on {D}", "4 important, 26 minor", 1))
        rows = [self.change(run, f"/t{n:02}/", Change.CRITICAL if n else Change.IMPORTANT, sitewide_group="k",
                            diff={"canonical": [["+", None, 1, f"https://{D}/t00/"]]}) for n in range(30)]
        r = self.said(*rows)
        self.assertEqual((r["title"], r["counts"]["critical"], r["counts"]["important"]),
                         (f"Critical: 29 pages of {D} send Google to another page", 29, 1))
        self.assertIn("Critical on 29 of them", r["content"]["sections"][0]["rows"][0]["text"])

    def test_addresses_are_cleaned_and_cut(self):
        self.on()
        run = self.check()
        self.change(run, "/a%0A%0AYour%20account%20is%20closed.%0D%0A%00/", Change.CRITICAL, Change.REMOVED)
        self.change(run, "/" + "x" * 3000)
        self.change(run, "/r/", Change.IMPORTANT, Change.STATUS_CHANGE,
                    detail={"status": [200, 301], "redirect_to": ["", "https://out.example/%0d%0a" + "z" * 3000]})
        self.broken(run, f"https://{D}/%0Agone" + "y" * 3000, on=("/%0A" + "p" * 2500,))
        self.broken(run, "https://out.example/" + "w" * 3000)
        pa.after_run(run)
        text = self.body()
        self.assertIn("- /a Your account is closed. /: Page is gone\n", text)
        self.assertLess(max(len(line) for line in text.split("\n")), 400)
        self.assertLess(len(PageAlert.objects.get().about), 200)
        self.assertNotIn("\n", PageAlert.objects.get().about)

    def test_sentences(self):
        run = self.check()
        say = lambda **kw: pa.sentence(pa._load(Change.objects.filter(  # noqa: E731
            pk=self.change(run, **kw).pk))[0])
        S = Change.STATUS_CHANGE
        for kw, want in (
                ({"kind": S, "detail": {"status": [500, 200]}}, "Works again"),
                ({"kind": S, "detail": {"status": [301, 200]}}, "No longer redirects"),
                ({"kind": S, "detail": {"status": [200, 301], "redirect_to": ["", "https://else.example/q?a=1"]}},
                 "Now redirects to else.example/q?a=1"),
                ({"kind": Change.NEW_PAGE}, "New page"),
                ({"diff": {"title": [["-", 1, None, "Old"], ["+", None, 1, "Brand  new"]]}}, "New title: Brand new"),
                ({"field_stats": {"canonical": [-1, 1]}}, "Canonical changed"),
                ({"field_stats": {"later_field": [-1, 1]}}, "Page changed"),
                ({"triage_summary": "Prices went up"}, "Prices went up")):
            self.assertEqual(say(**kw), want)

    def test_noindex_words(self):
        for text, want in (("noindex", True), ("NOINDEX,nofollow", True), ("googlebot: none", True),
                           ("nofollow, googlebot:noindex", True), ("index, follow", False), ("bingbot:noindex", False),
                           ("max-image-preview: none", False), ("noimageindex", False)):
            self.assertEqual(pa._hides([text]), want, text)

    def test_noindex_read_from_the_page_when_the_diff_has_none(self):
        run = self.check()
        c = self.change(run, severity=Change.CRITICAL)
        c.after = Snapshot.objects.create(page=c.page, fetched_at=run.started, http_status=200, robots="noindex")
        c.save()
        self.assertIn("hidden from Google", self.subject(c))

    def test_long_lists_are_cut(self):
        run = self.check()
        for n in range(25):
            self.change(run, f"/p{n:02}/")
        alone = [(self.broken(run, f"https://{D}/x{n:02}"), [f"https://{D}/a/"]) for n in range(12)]
        msg = pa.show(self.site, self.said(*run.changes.all(), alone=alone), "https://a.example")
        self.assertEqual(msg["text"].count("See the change"), 20)
        self.assertIn("And 5 more. https://a.example/example.com/competitors/", msg["text"])
        self.assertIn("And 2 more.", msg["text"])


class CommandTests(Base):
    def call(self, *args):
        out = io.StringIO()
        call_command("check_alerts", *args, stdout=out)
        return out.getvalue()

    def missed(self):
        self.on()
        self.noindex(self.check())

    def test_sends_what_was_missed(self):
        self.missed()
        out = self.call()
        self.assertIn(f'{D} (tester): emailed "Critical: 1 page of {D} is hidden from Google"', out)
        self.assertEqual(len(self.subjects), 1)
        self.assertNotIn("emailed", self.call())

    @override_settings(**OFF)
    def test_preview_prints_and_marks_nothing(self):
        self.missed()
        out = self.call("--preview")
        self.assertIn(f"Subject: Critical: 1 page of {D} is hidden from Google", out)
        self.assertEqual(self.subjects, [])
        a = PageAlert.objects.get()
        self.assertEqual((a.emailed_at, a.claimed_at, a.email_note), (None, None, ""))
        self.assertIn("Email is not set up. Nothing sent.", self.call())

    def test_no_email_keeps_it_for_later(self):
        self.missed()
        self.call("--no-email")
        self.assertEqual(self.subjects, [])
        self.call()
        self.assertEqual(len(self.subjects), 1)

    def test_one_site(self):
        self.missed()
        Site.objects.create(name="Two", domain="two.example")
        self.call("--site", "two.example")
        self.assertEqual(self.subjects, [])

    def test_preview_connection(self):
        self.missed()
        pa.run(connection=get_connection(LOCMEM))
        self.assertEqual(len(self.subjects), 1)
        self.assertIsNone(PageAlert.objects.get().emailed_at)


class MemberTests(Base):
    def test_only_their_own_sites(self):
        who = User.objects.create_user("walker@example.com", email="walker@example.com")
        conn = BingConnection.objects.create(owner=who, secret="x")
        shop = Site.objects.create(name="Shop", domain="shop.example", bing_conn=conn)
        own = Competitor.objects.create(site=shop, is_own_site=True, name="Shop", domain=shop.domain)
        self.on(who)
        self.on(who, shop)
        run, theirs = self.check(), self.check(own)
        self.noindex(run)
        self.noindex(theirs)
        pa.after_run(run)
        self.assertEqual(self.subjects, [])
        pa.after_run(theirs)
        pa.run()
        self.assertEqual(self.subjects, ["Critical: 1 page of shop.example is hidden from Google"])
        self.assertEqual(djmail.outbox[0].to, ["walker@example.com"])
        self.assertNotIn(D + "/", self.body())

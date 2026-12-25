import json
import os
import socket
import tempfile
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import requests
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounts import exports
from accounts.models import DataExport
from accounts.tests.fake import LoginMixin
from competitors import fetch, links
from competitors.models import Change, CheckRun, Competitor, LinkTarget, MonitoredPage, PageLink, Snapshot
from competitors.tests.helpers import HTML, PUBLIC_IP, FakeAdapter, FakeClock, hold_check
from tracker.models import BingConnection, Site
from tracker.tests.test_page_alerts import own_lock

HOME = "https://mine.com"


def row(url, anchor="Text", place="main", nofollow=False):
    return {"url": url, "anchor": anchor, "place": place, "nofollow": nofollow}


class Web(FakeAdapter):
    def send(self, request, **kwargs):
        self.asked.append((request.method, request.url, self.clock.now))
        return super().send(request, **kwargs)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        lock = own_lock()
        lock.start()
        self.addCleanup(lock.stop)
        self.clock, self.routes, self.ips = FakeClock(), {}, {}
        self.web = Web(self.routes, self.clock)
        self.web.asked = []

        def session():
            s = fetch.Session()
            s.trust_env = False
            s.mount("http://", self.web)
            s.mount("https://", self.web)
            return s

        def resolve(host, port):
            ip = self.ips.get(host, PUBLIC_IP)
            if isinstance(ip, Exception):
                raise ip
            return [ip]

        for name, value in (("competitors.links.make_session", session), ("competitors.fetch.resolve_host", resolve),
                            ("competitors.links.Asker.sleep", staticmethod(self.clock.sleep)),
                            ("competitors.links.Asker.clock", staticmethod(self.clock.clock)),
                            ("competitors.links.WORKERS", 1)):
            patcher = mock.patch(name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.site = Site.objects.create(name="Mine", domain="mine.com")
        self.own = Competitor.objects.create(site=self.site, name="Mine", domain="mine.com", is_own_site=True)
        self.start = timezone.now() - timedelta(days=30)
        self.home, self.a, self.b = self.page("/"), self.page("/a"), self.page("/b")
        self.run = self.check_run()

    def page(self, path, **kw):
        kw = {"last_status": 200, "last_checked": timezone.now(), "first_seen": self.start, **kw}
        return MonitoredPage.objects.create(competitor=self.own, url=HOME + path, **kw)

    def check_run(self, **kw):
        now = timezone.now()
        return CheckRun.objects.create(competitor=self.own, started=now, finished=now, pages_checked=3, **kw)

    def change(self, page, kind=Change.UPDATED, **kw):
        kw.setdefault("detected_at", timezone.now())
        return Change.objects.create(competitor=self.own, page=page, check_run=self.run, kind=kind, **kw)

    def target(self, url):
        return LinkTarget.objects.get(url=url if "://" in url else HOME + url)

    def urls(self):
        return [u for _, u, _ in self.web.asked if not u.endswith("/robots.txt")]

    def older(self, url, **ago):
        LinkTarget.objects.filter(url=url).update(checked_at=timezone.now() - timedelta(**ago))


class RecordTests(Base):
    def test_first_reading_blames_nobody(self):
        ch = self.change(self.a)
        links.record(self.a, [row("/b", "To  B\n"), row("https://out.com/x#top", place="nav", nofollow=True)], ch)
        one, two = PageLink.objects.order_by("target__url")
        self.assertEqual((one.target.url, one.target.internal, one.target.page, one.anchor, one.place, one.added_by),
                         (HOME + "/b", True, self.b, "To B", "main", None))
        self.assertEqual((two.target.url, two.target.internal, two.place, two.nofollow),
                         ("https://out.com/x", False, "nav", True))

    def test_what_is_left_out(self):
        links.record(self.a, [row(u) for u in (
            "/a", "#top", HOME + "/a#x", "mailto:me@mine.com", "tel:123", "javascript:void(0)", "", None,
            "/cdn-cgi/l/email-protection", "https://out.com/cdn-cgi/x", "http://[bad", "https://out.com/" + "x" * 3000)])
        self.assertEqual(LinkTarget.objects.count(), 0)

    def test_most_links_of_one_page(self):
        with mock.patch.object(links, "MAX_LINKS", 3):
            links.record(self.a, [row(f"/x{n}") for n in range(9)])
        self.assertEqual(PageLink.objects.count(), 3)
        links.record(self.b, [row(f"https://out.com/{n}/" + "x" * 1900) for n in range(600)])
        size = sum(len(u) for u in LinkTarget.objects.filter(internal=False).values_list("url", flat=True))
        self.assertTrue(links.MAX_CHARS <= size < links.MAX_CHARS + fetch.MAX_URL, size)

    def test_same_address_twice_keeps_the_one_in_the_content(self):
        links.record(self.a, [row("/b", "Menu", "nav", True), row("/b", ""), row("/b", "Again")])
        link = PageLink.objects.get()
        self.assertEqual((link.anchor, link.place, link.nofollow), ("Again | Menu", "main", False))
        links.record(self.a, [row("/b", f"{n} " + "x" * 120) for n in range(4)])
        self.assertEqual(PageLink.objects.get().anchor.count("|"), 1)

    def test_added_removed_and_back(self):
        links.record(self.a, [row("/b"), row("https://out.com/")])
        first = PageLink.objects.get(target__url=HOME + "/b").first_seen
        ch1, ch2, ch3 = (self.change(self.a) for _ in range(3))
        links.record(self.a, [row("https://out.com/", "New text"), row("/")], ch1)
        gone = PageLink.objects.get(target__url=HOME + "/b")
        self.assertEqual((gone.removed_by, bool(gone.removed_at), gone.first_seen), (ch1, True, first))
        self.assertEqual(PageLink.objects.get(target__url=HOME + "/").added_by, ch1)
        kept = PageLink.objects.get(target__url="https://out.com/")
        self.assertEqual((kept.anchor, kept.added_by), ("New text", None))
        links.record(self.a, [row("https://out.com/", "New text"), row("/")], ch2)
        self.assertEqual(PageLink.objects.get(target__url=HOME + "/b").removed_by, ch1)
        links.record(self.a, [row("/b")], ch3)
        back = PageLink.objects.get(target__url=HOME + "/b")
        self.assertEqual((back.removed_at, back.removed_by, back.added_by), (None, None, ch3))
        self.assertGreater(back.first_seen, first)
        self.assertEqual(PageLink.objects.count(), 3)

    def test_new_page_and_a_page_that_had_no_links(self):
        new = self.change(self.b, Change.NEW_PAGE)
        links.record(self.b, [row("/a")], new)
        self.assertEqual(PageLink.objects.get(page=self.b).added_by, new)
        snap = Snapshot.objects.create(page=self.a, fetched_at=timezone.now(), http_status=200, version=2, content_hash="x")
        ch = self.change(self.a, before=snap)
        links.record(self.a, [row("/b")], ch)
        self.assertEqual(PageLink.objects.get(page=self.a).added_by, ch)

    def test_queries_do_not_grow_with_links(self):
        def count(path, size):
            page = MonitoredPage.objects.select_related("competitor").get(pk=self.page(path).pk)
            out = []
            for rows in ([row(f"{path}/{n}") for n in range(size)],
                         [row(f"{path}/{n}", "Other") for n in range(size // 3, size + size // 3)]):
                for _ in range(2):
                    with CaptureQueriesContext(connection) as seen:
                        links.record(page, rows)
                    out.append(len(seen))
            return out

        small, large = count("/s", 9), count("/l", 300)
        self.assertEqual(small, large)
        self.assertLess(max(large), 10)
        self.assertEqual((large[1], large[3]), (2, 2))


class FreeStateTests(Base):
    def test_removed_page_and_its_change(self):
        links.record(self.a, [row("/b")])
        links.record(self.home, [row("/b"), row("/a")])
        self.b.removed_at, self.b.last_status = timezone.now(), 404
        self.b.save()
        ch = self.change(self.b, Change.REMOVED, detail={"status": [200, 404]})
        links.after_run(self.run)
        t = self.target("/b")
        self.assertEqual((t.state, t.status, t.broken_by, t.state_since), ("broken", 404, ch, ch.detected_at))
        self.assertEqual(self.target("/a").state, "ok")
        ch.refresh_from_db()
        self.assertEqual(ch.broken_links, 2)
        self.assertEqual(self.urls(), [])

        fix = self.change(self.a)
        links.record(self.a, [], fix)
        links.after_run(self.run)
        ch.refresh_from_db()
        self.assertEqual(ch.broken_links, 1)
        self.b.removed_at, self.b.last_status = None, 200
        self.b.save()
        self.change(self.b, Change.STATUS_CHANGE, detail={"status": [404, 200], "redirect_to": ["", ""]})
        links.after_run(self.run)
        ch.refresh_from_db()
        t.refresh_from_db()
        self.assertEqual((ch.broken_links, t.state, t.broken_by), (0, "ok", None))

    def test_moved_page_is_a_redirect_not_broken(self):
        links.record(self.a, [row("/b")])
        self.b.last_redirect_to = HOME + "/new"
        self.b.save()
        ch = self.change(self.b, Change.STATUS_CHANGE,
                         detail={"status": [200, 200], "redirect_to": ["", HOME + "/new"]})
        self.routes[HOME + "/b"] = (301, {"Location": "/mid"}, "")
        self.routes[HOME + "/mid"] = (302, {"Location": "/new"}, "")
        self.routes[HOME + "/new"] = (200, HTML, "")
        links.after_run(self.run)
        t = self.target("/b")
        ch.refresh_from_db()
        self.assertEqual((t.state, t.redirect_to, t.hops, t.broken_by, ch.broken_links),
                         ("redirect", HOME + "/new", 2, ch, 0))
        before = len(self.web.asked)
        links.after_run(self.run)
        self.assertEqual(len(self.web.asked), before)

    def test_server_error_needs_a_second_check(self):
        links.record(self.a, [row("/b")])
        self.b.last_status = 500
        self.b.save()
        ch = self.change(self.b, Change.STATUS_CHANGE, detail={"status": [200, 500], "redirect_to": ["", ""]})
        links.after_run(self.run)
        self.assertEqual(self.target("/b").state, "unsure")
        links.after_run(self.run)
        self.assertEqual(self.target("/b").state, "unsure")
        links.after_run(self.check_run())
        ch.refresh_from_db()
        self.assertEqual((self.target("/b").state, self.target("/b").broken_by, ch.broken_links), ("broken", ch, 1))

    def test_sitemap_page_that_never_answered_is_asked(self):
        self.page("/never", last_status=None, last_checked=None)
        links.record(self.a, [row("/never")])
        links.after_run(self.run)
        self.assertEqual(self.target("/never").state, "broken")

    def test_links_on_a_removed_or_moved_page_do_not_count(self):
        gone = self.page("/gone", removed_at=timezone.now(), last_status=404)
        links.record(self.a, [row(gone.url)])
        links.record(self.b, [row(gone.url)])
        links.record(self.home, [row(gone.url)])
        ch = self.change(gone, Change.REMOVED)
        MonitoredPage.objects.filter(pk=self.a.pk).update(last_redirect_to=HOME + "/b")
        MonitoredPage.objects.filter(pk=self.home.pk).update(removed_at=timezone.now())
        links.after_run(self.run)
        ch.refresh_from_db()
        self.assertEqual(ch.broken_links, 1)

    def test_other_websites_are_left_alone(self):
        rival = Competitor.objects.create(site=self.site, name="Rival", domain="rival.com")
        run = CheckRun.objects.create(competitor=rival, started=timezone.now(), finished=timezone.now())
        with mock.patch.object(links, "check") as check:
            links.after_run(run)
        check.assert_not_called()


class AskTests(Base):
    def ask(self, url, **kw):
        links.record(self.a, [row(url)])
        links.check(self.own, **kw)
        return self.target(url)

    def test_states(self):
        out = "https://out.com"
        self.routes.update({
            out + "/ok": (200, HTML, ""), out + "/gone": (410, {}, ""), out + "/no": (403, {}, ""),
            out + "/pay": (402, {}, ""), out + "/in": (401, {}, ""), out + "/err": (500, {}, ""),
            out + "/slow": requests.Timeout(), out + "/down": requests.ConnectionError(),
            out + "/moved": (301, {"Location": "/moved2"}, ""), out + "/moved2": (301, {"Location": "/ok"}, ""),
            out + "/dead": (302, {"Location": "/missing"}, ""), out + "/loop": (302, {"Location": "/loop"}, ""),
        })
        names = ("ok", "gone", "missing", "no", "pay", "in", "err", "slow", "ok", "down", "moved", "dead", "loop")
        links.record(self.a, [row(f"{out}/{n}") for n in names])
        links.check(self.own)
        got = {t.url.rsplit("/", 1)[1]: (t.state, t.status, t.reason, t.hops) for t in LinkTarget.objects.all()}
        self.assertEqual(got, {
            "ok": ("ok", 200, "", 0), "gone": ("broken", 410, "", 0), "missing": ("broken", 404, "", 0),
            "no": ("unsure", 403, "", 0), "pay": ("unsure", 402, "", 0), "in": ("unsure", 401, "", 0),
            "err": ("unsure", 500, "", 0), "slow": ("unsure", None, fetch.TIMEOUT, 0),
            "down": ("unsure", None, fetch.CONNECTION, 0), "moved": ("redirect", 200, "", 2),
            "dead": ("broken", 404, "", 1), "loop": ("unsure", None, fetch.REDIRECT_LOOP, 1)})
        self.assertEqual(self.target(out + "/moved").redirect_to, out + "/ok")

    def test_get_when_head_is_refused(self):
        self.routes["https://out.com/x"] = lambda r: (405 if r.method == "HEAD" else 200, {}, "")
        self.assertEqual(self.ask("https://out.com/x").state, "ok")
        self.assertEqual([m for m, u, _ in self.web.asked if u.endswith("/x")], ["HEAD", "GET"])
        self.assertTrue(all(h["User-Agent"].startswith("RankByDataBot") for _, h, _ in self.web.calls))

    def test_private_addresses_are_refused(self):
        self.ips.update({"127.0.0.1": "127.0.0.1", "inside.com": "10.1.2.3", "169.254.169.254": "169.254.169.254"})
        for n, url in enumerate(("http://127.0.0.1/admin", "https://inside.com/", "http://169.254.169.254/latest/",
                                 "https://out.com:8080/")):
            t = self.ask(url)
            self.assertEqual((t.state, t.reason), ("unsure", links.PORT if "8080" in url else fetch.UNSAFE), url)
        self.assertEqual(self.web.asked, [])

    def test_redirect_to_a_private_address_is_refused(self):
        self.ips["127.0.0.1"] = "127.0.0.1"
        self.routes["https://out.com/x"] = (302, {"Location": "http://127.0.0.1/admin"}, "")
        t = self.ask("https://out.com/x")
        self.assertEqual((t.state, t.reason), ("unsure", fetch.UNSAFE))
        self.assertEqual([u for _, u, _ in self.web.asked if "127.0.0.1" in u], [])

    def missing(self, *hours, start="2026-12-24T23:55:00+00:00"):
        self.ips["lost.com"] = socket.gaierror(socket.EAI_NONAME, "unknown")
        LinkTarget.objects.all().delete()
        first, out = datetime.fromisoformat(start), []
        for h in hours:
            with mock.patch("django.utils.timezone.now", return_value=first + timedelta(hours=h)):
                out.append(self.ask("https://lost.com/", again=True).state)
        return out

    def test_missing_website_is_broken_on_the_second_day(self):
        self.assertEqual(self.missing(0, 24, 48), ["unsure", "broken", "broken"])
        # nightly starts drift
        self.assertEqual(self.missing(0, 21), ["unsure", "broken"])

    def test_ten_minutes_around_midnight_are_not_two_days(self):
        self.assertEqual(self.missing(0, 1 / 6, 11, 24), ["unsure", "unsure", "unsure", "broken"])
        for zone in ("UTC", "America/Los_Angeles", "Australia/Eucla"):
            with override_settings(TIME_ZONE=zone):
                for hour in range(24):
                    start = f"2026-12-24T{hour:02}:55:00+00:00"
                    self.assertEqual(self.missing(0, 1 / 6, start=start), ["unsure", "unsure"], (zone, hour))

    def test_checking_often_does_not_put_off_the_second_day(self):
        self.assertEqual(self.missing(0, 6, 12, 18, 24), ["unsure"] * 4 + ["broken"])

    def test_missing_website_that_answered_in_between_starts_again(self):
        self.missing(0)
        at = datetime.fromisoformat("2026-12-25T12:00:00+00:00")
        for hours, there, state in ((0, True, "ok"), (72, False, "unsure"), (73, False, "unsure"), (96, False, "broken")):
            self.ips["lost.com"] = PUBLIC_IP if there else socket.gaierror(socket.EAI_NONAME, "unknown")
            self.routes["https://lost.com/"] = (200, HTML, "")
            with mock.patch("django.utils.timezone.now", return_value=at + timedelta(hours=hours)):
                self.assertEqual(self.ask("https://lost.com/", again=True).state, state, hours)

    def test_name_server_trouble_is_not_a_missing_website(self):
        self.ips["lost.com"] = socket.gaierror(socket.EAI_AGAIN, "try again")
        self.ask("https://lost.com/")
        self.older("https://lost.com/", days=2)
        self.assertEqual(self.ask("https://lost.com/").state, "unsure")

    def test_nothing_is_asked_without_a_connection(self):
        for host in ("mine.com", "www.mine.com", "out.com"):
            self.ips[host] = socket.gaierror(socket.EAI_NONAME, "offline")
        with self.assertLogs("competitors.links", "WARNING"):
            self.assertEqual(self.ask("https://out.com/").state, "unchecked")

    def test_robots_txt_is_followed(self):
        self.routes["https://out.com/robots.txt"] = (200, {}, "User-agent: *\nDisallow: /x\n")
        t = self.ask("https://out.com/x")
        self.assertEqual((t.state, t.reason, self.urls()), ("unsure", fetch.ROBOTS, []))

    def test_how_often(self):
        out = "https://out.com/"
        self.routes.update({out + "ok": (200, {}, ""), out + "no": (403, {}, "")})
        links.record(self.a, [row(out + n) for n in ("ok", "no", "dead")])
        links.check(self.own)

        def again(**ago):
            for n in ("ok", "no", "dead"):
                self.older(out + n, **ago)
            del self.web.asked[:]
            links.check(self.own)
            return sorted({u.rsplit("/", 1)[1] for u in self.urls()})

        self.assertEqual(again(hours=2), [])
        self.assertEqual(again(days=1), ["dead"])
        self.assertEqual(again(days=8), ["dead", "no", "ok"])
        LinkTarget.objects.filter(url=out + "dead").update(ignored=True)
        self.assertEqual(again(days=1), [])

    def test_pause_between_requests_to_one_host(self):
        links.record(self.a, [row(f"https://out.com/{n}") for n in range(4)])
        links.check(self.own)
        times = [t for _, _, t in self.web.asked]
        self.assertGreaterEqual(len(times), 9)
        self.assertTrue(all(b - a >= 1.5 for a, b in zip(times, times[1:])))

    def test_stops_when_the_time_is_up_and_goes_on_next_time(self):
        links.record(self.a, [row(f"https://out.com/{n}") for n in range(10)])
        self.assertEqual(links.check(self.own, seconds=10), (3, 10))
        self.assertEqual(LinkTarget.objects.filter(state="unchecked").count(), 7)
        self.assertEqual(links.check(self.own, seconds=1000), (7, 7))

    def test_a_host_that_says_stop_or_is_down_is_left(self):
        for n in range(5):
            self.routes[f"https://busy.com/{n}"] = (429, {}, "")
            self.routes[f"https://down.com/{n}"] = requests.ConnectionError()
        links.record(self.a, [row("https://busy.com/ok")])
        self.routes["https://busy.com/ok"] = (200, {}, "")
        links.check(self.own)
        self.older("https://busy.com/ok", days=8)
        links.record(self.a, [row("https://busy.com/ok")] + [
            row(f"https://{h}.com/{n}") for h in ("busy", "down") for n in range(5)])
        del self.web.asked[:]
        self.assertEqual(links.check(self.own), (10, 11))
        self.assertEqual(set(self.urls()), {"https://busy.com/0", *(f"https://down.com/{n}" for n in range(3))})
        self.assertEqual(self.target("https://busy.com/ok").state, "ok")
        self.assertEqual(set(LinkTarget.objects.filter(url__startswith="https://busy.com/").exclude(state="ok")
                             .values_list("state", "status")), {("unsure", 429)})
        self.assertEqual(set(LinkTarget.objects.filter(url__startswith="https://down.com/")
                             .values_list("state", "reason")), {("unsure", fetch.CONNECTION)})

    def test_edit_that_adds_a_dead_link_counts_it(self):
        out = "https://out.com/"
        self.routes[out + "ok"] = (200, {}, "")
        links.record(self.a, [row(out + "old"), row(out + "ok")])
        links.check(self.own)
        links.record(self.b, [row("/a")])
        one, two = self.change(self.b), self.change(self.b)
        links.record(self.b, [row("/a"), row(out + "new"), row(out + "old"), row(out + "ok")], one)
        links.check(self.own)
        one.refresh_from_db()
        self.assertEqual(one.broken_links, 2)
        # dies later, not this edit
        self.routes[out + "ok"] = (404, {}, "")
        self.older(out + "ok", days=8)
        links.check(self.own)
        one.refresh_from_db()
        self.assertEqual((self.target(out + "ok").state, one.broken_links), ("broken", 2))
        links.record(self.b, [row("/a"), row(out + "old")], two)
        LinkTarget.objects.filter(url=out + "old").update(ignored=True)
        links.recount(self.own)
        one.refresh_from_db()
        self.assertEqual(one.broken_links, 0)

    def test_one_at_a_time(self):
        self.addCleanup(os.close, links._take(self.own))
        links.record(self.a, [row("https://out.com/")])
        with mock.patch("competitors.links.time.sleep"):
            self.assertIsNone(links.check(self.own))
            self.assertFalse(links.start(self.own))
        self.assertEqual((self.web.asked, links.progress(self.own)), ([], {"done": 0, "total": 0}))


class CommandTests(Base):
    def test_sites(self):
        other = Site.objects.create(name="Other", domain="other.com")
        Competitor.objects.create(site=other, name="Other", domain="other.com", is_own_site=True)
        Competitor.objects.create(site=other, name="Rival", domain="rival.com")
        with mock.patch.object(links, "check", return_value=(1, 2)) as check, open(os.devnull, "w") as out, \
                mock.patch("competitors.jobs.limit_self") as limit:
            call_command("check_links", stdout=out)
            self.assertEqual({c.args[0].domain for c in check.call_args_list}, {"mine.com", "other.com"})
            check.reset_mock()
            call_command("check_links", "--site", "mine.com", stdout=out)
            self.assertEqual([c.args[0] for c in check.call_args_list], [self.own])
        # more than its own time limit
        self.assertEqual([c.args[0] for c in limit.call_args_list], [2 * (links.SECONDS + 300), links.SECONDS + 300])


class LonelyTests(Base):
    def test_pages_nobody_links_to(self):
        self.page("/robots.txt", is_file=True)
        self.page("/old", last_redirect_to=HOME + "/b")
        slash = self.page("/slash", last_redirect_to=HOME + "/slash/")
        links.record(self.home, [row("/a"), row("/slash/")])
        links.record(self.b, [row("/")])
        links.refresh(self.own)
        links.tally(self.own)
        self.assertEqual([p.url for p in links.lonely(self.own)], [self.b.url])
        self.assertEqual(self.target("/slash/").state, "ok")
        links.record(self.a, [row("/old")])
        links.refresh(self.own)
        links.tally(self.own)
        self.assertEqual(links.lonely(self.own), [])
        self.assertEqual(links.pages_read(self.own), (3, 5))
        self.assertTrue(slash)


class DataTests(Base):
    def test_download_has_the_link_tables(self):
        links.record(self.a, [row("https://out.com/", "=cmd()")])
        with mock.patch("accounts.removal.own_sites", return_value=[self.site]), tempfile.TemporaryDirectory() as folder:
            with override_settings(EXPORT_DIR=Path(folder)):
                name, _ = exports.build(DataExport(user=User.objects.create_user("ann")))
                zf = zipfile.ZipFile(Path(folder) / name)
        names = zf.namelist()
        self.assertIn("sites/mine.com/link_target.csv", names)
        self.assertIn("https://out.com/", zf.read("sites/mine.com/link_target.csv").decode())
        self.assertIn("'=cmd()", zf.read("sites/mine.com/page_link.csv").decode())

    def test_deleting_the_site_deletes_the_links(self):
        ch = self.change(self.a, Change.NEW_PAGE)
        links.record(self.a, [row("https://out.com/"), row("/b")], ch)
        LinkTarget.objects.update(broken_by=ch)
        self.site.delete()
        self.assertEqual((LinkTarget.objects.count(), PageLink.objects.count()), (0, 0))


class ApiBase(LoginMixin, Base):
    def setUp(self):
        super().setUp()
        self.boss = User.objects.create_user("owner", password="not-used-123", is_staff=True)
        self.client.force_login(self.boss)

    def api(self, path="", method="get", data=None, site="mine.com"):
        url = f"/api/s/{site}/links/{path}"
        if method == "get":
            r = self.client.get(url, data or {})
        else:
            r = getattr(self.client, method)(url, json.dumps(data or {}), content_type="application/json")
        return r.status_code, r.json()

    def broken_page(self):
        gone = self.page("/gone", removed_at=timezone.now(), last_status=404)
        links.record(self.a, [row("/gone", "Old guide"), row("https://out.com/dead", "Source"), row("/moved")])
        links.record(self.home, [row("/gone", "Menu", "nav"), row("/a"), row("https://out.com/no")])
        links.record(self.b, [])
        self.routes.update({"https://out.com/no": (403, {}, ""), HOME + "/moved": (301, {"Location": "/a"}, ""),
                            HOME + "/a": (200, HTML, "")})
        ch = self.change(gone, Change.REMOVED, detail={"status": [200, 404]})
        links.after_run(self.run)
        return ch


class ApiTests(ApiBase):
    def test_numbers_and_lists(self):
        ch = self.broken_page()
        code, r = self.api()
        self.assertEqual((code, r["state"], r["running"]), (200, "ready", False))
        self.assertEqual(r["counts"], {"broken": 2, "redirect": 1, "unsure": 1, "ignored": 0})
        self.assertEqual((r["inside"]["broken"], r["lonely"], r["addresses"]), (1, 1, 5))
        MonitoredPage.objects.filter(pk=self.b.pk).update(links_read=False)
        r = self.api()[1]
        self.assertEqual((r["lonely"], r["pages"]), (None, {"read": 2, "total": 3}))
        r = self.api("rows/")[1]
        one, two = r["rows"]
        self.assertEqual((one["url"], one["pages"], one["why"], one["by"]["id"], one["by"]["what"]),
                         (HOME + "/gone", 2, "Not found (404)", ch.pk, "removed"))
        self.assertEqual((two["url"], two["internal"], two["by"]), ("https://out.com/dead", False, None))
        r = self.api("rows/", data={"list": "redirect"})[1]["rows"][0]
        self.assertEqual((r["to"], r["hops"]), (HOME + "/a", 1))
        r = self.api("rows/", data={"list": "unsure"})[1]["rows"][0]
        self.assertEqual((r["state"], r["why"]), ("unsure", "Access refused (403)"))
        r = self.api("rows/", data={"list": "lonely"})[1]["rows"]
        self.assertEqual([x["url"] for x in r], [HOME + "/b"])
        self.assertEqual(self.api("rows/", data={"where": "out"})[1]["total"], 1)
        self.assertEqual(self.api("rows/", data={"q": "GONE"})[1]["total"], 1)
        self.assertEqual(self.api("rows/", data={"list": "x"})[0], 400)

    def test_one_address(self):
        self.broken_page()
        code, r = self.api(f"{self.target('/gone').pk}/")
        self.assertEqual((code, r["pages"], r["menu"]), (200, 2, 1))
        self.assertEqual([(x["url"], x["texts"], x["place"]) for x in r["on"]],
                         [(HOME + "/a", ["Old guide"], "main"), (HOME + "/", ["Menu"], "nav")])
        rows = self.api("export/")[1]["rows"]
        self.assertEqual([(x["url"], x["page"], x["text"], x["place"]) for x in rows], [
            (HOME + "/gone", HOME + "/a", "Old guide", "main"), (HOME + "/gone", HOME + "/", "Menu", "nav"),
            ("https://out.com/dead", HOME + "/a", "Source", "main")])

    def test_ignore_and_undo(self):
        ch = self.broken_page()
        pk = self.target("/gone").pk
        self.assertEqual(self.api(f"{pk}/", "patch", {"ignored": True})[0], 200)
        ch.refresh_from_db()
        self.assertEqual((self.api()[1]["counts"]["broken"], ch.broken_links), (1, 0))
        self.assertEqual([x["id"] for x in self.api("rows/", data={"list": "ignored"})[1]["rows"]], [pk])
        self.api(f"{pk}/", "patch", {"ignored": False})
        ch.refresh_from_db()
        self.assertEqual((self.api()[1]["counts"]["broken"], ch.broken_links), (2, 2))
        self.assertEqual(self.api(f"{pk}/", "patch", {"ignored": "yes"})[0], 400)

    def test_one_update(self):
        ch = self.broken_page()
        r = self.api("", data={"change": ch.pk})[1]["change"]
        self.assertEqual((r["what"], r["url"], r["links"], r["addresses"]),
                         ("removed", HOME + "/gone", {"broken": 2, "redirect": 0}, {"broken": 1, "redirect": 0}))
        self.assertEqual([x["url"] for x in self.api("rows/", data={"change": ch.pk})[1]["rows"]], [HOME + "/gone"])
        edit = self.change(self.b)
        links.record(self.b, [row("/a")])
        links.record(self.b, [row("/a"), row("https://out.com/dead")], edit)
        links.after_run(self.run)
        self.assertEqual(self.api("", data={"change": edit.pk})[1]["change"]["links"]["broken"], 1)
        r = self.api("rows/", data={"change": edit.pk})[1]["rows"]
        self.assertEqual([(x["url"], x["pages"], x["by"]["id"]) for x in r], [("https://out.com/dead", 2, edit.pk)])
        rival = Competitor.objects.create(site=self.site, name="Rival", domain="rival.com")
        page = MonitoredPage.objects.create(competitor=rival, url="https://rival.com/", first_seen=self.start)
        run = CheckRun.objects.create(competitor=rival, started=self.start)
        other = Change.objects.create(competitor=rival, page=page, check_run=run, kind="updated", detected_at=self.start)
        for pk in (other.pk, 999, "x"):
            self.assertEqual(self.api("", data={"change": pk})[0], 404)
            self.assertEqual(self.api("rows/", data={"change": pk})[0], 404)

    def test_same_edit_on_many_pages_is_one_update(self):
        self.broken_page()
        one, two = (self.change(p, sitewide_group="g") for p in (self.b, self.home))
        links.record(self.b, [row("/a")])
        links.record(self.b, [row("/a"), row("https://out.com/new")], one)
        links.record(self.home, [row("/a"), row("https://out.com/new")], two)
        links.after_run(self.run)
        r = self.api("", data={"change": one.pk})[1]["change"]
        self.assertEqual((r["group"], r["links"]["broken"], r["addresses"]["broken"]), (2, 2, 1))
        Change.objects.filter(pk=two.pk).update(pages=6)
        self.assertEqual(self.api("", data={"change": one.pk})[1]["change"]["group"], 7)

    def test_pages_of_fifty_and_the_same_number_of_queries(self):
        links.record(self.a, [row("/x0")])
        links.after_run(self.run)
        with CaptureQueriesContext(connection) as seen:
            self.api("rows/")
        links.record(self.a, [row(f"/x{n}") for n in range(120)])
        links.after_run(self.run)
        with self.assertNumQueries(len(seen)):
            r = self.api("rows/", data={"p": 3})[1]
        self.assertEqual((r["total"], r["pages"], r["page"], len(r["rows"])), (120, 3, 3, 20))


class StateTests(ApiBase):
    def test_off_and_waiting(self):
        CheckRun.objects.update(started=self.start)
        self.assertEqual(self.api()[1]["state"], "waiting")
        with mock.patch("competitors.jobs.spawn") as spawn:
            code, r = self.api("check/", "post")
            self.assertEqual((code, r["running"], spawn.call_args[0][0]), (200, True, ["--competitor", str(self.own.pk)]))
            self.assertEqual(self.api("check/", "post")[0], 409)
        cache.clear()
        hold_check(self, self.own)
        CheckRun.objects.create(competitor=self.own, started=timezone.now(), pages_found=9, pages_checked=2)
        self.assertEqual(self.api("check/")[1]["reading"], {"checked": 2, "found": 9})
        self.own.delete()
        self.assertEqual(self.api()[1]["state"], "off")
        self.assertEqual(self.api("rows/")[0], 409)
        self.assertEqual(self.api("check/", "post")[0], 409)

    def test_check_now(self):
        self.broken_page()
        held = []

        def spawn(args, keep_fds=()):
            held.append((args, os.dup(keep_fds[0])))

        with mock.patch("competitors.links.service.spawn", spawn):
            code, r = self.api("check/", "post")
            self.assertEqual((code, r["running"], held[0][0][:4]),
                             (200, True, ["check_links", "--competitor", str(self.own.pk), "--again"]))
            self.assertEqual(self.api("check/", "post")[0], 409)
            links._tell(held[0][1], done=3, total=8)
            self.assertEqual(self.api("check/")[1]["checking"], {"done": 3, "total": 8})
            os.close(held[0][1])
        self.assertEqual(self.api("check/")[1]["running"], False)


class AccessTests(ApiBase):
    def test_other_people_get_404(self):
        ch = self.broken_page()
        pk = self.target("/gone").pk
        self.client.logout()
        self.log_in_as("walker@example.com")
        who = User.objects.get(pk=self.client.session["_auth_user_id"])
        shop = Site.objects.create(name="Shop", domain="shop.example.com",
                                   bing_conn=BingConnection.objects.create(owner=who, secret="x"))
        for path, method in (("", "get"), ("rows/", "get"), ("export/", "get"), ("check/", "get"), ("check/", "post"),
                             (f"{pk}/", "get"), (f"{pk}/", "patch")):
            self.assertEqual(self.api(path, method, {"ignored": True} if method == "patch" else None)[0], 404, path)
        self.assertFalse(self.target("/gone").ignored)
        # same ids through their own site
        Competitor.objects.create(site=shop, name="Shop", domain="shop.example.com", is_own_site=True)
        for path, method, data in ((f"{pk}/", "get", None), (f"{pk}/", "patch", {"ignored": True}),
                                   ("", "get", {"change": ch.pk}), ("rows/", "get", {"change": ch.pk}),
                                   ("export/", "get", {"change": ch.pk})):
            self.assertEqual(self.api(path, method, data, site=shop.domain)[0], 404, path)
        self.assertFalse(self.target("/gone").ignored)

    def test_login_and_csrf(self):
        self.broken_page()
        strict = Client(enforce_csrf_checks=True)
        self.assertEqual(strict.get("/api/s/mine.com/links/").status_code, 401)
        strict.force_login(self.boss)
        self.assertEqual(strict.post("/api/s/mine.com/links/check/").status_code, 403)

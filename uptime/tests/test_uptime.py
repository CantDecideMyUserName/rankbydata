import csv
import io
import json
import os
import ssl
import tempfile
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import requests
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from django.contrib.auth.models import User
from django.core import mail as outbox
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings

from accounts import exports
from accounts.models import DataExport
from accounts.tests.fake import LoginMixin
from competitors.tests.helpers import FakeAdapter, public_dns
from teams import tasks
from tracker.models import BingConnection, EmailPref, Site
from tracker.notify import page_alerts
from uptime import engine, look, mails
from uptime.models import Registry, Watch, WatchDay, WatchEvent, WatchMail, WatchPerson, WatchPref

D = "mine.com"
HOME = f"https://{D}/"
NOW = datetime(2026, 12, 25, 10, 0, tzinfo=timezone.utc)
SERVERS = {"com": "https://registry.test/com/", "uk": "https://registry.test/uk/"}
MINUTE, HOUR, DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)
GOOD_CERT = {"end": NOW + 60 * DAY, "start": NOW - 30 * DAY, "by": "A maker", "note": ""}


def rdap(end="2027-06-01T10:00:00Z"):
    events = [{"eventAction": "registration", "eventDate": "2020-01-01T00:00:00Z"}]
    return json.dumps({"events": events + ([{"eventAction": "expiration", "eventDate": end}] if end else [])})


class Web(SimpleTestCase):
    def setUp(self):
        self.routes = {HOME: (200, {}, "<html>")}
        self.web = FakeAdapter(self.routes)

        def session():
            s = requests.Session()
            s.mount("https://", self.web)
            s.mount("http://", self.web)
            return s

        self.cert = dict(GOOD_CERT)
        for patch in (mock.patch("competitors.fetch.make_session", session), public_dns(), mock.patch("uptime.look.time.sleep"),
                      mock.patch("uptime.look.certificate", lambda host: self.cert)):
            self.addCleanup(patch.stop)
            patch.start()

    def lost(self, url=HOME):
        self.routes[url] = requests.ConnectionError("no")


class LookTests(Web):
    def home(self, url="", hosts=(D, f"www.{D}")):
        return look.home(url, D, set(hosts))

    def test_what_counts_as_an_answer(self):
        for answer, ok, reason in (((200, {}, ""), True, ""), ((404, {}, ""), True, ""), ((403, {}, ""), True, ""), ((429, {}, ""), True, ""),
                                   ((301, {"location": "https://else.com/"}, ""), True, ""), ((503, {"cf-mitigated": "challenge"}, ""), True, ""),
                                   ((502, {}, ""), False, "Server error 502"), ((301, {"location": HOME}, ""), False, look.CIRCLE),
                                   (requests.Timeout("slow"), False, look.NO_ANSWER), (requests.ConnectionError("no"), False, look.NO_CONNECTION)):
            self.routes[HOME] = answer
            r = self.home(HOME)
            self.assertEqual((r["ok"], r["reason"]), (ok, reason), answer)

    def test_private_addresses_are_never_opened(self):
        with mock.patch("competitors.fetch.resolve_host", return_value=["10.0.0.5"]):
            r = self.home()
        self.assertEqual((r["ok"], r["reason"], self.web.calls), (False, look.NO_SERVER, []))

    def test_first_address_that_answers(self):
        self.lost()
        self.routes[f"https://www.{D}/"] = (200, {}, "")
        self.assertEqual(self.home()["url"], f"https://www.{D}/")
        self.lost(f"https://www.{D}/")
        self.routes[f"http://{D}/"] = (200, {}, "")
        self.assertEqual(self.home()["url"], f"http://{D}/")
        self.routes[f"http://{D}/"] = (404, {}, "")
        self.assertEqual((self.home()["url"], self.home()["ok"]), (HOME, False))

    def test_a_bad_certificate(self):
        self.lost()
        self.cert = {**GOOD_CERT, "note": look.CERT_OVER, "blocks": True}
        self.assertEqual((self.home()["ok"], self.home()["reason"]), (False, look.CERT_OVER))
        # browsers fetch the missing part
        self.cert = {**GOOD_CERT, "note": look.CERT_CHAIN, "chain": True}
        self.assertEqual((self.home()["ok"], self.home()["cert"]["note"]), (True, look.CERT_CHAIN))

    def test_own_line(self):
        self.assertTrue(look.line_works(), "404 is an answer")
        for url in look.CONTROLS:
            self.lost(url)
        self.assertFalse(look.line_works())

    def test_registry_list(self):
        self.routes[look.SOURCES] = (200, {}, json.dumps({"services": [[["com"], ["http://a.test/", "https://b.test/"]], [["kg"], ["http://k.test/"]],
                                                                       [[f"x{i}" for i in range(120)], ["https://x.test/"]]]}))
        found = look.registries()
        self.assertEqual((found["com"], found["kg"]), ("https://b.test/", "http://k.test/"))
        for bad in ("{}", "[]", "<html>", json.dumps({"services": []})):
            self.routes[look.SOURCES] = (200, {}, bad)
            self.assertIsNone(look.registries())

    def test_domain_dates(self):
        self.routes.update({
            "https://registry.test/uk/domain/mine.co.uk": (200, {}, rdap("2027-06-01T23:30:00-01:00")),
            "https://registry.test/uk/domain/co.uk": (200, {}, rdap(None)), "https://registry.test/com/domain/none.com": (200, {}, rdap(None)),
            "https://registry.test/com/domain/moved.com": (302, {"location": "https://other.test/domain/moved.com"}, ""),
            "https://other.test/domain/moved.com": (200, {}, rdap()), "https://registry.test/com/domain/busy.com": (429, {}, ""),
            "https://registry.test/com/domain/odd.com": (200, {}, "<html>"), "https://registry.test/com/domain/odder.com": (200, {}, '{"events": [1]}')})
        for name, bought, end, note in (("shop.mine.co.uk", "mine.co.uk", date(2027, 6, 2), ""), ("none.com", "none.com", None, "of .com does not publish"),
                                        ("moved.com", "moved.com", date(2027, 6, 1), ""), ("gone.com", "gone.com", None, look.NOT_FOUND),
                                        ("busy.com", "busy.com", None, look.NO_REGISTRY), ("odd.com", "odd.com", None, look.NO_REGISTRY),
                                        ("odder.com", "odder.com", None, look.NO_REGISTRY), ("mine.de", "mine.de", None, "of .de does not publish")):
            r = look.domain(name, SERVERS)
            self.assertEqual((r["name"], r["end"]), (bought, end), name)
            self.assertIn(note, r["note"])


class CertificateTests(SimpleTestCase):
    def der(self, end):
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "A maker"), x509.NameAttribute(NameOID.COMMON_NAME, "R1")])
        made = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
                .not_valid_before(end - 90 * DAY).not_valid_after(end).sign(key, hashes.SHA256()))
        return made.public_bytes(serialization.Encoding.DER)

    def read(self, code=None, end=NOW):
        def der(host, trust):
            if trust and code:
                e = ssl.SSLCertVerificationError(1, "no")
                e.verify_code = code
                raise e
            return self.der(end)

        with mock.patch("uptime.look._der", der):
            return look.certificate(D)

    def test_dates_and_problems(self):
        r = self.read()
        self.assertEqual((r["end"], r["start"], r["by"], r["note"]), (NOW, NOW - 90 * DAY, "A maker", ""))
        for code, note, key in ((10, look.CERT_OVER, "blocks"), (62, look.CERT_OTHER, "blocks"), (18, look.CERT_SELF, "blocks"), (20, look.CERT_CHAIN, "chain")):
            r = self.read(code)
            self.assertEqual((r["note"], r[key], r["end"]), (note, True, NOW))

    def test_no_private_address_and_no_answer(self):
        with mock.patch("uptime.look.socket.create_connection") as connect:
            for ips in (["10.0.0.5"], ["127.0.0.1"], ["8.8.8.8", "192.168.1.1"], []):
                with mock.patch("competitors.fetch.resolve_host", return_value=ips):
                    self.assertEqual(look.certificate(D)["note"], look.CERT_UNREAD)
            connect.assert_not_called()
            connect.side_effect = TimeoutError
            with mock.patch("competitors.fetch.resolve_host", return_value=["8.8.8.8"]):
                self.assertEqual(look.certificate(D)["note"], look.CERT_UNREAD)
            connect.assert_called_once_with(("8.8.8.8", 443), timeout=8)


@override_settings(EMAIL_HOST="mail.test", SITE_URL="https://app.test")
class Base(Web, TestCase):
    def setUp(self):
        super().setUp()
        self.site = Site.objects.create(name="Mine", domain=D)
        self.me = User.objects.create_user("me", "me@example.com", is_superuser=True)
        Registry.objects.create(servers=SERVERS, fetched=NOW)
        self.routes["https://registry.test/com/domain/mine.com"] = (200, {}, rdap())
        self.now = NOW
        clock = mock.patch("django.utils.timezone.now", lambda: self.now)
        ready = mock.patch("tracker.notify.mail.configured", return_value=True)
        spawn = mock.patch("uptime.engine.service.spawn")
        self.meanwhile = lambda: None
        for patch in (clock, ready, mock.patch("uptime.management.commands.watch_sites.sleep", self.wait)):
            self.addCleanup(patch.stop)
            patch.start()
        self.addCleanup(spawn.stop)
        self.spawn = spawn.start()

    def run_all(self, after=0, *args):
        self.now += after * MINUTE
        out = io.StringIO()
        call_command("watch_sites", *args, stdout=out, stderr=out)
        return out.getvalue()

    # the command sleeps between two looks
    def wait(self, seconds):
        self.now += timedelta(seconds=seconds)
        self.meanwhile()

    def next_turn(self):
        self.now = self.watch().next_at
        return self.run_all()

    def back(self):
        self.routes[HOME] = (200, {}, "")

    def watch(self):
        return Watch.objects.get(site=self.site)

    def subjects(self):
        return [m.subject for m in outbox.outbox]


class WatchTests(Base):
    def test_first_look(self):
        engine.switch(self.site, True, self.me)
        self.spawn.assert_called_once_with(["watch_sites", "--site", D])
        self.run_all(0, "--site", D)
        w = self.watch()
        self.assertEqual((w.state, w.url, w.cert_from, w.domain, w.domain_end), ("up", HOME, "A maker", D, date(2027, 6, 1)))
        self.assertEqual((outbox.outbox, WatchEvent.objects.count()), ([], 0))

    def test_every_four_hours(self):
        engine.switch(self.site, True, self.me)
        looks = []
        for _ in range(4 * 24 + 1):
            before = self.web.urls().count(HOME)
            self.run_all()
            looks += [self.now] * (self.web.urls().count(HOME) - before)
            self.now += 15 * MINUTE
        # the first one comes at once
        self.assertLessEqual(looks[1] - looks[0], 4 * HOUR)
        self.assertEqual({b - a for a, b in zip(looks[1:], looks[2:])}, {4 * HOUR})
        self.assertEqual((len(looks), sum("registry" in u for u in self.web.urls())), (7, 1))
        self.assertEqual(engine.tally(self.site, self.now)["checks"], 7)

    def test_sites_are_spread_over_the_four_hours(self):
        turns = [engine.turn(Watch(pk=n), NOW) for n in range(1, 161)]
        self.assertTrue(all(NOW - 4 * HOUR < t <= NOW for t in turns))
        self.assertEqual((len(set(turns)), {turns.count(t) for t in turns}), (16, {10}))
        self.assertEqual(engine.turn(Watch(pk=5), NOW + 4 * HOUR) - engine.turn(Watch(pk=5), NOW), 4 * HOUR)

    def test_one_bad_check_is_not_down(self):
        engine.switch(self.site, True, self.me)
        self.run_all()
        self.lost()
        self.meanwhile = self.back
        said = self.next_turn()
        self.assertEqual(said.count("1 checked, 0 down"), 2, "looked twice in one run")
        w = self.watch()
        self.assertEqual((w.state, w.failed, w.answered, WatchEvent.objects.count(), outbox.outbox), ("up", None, self.now, 0, []))
        self.assertEqual(engine.tally(self.site, self.now), {"checks": 2, "answered": 2})

    def test_a_look_that_comes_too_soon_decides_nothing(self):
        engine.switch(self.site, True, self.me)
        self.lost()
        self.run_all(0, "--site", D)
        Watch.objects.update(next_at=None)
        self.run_all(1, "--site", D)
        w = self.watch()
        self.assertEqual((w.state, w.failed, w.next_at), ("", NOW, self.now + engine.AGAIN))
        # the next run decides
        self.run_all(15, "--site", D)
        self.assertEqual((self.watch().state, self.subjects()), ("down", [f"{D} is down"]))

    def test_down_and_back(self):
        engine.switch(self.site, True, self.me)
        self.run_all()
        self.routes[HOME] = (502, {}, "")
        self.next_turn()
        first = self.now - 4 * MINUTE
        self.assertEqual((self.watch().state, self.subjects()), ("down", [f"{D} is down"]))
        text = outbox.outbox[0].body
        for said in ("Server error 502.", f"The first bad check was at {first:%H:%M} UTC on 25 Dec", "The last good answer was at 10:00 UTC on 25 Dec",
                     "every 15 minutes", f"https://app.test/{D}/alerts/", "https://app.test/account/emails/"):
            self.assertIn(said, text)
        self.now = first
        for _ in range(3):
            self.run_all(15)
        self.assertEqual(len(outbox.outbox), 1, "said once")
        self.back()
        self.run_all(15)
        self.assertEqual(self.subjects()[1:], [f"{D} is back"])
        self.assertIn("60 minutes after the first bad check", outbox.outbox[1].body)
        self.next_turn()
        event = WatchEvent.objects.get()
        self.assertEqual((event.start, event.end - event.start, event.reason, len(outbox.outbox)), (first, HOUR, "Server error 502", 2))

    def test_looked_at_more_often_while_down(self):
        engine.switch(self.site, True, self.me)
        self.lost()
        self.run_all()
        looks, start = [], NOW + 15 * MINUTE
        for n in range(4 * 30):
            self.now = start + n * 15 * MINUTE
            before = self.web.urls().count(HOME)
            self.run_all()
            looks += [self.now] * (self.web.urls().count(HOME) > before)
        gaps = [b - a for a, b in zip(looks, looks[1:])]
        self.assertEqual((gaps[0], gaps[-1], sorted(set(gaps))), (15 * MINUTE, HOUR, [15 * MINUTE, HOUR]))
        self.assertEqual(engine.pace(self.watch(), NOW + HOUR), "every 15 minutes")
        self.assertEqual(engine.pace(self.watch(), self.now), "every hour")
        # still one count every four hours
        self.assertIn(engine.tally(self.site, self.now)["checks"], (8, 9))
        self.assertEqual((engine.tally(self.site, self.now)["answered"], len(outbox.outbox)), (0, 1))

    def test_our_own_line_is_broken(self):
        engine.switch(self.site, True, self.me)
        self.run_all()
        for url in (HOME, *look.CONTROLS):
            self.lost(url)
        self.assertIn("this server has no connection", self.next_turn())
        for _ in range(4):
            self.assertIn("this server has no connection", self.run_all(15))
        self.assertEqual((self.watch().state, self.watch().failed, WatchEvent.objects.count(), outbox.outbox), ("up", None, 0, []))
        self.assertEqual(engine.tally(self.site, self.now)["checks"], 1)

    def test_our_own_line_breaks_before_the_second_look(self):
        engine.switch(self.site, True, self.me)
        self.run_all()
        self.lost()
        self.meanwhile = lambda: [self.lost(url) for url in look.CONTROLS]
        self.assertIn("this server has no connection", self.next_turn())
        self.assertEqual((self.watch().state, WatchEvent.objects.count(), outbox.outbox), ("up", 0, []))

    def test_a_long_gap_starts_again(self):
        engine.switch(self.site, True, self.me)
        self.lost()
        self.run_all(0, "--site", D)
        self.run_all(600, "--site", D)
        self.assertEqual((self.watch().state, self.watch().failed, WatchEvent.objects.count()), ("", self.now, 0))

    def test_domain_warnings(self):
        self.routes["https://registry.test/com/domain/mine.com"] = (200, {}, rdap("2027-01-08T10:00:00Z"))
        engine.switch(self.site, True, self.me)
        self.run_all()
        self.assertEqual(self.subjects(), [f"The domain {D} runs out in 14 days"])
        self.assertIn("8 Jan 2027", outbox.outbox[0].body)
        for _ in range(17):
            self.run_all(24 * 60)
        self.assertEqual(self.subjects()[1:], [f"The domain {D} runs out in 7 days", f"The domain {D} runs out tomorrow", f"The domain {D} has run out"])
        self.routes["https://registry.test/com/domain/mine.com"] = (200, {}, rdap("2028-01-08T10:00:00Z"))
        self.run_all(24 * 60)
        self.assertEqual((self.watch().domain_end, len(outbox.outbox)), (date(2028, 1, 8), 4))
        self.assertGreater(self.watch().domain_next, self.now + 6 * DAY)

    def test_certificate_warnings(self):
        engine.switch(self.site, True, self.me)
        for left, life, said in ((20, 90, 0), (14, 90, 1), (12, 90, 0), (2, 90, 1), (13, 45, 1), (14, 45, 0), (4, 6, 0), (1, 6, 1)):
            outbox.outbox.clear()
            WatchEvent.objects.all().delete()
            Watch.objects.update(cert_checked=None, next_at=None)
            self.cert = {**GOOD_CERT, "end": self.now + left * DAY, "start": self.now + (left - life) * DAY}
            if left == 12:
                WatchEvent.objects.create(site=self.site, kind="cert", expires=self.cert["end"].date(), mark=14, start=self.now - DAY * 2)
            self.run_all()
            self.assertEqual(len(outbox.outbox), said, (left, life))
        self.assertIn(f"The certificate of {D} runs out tomorrow", self.subjects())

    def test_a_silent_registry_keeps_the_old_date(self):
        engine.switch(self.site, True, self.me)
        self.run_all()
        self.routes["https://registry.test/com/domain/mine.com"] = (500, {}, "")
        self.run_all(8 * 24 * 60)
        self.assertEqual((self.watch().domain_end, self.watch().domain_note), (date(2027, 6, 1), look.NO_REGISTRY))

    def test_registry_list_is_kept_when_the_new_one_fails(self):
        Registry.objects.update(fetched=NOW - 30 * DAY)
        self.assertEqual(engine.servers(), SERVERS)

    def test_who_gets_emails(self):
        people = {n: User.objects.create_user(n, f"{n}@example.com" if n != "nomail" else "", is_superuser=n != "stranger", is_active=n != "left")
                  for n in ("off", "none", "nomail", "left", "stranger", "picky")}
        engine.switch(self.site, True, self.me)
        for name, user in people.items():
            WatchPerson.objects.create(user=user, site=self.site, emails=name != "off")
        EmailPref.objects.create(user=people["none"], mode="none")
        EmailPref.objects.create(user=people["picky"], mode="custom")
        WatchPref.objects.create(user=people["picky"], site_checks=False)
        self.lost()
        with mock.patch("tracker.access.can_access", lambda user, site: user != people["stranger"]):
            self.run_all()
        self.assertEqual([m.to for m in outbox.outbox], [["me@example.com"]])
        self.assertEqual(sorted(WatchMail.objects.exclude(note="").values_list("user__username", "note")),
                         [("nomail", "no_address"), ("none", "opted_out"), ("picky", "opted_out")])

    def test_people_of_other_people_get_nothing(self):
        theirs = User.objects.create_user("theirs", "theirs@example.com")
        self.site.bing_conn = BingConnection.objects.create(owner=theirs, secret="x")
        self.site.save()
        stranger = User.objects.create_user("stranger", "stranger@example.com")
        engine.switch(self.site, True, theirs)
        WatchPerson.objects.create(user=stranger, site=self.site)
        self.lost()
        self.run_all()
        self.assertEqual([m.to for m in outbox.outbox], [["theirs@example.com"]])

    def test_a_failed_email_is_tried_again(self):
        engine.switch(self.site, True, self.me)
        self.lost()
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("secret host")):
            said = self.run_all()
        self.assertIn("failed: OSError", said)
        self.assertNotIn("secret host", said)
        self.run_all(15)
        self.assertEqual(self.subjects(), [f"{D} is down"])

    def test_no_word_of_back_without_a_word_of_down(self):
        engine.switch(self.site, True, self.me)
        self.lost()
        with mock.patch("tracker.notify.mail.configured", return_value=False):
            self.run_all()
        self.back()
        self.run_all(15)
        self.assertEqual((WatchEvent.objects.get().end, outbox.outbox), (self.now, []))

    def test_off_and_on_again(self):
        engine.switch(self.site, True, self.me)
        self.lost()
        self.run_all()
        engine.switch(self.site, False)
        self.assertIn("0 checked", self.run_all(5))
        self.assertIsNotNone(WatchEvent.objects.get().end)
        self.back()
        engine.switch(self.site, True, self.me)
        self.run_all(5)
        self.assertEqual(self.subjects(), [f"{D} is down"], "turning off is not being back")

    def test_turned_off_during_a_check(self):
        engine.switch(self.site, True, self.me)
        w = self.watch()
        engine.switch(self.site, False)
        engine.save(w, {"ok": True, "status": 200, "reason": "", "url": HOME}, NOW)
        self.assertEqual((self.watch().on, self.watch().state), (False, ""))

    def test_one_run_at_a_time(self):
        fd = engine.service.lock(engine.service.site_lock("uptime", "all"))
        try:
            self.assertIn("already running", self.run_all())
            # someone just turned it on
            engine.switch(self.site, True, self.me)
            self.meanwhile = lambda: os.close(fd)
            self.assertIn("1 checked", self.run_all(0, "--site", D))
        finally:
            if self.watch().checked is None:
                os.close(fd)

    def test_how_many_checks_answered(self):
        self.assertEqual(engine.tally(self.site, NOW), {"checks": 0, "answered": 0})
        for ago, checks, answered in ((0, 3, 3), (1, 6, 4), (29, 6, 6), (30, 6, 0)):
            WatchDay.objects.create(site=self.site, day=(NOW - ago * DAY).date(), checks=checks, answered=answered)
        self.assertEqual(engine.tally(self.site, NOW), {"checks": 15, "answered": 13})
        engine.tidy(NOW + 380 * DAY)
        self.assertEqual(WatchDay.objects.count(), 2)

    def test_how_long(self):
        for minutes, text in ((0, "1 minute"), (94, "94 minutes"), (120, "2 hours"), (151, "2 hours 31 minutes"), (60 * 20 + 40, "21 hours"), (60 * 50, "2 days")):
            self.assertEqual(mails.lasted(NOW, NOW + minutes * MINUTE), text)


class ApiTests(LoginMixin, Base):
    def setUp(self):
        super().setUp()
        self.log_in_as("guest@example.com")
        self.guest = User.objects.get(username="guest@example.com")
        self.site.bing_conn = BingConnection.objects.create(owner=self.guest, secret="x")
        self.site.save()

    def call(self, data=None):
        url = f"/api/s/{D}/uptime/"
        r = self.client.get(url) if data is None else self.client.put(url, json.dumps(data), content_type="application/json")
        return r.status_code, r.json()

    def test_whole_way(self):
        code, r = self.call()
        self.assertEqual((code, r["on"], r["emails"], r["outages"]["total"], Watch.objects.count()), (200, False, False, 0, 0))
        r = self.call({"on": True})[1]
        self.assertEqual((r["on"], r["emails"], r["state"], r["checked"]), (True, True, "", None))
        self.run_all()
        self.now += 90 * MINUTE
        r = self.call()[1]
        self.assertEqual((r["state"], r["pace"], r["late"], r["tally"]), ("up", "every 4 hours", False, {"checks": 1, "answered": 1}))
        self.assertEqual((r["certificate"]["days"], r["domain"]["days"], r["domain"]["name"]), (60, 158, D))
        self.now += 4 * HOUR
        self.assertTrue(self.call()[1]["late"])
        self.lost()
        self.run_all()
        r = self.call()[1]
        self.assertEqual((r["state"], r["pace"], r["late"], r["tally"]["answered"]), ("down", "every 15 minutes", False, 1))
        self.assertEqual((r["reason"], r["outages"]["rows"][0]["lasted"], r["outages"]["rows"][0]["end"]), (look.NO_CONNECTION, "4 minutes", None))
        self.assertEqual(outbox.outbox[0].to, ["guest@example.com"])
        self.assertEqual(self.call({"emails": False})[1]["emails"], False)
        self.assertEqual(self.call({"on": False})[1]["on"], False)

    def test_emails_when_all_were_off(self):
        self.call({"on": True, "emails": False})
        EmailPref.objects.create(user=self.guest, mode="none")
        self.assertTrue(self.call()[1]["email"]["none"])
        r = self.call({"emails": True})[1]
        pref = EmailPref.objects.get(user=self.guest)
        self.assertEqual((r["emails"], r["email"]["none"], pref.wants("drop_alerts"), pref.wants("weekly_indexing")), (True, False, False, False))
        self.assertEqual((page_alerts.wants(self.guest), tasks.wants(self.guest), mails.allowed(self.guest)), (False, False, True))

    def test_the_switch_in_account(self):
        put = lambda url, data: self.client.put(url, json.dumps(data), content_type="application/json").json()  # noqa: E731
        self.assertIs(self.client.get("/api/email/prefs/").json()["site_checks"], True)
        self.assertIs(put("/api/email/prefs/", {"mode": "custom", "site_checks": False})["site_checks"], False)
        self.assertFalse(mails.allowed(self.guest))
        # the others stay as they were
        self.call({"on": True})
        self.call({"emails": True})
        self.assertEqual((mails.allowed(self.guest), page_alerts.wants(self.guest), tasks.wants(self.guest)), (True, True, True))
        # all others off on Alerts
        put("/api/email/prefs/", {"mode": "custom", "tasks": False})
        put(f"/api/s/{D}/alerts/", {"email": {"weekly": False, "drops": False, "pages": False}})
        self.assertEqual((EmailPref.objects.get(user=self.guest).mode, mails.allowed(self.guest)), ("custom", True))
        self.assertEqual(self.client.put("/api/email/prefs/", '{"site_checks": 1}', content_type="application/json").status_code, 400)
        html = self.client.get("/api/email/preview/site_checks/").content.decode()
        self.assertIn("example.com is down", html)
        self.assertIn("Preview. This email was not sent.", html)

    def test_bad_input_and_people_who_may_only_look(self):
        self.assertEqual((self.call({"on": "yes"})[0], self.call({"emails": 1})[0]), (400, 400))
        with mock.patch("tracker.access.can_edit", return_value=False):
            self.assertEqual((self.call({"on": True})[0], self.call()[1]["can_edit"]), (403, False))
            self.assertEqual(self.call({"emails": True})[1]["emails"], True, "their own choice")
        with mock.patch("dash.api.uptime.too_many", return_value=True):
            self.assertEqual(self.call({"on": True})[0], 429)
        self.assertFalse(Watch.objects.filter(on=True).exists())

    def test_card_is_on_alerts_and_settings_only(self):
        for path, there in (("alerts/", True), ("settings/", True), ("settings/brand/", False), ("today/", False)):
            self.assertEqual('id="upt"' in self.client.get(f"/{D}/{path}").content.decode(), there, path)
        self.assertNotIn('id="upt"', self.client.get("/alerts/").content.decode())

    def test_in_the_download_and_gone_with_the_site(self):
        self.call({"on": True})
        self.lost()
        self.run_all()
        WatchPerson.objects.create(user=self.me, site=self.site)
        with tempfile.TemporaryDirectory() as folder, override_settings(EXPORT_DIR=Path(folder)):
            name, _ = exports.build(DataExport(user=self.guest))
            with zipfile.ZipFile(Path(folder) / name) as zf:
                read = {n: list(csv.DictReader(io.StringIO(zf.read(f"sites/{D}/{n}.csv").decode()))) for n in ("watch", "watch_day", "watch_event", "watch_mail", "watch_person")}
        self.assertEqual((read["watch"][0]["state"], read["watch_event"][0]["reason"]), ("down", look.NO_CONNECTION))
        self.assertEqual((read["watch_day"][0]["checks"], read["watch_day"][0]["answered"]), ("1", "0"))
        self.assertEqual((len(read["watch_mail"]), len(read["watch_person"])), (1, 1), "nobody else's choice")
        self.site.delete()
        self.assertEqual([m.objects.count() for m in (Watch, WatchDay, WatchEvent, WatchMail, WatchPerson)], [0, 0, 0, 0, 0])

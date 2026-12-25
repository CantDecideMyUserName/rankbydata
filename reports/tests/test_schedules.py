import io
import re
from datetime import UTC, date, datetime, timedelta
from unittest import mock

from django.core import mail as outbox
from django.core.management import call_command
from django.test import override_settings

from reports import schedules
from reports.models import ReportDelivery, ReportHold, ReportReader, ReportSchedule
from tracker.analytics.dates import last_full_day
from tracker.models import GscSiteDay
from tracker.tests.test_share import seed

from .base import SHOP, TEA, Base, picture

ON = {"EMAIL_HOST": "mail.example", "DEFAULT_FROM_EMAIL": "Rank by Data <hello@rankbydata.example>",
      "REPORTS_FROM_EMAIL": "reports@send.example"}
ANNA, BEN = "anna@client.example", "ben@client.example"


class DayTests(Base):
    def test_due_days(self):
        def on(every, day, *when):
            return schedules.due(every, day, date(*when)).isoformat()

        self.assertEqual(on("weekly", 0, 2026, 12, 21), "2026-12-21")
        self.assertEqual(on("weekly", 0, 2026, 12, 27), "2026-12-21")
        self.assertEqual(on("weekly", 6, 2026, 12, 26), "2026-12-20")
        self.assertEqual(on("monthly", 1, 2026, 12, 1), "2026-12-01")
        self.assertEqual(on("monthly", 15, 2026, 12, 14), "2026-11-15")
        # the 31st is the last day
        self.assertEqual(on("monthly", 31, 2027, 2, 28), "2027-02-28")
        self.assertEqual(on("monthly", 31, 2027, 3, 1), "2027-02-28")
        self.assertEqual(on("monthly", 30, 2027, 2, 27), "2027-01-30")

    def test_whole_periods_end(self):
        self.assertEqual(schedules.wanted_end("lw", date(2026, 12, 23)), date(2026, 12, 20))
        self.assertEqual(schedules.wanted_end("lm", date(2026, 12, 1)), date(2026, 11, 30))
        self.assertEqual(schedules.wanted_end("lq", date(2026, 12, 1)), date(2026, 9, 30))


@override_settings(**ON)
class SendTests(Base):
    def setUp(self):
        super().setUp()
        self.through = last_full_day(self.shop)
        # a Tuesday
        self.day = self.through + timedelta(days=4)
        self.now = datetime(self.day.year, self.day.month, self.day.day, 6, tzinfo=UTC) - timedelta(days=1)
        clock = mock.patch("django.utils.timezone.now", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        for client, user in ((self.client, self.pat), (self.sams, self.sam)):
            client.force_login(user)
        self.url = f"/api/s/{SHOP}/report-emails/"

    def form(self, **over):
        return {"every": "weekly", "day": self.day.weekday(), "range": "28d", "cmp": "prev", "emails": [ANNA, BEN],
                "options": {"show": ["queries", "pages"], "notes": False, "fixed": False}, **over}

    def make(self, **over):
        r = self.send("post", self.url, self.form(**over))
        self.assertEqual(r.status_code, 201, r.content)
        return ReportSchedule.objects.get(pk=r.json()["report"]["id"])

    def run_at(self, days=0, hours=0):
        self.now += timedelta(days=days, hours=hours)
        outbox.outbox.clear()
        out = io.StringIO()
        call_command("send_reports", stdout=out)
        self.said = out.getvalue()
        return outbox.outbox

    def more(self, days):
        GscSiteDay.objects.bulk_create([GscSiteDay(site=self.shop, date=self.through + timedelta(days=n), clicks=40,
                                                   impressions=900, position=8.0) for n in range(1, days + 1)])

    def links(self, message):
        return [re.search(rf"https://app\.example(/share/[^/\s]+/{end})\s", message.body)[1] for end in ("", "stop/")]

    def test_one_email_each_with_the_numbers(self):
        self.design(logo=self.as_logo(picture()))
        self.make(message="Hi <Anna>")
        self.assertEqual(self.run_at(), [])
        sent = list(self.run_at(days=1))
        self.assertEqual(sorted(m.to for m in sent), [[ANNA], [BEN]])
        message = next(m for m in sent if m.to == [ANNA])
        self.assertEqual(message.from_email, "Northway <reports@send.example>")
        self.assertEqual(message.reply_to, ["pat@mail.example"])
        root, stop = self.links(message)
        page = self.anon.get(f"{root}api/s/{SHOP}/chart/").json()
        clicks = page["totals"]["cur"]["clicks"]
        self.assertIn(f"Clicks: {clicks:,}", message.body)
        self.assertEqual(message.extra_headers["List-Unsubscribe"], f"<https://app.example{stop}>")
        self.assertEqual(message.extra_headers["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")
        html = message.alternatives[0].content
        self.assertIn("Hi &lt;Anna&gt;", html)
        self.assertIn('src="cid:logo"', html)
        raw = message.message().as_bytes()
        self.assertIn(b"Content-ID: <logo>", raw)
        self.assertRegex(raw.decode(), r'filename="?shop\.example\.co\.uk-[\d-]+-to-[\d-]+\.pdf')
        name, data, _ = next(a for a in message.attachments if isinstance(a, tuple))
        self.assertTrue(data.startswith(b"%PDF"))
        for text in (message.subject, message.body, html):
            self.assertNotIn("rank by data", text.lower())
            self.assertNotIn(BEN, text)
        # the page shows the same days later
        GscSiteDay.objects.filter(site=self.shop, date=self.through).update(date=self.through + timedelta(days=1))
        self.assertEqual(self.anon.get(f"{root}api/s/{SHOP}/meta/").json()["range"]["end"], self.through.isoformat())
        self.assertEqual(self.anon.get(f"{root}report.pdf")["Content-Type"], "application/pdf")

    def test_never_twice(self):
        schedule = self.make()
        self.assertEqual(len(self.run_at(days=1)), 2)
        for hours in (0, 1, 5, 30):
            self.assertEqual(self.run_at(hours=hours), [], hours)
        # a later day in the same week
        friday = self.send("patch", f"{self.url}{schedule.pk}/", self.form(day=4)).json()["report"]
        self.assertEqual(friday["next"], (self.day + timedelta(days=10)).isoformat())
        self.assertEqual(self.run_at(days=2), [])
        self.assertEqual(ReportDelivery.objects.count(), 2)

    def test_two_runs_at_once(self):
        self.make(emails=[ANNA])
        self.run_at()
        real = schedules.letters.Letter.send

        def other_run_first(letter, *args, **kwargs):
            schedules.run()
            return real(letter, *args, **kwargs)

        with mock.patch.object(schedules.letters.Letter, "send", other_run_first):
            self.assertEqual(len(self.run_at(days=1)), 1)

    def test_a_failed_send_is_tried_again(self):
        self.make()
        real = outbox.EmailMultiAlternatives.send
        down = {ANNA}

        def send(message, *args, **kwargs):
            if message.to[0] in down:
                raise ConnectionError("password in here")
            return real(message, *args, **kwargs)

        with mock.patch.object(outbox.EmailMultiAlternatives, "send", send):
            self.assertEqual([m.to for m in self.run_at(days=1)], [[BEN]])
            self.assertIn("1 sent, 1 not sent", self.said)
            row = ReportDelivery.objects.get(reader__email=ANNA)
            self.assertEqual((row.note, row.tries, row.claimed_at), ("failed: ConnectionError", 1, None))
            self.assertEqual(self.send("get", self.url).json()["reports"][0]["last"]["rows"][0]["state"], "retry")
            down.clear()
            self.assertEqual(self.run_at(hours=.1), [])
            self.assertEqual([m.to for m in self.run_at(hours=1)], [[ANNA]])
            self.assertEqual(self.run_at(hours=9), [])

    def test_stopped_in_the_middle_is_not_sent_again(self):
        self.make(emails=[ANNA])
        with mock.patch.object(schedules.letters.Letter, "send", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_at(days=1)
        for _ in range(4):
            self.assertEqual(self.run_at(hours=12), [])
        self.assertEqual(self.client.get(self.url).json()["reports"][0]["last"]["rows"][0]["state"], "unsure")

    def test_gives_up_in_the_end(self):
        self.make(emails=[ANNA])
        with mock.patch.object(outbox.EmailMultiAlternatives, "send", side_effect=OSError):
            self.run_at(days=1)
            for _ in range(60):
                self.run_at(hours=3)
        self.assertLessEqual(ReportDelivery.objects.order_by("pk").first().tries, schedules.TRIES)
        self.assertEqual(schedules.state_of(ReportDelivery.objects.order_by("pk").first()), "failed")

    def test_waits_for_late_numbers(self):
        monday = self.through + timedelta(days=7 - self.through.weekday())
        self.now = datetime(monday.year, monday.month, monday.day, 6, tzinfo=UTC)
        self.make(day=0, range="lw", emails=[ANNA])
        self.assertEqual(self.run_at(), [])
        self.assertIn("waiting for numbers", self.said)
        self.assertEqual(self.client.get(self.url).json()["reports"][0]["waiting"], "late")
        self.more(7)
        self.now += timedelta(days=2)
        message, = self.run_at()
        sunday = monday - timedelta(days=1)
        self.assertEqual(ReportDelivery.objects.get().end, sunday)

    def test_nothing_for_days_before_it_was_made(self):
        self.now += timedelta(days=3)
        self.make()
        self.assertEqual(self.run_at(), [])
        self.assertEqual(ReportDelivery.objects.count(), 0)

    def test_off_or_no_access(self):
        schedule = self.make()
        self.now += timedelta(days=1)
        ReportSchedule.objects.update(on=False)
        self.assertEqual(self.run_at(), [])
        ReportSchedule.objects.update(on=True, created_by=self.sam)
        self.assertEqual(self.run_at(), [])
        ReportSchedule.objects.update(created_by=self.pat)
        with override_settings(EMAIL_HOST=""):
            self.assertEqual(self.run_at(), [])
            self.assertIn("Email is not set up", self.said)
        with override_settings(SITE_URL=""):
            self.assertEqual(self.run_at(), [])
        self.assertEqual(ReportDelivery.objects.count(), 0)
        self.assertEqual(len(self.run_at()), 2, schedule)

    def test_preview_keeps_nothing(self):
        self.make()
        out = io.StringIO()
        call_command("send_reports", "--preview", "--today", self.day.isoformat(), stdout=out)
        self.assertIn(f"To: {ANNA}", out.getvalue())
        self.assertEqual((ReportDelivery.objects.count(), outbox.outbox), (0, []))

    def say(self, schedule, do="send", client=None, **over):
        hold = ReportHold.objects.filter(schedule=schedule).order_by("-period").first()
        data = {"do": do, "period": hold and hold.period.isoformat(), **over}
        with mock.patch.object(schedules.service, "spawn") as spawn:
            r = self.send("post", f"{self.url}{schedule.pk}/answer/", data, client or self.client)
        self.spawned = [c.args[0] for c in spawn.call_args_list]
        return r

    def test_waits_for_an_ok(self):
        schedule = self.make(ask=True, message="Usual words")
        ask, = self.run_at(days=1)
        self.assertEqual((ask.to, ReportDelivery.objects.count()), (["pat@mail.example"], 0))
        self.assertIn("Ready for your OK", ask.subject)
        page = re.search(r"https://app\.example(/\S+)", ask.body)[1]
        self.assertEqual(page, f"/{SHOP}/settings/sharing/?tab=emails&r={schedule.pk}")
        # the link alone opens nothing
        login = self.anon.get(page)
        self.assertEqual(login.status_code, 302)
        self.assertIn("login", login["Location"])
        self.assertEqual(self.sams.get(page).status_code, 404)
        self.assertEqual(self.client.get(page).status_code, 200)
        listed = self.client.get(self.url).json()["reports"][0]
        self.assertEqual((listed["held"]["people"], listed["held"]["until"]),
                         (2, (self.day + timedelta(days=5)).isoformat()))
        root = listed["held"]["open"].replace("https://app.example", "")
        self.assertEqual(self.anon.get(root).status_code, 200)
        look = self.say(schedule, "look", note="Good <month>").json()
        self.assertLess(look["html"].index("Good &lt;month&gt;"), look["html"].index("Usual words"))
        self.assertEqual(self.run_at(hours=1), [])
        r = self.say(schedule, note="Good month")
        self.assertEqual((r.status_code, r.json()["report"]["held"]), (200, None))
        self.assertEqual(self.spawned, [["send_reports", "--site", SHOP]])
        sent = list(self.run_at())
        self.assertEqual(sorted(m.to for m in sent), [[ANNA], [BEN]])
        self.assertLess(sent[0].body.index("Good month"), sent[0].body.index("Usual words"))
        # never twice, whatever is pressed
        self.assertEqual(self.say(schedule).status_code, 409)
        for _ in range(8):
            self.assertEqual(self.run_at(hours=20), [])
        self.assertEqual(ReportDelivery.objects.count(), 2)

    def test_no_answer_one_reminder(self):
        schedule = self.make(ask=True)
        got = [m for m in self.run_at(days=1)]
        for _ in range(6 * 8):
            got += self.run_at(hours=3)
        self.assertEqual([m.to for m in got], [["pat@mail.example"]] * 2)
        self.assertIn("Still waiting for your OK", got[1].subject)
        self.assertEqual(ReportDelivery.objects.count(), 0)
        self.assertEqual(self.say(schedule).status_code, 409)
        listed = self.client.get(self.url).json()["reports"][0]
        self.assertEqual((listed["held"], listed["closed"]["state"]), (None, "no_answer"))
        # turning it off sends nothing old
        self.send("patch", f"{self.url}{schedule.pk}/", self.form(ask=False))
        self.assertEqual(self.run_at(), [])

    def test_skip_and_no_ok_for_others(self):
        schedule = self.make(ask=True)
        self.run_at(days=1)
        for do in ("look", "send", "skip"):
            self.assertEqual(self.say(schedule, do, self.sams).status_code, 404)
            self.assertIn(self.say(schedule, do, self.anon).status_code, (401, 403))
            with mock.patch("dash.api.report_emails.can_edit", return_value=False):
                self.assertEqual(self.say(schedule, do).status_code, 403)
                self.assertNotIn("open", self.client.get(self.url).json()["reports"][0]["held"])
        for over in ({"do": "yes"}, {"note": "x" * 601}, {"note": 5}):
            self.assertEqual(self.say(schedule, **over).status_code, 400, over)
        self.assertEqual(self.say(schedule, period="2020-01-06").status_code, 409)
        self.assertEqual(self.say(schedule, "skip").status_code, 200)
        self.assertEqual((self.spawned, self.say(schedule).status_code), ([], 409))
        for _ in range(8):
            self.assertEqual(self.run_at(hours=20), [])
        self.assertEqual(self.client.get(self.url).json()["reports"][0]["closed"]["state"], "skipped")
        # the next week asks again
        self.more(7)
        self.assertEqual([m.to for m in self.run_at(hours=8)], [["pat@mail.example"]])

    def test_switching_the_ok_off_does_not_send_a_waiting_one(self):
        schedule = self.make(ask=True)
        self.run_at(days=1)
        self.send("patch", f"{self.url}{schedule.pk}/", self.form(ask=False))
        self.assertEqual(self.run_at(hours=1), [])
        self.assertEqual(self.say(schedule).status_code, 200)
        self.assertEqual(len(self.run_at()), 2)

    def test_the_ok_email_is_tried_again_and_never_doubled(self):
        self.make(ask=True)
        with mock.patch.object(outbox.EmailMultiAlternatives, "send", side_effect=OSError):
            self.assertEqual(self.run_at(days=1), [])
        self.assertIn("email not sent", self.said)
        self.assertEqual(self.run_at(hours=.1), [])
        real = schedules.holds.mail.send

        def other_run_first(*args, **kwargs):
            schedules.run()
            return real(*args, **kwargs)

        with mock.patch.object(schedules.holds.mail, "send", other_run_first):
            self.assertEqual(len(self.run_at(hours=1)), 1)

    def test_a_person_taken_off_is_not_mailed(self):
        schedule = self.make()
        with mock.patch.object(outbox.EmailMultiAlternatives, "send", side_effect=OSError):
            self.run_at(days=1)
        self.send("patch", f"{self.url}{schedule.pk}/", self.form(emails=[BEN]))
        self.assertEqual([m.to for m in self.run_at(hours=1)], [[BEN]])

    def test_unsubscribe(self):
        self.make()
        message = next(m for m in self.run_at(days=1) if m.to == [ANNA])
        stop = self.links(message)[1]
        # opening the link changes nothing
        page = self.anon.get(stop)
        self.assertContains(page, ANNA)
        self.assertEqual(page["X-Frame-Options"], "DENY")
        self.assertIsNone(ReportReader.objects.get(email=ANNA).stopped_at)
        self.assertContains(self.anon.post(stop, {"List-Unsubscribe": "One-Click"}), "The emails are stopped")
        self.more(7)
        self.assertEqual([m.to for m in self.run_at(days=7)], [[BEN]])
        listed = self.client.get(self.url).json()["reports"][0]
        self.assertEqual(listed["stopped"], [ANNA])
        # the person cannot undo it
        self.send("patch", f"{self.url}{listed['id']}/", self.form(emails=[BEN]))
        self.send("patch", f"{self.url}{listed['id']}/", self.form())
        self.assertIsNotNone(ReportReader.objects.get(email=ANNA).stopped_at)
        self.assertContains(self.anon.post(stop, {"again": "1"}), "You get the reports again")
        self.assertIsNone(ReportReader.objects.get(email=ANNA).stopped_at)
        for wrong in ("x" * 32, stop.split("/")[2][:-1] + "!", self.links(message)[0].split("/")[2]):
            self.assertEqual(self.anon.post(f"/share/{wrong}/stop/").status_code, 404)

    def test_a_site_owner_has_a_daily_limit(self):
        with mock.patch.object(schedules, "A_DAY", 3):
            first = self.make(emails=[ANNA, "gone@client.example"])
            second = self.make(emails=[BEN, "cat@client.example"])
            self.assertEqual(len(self.run_at(days=1)), 3)
            self.assertIn("1 sent, 1 over the daily limit", self.said)
            listed = {r["id"]: r["last"]["rows"] for r in self.client.get(self.url).json()["reports"]}
            self.assertEqual([r["state"] for r in listed[second.pk]], ["sent", "full"])
            self.assertEqual(ReportDelivery.objects.get(reader__email="cat@client.example").tries, 0)
            # deleting does not start it over
            self.send("delete", f"{self.url}{first.pk}/")
            again = self.make(emails=["dan@client.example"])
            self.assertEqual(self.run_at(hours=1), [])
            r = self.send("post", f"{self.url}test/", self.form())
            self.assertEqual(r.status_code, 429)
            self.assertIn("Try again tomorrow", r.json()["error"]["message"])
            self.assertEqual({m.to[0] for m in self.run_at(days=1)}, {"cat@client.example", "dan@client.example"})
            self.assertEqual(schedules.state_of(again.deliveries.get()), "sent")

    def test_another_owner_is_not_held_up(self):
        seed(self.tea)
        with mock.patch.object(schedules, "A_DAY", 1):
            self.make()
            r = self.send("post", f"/api/s/{TEA}/report-emails/", self.form(emails=["eve@client.example"]), self.sams)
            self.assertEqual(r.status_code, 201)
            self.assertEqual([m.to[0] for m in self.run_at(days=1)], [ANNA, "eve@client.example"])

    def test_the_whole_server_has_a_daily_limit(self):
        seed(self.tea)
        self.make(emails=[ANNA])
        self.send("post", f"/api/s/{TEA}/report-emails/", self.form(emails=["eve@client.example"]), self.sams)
        with override_settings(REPORT_MAILS_A_DAY=1):
            self.assertEqual([m.to for m in self.run_at(days=1)], [[ANNA]])
            self.assertEqual([m.to[0] for m in self.run_at(days=1)], ["eve@client.example"])

    def test_test_emails_count(self):
        with mock.patch.object(schedules, "A_DAY", 1):
            self.assertEqual(self.send("post", f"{self.url}test/", self.form()).status_code, 200)
            self.assertEqual(self.send("post", f"{self.url}test/", self.form()).status_code, 429)
            self.make(emails=[ANNA])
            self.assertEqual(self.run_at(), [])

    def test_a_limit_every_day_ends_in_words(self):
        self.make(emails=[ANNA])
        with mock.patch.object(schedules, "A_DAY", 0):
            self.assertEqual(self.run_at(days=1), [])
            self.now += schedules.WAIT + timedelta(hours=1)
            self.assertEqual(self.run_at(), [])
        self.assertEqual(self.client.get(self.url).json()["reports"][0]["last"]["rows"][0]["state"], "skipped")

    def test_old_links_end_with_the_emails(self):
        schedule = self.make()
        # keeps her on this site
        self.make(emails=[ANNA], range="7d")
        self.run_at(days=1)
        one = f"{self.url}{schedule.pk}/"
        row = ReportDelivery.objects.get(schedule=schedule, reader__email=ANNA)
        root = f"/share/{schedules.token_of(row)}/"
        paths = (root, f"{root}api/s/{SHOP}/chart/", f"{root}report.pdf")

        def said():
            return {self.anon.get(p).status_code for p in paths}

        self.assertEqual(said(), {200})
        self.send("patch", one, self.form(on=False))
        self.assertEqual(said(), {404})
        self.send("patch", one, self.form())
        self.assertEqual(said(), {200})
        self.anon.post(f"/share/{row.reader.secret}/stop/")
        self.assertEqual(said(), {404})
        self.anon.post(f"/share/{row.reader.secret}/stop/", {"again": "1"})
        self.assertEqual(said(), {200})
        self.send("patch", one, self.form(emails=[BEN]))
        self.assertTrue(ReportReader.objects.filter(email=ANNA).exists())
        self.assertEqual(said(), {404})

    def test_fixed_dates_stay_in_an_email_link(self):
        self.make(emails=[ANNA], options={"show": ["queries"], "notes": False, "fixed": True})
        root = self.links(self.run_at(days=1)[0])[0]
        self.more(3)
        new = (self.through + timedelta(days=3)).isoformat()
        for ask in ("range=7d", f"range=custom&start={new}&end={new}", "cmp=yoy"):
            meta = self.anon.get(f"{root}api/s/{SHOP}/meta/?{ask}").json()
            self.assertEqual(meta["range"]["end"], self.through.isoformat(), ask)
            self.assertEqual(meta["range"]["days"], 28, ask)

    def test_the_link_in_an_email(self):
        schedule = self.make()
        root = self.links(self.run_at(days=1)[0])[0]
        self.assertEqual(self.anon.get(root).status_code, 200)
        # cards that are off stay off
        self.assertEqual(self.anon.get(f"{root}api/s/{SHOP}/countries/").status_code, 404)
        self.assertEqual(self.anon.get(f"{root}api/s/{TEA}/chart/").status_code, 404)
        kind, pk, sign = root.split("/")[2].split("-")
        other = ReportDelivery.objects.exclude(pk=pk).get()
        for bad in (f"mail-{other.pk}-{sign}", f"mail-{pk}-{sign[:-1]}x", f"mail-{pk}-", f"mail-x-{sign}", "mail--", "test-x"):
            self.assertEqual(self.anon.get(f"/share/{bad}/").status_code, 404, bad)
        self.pat.is_active = False
        self.pat.save()
        self.assertEqual(self.anon.get(root).status_code, 404)
        self.pat.is_active = True
        self.pat.save()
        self.now += timedelta(days=schedules.LINK_DAYS + 1)
        self.assertEqual(self.anon.get(root).status_code, 404)
        self.now -= timedelta(days=schedules.LINK_DAYS + 1)
        self.assertEqual(self.anon.get(root).status_code, 200)
        self.client.force_login(self.pat)
        self.assertEqual(self.send("delete", f"{self.url}{schedule.pk}/").status_code, 200)
        self.assertEqual(self.anon.get(root).status_code, 404)
        self.assertFalse(ReportReader.objects.exists())


@override_settings(**ON)
class ApiTests(Base):
    def setUp(self):
        super().setUp()
        self.url = f"/api/s/{SHOP}/report-emails/"
        self.data = {"every": "monthly", "day": 1, "range": "lm", "cmp": "yoy", "emails": [ANNA, f" {ANNA.upper()} "],
                     "options": {}, "subject": "Monthly\nnumbers"}

    def test_make_change_delete(self):
        r = self.send("post", self.url, self.data)
        row = r.json()["report"]
        self.assertEqual((r.status_code, row["emails"], row["range"], row["cmp"], row["subject"]),
                         (201, [ANNA], "lm", "yoy", "Monthly numbers"))
        self.assertNotIn(ReportReader.objects.get().secret, r.content.decode() + self.client.get(self.url).content.decode())
        r = self.send("patch", f"{self.url}{row['id']}/", {**self.data, "emails": [BEN], "on": False})
        self.assertEqual((r.json()["report"]["emails"], r.json()["report"]["next"]), ([BEN], None))
        self.assertEqual(list(ReportReader.objects.values_list("email", flat=True)), [BEN])
        self.assertEqual(self.send("delete", f"{self.url}{row['id']}/").status_code, 200)
        self.assertFalse(ReportSchedule.objects.exists() or ReportReader.objects.exists())

    def test_what_is_refused(self):
        for over in ({"emails": []}, {"emails": ["nobody"]}, {"emails": f"{ANNA}"}, {"day": 0}, {"day": 32}, {"day": True},
                     {"every": "daily"}, {"range": "custom"}, {"cmp": "custom"}, {"subject": "x" * 121},
                     {"emails": [f"p{n}@client.example" for n in range(21)]}, {"attach": "yes"}, {"ask": 1},
                     {"emails": [f"{ANNA}\nBcc: x@y.example"]}, {"subject": "Log in at paypal.example"},
                     {"subject": "Write to help@pay.example"}, {"subject": "https://evil"}):
            self.assertEqual(self.send("post", self.url, {**self.data, **over}).status_code, 400, over)
        self.assertFalse(ReportSchedule.objects.exists())

    def test_other_people(self):
        pk = self.send("post", self.url, self.data).json()["report"]["id"]
        theirs = f"/api/s/{TEA}/report-emails/"
        for method, path in (("get", self.url), ("post", self.url), ("patch", f"{self.url}{pk}/"), ("delete", f"{self.url}{pk}/"),
                             ("patch", f"{theirs}{pk}/"), ("delete", f"{theirs}{pk}/"), ("post", f"{self.url}preview/"),
                             ("post", f"{self.url}test/"), ("post", f"{self.url}{pk}/answer/"), ("post", f"{theirs}{pk}/answer/")):
            self.assertEqual(self.send(method, path, self.data, self.sams).status_code, 404, (method, path))
        self.assertEqual(ReportSchedule.objects.count(), 1)

    def test_people_who_only_look(self):
        self.send("post", self.url, self.data)
        pk = ReportSchedule.objects.get().pk
        with mock.patch("reports.common.can_edit", return_value=False), mock.patch(
                "dash.api.report_emails.can_edit", return_value=False):
            r = self.client.get(self.url)
            self.assertNotIn(ANNA, r.content.decode())
            self.assertEqual(r.json()["reports"][0]["people"], 1)
            for method, path in (("post", self.url), ("patch", f"{self.url}{pk}/"), ("delete", f"{self.url}{pk}/"),
                                 ("post", f"{self.url}test/")):
                self.assertEqual(self.send(method, path, self.data).status_code, 403, (method, path))

    def test_a_test_goes_to_me_only(self):
        r = self.send("post", f"{self.url}test/", self.data)
        self.assertEqual((r.status_code, r.json()["to"]), (200, "pat@mail.example"))
        message, = outbox.outbox
        self.assertEqual((message.to, message.cc, message.bcc), (["pat@mail.example"], [], []))
        self.assertTrue(message.subject.startswith("Test: "))
        self.assertNotIn("List-Unsubscribe", message.extra_headers)
        root = re.search(r"https://app\.example(/share/test-[^/\s]+/)", message.body)[1]
        self.assertEqual(self.anon.get(root).status_code, 200)
        self.assertEqual(self.anon.get(f"/share/{root.split('/')[2][:-2]}xx/").status_code, 404)
        self.assertFalse(ReportSchedule.objects.exists() or ReportDelivery.objects.exists())
        for _ in range(9):
            self.send("post", f"{self.url}test/", self.data)
        self.assertEqual(self.send("post", f"{self.url}test/", self.data).status_code, 429)
        self.assertEqual(len(outbox.outbox), 10)

    def test_a_site_name_is_no_way_round(self):
        self.shop.name = "Log in at paypal.example now"
        self.shop.save()
        r = self.send("post", f"{self.url}preview/", {**self.data, "subject": ""}).json()
        self.assertTrue(r["subject"].startswith(f"{SHOP}: search results"), r["subject"])

    def test_preview_sends_nothing(self):
        self.design()
        r = self.send("post", f"{self.url}preview/", {**self.data, "message": "Hello <b>", "emails": []}).json()
        self.assertEqual((r["from"], r["subject"]), ("Northway", "Monthly numbers"))
        self.assertIn("Hello &lt;b&gt;", r["html"])
        self.assertEqual(outbox.outbox, [])

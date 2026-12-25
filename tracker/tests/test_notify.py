import io
import re
import smtplib
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail as djmail
from django.core.mail import get_connection
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from tracker.models import (
    AlertEvent, AlertSetting, ContentGroup, EmailPref, GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay,
    IndexSetting, Keyword, Site, TopicCluster,
)
from tracker.notify import alerts, mail, weekly

DOMAIN = "mypassdesk.example"
T = date(2026, 11, 13)
ON = {"EMAIL_HOST": "smtp.example.com", "DEFAULT_FROM_EMAIL": "rt@example.com", "SITE_URL": ""}
OFF = {"EMAIL_HOST": "", "DEFAULT_FROM_EMAIL": "", "SITE_URL": ""}
LOCMEM = "django.core.mail.backends.locmem.EmailBackend"


def daily(model, site, start, end, value, **fields):
    d = start
    while d <= end:
        model.objects.create(site=site, date=d, **{k: v(d) if callable(v) else v for k, v in fields.items()},
                             **value(d))
        d += timedelta(days=1)


def split(prev, cur, through=T):
    cut = through - timedelta(days=6)
    return lambda d: prev if d < cut else cur


class Base(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="Trail Pass", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}")
        self.user = User.objects.create_user("tester", email="t@example.com", password="pw-test-123", is_staff=True)
        self.client.force_login(self.user)

    def site_days(self, prev, cur, site=None, start=None, end=T):
        f = split(prev, cur, end)
        daily(GscSiteDay, site or self.site, start or end - timedelta(days=13), end,
              lambda d: {"clicks": f(d), "impressions": f(d) * 10, "position": 5.0})

    def flat(self):
        if not GscSiteDay.objects.filter(site=self.site).exists():
            self.site_days(10, 10)

    def setting(self, site=None, **kw):
        return AlertSetting.objects.create(user=self.user, site=site or self.site, enabled=True, **kw)


class MailTests(TestCase):
    @override_settings(**OFF)
    def test_not_configured(self):
        self.assertEqual(mail.send(["a@example.com"], "s", "t"), {"sent": False, "note": "not_configured"})
        self.assertEqual(len(djmail.outbox), 0)

    @override_settings(**ON)
    def test_sends_with_html(self):
        r = mail.send(["a@example.com"], "Hello", "text", "<p>html</p>")
        self.assertEqual(r, {"sent": True, "note": ""})
        msg = djmail.outbox[0]
        self.assertEqual(msg.from_email, "Rank by Data <rt@example.com>")
        self.assertEqual(msg.alternatives[0][1], "text/html")

    @override_settings(**ON)
    def test_no_address(self):
        self.assertEqual(mail.send(["", None], "s", "t")["note"], "no_address")

    @override_settings(**ON)
    def test_failure_hides_message(self):
        err = smtplib.SMTPAuthenticationError(535, b"bad password hunter2")
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=err):
            r = mail.send(["a@example.com"], "s", "t")
        self.assertEqual(r, {"sent": False, "note": "failed: SMTPAuthenticationError"})

    @override_settings(**OFF)
    def test_explicit_connection_bypasses_setup(self):
        r = mail.send(["a@example.com"], "s", "t", connection=get_connection(LOCMEM))
        self.assertTrue(r["sent"])
        self.assertEqual(len(djmail.outbox), 1)


class RuleTests(Base):
    def test_site_drop_fires(self):
        self.site_days(50, 20)
        events = alerts.check_site(self.setting())
        self.assertEqual(len(events), 1)
        e = events[0]
        self.assertEqual((e.kind, e.metric, e.before, e.after, e.change_pct), ("site", "clicks", 350, 140, -60.0))
        self.assertEqual((e.window_start, e.window_end), (T - timedelta(days=6), T))
        self.assertEqual(e.label, DOMAIN)
        self.assertEqual(alerts.sentence(e), f"Clicks on {DOMAIN} dropped 60% this week, from 350 to 140.")

    def test_small_drop(self):
        self.site_days(50, 40)
        self.assertEqual(alerts.check_site(self.setting()), [])

    def test_threshold_is_setting(self):
        self.site_days(50, 40)
        self.assertEqual(len(alerts.check_site(self.setting(drop_pct=20))), 1)

    def test_min_clicks(self):
        self.site_days(2, 0)
        self.assertEqual(alerts.check_site(self.setting()), [])
        self.assertEqual(len(alerts.check_site(AlertSetting(user=self.user, site=self.site, min_clicks=14))), 1)

    def test_latest_stored_date_is_default(self):
        self.site_days(50, 20)
        self.assertEqual(alerts.check_site(self.setting())[0].window_end, T)

    def test_fresh_days_skipped(self):
        today = date.today()
        self.site_days(50, 10, start=today - timedelta(days=20), end=today - timedelta(days=1))
        self.assertEqual(alerts.check_site(self.setting())[0].window_end, today - timedelta(days=3))

    def test_no_data(self):
        self.assertEqual(alerts.check_site(self.setting()), [])

    def test_dedupe_same_window(self):
        self.site_days(50, 20)
        s = self.setting()
        self.assertEqual(len(alerts.check_site(s)), 1)
        self.assertEqual(alerts.check_site(s), [])
        self.assertEqual(AlertEvent.objects.count(), 1)

    def test_one_drop_alerts_once(self):
        self.site_days(50, 20)
        daily(GscSiteDay, self.site, T + timedelta(days=1), T + timedelta(days=14),
              lambda d: {"clicks": 60 if d <= T + timedelta(days=7) else 10, "impressions": 100, "position": 5.0})
        s = self.setting()
        self.assertEqual(len(alerts.check_site(s, T)), 1)
        for n in range(1, 14):
            self.assertEqual(alerts.check_site(s, T + timedelta(days=n)), [], n)
        later = alerts.check_site(s, T + timedelta(days=14))
        self.assertEqual(len(later), 1)
        self.assertEqual(later[0].window_end, T + timedelta(days=14))

    def test_flags(self):
        self.site_days(50, 20)
        self.assertEqual(alerts.check_site(self.setting(site_clicks=False)), [])

    def test_priority_group(self):
        f = split(30, 5)
        for path in ("/rates/a", "/rates/b", "/blog/x"):
            daily(GscPageDay, self.site, T - timedelta(days=13), T,
                  lambda d, p=path: {"page": f"https://{DOMAIN}{p}", "clicks": f(d) if "rates" in p else 30,
                                     "impressions": 100, "position": 4.0})
        rules = [{"field": "page", "op": "contains", "value": "/rates/"}]
        self.flat()
        g = ContentGroup.objects.create(site=self.site, name="Rates pages", priority=True, rules=rules)
        ContentGroup.objects.create(site=self.site, name="Not starred", priority=False, rules=rules)
        events = alerts.check_site(self.setting())
        self.assertEqual([(e.kind, e.key, e.label, e.before, e.after) for e in events],
                         [("group", str(g.pk), "Rates pages", 420, 70)])
        self.assertIn("Rates pages section dropped 83%", alerts.sentence(events[0]))

    def test_priority_cluster(self):
        f = split(20, 2)
        for q in ("dog walking group trail pass", "trail pass refund"):
            daily(GscQueryDay, self.site, T - timedelta(days=13), T,
                  lambda d, q=q: {"query": q, "clicks": f(d) if "dog" in q else 20, "impressions": 100,
                                  "position": 3.0})
        self.flat()
        c = TopicCluster.objects.create(site=self.site, name="Dog walking groups", priority=True,
                                        rules=[{"field": "query", "op": "any", "value": ["dog walking"]}])
        events = alerts.check_site(self.setting())
        self.assertEqual([(e.kind, e.key, e.before, e.after) for e in events], [("cluster", str(c.pk), 140, 14)])

    def test_refused_regex_skips_only_its_topic(self):
        f = split(20, 2)
        daily(GscQueryDay, self.site, T - timedelta(days=13), T,
              lambda d: {"query": "refund", "clicks": f(d), "impressions": 100, "position": 3.0})
        self.flat()
        for name, value in (("Big", "(?:a{900}|refund){900}"), ("Refunds", "refund")):
            TopicCluster.objects.create(site=self.site, name=name, priority=True,
                                        rules=[{"field": "query", "op": "regex", "value": value}])
        self.assertEqual([e.label for e in alerts.check_site(self.setting())], ["Refunds"])

    def test_mixed_rules_use_query_page_rows(self):
        f = split(20, 2)
        daily(GscQueryPageDay, self.site, T - timedelta(days=13), T,
              lambda d: {"query": "rates", "page": f"https://{DOMAIN}/rates/", "clicks": f(d), "impressions": 50,
                         "position": 2.0})
        self.flat()
        ContentGroup.objects.create(site=self.site, name="Rates", priority=True, rules=[
            {"field": "query", "op": "contains", "value": "rates"},
            {"field": "page", "op": "contains", "value": "/rates/"}])
        self.assertEqual([e.kind for e in alerts.check_site(self.setting())], ["group"])

    def kw_days(self, text, prev, cur, imp=(100, 100)):
        self.flat()
        Keyword.objects.get_or_create(site=self.site, text=text)
        f = split(prev, cur)
        g = split(*imp)
        daily(GscQueryDay, self.site, T - timedelta(days=13), T,
              lambda d: {"query": text, "clicks": 1, "impressions": g(d), "position": f(d)})

    def test_keyword_position_drop(self):
        self.kw_days("trail pass calculator", 3.2, 7.9)
        events = alerts.check_site(self.setting())
        self.assertEqual([(e.kind, e.metric, e.before, e.after) for e in events],
                         [("keyword", "position", 3.2, 7.9)])
        self.assertEqual(alerts.sentence(events[0]), "trail pass calculator dropped from position 3.2 to 7.9.")

    def test_keyword_position_is_impression_weighted(self):
        self.flat()
        Keyword.objects.create(site=self.site, text="kw")
        for d, imp, pos in ((T - timedelta(days=10), 90, 2.0), (T - timedelta(days=9), 10, 12.0),
                            (T - timedelta(days=2), 50, 6.0)):
            GscQueryDay.objects.create(site=self.site, date=d, query="kw", clicks=0, impressions=imp, position=pos)
        events = alerts.check_site(self.setting())
        self.assertEqual([(e.before, e.after) for e in events], [(3.0, 6.0)])

    def test_keyword_small_or_deep_moves(self):
        self.kw_days("a", 3.0, 5.0)
        self.kw_days("b", 25.0, 40.0)
        self.assertEqual(alerts.check_site(self.setting()), [])

    def test_keyword_low_volume(self):
        self.kw_days("a", 2.0, 9.0, imp=(1, 1))
        self.assertEqual(alerts.check_site(self.setting()), [])

    def test_keyword_vanished(self):
        Keyword.objects.create(site=self.site, text="trail pass refund")
        daily(GscQueryDay, self.site, T - timedelta(days=13), T - timedelta(days=7),
              lambda d: {"query": "trail pass refund", "clicks": 0, "impressions": 20, "position": 9.0})
        self.site_days(10, 10)
        events = alerts.check_site(self.setting())
        self.assertEqual([(e.metric, e.before, e.after, e.change_pct) for e in events],
                         [("impressions", 140, 0, -100.0)])
        self.assertIn("got no impressions this week, after 140", alerts.sentence(events[0]))

    def test_keyword_few_people_saw(self):
        self.kw_days("quiet", 2.0, 30.0, imp=(14, 14))
        self.kw_days("seen", 2.0, 30.0, imp=(15, 1))
        s = self.setting()
        self.assertEqual([e.label for e in alerts.evaluate(s)], ["seen"])
        self.assertEqual([(r["key"], small) for r, small, _ in alerts.keyword_falls(s, T)],
                         [("seen", False), ("quiet", True)])

    def test_keyword_few_impressions_but_clicks(self):
        Keyword.objects.create(site=self.site, text="kw")
        self.flat()
        f = split(({"clicks": 3, "position": 2.0}), ({"clicks": 0, "position": 8.0}))
        daily(GscQueryDay, self.site, T - timedelta(days=13), T,
              lambda d: {"query": "kw", "impressions": 6, **f(d)})
        s = self.setting()
        self.assertEqual([e.label for e in alerts.evaluate(s)], ["kw"])
        s.min_clicks = 22
        self.assertEqual(alerts.evaluate(s), [])

    def test_keyword_threshold_can_be_changed(self):
        self.kw_days("quiet", 2.0, 9.0, imp=(14, 14))
        s = self.setting()
        self.assertEqual(alerts.evaluate(s), [])
        s = alerts.save_setting(self.user, self.site, {"min_impressions": 98})
        self.assertEqual([e.label for e in alerts.evaluate(s)], ["quiet"])
        s = AlertSetting.objects.get(pk=s.pk)
        self.assertEqual((alerts.min_impressions(s), s.enabled), (98, True))
        self.assertEqual([e.label for e in alerts.check_site(s)], ["quiet"])

    def test_vanished_from_deep_is_no_alert(self):
        Keyword.objects.create(site=self.site, text="deep")
        self.flat()
        daily(GscQueryDay, self.site, T - timedelta(days=13), T - timedelta(days=7),
              lambda d: {"query": "deep", "clicks": 0, "impressions": 50, "position": 45.0})
        self.assertEqual(alerts.evaluate(self.setting()), [])

    def test_keyword_numbers_of_an_event(self):
        self.kw_days("kw", 2.0, 9.0, imp=(20, 10))
        ev = alerts.check_site(self.setting())[0]
        self.assertEqual(alerts.keyword_numbers([ev])[ev.pk]["impressions"], {"before": 140, "after": 70})

    def test_evaluate_saves_nothing(self):
        self.site_days(50, 20)
        self.assertEqual(len(alerts.evaluate(self.setting())), 1)
        self.assertEqual(AlertEvent.objects.count(), 0)


class RunTests(Base):
    def setUp(self):
        super().setUp()
        self.site_days(50, 20)
        self.s = self.setting()

    @override_settings(**OFF)
    def test_not_configured_records(self):
        r = alerts.run()
        self.assertEqual(r["fired"], 1)
        self.assertEqual(len(djmail.outbox), 0)
        self.assertEqual(AlertEvent.objects.get().email_note, "not_configured")
        self.assertIn("Email is not set up. Nothing sent.", r["lines"])

    @override_settings(**ON)
    def test_one_digest_per_user(self):
        other = Site.objects.create(name="Tents", domain="tentdesk.example")
        self.site_days(40, 10, site=other)
        self.setting(site=other)
        r = alerts.run()
        self.assertEqual((r["fired"], r["emails"]), (2, 1))
        self.assertEqual(len(djmail.outbox), 1)
        msg = djmail.outbox[0]
        self.assertEqual(msg.subject, "Drops on 2 sites")
        self.assertEqual(msg.to, ["t@example.com"])
        self.assertIn(f"Clicks on {DOMAIN} dropped 60% this week, from 350 to 140.", msg.body)
        self.assertFalse(AlertEvent.objects.filter(emailed_at__isnull=True).exists())
        alerts.run()
        self.assertEqual(len(djmail.outbox), 1)

    @override_settings(**ON)
    def test_single_site_subject_and_html(self):
        alerts.run()
        msg = djmail.outbox[0]
        self.assertEqual(msg.subject, f"Clicks dropped on {DOMAIN}")
        html = msg.alternatives[0][0]
        self.assertIn("You get this because drop alerts are on.", html)
        self.assertNotIn('href="/', html)

    @override_settings(**{**ON, "SITE_URL": "https://rank.example.com"})
    def test_links_are_absolute(self):
        alerts.run()
        html = djmail.outbox[0].alternatives[0][0]
        link = f"https://rank.example.com/s/{DOMAIN}/?range=custom&amp;start=2026-11-07&amp;end=2026-11-13"
        self.assertIn(f'href="{link}"', html)
        for body in (html, djmail.outbox[0].body):
            self.assertIn(f"https://rank.example.com/{DOMAIN}/alerts/", body)
            self.assertIn("https://rank.example.com/account/emails/", body)
            self.assertNotIn("/settings/alerts/", body)
        self.assertIn("Change it in Alerts or in Account, Emails.", djmail.outbox[0].body)

    @override_settings(**ON)
    def test_opted_out(self):
        EmailPref.objects.create(user=self.user, mode="custom", drop_alerts=False)
        alerts.run()
        self.assertEqual(len(djmail.outbox), 0)
        self.assertEqual(AlertEvent.objects.get().email_note, "opted_out")

    @override_settings(**ON)
    def test_none_mode(self):
        EmailPref.objects.create(user=self.user, mode="none")
        alerts.run()
        self.assertEqual(AlertEvent.objects.get().email_note, "opted_out")

    @override_settings(**ON)
    def test_no_address(self):
        User.objects.filter(pk=self.user.pk).update(email="")
        alerts.run()
        self.assertEqual(AlertEvent.objects.get().email_note, "no_address")

    @override_settings(**ON)
    def test_failed_send(self):
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("secret")):
            alerts.run()
        e = AlertEvent.objects.get()
        self.assertEqual((e.email_note, e.emailed_at), ("failed: OSError", None))

    @override_settings(**OFF)
    def test_preview_marks_nothing(self):
        r = alerts.run(connection=get_connection(LOCMEM))
        self.assertEqual(r["emails"], 1)
        self.assertEqual(len(djmail.outbox), 1)
        e = AlertEvent.objects.get()
        self.assertEqual((e.emailed_at, e.email_note), (None, ""))

    @override_settings(**ON)
    def test_pending_from_check_now_goes_out(self):
        alerts.check_site(self.s)
        alerts.run(send_email=False)
        self.assertEqual(len(djmail.outbox), 0)
        r = alerts.run()
        self.assertEqual((r["fired"], r["emails"]), (0, 1))
        self.assertIsNotNone(AlertEvent.objects.get().emailed_at)

    @override_settings(**ON)
    def test_disabled_or_inactive_skipped(self):
        AlertSetting.objects.update(enabled=False)
        self.assertEqual(alerts.run()["checked"], 0)
        AlertSetting.objects.update(enabled=True)
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertEqual(alerts.run()["checked"], 0)

    @override_settings(**ON)
    def test_site_filter(self):
        other = Site.objects.create(name="Tents", domain="tentdesk.example")
        self.site_days(40, 10, site=other)
        self.setting(site=other)
        r = alerts.run(site=other)
        self.assertEqual(r["checked"], 1)
        self.assertEqual(djmail.outbox[0].subject, "Clicks dropped on tentdesk.example")


def digest(domain=DOMAIN, lost=2, gained=1):
    return {"domain": domain, "name": "Trail Pass", "enabled": True, "index_pct": 86.8, "indexed": 66, "total": 76,
            "indexed_change": 4,
            "deindexed": [{"url": f"https://{domain}/a", "label": "/a", "before": "Submitted and indexed",
                           "after": "Crawled - currently not indexed", "date": "2026-11-19"}][:lost],
            "deindexed_total": lost,
            "newly_indexed": [{"url": f"https://{domain}/b", "label": "/b", "date": "2026-11-18"}][:gained],
            "newly_indexed_total": gained,
            "at_risk": [{"url": f"https://{domain}/c", "label": "/c", "last_crawl": "2026-08-01"}], "at_risk_total": 1,
            "recent_not_indexed": [{"url": f"https://{domain}/d", "label": "/d", "first_seen": "2026-11-15",
                                    "coverage_state": "Discovered - currently not indexed"}],
            "recent_not_indexed_total": 5}


MONDAY = date(2026, 11, 23)


class WeeklyTests(Base):
    def setUp(self):
        super().setUp()
        IndexSetting.objects.create(site=self.site, enabled=True)

    def patch(self, fn=None):
        return mock.patch("tracker.analytics.indexing.weekly_digest", side_effect=fn or (lambda s, a, b: digest()))

    def test_week_of(self):
        self.assertEqual(weekly.week_of(date(2026, 11, 25)), MONDAY)
        self.assertEqual(weekly.week_of(MONDAY), MONDAY)
        self.assertEqual(weekly.week_of(date(2026, 11, 29)), MONDAY)
        self.assertEqual(weekly.period(MONDAY), (date(2026, 11, 16), date(2026, 11, 22)))

    def test_build_window_and_sections(self):
        with self.patch() as m:
            msg = weekly.build(self.user, MONDAY, base="")
        m.assert_called_once_with(self.site, date(2026, 11, 16), date(2026, 11, 22))
        self.assertEqual(msg["subject"], "Weekly indexing report: 2 pages lost indexing")
        for text in ("Lost indexing", "Newly indexed", "At risk of de-indexing",
                     "Added to the sitemap, not indexed yet", "And 4 more", "Submitted and indexed, now Crawled",
                     "86.8%", "+4 this week", "Last crawl 1 Aug 2026", "First seen 15 Nov"):
            self.assertIn(text, msg["text"], text)
        self.assertIn("You get this because the weekly indexing report is on.", msg["html"])

    def test_subjects(self):
        self.assertEqual(weekly.subject_for([digest(lost=1)]), "Weekly indexing report: 1 page lost indexing")
        self.assertEqual(weekly.subject_for([digest(lost=0, gained=3)]),
                         "Weekly indexing report: 3 pages newly indexed")
        self.assertEqual(weekly.subject_for([digest(lost=0, gained=0)]), "Weekly indexing report: no changes")

    def test_build_none_when_off(self):
        IndexSetting.objects.update(enabled=False)
        with self.patch() as m:
            self.assertIsNone(weekly.build(self.user, MONDAY))
        m.assert_not_called()

    def test_digest_disabled_or_missing(self):
        with self.patch(lambda s, a, b: {"domain": DOMAIN, "name": "x", "enabled": False}):
            self.assertIsNone(weekly.build(self.user, MONDAY))
        with mock.patch("tracker.analytics.indexing.weekly_digest", side_effect=NotImplementedError):
            self.assertIsNone(weekly.build(self.user, MONDAY))

    def test_real_digest_before_first_checks(self):
        msg = weekly.build(self.user, MONDAY, base="")
        self.assertEqual(msg["subject"], "Weekly indexing report: no changes")
        self.assertIn("No pages checked yet.", msg["text"])

    def test_one_bad_site_skips(self):
        other = Site.objects.create(name="Tents", domain="tentdesk.example", gsc_property="sc-domain:x")
        IndexSetting.objects.create(site=other, enabled=True)

        def fn(s, a, b):
            if s.domain == DOMAIN:
                raise ValueError("boom")
            return digest(domain=s.domain)

        with self.patch(fn), self.assertLogs("tracker.notify.weekly", "ERROR"):
            msg = weekly.build(self.user, MONDAY, base="")
        self.assertIn("tentdesk.example", msg["text"])
        self.assertNotIn(DOMAIN, msg["text"])

    @override_settings(**ON)
    def test_run_sends_once_a_week(self):
        with self.patch():
            r = weekly.run(today=date(2026, 11, 23))
            self.assertEqual(r["sent"], 1)
            self.assertEqual(EmailPref.objects.get(user=self.user).weekly_sent_for, MONDAY)
            weekly.run(today=date(2026, 11, 24))
            self.assertEqual(len(djmail.outbox), 1)
            weekly.run(today=date(2026, 11, 24), force=True)
            self.assertEqual(len(djmail.outbox), 2)
            weekly.run(today=date(2026, 11, 30))
            self.assertEqual(len(djmail.outbox), 3)
        self.assertEqual(djmail.outbox[0].subject, "Weekly indexing report: 2 pages lost indexing")

    @override_settings(**{**ON, "SITE_URL": "https://rank.example.com"})
    def test_footer_links(self):
        with self.patch():
            msg = weekly.build(self.user, MONDAY)
        self.assertIn("Change it in Alerts or in Account, Emails.", msg["text"])
        for body in (msg["text"], msg["html"]):
            self.assertIn("https://rank.example.com/account/emails/", body)
            self.assertRegex(body, r"https://rank\.example\.com/[a-z.]+/alerts/")

    @override_settings(**OFF)
    def test_run_not_configured(self):
        with self.patch() as m:
            r = weekly.run(today=MONDAY)
        self.assertEqual(r["lines"], ["Email is not set up. Nothing sent."])
        m.assert_not_called()
        self.assertEqual(len(djmail.outbox), 0)

    @override_settings(**ON)
    def test_run_recipients(self):
        User.objects.create_user("noaddr", email="")
        User.objects.create_user("gone", email="g@example.com", is_active=False)
        opted = User.objects.create_user("opted", email="o@example.com")
        EmailPref.objects.create(user=opted, mode="custom", weekly_indexing=False)
        nobody = User.objects.create_user("nobody", email="n@example.com")
        EmailPref.objects.create(user=nobody, mode="none")
        with self.patch():
            r = weekly.run(today=MONDAY)
        self.assertEqual([m.to for m in djmail.outbox], [["t@example.com"]])
        self.assertIn("noaddr: no email address", r["lines"])
        self.assertIn("opted: weekly indexing report is off", r["lines"])

    @override_settings(**ON)
    def test_run_one_user(self):
        other = User.objects.create_user("other", email="x@example.com", is_staff=True)
        with self.patch():
            weekly.run(today=MONDAY, user=other)
        self.assertEqual([m.to for m in djmail.outbox], [["x@example.com"]])

    @override_settings(**OFF)
    def test_preview_marks_nothing(self):
        with self.patch():
            r = weekly.run(today=MONDAY, connection=get_connection(LOCMEM))
        self.assertEqual(r["sent"], 1)
        self.assertFalse(EmailPref.objects.filter(weekly_sent_for__isnull=False).exists())


class ApiTests(Base):
    def url(self, name, *args):
        return reverse(f"rt:api:{name}", args=args or [DOMAIN])

    def put(self, url, data):
        return self.client.put(url, data=data, content_type="application/json")

    def test_settings_get_defaults(self):
        r = self.client.get(self.url("alert_settings")).json()
        self.assertEqual(r["setting"], {"enabled": False, "site_clicks": True, "priority_groups": True,
                                        "priority_clusters": True, "tracked_keywords": True, "drop_pct": 30,
                                        "min_clicks": 20, "position_drop": 3, "min_impressions": 100})
        self.assertIn("ready", r["email"])
        self.assertFalse(AlertSetting.objects.exists())

    def test_settings_put(self):
        r = self.put(self.url("alert_settings"), {"enabled": True, "drop_pct": "40", "tracked_keywords": False})
        self.assertEqual(r.status_code, 200)
        s = AlertSetting.objects.get(user=self.user, site=self.site)
        self.assertEqual((s.enabled, s.drop_pct, s.tracked_keywords, s.min_clicks), (True, 40, False, 20))
        self.put(self.url("alert_settings"), {"min_clicks": 5})
        self.assertEqual(AlertSetting.objects.get().min_clicks, 5)

    def test_settings_limits(self):
        for data in ({"drop_pct": 4}, {"drop_pct": 96}, {"min_clicks": 0}, {"min_clicks": 100001},
                     {"position_drop": 51}, {"position_drop": None}, {"min_impressions": 0}, {"drop_pct": True}, {"enabled": "yes"}):
            r = self.put(self.url("alert_settings"), data)
            self.assertEqual(r.status_code, 400, data)
            self.assertEqual(r.json()["error"]["code"], "bad_input")
            self.assertEqual(r.json()["error"]["field"], next(iter(data)))
        self.assertFalse(AlertSetting.objects.exists())

    def test_unknown_site(self):
        self.assertEqual(self.client.get(self.url("alert_settings", "nope.com")).status_code, 404)

    def test_events_pages(self):
        other = User.objects.create_user("other")
        for n in range(30):
            AlertEvent.objects.create(user=self.user, site=self.site, kind="keyword", key=f"k{n}", label=f"k{n}",
                                      metric="position", before=2, after=9, window_start=T - timedelta(days=6),
                                      window_end=T)
        AlertEvent.objects.create(user=other, site=self.site, kind="site", key="", label=DOMAIN, metric="clicks",
                                  before=100, after=10, change_pct=-90, window_start=T, window_end=T)
        r = self.client.get(self.url("alert_events")).json()
        self.assertEqual(r["pagination"], {"page": 1, "per": 25, "pages": 2, "total": 30})
        self.assertEqual(len(r["items"]), 25)
        item = r["items"][0]
        for key in ("id", "kind", "label", "metric", "before", "after", "change_pct", "window_start", "window_end",
                    "fired_at", "emailed_at", "email_note", "text"):
            self.assertIn(key, item)
        self.assertEqual(len(self.client.get(self.url("alert_events") + "?page=2").json()["items"]), 5)
        self.assertEqual(self.client.get(self.url("alert_events") + "?page=x").status_code, 400)

    def test_check(self):
        r = self.client.post(self.url("alert_check"))
        self.assertEqual((r.status_code, r.json()["error"]["message"]), (400, "Turn alerts on first."))
        self.site_days(50, 20)
        self.setting()
        r = self.client.post(self.url("alert_check")).json()
        self.assertEqual([f["kind"] for f in r["fired"]], ["site"])
        self.assertEqual(r["through"], T.isoformat())
        self.assertEqual(self.client.post(self.url("alert_check")).json()["fired"], [])
        self.assertEqual(len(djmail.outbox), 0)
        self.assertEqual(AlertEvent.objects.get().email_note, "")

    def test_prefs(self):
        url = reverse("rt:api:email_prefs")
        r = self.client.get(url).json()
        self.assertEqual((r["mode"], r["weekly_indexing"], r["drop_alerts"]), ("all", True, True))
        self.assertEqual(r["user"]["email"], "t@example.com")
        self.assertNotIn("users", r)
        r = self.put(url, {"mode": "custom", "weekly_indexing": False, "email": " new@example.com "}).json()
        self.assertEqual((r["mode"], r["weekly_indexing"]), ("custom", False))
        self.assertEqual(User.objects.get(pk=self.user.pk).email, "new@example.com")
        self.assertFalse(EmailPref.objects.get(user=self.user).wants("weekly_indexing"))
        for data in ({"mode": "some"}, {"drop_alerts": 1}, {"email": "not an email"}):
            self.assertEqual(self.put(url, data).status_code, 400, data)

    def test_prefs_other_member(self):
        other = User.objects.create_user("other", email="o@example.com")
        url = reverse("rt:api:email_prefs") + f"?user={other.pk}"
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.put(url, {"mode": "none"}).status_code, 403)
        User.objects.filter(pk=self.user.pk).update(is_superuser=True)
        r = self.client.get(url).json()
        self.assertEqual(r["user"]["username"], "other")
        self.assertEqual([u["username"] for u in r["users"]], ["other", "tester"])
        self.put(url, {"mode": "none"})
        self.assertEqual(EmailPref.objects.get(user=other).mode, "none")
        self.assertFalse(EmailPref.objects.filter(user=self.user).exists())
        self.assertEqual(self.client.get(reverse("rt:api:email_prefs") + "?user=999").status_code, 404)

    @override_settings(**OFF)
    def test_test_email_not_configured(self):
        r = self.client.post(reverse("rt:api:email_test"))
        self.assertEqual(r.status_code, 503)
        err = r.json()["error"]
        self.assertEqual((err["code"], err["setup"]["key"]), ("not_configured", "email"))

    @override_settings(**ON)
    def test_test_email(self):
        r = self.client.post(reverse("rt:api:email_test"))
        self.assertEqual(r.json(), {"ok": True, "sent": True, "to": "t@example.com"})
        self.assertEqual(djmail.outbox[0].subject, "Rank by Data test email")
        User.objects.filter(pk=self.user.pk).update(email="")
        r = self.client.post(reverse("rt:api:email_test"))
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (400, "no_address"))

    @override_settings(**ON)
    def test_test_email_failure(self):
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=smtplib.SMTPException("pw")):
            r = self.client.post(reverse("rt:api:email_test"))
        self.assertEqual(r.status_code, 502)
        self.assertNotIn("pw", r.content.decode())

    def test_preview_unknown(self):
        self.assertEqual(self.client.get(reverse("rt:api:email_preview", args=["nope"])).status_code, 404)

    @override_settings(**ON)
    def test_preview_weekly(self):
        url = reverse("rt:api:email_preview", args=["weekly_indexing"]) + f"?site={DOMAIN}"
        r = self.client.get(url)
        self.assertEqual(r["Content-Type"], "text/html; charset=utf-8")
        self.assertIn(f"Index checks are off for {DOMAIN}", r.content.decode())
        IndexSetting.objects.create(site=self.site, enabled=True)
        with mock.patch("tracker.analytics.indexing.weekly_digest", side_effect=lambda s, a, b: digest()):
            html = self.client.get(url).content.decode()
        self.assertIn("Weekly indexing report", html)
        self.assertIn("Preview. This email was not sent.", html)
        self.assertEqual(len(djmail.outbox), 0)

    @override_settings(**ON)
    def test_preview_drops(self):
        url = reverse("rt:api:email_preview", args=["drop_alerts"]) + f"?site={DOMAIN}"
        self.assertIn("Nothing dropped on", self.client.get(url).content.decode())
        self.site_days(50, 20)
        html = self.client.get(url).content.decode()
        self.assertIn(f"Clicks on {DOMAIN} dropped 60% this week", html)
        self.assertFalse(AlertEvent.objects.exists())
        self.assertEqual(len(djmail.outbox), 0)


class CommandTests(Base):
    @override_settings(**OFF)
    def test_check_alerts_not_configured(self):
        self.site_days(50, 20)
        self.setting()
        out = io.StringIO()
        call_command("check_alerts", stdout=out)
        self.assertIn(f"{DOMAIN} (tester): 1 new alert", out.getvalue())
        self.assertIn("Email is not set up. Nothing sent.", out.getvalue())

    def test_check_alerts_nothing_on(self):
        out = io.StringIO()
        call_command("check_alerts", stdout=out)
        self.assertIn("No site has drop alerts on.", out.getvalue())

    @override_settings(**OFF)
    def test_check_alerts_preview_prints(self):
        self.site_days(50, 20)
        self.setting()
        out = io.StringIO()
        call_command("check_alerts", "--preview", "--through", "2026-11-13", stdout=out)
        self.assertIn(f"Subject: Clicks dropped on {DOMAIN}", out.getvalue())
        self.assertIsNone(AlertEvent.objects.get().emailed_at)

    def test_check_alerts_bad_args(self):
        with self.assertRaises(CommandError):
            call_command("check_alerts", "--through", "13/11/2026")
        with self.assertRaises(CommandError):
            call_command("check_alerts", "--site", "nope.com")

    @override_settings(**OFF)
    def test_weekly_not_configured(self):
        out = io.StringIO()
        call_command("send_weekly_indexing", "--today", "2026-11-23", stdout=out)
        self.assertEqual(out.getvalue().strip(), "Email is not set up. Nothing sent.")

    @override_settings(**ON)
    def test_weekly_command(self):
        IndexSetting.objects.create(site=self.site, enabled=True)
        out = io.StringIO()
        with mock.patch("tracker.analytics.indexing.weekly_digest", side_effect=lambda s, a, b: digest()):
            call_command("send_weekly_indexing", "--today", "2026-11-23", "--user", "tester", stdout=out)
        self.assertIn('tester: sent "Weekly indexing report: 2 pages lost indexing"', out.getvalue())
        with self.assertRaises(CommandError):
            call_command("send_weekly_indexing", "--user", "nobody")


class CopyTests(TestCase):
    def test_no_long_dashes(self):
        root = Path(__file__).resolve().parents[1]
        files = list((root / "notify").glob("*.py")) + list((root / "templates/rt/email").glob("*"))
        files += list((root / "templates/rt/settings").glob("alerts*.html")) + [Path(__file__)]
        for path in files:
            text = path.read_text()
            self.assertIsNone(re.search("[\\u2013\\u2014]", text), path.name)

import json
from datetime import timedelta
from unittest import mock

from django.core import mail as djmail
from django.test import override_settings
from django.utils import timezone

from competitors import check
from competitors.models import CheckRun
from hooks import outbox, sender
from hooks.models import Channel, Delivery, Told
from tracker.models import AlertSetting, BingConnection, IndexSetting
from tracker.notify import alerts, page_alerts, weekly
from tracker.notify.models import PageAlertSetting
from tracker.tests.test_page_alerts import Data
from uptime import mails
from uptime.models import Watch, WatchEvent

from .base import Base, User

ON = {"EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend", "EMAIL_HOST": "smtp.example.com",
      "DEFAULT_FROM_EMAIL": "alerts@example.com", "SITE_URL": "https://app.example.com"}


class DropTests(Base):
    def test_one_alert_goes_once(self):
        c, e = self.channel(), self.event()
        self.assertEqual(outbox.drops(self.user, [e]), 1)
        self.assertEqual(outbox.drops(self.user, [e]), 0)
        c.deliveries.all().delete()
        self.assertEqual(outbox.drops(self.user, [e]), 0)
        # a new one goes alone
        outbox.drops(self.user, [e, self.event(label="b", kind="group")])
        row = Delivery.objects.get()
        self.assertEqual([x["label"] for s in row.message["sites"] for x in s["lines"]], ["b section"])
        self.assertEqual(Told.objects.count(), 2)

    def test_who_gets_what(self):
        two = self.make_site("two.example")
        self.channel(name="all")
        self.channel(name="one", sites=[two])
        self.channel(name="other kind", alerts=["pages"])
        self.channel(name="paused", paused=True)
        self.channel(name="off", off_at=timezone.now())
        self.channel(name="new", since=timezone.now() + timedelta(minutes=1))
        gone = self.channel(name="its site was removed", sites=[two])
        gone.sites.clear()
        self.channel(name="someone else", user=User.objects.create_user("bob"))
        outbox.drops(self.user, [self.event(), self.event(two)])
        got = {d.channel.name: [s["domain"] for s in d.message["sites"]] for d in Delivery.objects.all()}
        self.assertEqual(got, {"all": ["example.com", "two.example"], "one": ["two.example"]})

    def test_sites_you_cannot_open_are_left_out(self):
        bob = BingConnection.objects.create(owner=User.objects.create_user("bob"), secret="x")
        theirs = self.make_site("bob.example", bing=bob)
        self.channel()
        self.assertEqual(outbox.drops(self.user, [self.event(theirs)]), 0)
        with mock.patch("tracker.access.can_edit", return_value=False):
            self.assertEqual(outbox.drops(self.user, [self.event()]), 0)

    def test_webhooks_get_one_message_a_site(self):
        self.channel("webhook")
        outbox.drops(self.user, [self.event(), self.event(self.make_site("two.example")), self.event(label="x", kind="group")])
        rows = {d.message["data"]["site"]["domain"]: d.message["data"] for d in Delivery.objects.all()}
        self.assertEqual({k: v["total"] for k, v in rows.items()}, {"example.com": 2, "two.example": 1})
        drop = rows["example.com"]["drops"][0]
        self.assertEqual((drop["before"], drop["after"], drop["change_pct"]), (350, 140, -60))
        self.assertTrue(drop["link"].startswith("https://app.example.com/example.com/google/?range=custom"))

    @override_settings(**ON)
    def test_the_daily_check(self):
        setting = AlertSetting.objects.create(user=self.user, site=self.site, enabled=True)
        self.channel()

        def fired(*args):
            return [] if setting.user.alert_events.exists() else [self.event()]

        with mock.patch.object(alerts, "check_site", side_effect=fired):
            # nothing is lost by a preview
            alerts.run(connection=mock.Mock(send_messages=lambda m: 1))
            self.assertEqual(Delivery.objects.count(), 0)
            alerts.run()
            alerts.run()
        self.assertEqual((Delivery.objects.count(), len(djmail.outbox)), (1, 1))
        self.assertFalse(self.post.called)

    @override_settings(**ON)
    def test_a_broken_queue_never_stops_the_email(self):
        AlertSetting.objects.create(user=self.user, site=self.site, enabled=True)
        self.channel()
        with mock.patch.object(alerts, "check_site", side_effect=lambda *a: [self.event()]), \
                mock.patch("hooks.messages.drops", side_effect=ValueError), self.assertLogs("hooks.outbox"):
            alerts.run()
        self.assertEqual((Delivery.objects.count(), len(djmail.outbox)), (0, 1))


class WeekTests(Base):
    def digest(self, site, **kw):
        return {"domain": site.domain, "name": site.name, "enabled": True, "index_pct": 90.0, "indexed": 90, "total": 100,
                "indexed_change": -2, "deindexed": [{"url": f"https://{site.domain}/lost/", "label": "/lost/",
                "before": "Indexed", "after": "Crawled", "date": "2026-12-15"}], "deindexed_total": 2, **kw}

    def run_week(self, *sites):
        with mock.patch.object(weekly, "digests", return_value=[self.digest(s) for s in sites]):
            weekly.run(today=timezone.localdate())

    def test_goes_once_a_week_without_email(self):
        two = self.make_site("two.example")
        for s in (self.site, two):
            IndexSetting.objects.create(site=s, enabled=True)
        chat, hook = self.channel(), self.channel("webhook", sites=[two])
        self.channel("discord", alerts=["drops"])
        self.run_week(self.site, two)
        self.run_week(self.site, two)
        row = chat.deliveries.get()
        self.assertEqual(row.title, "Weekly indexing report: 4 pages lost indexing")
        self.assertEqual(row.message["sites"][0]["lines"][0]["text"], "90 of 100 pages, 90.0%, -2 this week")
        self.assertIn("2 pages: /lost/ and 1 more", json.dumps(row.message))
        data = hook.deliveries.get().message["data"]
        self.assertEqual((data["site"]["domain"], data["deindexed_total"]), ("two.example", 2))
        self.assertNotIn("label", data["deindexed"][0])


class PageTests(Data, Base):
    def setUp(self):
        super().setUp()
        self.site.delete()
        self.make()
        self.on(competitors=True)

    def test_page_changes_go_once(self):
        c = self.channel(user=self.user, alerts=["pages"])
        hook = self.channel("webhook", user=self.user)
        run = self.check()
        self.noindex(run)
        self.broken(run)
        page_alerts.after_run(run)
        page_alerts.run()
        row = c.deliveries.get()
        self.assertTrue(row.alert == "pages" and row.title)
        text = json.dumps(row.message)
        self.assertIn("/a/", text)
        self.assertIn("broken link", text)
        data = hook.deliveries.get().message["data"]
        self.assertEqual((data["changes"][0]["severity"], data["broken_links_total"]), ("critical", 1))
        self.assertEqual(data["changes"][0]["url"], "https://example.com/a/")
        sender.run()
        self.assertEqual(self.post.call_count, 2)

    def test_page_changes_go_without_email(self):
        PageAlertSetting.objects.filter(user=self.user).update(enabled=False, dashboard=True)
        c = self.channel(user=self.user, alerts=["pages"])
        run = self.check()
        self.noindex(run)
        page_alerts.after_run(run)
        page_alerts.run()
        self.assertIn("/a/", json.dumps(c.deliveries.get().message))
        self.assertEqual(len(djmail.outbox), 0)

    def test_a_site_nobody_could_read_is_told(self):
        c = self.channel(user=self.user, alerts=["pages"])
        run = self.check()
        CheckRun.objects.filter(pk=run.pk).update(note=check.SITE_DOWN, pages_checked=0)
        run.refresh_from_db()
        page_alerts.after_run(run)
        self.assertIn("The site was down", json.dumps(c.deliveries.get().message))

    def test_competitors_are_their_own_kind(self):
        from competitors.models import Competitor

        own, rival = self.channel(user=self.user, alerts=["pages"]), self.channel(user=self.user, alerts=["competitors"])
        them = Competitor.objects.create(site=self.site, name="Rival", domain="rival.example")
        self.check(them, baseline=True, at=self.start - timedelta(days=9))
        self.change(self.check(them), "/price/", diff={"title": [["+", None, 1, "New"]]}, field_stats={"title": [0, 1]})
        page_alerts.run()
        self.assertEqual((own.deliveries.count(), rival.deliveries.count()), (0, 1))
        self.assertIn("rival.example/price/", json.dumps(rival.deliveries.get().message))


class SiteCheckTests(Base):
    def setUp(self):
        super().setUp()
        self.now = timezone.now()
        Watch.objects.create(site=self.site, on=True, since=self.now - timedelta(days=9))

    def put(self, kind="down", site=None, **kw):
        kw = {"start": self.now - timedelta(minutes=30), "reason": "Server error 502", **kw}
        return WatchEvent.objects.create(site=site or self.site, kind=kind, **kw)

    def test_down_and_back_go_once(self):
        chat, hook = self.channel(), self.channel("webhook")
        self.channel("discord", alerts=["drops"])
        e = self.put()
        mails.deliver(self.now)
        mails.deliver(self.now)
        self.assertEqual((chat.deliveries.get().title, Delivery.objects.count()), ("example.com is down", 2))
        self.assertEqual(chat.deliveries.get().message["sites"][0]["lines"][0]["text"], "Server error 502")
        e.end = self.now
        e.save()
        mails.deliver(self.now)
        self.assertEqual([d.title for d in chat.deliveries.order_by("pk")], ["example.com is down", "example.com is back"])
        self.assertIn("30 minutes after the first bad check", json.dumps(chat.deliveries.first().message))
        down, back = [d.message["data"] for d in hook.deliveries.order_by("pk")]
        self.assertEqual((down["what"], down["reason"], down["answered_again"], back["what"]), ("down", "Server error 502", None, "back"))
        self.assertEqual(back["answered_again"], self.now.isoformat())
        sender.run()
        self.assertEqual((self.post.call_count, len(djmail.outbox)), (4, 0))
        self.assertIn("alert.uptime", [self.sent(n).get("type") for n in range(4)])

    def test_a_date_that_comes_near(self):
        c = self.channel()
        self.put("domain", expires=self.now.date() + timedelta(days=7), mark=7, reason="")
        mails.deliver(self.now)
        row = c.deliveries.get()
        self.assertEqual(row.title, "The domain example.com runs out in 7 days")
        self.assertIn("last day", row.message["sites"][0]["lines"][0]["text"])

    def test_who_gets_nothing(self):
        other = self.make_site("other.example")
        admin = User.objects.create_user("boss", is_superuser=True, is_staff=True)
        self.channel(name="another site", sites=[other])
        self.channel(name="newer", since=self.now)
        self.channel(name="stranger", user=User.objects.create_user("bob"))
        self.channel(name="staff", user=admin)
        picked = self.channel(name="staff picked it", user=admin, sites=[self.site])
        e = self.put()
        mails.deliver(self.now)
        self.assertEqual([d.channel for d in Delivery.objects.all()], [picked])
        # back is only news after down
        Channel.objects.filter(name="newer").update(since=self.now - timedelta(days=1))
        e.end = self.now
        e.save()
        mails.deliver(self.now)
        self.assertEqual([d.channel for d in Delivery.objects.all()], [picked, picked])

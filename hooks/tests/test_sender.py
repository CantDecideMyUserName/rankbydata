from datetime import timedelta
from unittest import mock

from django.core import mail as djmail
from django.test import override_settings
from django.utils import timezone

from hooks import formats, outbox, sender, wire
from hooks.models import Channel, Delivery
from tracker import crypto
from tracker.models import EmailPref

from .base import DISCORD, HOOK, SLACK, Base
from .test_outbox import ON


class SendTests(Base):
    def queue(self, kind="slack", label="", **kw):
        c = self.channel(kind, **kw)
        outbox.drops(self.user, [self.event(label=label)])
        return c, c.deliveries.get()

    def later(self, **kw):
        # as if time went by
        Delivery.objects.filter(state="waiting").update(next_try=timezone.now() - timedelta(seconds=1), **kw)

    def answer(self, status=200, text="", **kw):
        self.post.return_value = wire.Answer(status=status, text=text, **kw)

    def test_sent_once(self):
        c, row = self.queue()
        self.assertEqual(sender.run(), 1)
        self.assertEqual(sender.run(), 0)
        self.assertEqual((self.post.call_count, self.post.call_args.args[0]), (1, SLACK))
        row.refresh_from_db()
        c.refresh_from_db()
        self.assertEqual((row.state, row.tries, row.status, row.claimed_at), ("sent", 1, 200, None))
        self.assertTrue(c.last_ok and row.done_at)

    def test_two_processes_send_once(self):
        _, row = self.queue()
        self.assertTrue(sender._claim(row))
        self.assertFalse(sender._claim(Delivery.objects.get()))
        self.assertEqual(sender.run(), 0)
        self.assertFalse(self.post.called)

    def test_discord_is_asked_for_errors(self):
        self.queue("discord")
        sender.run()
        self.assertEqual(self.post.call_args.args[0], f"{DISCORD}?wait=true")

    def test_webhooks_are_signed_the_same_id_every_try(self):
        c, row = self.queue("webhook")
        self.answer(503)
        sender.run()
        self.later()
        self.answer(204)
        sender.run()
        self.assertEqual((self.post.call_count, self.post.call_args.args[0]), (2, HOOK))
        for n in (0, 1):
            h, payload = self.headers(n), self.post.call_args_list[n].args[1]
            self.assertEqual((h["webhook-id"], self.sent(n)["id"]), (row.uid, row.uid))
            self.assertEqual(h["webhook-signature"],
                             formats.signature(crypto.decrypt(c.signing), row.uid, int(h["webhook-timestamp"]), payload))
        self.assertEqual(self.sent()["type"], "alert.drops")

    def test_tries_and_gives_up(self):
        c, row = self.queue("webhook")
        self.answer(500)
        for n in range(1, 6):
            sender.run()
            row.refresh_from_db()
            self.assertEqual(row.tries, n)
            self.assertEqual(row.state, "waiting" if n < 5 else "failed")
            sender.run()
            self.later()
        self.assertEqual((self.post.call_count, row.note, row.status), (5, "The address answered 500", 500))
        c.refresh_from_db()
        self.assertTrue(c.on and c.fails == 5)

    def test_waits_as_long_as_asked(self):
        _, row = self.queue()
        self.answer(429, headers={"retry-after": "1200"})
        sender.run()
        row.refresh_from_db()
        self.assertGreater(row.next_try, timezone.now() + timedelta(minutes=19))
        self.assertEqual(row.note, "Slack asked to slow down")

    def test_never_waits_longer_than_the_longest(self):
        for n, asked in enumerate(("inf", "9" * 400, "99999999999999")):
            _, row = self.queue("webhook", label=f"g{n}", name=f"Hook {n}")
            self.answer(429, headers={"retry-after": asked})
            sender.run()
            row.refresh_from_db()
            self.assertEqual((row.state, row.tries), ("waiting", 1), asked)
            self.assertAlmostEqual(row.next_try, timezone.now() + sender.LONGEST, delta=timedelta(minutes=5))
            Channel.objects.all().delete()

    def test_a_chat_message_that_may_have_arrived_is_not_sent_again(self):
        for n, answer in enumerate(({"error": "timeout", "unsure": True}, {"status": 504})):
            Channel.objects.all().delete()
            _, row = self.queue(label=f"g{n}")
            self.answer(**answer)
            sender.run()
            self.later()
            sender.run()
            row.refresh_from_db()
            self.assertEqual((row.state, row.tries), ("unsure", 1), answer)
        _, row = self.queue("teams", label="g3")
        self.answer(0, error="connection")
        sender.run()
        row.refresh_from_db()
        self.assertEqual(row.state, "waiting")

    def test_a_process_that_died(self):
        c = self.channel()
        _, hook = self.queue("webhook")
        chat = c.deliveries.get()
        Delivery.objects.update(claimed_at=timezone.now() - timedelta(minutes=6), tries=1)
        sender.run()
        chat.refresh_from_db()
        hook.refresh_from_db()
        self.assertEqual((chat.state, hook.state, self.post.call_count), ("unsure", "sent", 1))

    @override_settings(**ON)
    def test_gone_is_switched_off_at_once(self):
        c, row = self.queue(name="SEO room")
        outbox.drops(self.user, [self.event(label="b", kind="group")])
        self.answer(404, "no_service")
        sender.run()
        c.refresh_from_db()
        self.assertEqual((c.on, c.off_note), (False, "Slack says this webhook was removed"))
        self.assertEqual(sorted(c.deliveries.values_list("state", flat=True)), ["failed", "skipped"])
        self.assertEqual(self.post.call_count, 1)
        msg = djmail.outbox[0]
        self.assertEqual((msg.to, msg.subject), (["ann@example.com"], "SEO room: alerts to Slack are switched off"))
        self.assertIn("https://app.example.com/account/channels/", msg.body)
        self.assertNotIn(SLACK, msg.body + msg.alternatives[0][0])

    @override_settings(**ON)
    def test_many_failures_switch_it_off(self):
        c, row = self.queue("webhook")
        self.answer(500)
        Channel.objects.update(fails=20, fail_since=timezone.now() - timedelta(hours=2))
        sender.run()
        c.refresh_from_db()
        # a bad hour is not enough
        self.assertTrue(c.on)
        Channel.objects.update(fail_since=timezone.now() - timedelta(days=2))
        self.later()
        sender.run()
        c.refresh_from_db()
        self.assertFalse(c.on)
        self.assertEqual(len(djmail.outbox), 1)

    @override_settings(**ON)
    def test_no_email_when_emails_are_off(self):
        EmailPref.objects.create(user=self.user, mode="none")
        self.queue()
        self.answer(410)
        sender.run()
        self.assertEqual(len(djmail.outbox), 0)

    def test_a_good_answer_clears_the_count(self):
        c, _ = self.queue()
        Channel.objects.update(fails=9, fail_since=timezone.now() - timedelta(days=2))
        sender.run()
        c.refresh_from_db()
        self.assertEqual((c.fails, c.fail_since), (0, None))

    def test_a_slow_place_holds_up_only_itself(self):
        slow, fine = self.channel("webhook"), self.channel("slack")
        for n in range(3):
            outbox.drops(self.user, [self.event(label=f"g{n}", kind="group")])
        self.post.side_effect = lambda url, *a: (wire.Answer(error="timeout", unsure=True) if url == HOOK
                                                 else wire.Answer(status=200))
        self.assertEqual(sender.run(), 3)
        self.assertEqual(self.post.call_count, 4)

    def test_access_is_checked_again(self):
        self.queue()
        two = self.make_site("two.example")
        both = self.channel("teams")
        outbox.drops(self.user, [self.event(label="g", kind="group"), self.event(two)])
        # the first site moved to someone else
        self.site.bing_conn = None
        self.site.save()
        sender.run()
        self.assertEqual(Delivery.objects.filter(state="skipped").count(), 1)
        for n in range(self.post.call_count):
            self.assertNotIn("/example.com/", str(self.sent(n)))
        self.assertEqual(both.deliveries.get().state, "sent")

    def test_closed_accounts_send_nothing(self):
        self.queue()
        self.user.is_active = False
        self.user.save()
        sender.run()
        self.assertFalse(self.post.called)

    def test_unreadable_address(self):
        _, row = self.queue()
        Channel.objects.update(secret="junk")
        sender.run()
        row.refresh_from_db()
        self.assertEqual((row.state, row.note), ("failed", "The saved address cannot be read. Paste it again."))

    def test_old_ones_are_tidied(self):
        _, row = self.queue()
        Delivery.objects.update(created=timezone.now() - timedelta(days=2))
        sender.run()
        row.refresh_from_db()
        self.assertEqual((row.state, self.post.called), ("failed", False))
        Delivery.objects.update(created=timezone.now() - timedelta(days=61))
        sender.run()
        self.assertFalse(Delivery.objects.exists())

    def test_one_run_at_a_time(self):
        with mock.patch("hooks.sender.service.lock", return_value=None):
            self.assertIsNone(sender.run())

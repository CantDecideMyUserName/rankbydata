import json
import logging
from datetime import timedelta
from unittest import mock

import requests
from django.core import mail
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from accounts import exports
from hooks import addresses, formats, reasons, sender, telegram, wire
from hooks.models import Channel, Delivery
from tracker import crypto
from tracker.api.common import BadInput

from .base import BOT, PUBLIC, TELEGRAM, Base, User
from .test_formats import body, message
from .test_sender import ON

URL = "/api/channels/"
GROUP = {"id": -1001, "type": "supergroup", "title": "SEO  <b>team</b>"}
ANN = {"id": 42, "type": "private", "first_name": "Ann", "last_name": "Lee"}


def says(status=200, **data):
    return wire.Answer(status=status, text=json.dumps({"ok": status == 200, **data}))


def result(value):
    return says(result=value)


def refused(status, description, **parameters):
    return says(status, error_code=status, description=description, **({"parameters": parameters} if parameters else {}))


class WordsTests(SimpleTestCase):
    def test_tokens(self):
        self.assertEqual(telegram.clean(f" {BOT} "), BOT)
        for bad in (None, 5, "", "hello", "0123:abcdefgh", "123:abc/../x1", "123:abcdefgh?x=1", "123:abcdefgh@evil.example",
                    f"{BOT}\n1", "1" * 30 + ":abcdefgh", "123456:" + "a" * 80, "１２３:abcdefgh"):
            with self.assertRaises(BadInput):
                telegram.clean(bad)

    def test_address(self):
        self.assertEqual(telegram.split(telegram.address(BOT, "-1001")), (BOT, -1001))
        with self.assertRaisesMessage(BadInput, "Telegram above"):
            addresses.clean("webhook", TELEGRAM)

    def test_chats(self):
        kicked = {"chat": {"id": 7, "type": "group", "title": "Left"}, "new_chat_member": {"status": "kicked"}}
        found = telegram._found([
            {"update_id": 1, "message": {"chat": {"id": 7, "type": "group", "title": "Left"}}},
            {"update_id": 2, "message": {"chat": GROUP, "text": "/start@bot"}},
            {"update_id": 3, "message": {"chat": {"id": -5, "type": "group", "title": "Old"}, "migrate_to_chat_id": -1005}},
            {"update_id": 4, "my_chat_member": kicked},
            {"update_id": 5, "channel_post": {"chat": {"id": -1009, "type": "channel", "title": "News"}}},
            {"update_id": 6, "message": {"chat": ANN}}, {"update_id": 7, "message": {"chat": ANN}},
            {"update_id": 8, "poll": {}}, {"message": {"chat": {"id": "x", "type": "group"}}}, "junk"])
        self.assertEqual([(c["id"], c["title"], c["type"]) for c in found],
                         [("42", "Ann Lee", "Private chat"), ("-1009", "News", "Channel"), ("-1005", "Old", "Group"),
                          ("-1001", "SEO <b>team</b>", "Group")])
        self.assertEqual(telegram._found(None), [])

    def test_words_cannot_mention_or_break_out(self):
        nasty = '</b><a href="https://evil.example">x</a> & @everyone'
        got = body("telegram", message(label=nasty, text=nasty))
        self.assertEqual((got["parse_mode"], got["link_preview_options"]), ("HTML", {"is_disabled": True}))
        self.assertNotIn("<a href=\"https://evil", got["text"])
        self.assertNotIn("@everyone", got["text"])
        self.assertIn("&lt;/b&gt;", got["text"])
        self.assertIn('<a href="https://app.example.com/a?x=1&amp;y=(2)">', got["text"])

    def test_sizes_stay_inside_the_limits(self):
        for sites, lines in ((1, 1), (1, 8), (10, 8), (40, 8)):
            for text in ("語" * 900, "😀" * 900, "short"):
                got = body("telegram", message(sites, lines, label="ж" * 300, text=text, count=500))
                self.assertTrue(formats._telegram_fits(got))
                self.assertLessEqual(got["text"].count("<a ") + got["text"].count("<b>") + got["text"].count("<i>"), 100)
        self.assertIn("more sites.", got["text"])

    def test_why_it_failed(self):
        read = lambda *a: reasons.read("telegram", refused(*a))  # noqa: E731
        for status, words in ((403, "Forbidden: bot was kicked from the supergroup chat"),
                              (403, "Forbidden: bot was blocked by the user"), (401, "Unauthorized"), (404, "Not Found"),
                              (400, "Bad Request: chat not found")):
            self.assertEqual(read(status, words)[1:], (True, False), words)
        for words in ("Bad Request: not enough rights to send text messages to the chat", "Bad Request: CHAT_WRITE_FORBIDDEN",
                      "Bad Request: need administrator rights in the channel chat"):
            self.assertEqual(read(400, words), ("The bot may not write in this chat. Allow it to post there.", False, False))
        self.assertEqual(read(400, "Bad Request: can't parse entities")[1:], (False, False))
        self.assertEqual(read(429, "Too Many Requests: retry after 5"), ("Telegram asked to slow down", False, True))
        self.assertEqual([read(s, "x")[2] for s in (500, 502, 503)], [True, False, True])


class ApiTests(Base):
    def send(self, method, url, data=None):
        return self.client.generic(method, url, json.dumps(data or {}), content_type="application/json")

    def add(self, *answers, **kw):
        self.post.side_effect = answers or (result({"username": "rank_bot"}), result(GROUP))
        return self.send("POST", URL, {"kind": "telegram", "name": "Room", "token": BOT, "chat": "-1001",
                                       "alerts": ["drops"], **kw})

    def test_find_chats(self):
        self.post.side_effect = [result({"username": "rank_bot"}), result([{"message": {"chat": ANN}}])]
        r = self.send("POST", f"{URL}telegram/", {"token": BOT})
        self.assertEqual(r.json(), {"ok": True, "bot": "rank_bot",
                                    "chats": [{"id": "42", "title": "Ann Lee", "type": "Private chat"}]})
        calls = [c.args for c in self.post.call_args_list]
        self.assertEqual([u for u, _ in calls],
                         [f"https://api.telegram.org/bot{BOT}/{m}" for m in ("getMe", "getUpdates")])
        # nothing of theirs is changed
        self.assertEqual(calls[1][1], b"{}")

    def test_find_chats_says_what_is_wrong(self):
        me = result({"username": "rank_bot"})
        for answers, words in (([refused(401, "Unauthorized")], "does not know this token"),
                               ([me, refused(409, "Conflict: can't use getUpdates")], "Another app already uses"),
                               ([me, refused(429, "Too Many Requests")], "slow down"),
                               ([wire.Answer(error="timeout", unsure=True)], "did not answer"),
                               ([wire.Answer(status=200, text="<html>")], "did not answer")):
            self.post.side_effect = answers
            r = self.send("POST", f"{URL}telegram/", {"token": BOT})
            self.assertIn(words, r.json()["error"]["message"])
            self.assertNotIn("SECRET", r.content.decode())
        self.post.reset_mock()
        r = self.send("POST", f"{URL}telegram/", {"token": "evil.example/x"})
        self.assertEqual((r.status_code, r.json()["error"]["field"], self.post.called), (400, "token", False))
        with mock.patch("dash.api.channels.LOOKS", 0):
            self.assertEqual(self.send("POST", f"{URL}telegram/", {"token": BOT}).status_code, 429)

    def test_add_change_and_never_show_the_token(self):
        r = self.add()
        self.assertEqual((r.status_code, r.json()["item"]["hint"]), (201, "@rank_bot, SEO <b>team</b>"))
        c = Channel.objects.get()
        self.assertEqual(crypto.decrypt(c.secret), TELEGRAM)
        self.assertNotIn("SECRET", c.secret)
        self.assertIn("already uses this chat", self.add().json()["error"]["message"])
        # the saved bot, another chat
        self.post.side_effect = [result({"username": "rank_bot"}), result([{"message": {"chat": ANN}}])]
        found = self.send("POST", f"{URL}telegram/", {"channel": c.pk}).json()["chats"]
        self.post.side_effect = [result({"username": "rank_bot"}), result(ANN)]
        Channel.objects.update(off_at=timezone.now(), off_note="gone")
        r2 = self.send("PATCH", f"{URL}{c.pk}/", {"chat": found[0]["id"], "token": ""})
        self.assertEqual((r2.json()["item"]["hint"], r2.json()["item"]["off"]), ("@rank_bot, Ann Lee", None))
        self.assertEqual(crypto.decrypt(Channel.objects.get().secret), telegram.address(BOT, 42))
        seen = [r, r2, self.client.get(URL), self.client.get(f"{URL}deliveries/")]
        text = "".join(x.content.decode() for x in seen) + json.dumps(exports.account_json(self.user), default=str)
        self.assertNotIn("SECRET", text)
        self.assertNotIn("api.telegram.org", text)

    def test_bad_input(self):
        for data in ({"chat": None}, {"chat": "@name"}, {"chat": 5}, {"chat": "1&x=2"}, {"token": "x"}, {"token": None}):
            self.post.reset_mock()
            self.assertEqual(self.add(**data).status_code, 400, data)
            self.assertFalse(self.post.called)
        r = self.add(result({"username": "rank_bot"}), refused(400, "Bad Request: chat not found"))
        self.assertIn("cannot see that chat", r.json()["error"]["message"])
        self.assertEqual(Channel.objects.count(), 0)

    def test_someone_elses_bot(self):
        theirs = self.channel("telegram", user=User.objects.create_user("bob"))
        slack = self.channel("slack")
        for pk, status in ((theirs.pk, 404), (99999, 404), ("x", 404), (2**70, 404), (slack.pk, 400)):
            self.assertEqual(self.send("POST", f"{URL}telegram/", {"channel": pk}).status_code, status)
        self.assertEqual(self.send("PATCH", f"{URL}{theirs.pk}/", {"chat": "42"}).status_code, 404)
        self.assertFalse(self.post.called)


class SendTests(Base):
    def queue(self, **kw):
        c = self.channel("telegram")
        row = Delivery.objects.create(channel=c, alert="drops", title="t", message=message(), **kw)
        return c, row

    def test_sent(self):
        c, row = self.queue()
        self.assertEqual(sender.run(), 1)
        url, payload = self.post.call_args.args
        self.assertEqual(url, f"https://api.telegram.org/bot{BOT}/sendMessage")
        self.assertEqual((json.loads(payload)["chat_id"], json.loads(payload)["parse_mode"]), (-1001, "HTML"))
        row.refresh_from_db()
        self.assertEqual(row.state, "sent")

    def test_the_group_got_a_new_id(self):
        c, row = self.queue()
        self.post.side_effect = [refused(400, "Bad Request: group chat was upgraded to a supergroup chat",
                                         migrate_to_chat_id=-1002), says(result={})]
        self.assertEqual(sender.run(), 1)
        self.assertEqual(self.sent()["chat_id"], -1002)
        c.refresh_from_db()
        self.assertEqual((crypto.decrypt(c.secret), c.fails), (telegram.address(BOT, -1002), 0))

    def test_waits_as_long_as_asked(self):
        _, row = self.queue()
        self.post.return_value = refused(429, "Too Many Requests: retry after 900", retry_after=900)
        sender.run()
        row.refresh_from_db()
        self.assertEqual((row.state, row.note), ("waiting", "Telegram asked to slow down"))
        self.assertGreater(row.next_try, timezone.now() + timedelta(seconds=880))

    @override_settings(**ON)
    def test_removed_bot_is_switched_off(self):
        c, row = self.queue()
        self.post.return_value = refused(403, "Forbidden: bot was kicked from the supergroup chat")
        sender.run()
        c.refresh_from_db()
        row.refresh_from_db()
        self.assertEqual((c.on, row.state, row.status), (False, "failed", 403))
        self.assertIn("removed from the chat", c.off_note)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Telegram", mail.outbox[0].subject)
        self.assertNotIn("SECRET", mail.outbox[0].body + c.off_note + row.note)

    def test_may_have_arrived(self):
        _, row = self.queue()
        self.post.return_value = wire.Answer(error="timeout", unsure=True)
        sender.run()
        row.refresh_from_db()
        self.assertEqual(row.state, "unsure")


class SecretTests(SimpleTestCase):
    def test_no_address_in_logs_or_errors(self):
        logging.disable(logging.NOTSET)
        root, level = logging.getLogger(), logging.getLogger().level
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.setLevel, level)
        url = telegram.address(BOT, 5)

        def talks(*a, **kw):
            for name in ("urllib3.connectionpool", "urllib3.util.retry"):
                logging.getLogger(name).warning("%s", url)
            raise requests.ConnectionError(f"Max retries exceeded with url: {url}")

        with (self.assertLogs(level="DEBUG") as logs, mock.patch("socket.getaddrinfo", return_value=PUBLIC),
              mock.patch("requests.Session.post", side_effect=talks)):
            answer = telegram._call(BOT, "sendMessage")
            # others may still log
            logging.getLogger("urllib3.connectionpool").warning("after")
        self.assertEqual(answer.error, "connection")
        self.assertNotIn("SECRET", repr(answer))
        self.assertEqual([r.getMessage() for r in logs.records], ["after"])

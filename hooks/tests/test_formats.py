import base64
import hashlib
import hmac
import json

from django.test import SimpleTestCase

from hooks import formats
from hooks.models import Channel, Delivery

LINK = "https://app.example.com/a?x=1&y=(2)"


def message(sites=1, lines=2, label="Blue shoes", text="clicks 350 to 140, down 60%", count=None):
    return {"title": "Clicks dropped", "link": LINK, "sites": [
        {"domain": f"site{n}.example", "link": LINK, "when": "7 Dec to 13 Dec", "count": count or lines,
         "lines": [{"label": label, "text": text, "link": LINK} for _ in range(lines)]} for n in range(sites)]}


def body(kind, msg):
    row = Delivery(channel=Channel(kind=kind), alert="drops", title="t", message=msg)
    return json.loads(formats.body(row))


class FormatTests(SimpleTestCase):
    def test_numbers_and_links(self):
        for kind in ("slack", "teams", "discord"):
            text = json.dumps(body(kind, message()))
            for word in ("Clicks dropped", "Blue shoes", "clicks 350 to 140, down 60%", "app.example.com/a", "7 Dec to 13 Dec"):
                self.assertIn(word, text, kind)
            self.assertNotIn("site0.example", text, kind)
            self.assertIn("site1.example", json.dumps(body(kind, message(sites=2))), kind)

    def test_words_cannot_mention_or_break_out(self):
        nasty = "<!channel> @everyone [x](https://evil.example) *b* & <https://evil.example|here> | `c`"
        slack = body("slack", message(label=nasty, text=nasty))
        part = slack["blocks"][1]["text"]
        self.assertTrue(part["verbatim"])
        self.assertNotIn("<!channel>", part["text"])
        self.assertNotIn("<https://evil", part["text"])
        self.assertIn("&lt;!channel&gt;", part["text"])
        discord = body("discord", message(label=nasty, text=nasty))
        self.assertEqual(discord["allowed_mentions"], {"parse": []})
        self.assertNotIn("[x](", discord["embeds"][0]["description"])
        card = body("teams", message(label=nasty, text=nasty))["attachments"][0]["content"]
        # rich text is never read as Markdown
        self.assertEqual({b["type"] for b in card["body"]}, {"RichTextBlock"})

    def test_sizes_stay_inside_the_limits(self):
        for sites, lines in ((1, 1), (1, 8), (10, 8), (40, 8)):
            big = message(sites, lines, label="ж" * 300, text="語" * 900, count=500)
            slack = body("slack", big)
            self.assertLessEqual(len(slack["blocks"]), 50)
            for b in slack["blocks"]:
                if b["type"] == "section":
                    self.assertLessEqual(len(b["text"]["text"]), 3000)
            self.assertLessEqual(len(slack["blocks"][0]["text"]["text"]), 150)
            discord = body("discord", big)
            self.assertLessEqual(len(discord["embeds"]), 10)
            self.assertLessEqual(sum(len(e["title"]) + len(e["description"]) + len(e["footer"]["text"])
                                     for e in discord["embeds"]), 6000)
            self.assertLess(len(json.dumps(body("teams", big), ensure_ascii=False).encode()), 28 * 1024)
            if sites == 40:
                self.assertIn(" more sites.", json.dumps(slack))
                self.assertIn(" more sites.", discord["content"])

    def test_signature(self):
        # public example from standardwebhooks.com
        secret, uid = "whsec_" + "MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw", "msg_p5jXN8AQM9LWM0D4loKWxJek"
        got = formats.signature(secret, uid, 1614265330, b'{"test": 2432232314}')
        self.assertEqual(got, "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE=")
        key = base64.b64decode(secret[6:])
        mine = hmac.new(key, b'%s.1614265330.{"test": 2432232314}' % uid.encode(), hashlib.sha256).digest()
        self.assertEqual(got, f"v1,{base64.b64encode(mine).decode()}")

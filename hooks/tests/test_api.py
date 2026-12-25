import json
from unittest import mock

from accounts import exports
from hooks import wire
from hooks.models import Channel, Delivery, Told
from tracker import crypto
from tracker.models import AlertSetting, BingConnection

from .base import ADDRESS, DISCORD, HOOK, SLACK, Base, User

URL = "/api/channels/"
SECRETS = ("SECRET", "whsec_", "gAAAA")


class ApiTests(Base):
    def send(self, method, url, data=None):
        return self.client.generic(method, url, json.dumps(data or {}), content_type="application/json")

    def add(self, kind="slack", **kw):
        return self.send("POST", URL, {"kind": kind, "name": "Room", "address": ADDRESS.get(kind), "alerts": ["drops"], **kw})

    def test_add_and_list(self):
        AlertSetting.objects.create(user=self.user, site=self.site, enabled=True)
        for kind in ("slack", "teams", "discord", "webhook"):
            r = self.add(kind, sites=["example.com"] if kind == "slack" else [])
            self.assertEqual(r.status_code, 201, r.content)
            self.assertEqual("signing" in r.json(), kind == "webhook")
        text = self.client.get(URL).content.decode()
        for word in SECRETS:
            self.assertNotIn(word, text)
        d = json.loads(text)
        self.assertEqual([(i["kind"], i["limited"], i["sites"]) for i in d["items"]],
                         [("slack", True, ["example.com"]), ("teams", False, []), ("discord", False, []),
                          ("webhook", False, [])])
        self.assertEqual(d["watched"], {"drops": 1, "pages": 0, "competitors": 0, "indexing": 0, "uptime": 0})
        for c in Channel.objects.all():
            self.assertNotIn("SECRET", c.secret + c.signing)
            self.assertEqual(crypto.decrypt(c.secret), ADDRESS[c.kind])

    def test_bad_input(self):
        self.assertEqual(self.add().status_code, 201)
        for data, words in (({}, "My room already"), ({"name": ""}, "name"), ({"name": "x" * 81}, "name"),
                            ({"alerts": []}, "kind of alert"), ({"alerts": ["x"]}, "kind of alert"),
                            ({"address": DISCORD}, "Slack"), ({"kind": "email"}, "Pick Slack"),
                            ({"sites": ["nope.example"]}, "Site not found"), ({"sites": "example.com"}, "list")):
            r = self.add(**{"name": "Second", **data})
            self.assertIn(r.status_code, (400, 404), data)
            self.assertIn("Room already uses" if not data else words, r.json()["error"]["message"])
        self.assertEqual(Channel.objects.count(), 1)

    def test_kind_as_a_list(self):
        r = self.send("POST", URL, {"kind": ["slack"], "name": "Room"})
        self.assertEqual((r.status_code, "Pick Slack" in r.json()["error"]["message"]), (400, True))

    def test_a_person_who_can_only_read(self):
        with mock.patch("dash.api.channels.can_edit", return_value=False):
            self.assertEqual(self.add(sites=["example.com"]).status_code, 403)
        self.add()
        url = f"{URL}{Channel.objects.get().pk}/"
        with mock.patch("dash.api.channels.can_edit", return_value=False):
            self.assertEqual(self.send("PATCH", url, {"sites": ["example.com"]}).status_code, 403)

    def test_change(self):
        self.add()
        c = Channel.objects.get()
        url = f"{URL}{c.pk}/"
        r = self.send("PATCH", url, {"name": "New", "alerts": ["indexing", "drops"], "sites": ["example.com"]})
        self.assertEqual((r.json()["item"]["name"], r.json()["item"]["alerts"]), ("New", ["drops", "indexing"]))
        Delivery.objects.create(channel=c, alert="drops", title="t")
        self.assertTrue(self.send("PATCH", url, {"paused": True}).json()["item"]["paused"])
        self.assertEqual(Delivery.objects.get().state, "skipped")
        was = Channel.objects.get().since
        self.send("PATCH", url, {"paused": False})
        self.assertGreater(Channel.objects.get().since, was)
        self.assertEqual(self.send("PATCH", url, {}).status_code, 400)
        self.assertEqual(self.send("PATCH", url, {"paused": "yes"}).status_code, 400)

    def test_a_new_address_switches_it_on(self):
        self.add()
        Channel.objects.update(off_at="2026-12-01T00:00:00Z", off_note="gone", fails=9)
        url = f"{URL}{Channel.objects.get().pk}/"
        self.assertEqual(self.send("PATCH", url, {"address": DISCORD}).status_code, 400)
        self.send("PATCH", url, {"address": SLACK + "2"})
        c = Channel.objects.get()
        self.assertEqual((c.on, c.off_note, c.fails, crypto.decrypt(c.secret)), (True, "", 0, SLACK + "2"))

    def test_new_addresses_an_hour(self):
        self.add()
        url = f"{URL}{Channel.objects.get().pk}/"
        for n in range(59):
            self.assertEqual(self.send("PATCH", url, {"address": f"{SLACK}{n}"}).status_code, 200)
        r = self.send("PATCH", url, {"address": SLACK + "x"})
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (429, "rate_limited"))
        self.assertEqual(self.add("discord").status_code, 429)
        self.assertEqual(crypto.decrypt(Channel.objects.get().secret), SLACK + "58")
        self.assertEqual(self.send("PATCH", url, {"name": "Other"}).status_code, 200)

    def test_test_message(self):
        self.add()
        url = f"{URL}{Channel.objects.get().pk}/test/"
        d = self.send("POST", url).json()["delivery"]
        self.assertEqual((d["state"], d["title"], d["alert"]), ("sent", "Test from Rank by Data", ""))
        self.assertEqual(self.sent()["text"], "Test from Rank by Data")
        self.post.return_value = wire.Answer(status=404, text="no_service")
        d = self.send("POST", url).json()["delivery"]
        self.assertEqual((d["state"], d["why"]), ("failed", "Slack says this webhook was removed"))
        # a test never switches it off
        self.assertTrue(Channel.objects.get().on)
        rows = self.client.get(f"{URL}deliveries/").json()["items"]
        self.assertEqual([r["state"] for r in rows], ["failed", "sent"])
        with mock.patch("dash.api.channels.TESTS", 2):
            self.assertEqual(self.send("POST", url).status_code, 429)

    def test_new_signing_secret(self):
        first = self.add("webhook").json()["signing"]
        c = Channel.objects.get()
        second = self.send("POST", f"{URL}{c.pk}/signing/").json()["signing"]
        c.refresh_from_db()
        self.assertEqual((first != second, crypto.decrypt(c.signing)), (True, second))
        self.add()
        slack = Channel.objects.get(kind="slack")
        self.assertEqual(self.send("POST", f"{URL}{slack.pk}/signing/").status_code, 400)

    def test_someone_else(self):
        c = self.channel(user=User.objects.create_user("bob"))
        Delivery.objects.create(channel=c, title="theirs")
        for method, path in (("PATCH", ""), ("DELETE", ""), ("POST", "test/"), ("POST", "signing/")):
            self.assertEqual(self.send(method, f"{URL}{c.pk}/{path}", {"name": "x"}).status_code, 404)
        self.assertEqual(self.client.get(f"{URL}deliveries/?channel={c.pk}").status_code, 404)
        self.assertEqual(self.client.get(f"{URL}deliveries/").json()["items"], [])
        self.assertFalse(self.post.called)

    def test_remove(self):
        self.add()
        url = f"{URL}{Channel.objects.get().pk}/"
        self.send("POST", f"{url}test/")
        self.assertEqual(self.send("DELETE", url).status_code, 200)
        self.assertEqual((Channel.objects.count(), Delivery.objects.count()), (0, 0))

    def test_page(self):
        self.assertContains(self.client.get("/account/channels/"), "Slack and webhooks")


class DataTests(Base):
    def setUp(self):
        super().setUp()
        self.mine = self.channel("webhook", name="My server", sites=[self.site])
        bob = User.objects.create_user("bob")
        BingConnection.objects.create(owner=bob, secret="x")
        self.theirs = self.channel(user=bob, name="Bobs room")
        for c in (self.mine, self.theirs):
            row = Delivery.objects.create(channel=c, alert="drops", title=f"Drops for {c.name}", state="sent")
            row.sites.set([self.site])
            Told.objects.create(channel=c, ref="drop:1")

    def test_in_the_download(self):
        data = exports.account_json(self.user)
        self.assertEqual([(c["name"], c["sites"]) for c in data["alert_channels"]], [("My server", ["example.com"])])
        self.assertEqual([d["title"] for d in data["alert_deliveries"]], ["Drops for My server"])
        text = json.dumps(data, default=str)
        for word in (*SECRETS, HOOK, self.mine.secret, "Bob"):
            self.assertNotIn(word, text)
        self.assertFalse([m for m, _ in exports.tables() if m._meta.app_label == "hooks"])

    def test_gone_with_the_site_and_the_account(self):
        self.site.delete()
        # titles name the site
        self.assertFalse(Delivery.objects.exists())
        self.mine.refresh_from_db()
        self.assertEqual((self.mine.limited, self.mine.sites.count()), (True, 0))
        self.user.delete()
        self.assertEqual(list(Channel.objects.all()), [self.theirs])
        self.assertEqual(Told.objects.count(), 1)

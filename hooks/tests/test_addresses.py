import socket
from unittest import mock

from django.test import SimpleTestCase

from hooks import addresses
from tracker.api.common import BadInput

from .base import DISCORD, HOOK, PUBLIC, SLACK, TEAMS


class AddressTests(SimpleTestCase):
    def setUp(self):
        patch = mock.patch("socket.getaddrinfo", return_value=PUBLIC)
        self.dns = patch.start()
        self.addCleanup(patch.stop)

    def bad(self, kind, url, words=""):
        with self.assertRaises(BadInput) as e:
            addresses.clean(kind, url)
        self.assertIn(words, str(e.exception))

    def test_good_ones(self):
        for kind, url in (("slack", SLACK), ("slack", SLACK.replace("slack.com", "slack-gov.com")), ("teams", TEAMS),
                          ("teams", TEAMS.replace("direct/", "direct/cu/12/")), ("discord", DISCORD), ("webhook", HOOK),
                          ("discord", DISCORD.replace("/api/", "/api/v10/").replace("discord.com", "ptb.discord.com"))):
            self.assertEqual(addresses.clean(kind, f" {url} "), url)

    def test_each_service_has_its_own_host(self):
        for kind, url in (("slack", SLACK), ("teams", TEAMS), ("discord", DISCORD)):
            host = url.split("/")[2]
            for other in ("evil.example", f"{host}.evil.example".replace(":443", ""), f"evil.example/{host}",
                          f"evil{host}".replace(":443", ""), f"user@{host}", f"{host}:8443".replace(":443:", ":")):
                if kind == "teams" and other.startswith("evildefault1"):
                    continue
                self.bad(kind, url.replace(host, other, 1))
            self.bad(kind, url.replace("https:", "http:"))
            self.bad("webhook", url, "Pick Slack, Teams, Discord or Telegram")

    def test_old_and_wrong_ones_say_what_to_do(self):
        self.bad("teams", "https://acme.webhook.office.com/webhookb2/1", "Workflows")
        self.bad("teams", "https://outlook.office.com/webhook/1", "Workflows")
        self.bad("teams", "https://prod-1.westus.logic.azure.com:443/workflows/1", "copy its new one")
        self.bad("teams", TEAMS.split("&sig")[0], "cut off")
        self.bad("slack", "https://hooks.slack.com/triggers/T1/2/x", "incoming webhook")
        self.bad("discord", DISCORD + "/slack", "Remove /slack")
        for junk in ("", None, 5, "hello", "https://", "https://a b.example/", "https://[::1", "https://x.example:99999/",
                     "https://x.example/" + "a" * 2000, "javascript:alert(1)", "https://hooks.example/\\@x"):
            self.bad("webhook", junk)

    def test_no_private_addresses(self):
        for ip in ("127.0.0.1", "10.1.2.3", "169.254.169.254", "192.168.1.4", "::1", "fd00::1", "100.64.0.1"):
            self.dns.return_value = [(2, 1, 6, "", (ip, 443))]
            self.bad("webhook", HOOK, "private")
        self.dns.side_effect = socket.gaierror
        self.bad("webhook", HOOK, "No server was found")

    def test_hint_shows_little(self):
        self.assertEqual(addresses.hint("slack", SLACK), "hooks.slack.com, ends in CRET")
        self.assertEqual(addresses.hint("teams", TEAMS), "powerplatform.com, ends in Tsig")

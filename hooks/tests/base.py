import json
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from hooks import addresses, wire
from hooks.models import Channel
from tracker import crypto
from tracker.models import AlertEvent, BingConnection, Site

User = get_user_model()
D = "example.com"
SLACK = "https://hooks.slack.com/services/T0001/B0001/abcdSECRET"
TEAMS = ("https://default1.aa.environment.api.powerplatform.com:443/powerautomate/automations/direct/workflows/a1b2/"
         "triggers/manual/paths/invoke?api-version=1&sp=%2Ftriggers%2Fmanual%2Frun&sv=1.0&sig=SECRETsig")
DISCORD = "https://discord.com/api/webhooks/1234/tok-SECRET_1"
BOT = "123456:ABC-DEF1234_SECRETtoken"
TELEGRAM = f"https://api.telegram.org/bot{BOT}/sendMessage?chat_id=-1001"
HOOK = "https://hooks.shop.example/in?key=SECRETkey"
ADDRESS = {"slack": SLACK, "teams": TEAMS, "discord": DISCORD, "telegram": TELEGRAM, "webhook": HOOK}
NO_EMAIL = {"EMAIL_HOST": "", "SITE_URL": "https://app.example.com"}
OK = wire.Answer(status=200, text="ok")
PUBLIC = [(2, 1, 6, "", ("93.184.216.34", 443))]


@override_settings(**NO_EMAIL)
class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("ann", email="ann@example.com", password="pw-test-123")
        self.bing = BingConnection.objects.create(owner=self.user, secret="x")
        self.site = self.make_site(D)
        self.client.force_login(self.user)
        # no network, no waiting
        dns = mock.patch("socket.getaddrinfo", return_value=PUBLIC)
        self.dns = dns.start()
        self.addCleanup(dns.stop)
        post = mock.patch("hooks.wire.post", return_value=OK)
        self.post = post.start()
        self.addCleanup(post.stop)
        nap = mock.patch("hooks.sender.time.sleep")
        nap.start()
        self.addCleanup(nap.stop)

    def make_site(self, domain, bing=None):
        return Site.objects.create(name=domain, domain=domain, bing_conn=bing or self.bing,
                                   bing_site_url=f"https://{domain}/")

    def channel(self, kind="slack", user=None, sites=(), since=None, **kw):
        kw = {"alerts": [a for a, _ in Channel.ALERTS], "name": f"My {kind}", **kw}
        c = Channel.objects.create(user=user or self.user, kind=kind, secret=crypto.encrypt(ADDRESS[kind]),
                                   hint="x", limited=bool(sites), since=since or timezone.now() - timedelta(days=30),
                                   signing=crypto.encrypt(addresses.new_signing()) if kind == "webhook" else "", **kw)
        c.sites.set(sites)
        return c

    def event(self, site=None, user=None, label="", **kw):
        day = timezone.localdate()
        site = site or self.site
        kw = {"kind": "site", "key": label, "metric": "clicks", "before": 350, "after": 140, "change_pct": -60, **kw}
        return AlertEvent.objects.create(user=user or self.user, site=site, label=label or site.domain,
                                         window_start=day - timedelta(days=6), window_end=day, **kw)

    def sent(self, n=-1):
        return json.loads(self.post.call_args_list[n].args[1])

    def headers(self, n=-1):
        return self.post.call_args_list[n].args[2]

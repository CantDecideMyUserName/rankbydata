from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from accounts import ratelimit
from accounts.models import RateCounter

from .fake import PASSWORD


class LoginTests(TestCase):
    def test_a_user_logs_in(self):
        boss = get_user_model().objects.create_user("boss@example.com", password=PASSWORD, is_staff=True)
        res = self.client.post("/login/", {"username": "boss@example.com", "password": "wrong"})
        self.assertContains(res, "Wrong username or password.")
        res = self.client.post("/login/", {"username": "boss@example.com", "password": PASSWORD})
        self.assertRedirects(res, "/")
        self.assertEqual(self.client.get("/login/").wsgi_request.user.pk, boss.pk)


class RateLimitTests(TestCase):
    def ip(self, proxy, **meta):
        with override_settings(TRUST_PROXY=proxy):
            return ratelimit.client_ip(RequestFactory().get("/", REMOTE_ADDR="127.0.0.1", **meta))

    def test_visitor_address(self):
        fake = {"HTTP_X_FORWARDED_FOR": "1.1.1.1, 203.0.113.9", "HTTP_CF_CONNECTING_IP": "198.51.100.4"}
        self.assertEqual(self.ip("", **fake), "127.0.0.1")
        self.assertEqual(self.ip("nginx", **fake), "203.0.113.9")
        self.assertEqual(self.ip("cloudflare", **fake), "198.51.100.4")
        self.assertEqual(ratelimit.network("2001:db8::1"), ratelimit.network("2001:db8::ffff"))

    def test_window_and_cleanup(self):
        self.assertEqual([ratelimit.too_many("t", "a", 2, 60) for _ in range(3)][:2], [False, False])
        self.assertFalse(ratelimit.too_many("t", "b", 2, 60))
        RateCounter.objects.update(expires=timezone.now() - timedelta(minutes=5))
        self.assertEqual(RateCounter.objects.count(), 2)

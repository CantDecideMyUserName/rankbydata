from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from tracker.models import Site, UserSitePref
from tracker.sitechoice import visible_sites


class ChooseSitesTests(TestCase):
    def setUp(self):
        self.a = Site.objects.create(name="a", domain="a.example")
        self.b = Site.objects.create(name="b", domain="b.example")
        self.c = Site.objects.create(name="c", domain="c.example")
        self.user = User.objects.create_user("owner", password="pw-test-123", is_staff=True)
        self.other = User.objects.create_user("other", password="pw-test-123")
        self.client.force_login(self.user)
        self.url = reverse("rt:choose_sites")

    def test_needs_login(self):
        res = Client().get(self.url)
        self.assertEqual(res.status_code, 302)

    def test_csrf_required(self):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.user)
        self.assertEqual(strict.post(self.url, {"show": [str(self.a.pk)]}).status_code, 403)

    def test_visible_sites_keeps_current(self):
        UserSitePref.objects.create(user=self.user, site=self.b, hidden=True)
        self.assertEqual([s.domain for s in visible_sites(self.user)], ["a.example", "c.example"])
        self.assertEqual([s.domain for s in visible_sites(self.user, keep=self.b)],
                         ["a.example", "b.example", "c.example"])
        self.assertEqual(len(visible_sites(self.other)), 0)
        self.other.is_staff = True
        self.assertEqual(len(visible_sites(self.other)), 3)

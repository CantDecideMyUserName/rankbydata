import json

from django.contrib.auth import get_user_model
from django.test import Client, TestCase

from accounts.tests.fake import LoginMixin
from tracker.models import Site

User = get_user_model()
SHOPPER = "walker@example.com"


class Base(LoginMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.boss = User.objects.create_user("boss", is_superuser=True, is_staff=True)
        self.helper = User.objects.create_user("helper", is_staff=True)
        self.log_in_as(SHOPPER)
        self.walker = User.objects.get(username=SHOPPER)

    def as_user(self, user):
        client = Client()
        client.force_login(user)
        return client

    def post(self, client, url, **data):
        return client.post(url, json.dumps(data), content_type="application/json")


class PageTests(Base):
    def test_sections_a_person_sees(self):
        html = self.client.get("/account/").content.decode()
        menu = html[html.index('class="sn"'):html.index("</nav>", html.index('class="sn"'))]
        for name in ("Profile", "Connections", "AI", "Keys for AI apps", "Emails"):
            self.assertIn(f"{name}</a>", menu)
        for name in ("Users", "Trash"):
            self.assertNotIn(name, menu)
        self.assertIn("Users</a>", self.as_user(self.helper).get("/account/").content.decode())
        self.assertNotIn("Trash</a>", self.as_user(self.helper).get("/account/").content.decode())

    def test_no_developer_words(self):
        for section in ("", "connections/", "ai/", "keys/", "emails/"):
            text = self.client.get(f"/account/{section}").content.decode()
            for word in ("SITE_URL", "service account", "server key", "DeepSeek", "MCP"):
                self.assertNotIn(word, text, section)


class UserTests(Base):
    URL = "/api/account/users/"

    def test_people_get_nothing(self):
        self.assertEqual(self.client.get(self.URL).status_code, 404)
        self.assertEqual(self.post(self.client, self.URL, name="x", password="Blue-horse-91").status_code, 404)
        for action in ("promote", "reset", "deactivate"):
            r = self.post(self.client, f"{self.URL}{self.walker.pk}/", action=action, password="Blue-horse-91")
            self.assertEqual(r.status_code, 404)
        self.walker.refresh_from_db()
        self.assertFalse(self.walker.is_staff)

    def test_add_and_change(self):
        boss = self.as_user(self.boss)
        r = self.post(boss, self.URL, name="mia", password="Blue-horse-battery-91")
        self.assertEqual(r.status_code, 201)
        self.assertNotContains(r, "Blue-horse-battery-91", status_code=201)
        mia = User.objects.get(username="mia")
        self.assertTrue(mia.check_password("Blue-horse-battery-91"))
        self.assertEqual(self.post(boss, self.URL, name="tom", password="123").status_code, 400)
        rows = self.post(boss, f"{self.URL}{mia.pk}/", action="promote").json()["users"]
        self.assertTrue(next(u for u in rows if u["name"] == "mia")["admin"])
        self.post(boss, f"{self.URL}{mia.pk}/", action="deactivate")
        mia.refresh_from_db()
        self.assertFalse(mia.is_active)
        self.assertEqual(self.post(boss, f"{self.URL}{mia.pk}/", action="create").status_code, 400)

    def test_staff_cannot_touch_the_owner(self):
        helper = self.as_user(self.helper)
        row = next(u for u in helper.get(self.URL).json()["users"] if u["name"] == "boss")
        self.assertEqual((row["can_reset"], row["can_change"]), (False, False))
        for action in ("demote", "deactivate", "reset"):
            r = self.post(helper, f"{self.URL}{self.boss.pk}/", action=action, password="Blue-horse-battery-91")
            self.assertGreaterEqual(r.status_code, 400)
        self.boss.refresh_from_db()
        self.assertTrue(self.boss.is_active and self.boss.is_superuser)


class TrashTests(Base):
    def test_back_and_gone(self):
        site = Site.objects.create(domain="shop.example", name="Shop")
        boss = self.as_user(self.boss)
        self.assertEqual(self.post(boss, "/api/s/shop.example/settings/trash/").json()["next"], "/sites/")
        rows = boss.get("/api/account/trash/").json()["sites"]
        self.assertEqual([(s["domain"], s["by"]) for s in rows], [("shop.example", "boss")])
        for user in (self.walker, self.helper):
            client = self.as_user(user)
            self.assertEqual(client.get("/api/account/trash/").status_code, 404)
            self.assertEqual(client.delete(f"/api/account/trash/{site.pk}/").status_code, 404)
        self.assertEqual(self.post(boss, f"/api/account/trash/{site.pk}/").json()["sites"], [])
        self.assertTrue(Site.objects.filter(domain="shop.example").exists())

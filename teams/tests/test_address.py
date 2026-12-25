import re

from django.core import mail
from django.test import Client, TestCase

from accounts.tests.fake import PASSWORD
from teams.models import Member, TypedEmail, email_of
from tracker.models import OppAction

from .base import TeamMixin, User


class AddressTests(TeamMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.pam = self.made("pam")

    def made(self, name, **extra):
        user = User.objects.create_user(name, "", password=PASSWORD, **extra)
        user.client = Client()
        user.client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
        return user

    def link(self, n=-1):
        return re.search(r"https://app\.example(/confirm-address/\?t=\S+)", mail.outbox[n].body)[1]

    def type_in(self, email="pam@work.example"):
        self.send(self.pam, "PUT", "email/prefs/", {"email": email}, 200)

    def test_a_typed_address_waits_for_its_link(self):
        self.type_in()
        self.assertEqual((mail.outbox[-1].to, email_of(self.fresh(self.pam))), (["pam@work.example"], ""))
        self.assertFalse(self.get(self.pam, "email/prefs/")["email_confirmed"])
        # alerts go there already
        self.assertEqual(self.fresh(self.pam).email, "pam@work.example")
        self.invite("pam@work.example")
        token = self.token()
        self.assertContains(self.join(self.pam.client, token), "Confirm your email address first", status_code=409)
        self.assertEqual(self.pam.client.get(self.link()).status_code, 302)
        self.assertTrue(self.get(self.pam, "email/prefs/")["email_confirmed"])
        self.join(self.pam.client, token)
        self.assertEqual(Member.objects.get().user, self.pam)

    def test_only_that_login_and_that_address(self):
        self.type_in()
        link = self.link()
        for who in (self.boss, self.made("other")):
            who.client.get(link)
            self.assertEqual(email_of(self.fresh(self.pam)), "")
        self.assertIn("/login/", Client().get(link)["Location"])
        self.type_in("ceo@big.example")
        self.pam.client.get(link)
        self.pam.client.get("/confirm-address/?t=x")
        self.assertEqual(email_of(self.fresh(self.pam)), "")

    def test_set_by_staff_counts(self):
        root = self.made("root", is_staff=True, is_superuser=True)
        self.type_in()
        self.send(root, "PUT", f"email/prefs/?user={self.pam.pk}", {"email": "pam@home.example"}, 200)
        self.send(root, "PUT", "email/prefs/", {"email": "root@server.example"}, 200)
        self.assertEqual([email_of(self.fresh(u)) for u in (self.pam, root)], ["pam@home.example", "root@server.example"])
        self.assertFalse(TypedEmail.objects.exists())

    def test_a_typed_address_joins_nothing(self):
        Member.objects.create(team=self.member("ann@work.example").place.team, user=self.pam, role="viewer", all_sites=True)
        self.type_in("ceo@big.example")
        shown = [p["email"] for p in self.get(self.boss, "team/")["mine"]["people"]]
        self.assertEqual(shown, ["ann@work.example", "pam"])
        self.invite("ceo@big.example")

    def test_no_flood(self):
        for n in range(8):
            self.type_in(f"p{n}@work.example")
        self.assertEqual(len(mail.outbox), 5)


class PageTests(TeamMixin, TestCase):
    def test_only_pages_of_the_site(self):
        for key, code in (("https://one.example/a/", 201), ("http://www.one.example/b/", 201), ("https://blog.one.example/", 201),
                          ("https://one.example/a/#2", 201), ("https://evilone.example/", 400), ("javascript:alert(1)", 400),
                          ("https://one.example@evil.example/", 400), ("//evil.example/", 400), ("https://[", 400)):
            self.send(self.boss, "POST", "s/one.example/opps/action/items/", {"kind": "decay", "key": key, "status": "done"}, code)
            self.send(self.boss, "POST", "s/two.example/tasks/", {"opportunity": {"kind": "decay", "key": key}}, 400)
        self.send(self.boss, "POST", "s/one.example/opps/action/items/", {"kind": "striking", "key": "https://evil.example/", "status": "done"}, 400)
        self.assertEqual(OppAction.objects.count(), 4)

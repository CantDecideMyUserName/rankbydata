import json
import re
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import Client, override_settings

from accounts.tests.fake import LoginMixin
from teams.models import Member, Team
from tracker.models import GoogleConnection, Site

User = get_user_model()
MAIL = {"EMAIL_HOST": "stand-in.invalid", "DEFAULT_FROM_EMAIL": "x@stand-in.invalid", "SITE_URL": "https://app.example"}


class TeamMixin(LoginMixin):
    def setUp(self):
        super().setUp()
        patch = override_settings(**MAIL)
        patch.enable()
        self.addCleanup(patch.disable)
        for name in ("socket.getaddrinfo", "subprocess.Popen"):
            patch = mock.patch(name, side_effect=OSError)
            patch.start()
            self.addCleanup(patch.stop)
        self.boss = self.person("boss@agency.example")
        self.one, self.two = self.site("one.example", self.boss), self.site("two.example", self.boss)
        self.stranger = self.person("stranger@else.example")
        self.foreign = self.site("foreign.example", self.stranger)

    def person(self, email):
        client = Client()
        self.log_in_as(email, client=client)
        user = User.objects.get(email=email)
        user.client = client
        return user

    def site(self, domain, owner):
        conn = None
        if owner:
            conn, _ = GoogleConnection.objects.get_or_create(owner=owner, client_email=owner.email, defaults={"secret": "x"})
        return Site.objects.create(name=domain, domain=domain, google_conn=conn, gsc_property=f"sc-domain:{domain}")

    def member(self, email="ann@work.example", role="member", sites=None, owner=None):
        user = User.objects.filter(email=email).first() or self.person(email)
        if not hasattr(user, "client"):
            user.client = Client()
            self.log_in(email, client=user.client)
        team, _ = Team.objects.get_or_create(owner=owner or self.boss)
        place = Member.objects.create(team=team, user=user, role=role, all_sites=sites is None)
        place.sites.set(sites or [])
        user.place = place
        return user

    def send(self, user, method, path, data=None, ok=None):
        res = user.client.generic(method, f"/api/{path}", json.dumps(data or {}), content_type="application/json")
        if ok is not None:
            self.assertEqual(res.status_code, ok, res.content[:400])
        return res

    def get(self, user, path, ok=200):
        res = user.client.get(f"/api/{path}")
        self.assertEqual(res.status_code, ok, res.content[:400])
        return res.json()

    def invite(self, email="ann@work.example", by=None, ok=201, **data):
        data = {"email": email, "role": "member", "all_sites": True, **data}
        return self.send(by or self.boss, "POST", "team/invites/", data, ok)

    def token(self, n=-1):
        return re.search(r"/join/#token=(\S+)", mail.outbox[n].body)[1]

    def join(self, client, token):
        return client.post("/join/", {"token": token}, follow=True)

    def fresh(self, user):
        return User.objects.get(pk=user.pk)

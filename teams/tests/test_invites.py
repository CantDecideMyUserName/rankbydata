from datetime import timedelta
from unittest import mock

from django.core import mail
from django.test import Client, TestCase
from django.utils import timezone

from teams.models import Invite, Member
from tracker.access import role_on

from .base import TeamMixin


class InviteTests(TeamMixin, TestCase):

    def test_someone_with_a_login_joins_after_logging_in(self):
        ann = self.person("ann@work.example")
        self.invite()
        guest = Client()
        self.join(guest, self.token())
        self.log_in("ann@work.example", client=guest)
        guest.get("/join/")
        self.assertEqual(role_on(ann, self.one), "member")

    def test_the_link_works_once(self):
        ann = self.person("ann@work.example")
        self.invite()
        token = self.token()
        self.join(ann.client, token)
        self.assertEqual(role_on(ann, self.one), "member")
        ann.team_places.all().delete()
        self.assertContains(self.join(ann.client, token), "expired or was already used", status_code=400)
        self.assertIsNone(role_on(self.fresh(ann), self.one))

    def test_the_link_ends_after_a_week(self):
        ann = self.person("ann@work.example")
        self.invite()
        self.assertAlmostEqual(Invite.objects.get().expires, timezone.now() + timedelta(days=7), delta=timedelta(minutes=5))
        Invite.objects.update(expires=timezone.now() - timedelta(seconds=1))
        self.assertContains(self.join(ann.client, self.token()), "expired or was already used", status_code=400)
        self.assertFalse(Member.objects.exists())

    def test_only_the_invited_email(self):
        self.invite()
        res = self.join(self.stranger.client, self.token())
        self.assertContains(res, "This invite is for a***@work.example", status_code=403)
        self.assertNotContains(res, "ann@work.example", status_code=403)
        self.assertFalse(Member.objects.exists())
        # still there for the right person
        self.assertEqual(Invite.objects.count(), 1)

    def test_sending_again_ends_the_old_link(self):
        ann = self.person("ann@work.example")
        self.invite()
        row = Invite.objects.get()
        self.send(self.boss, "POST", f"team/invites/{row.pk}/", ok=200)
        self.assertEqual(len(mail.outbox), 2)
        self.assertContains(self.join(ann.client, self.token(0)), "already used", status_code=400)
        self.join(ann.client, self.token(1))
        self.assertEqual(role_on(ann, self.one), "member")

    def test_cancel(self):
        ann = self.person("ann@work.example")
        self.invite()
        self.send(self.boss, "DELETE", f"team/invites/{Invite.objects.get().pk}/", ok=200)
        self.assertContains(self.join(ann.client, self.token()), "already used", status_code=400)

    def test_the_token_is_never_kept_or_shown(self):
        res = self.invite()
        row = Invite.objects.get()
        self.assertNotIn(self.token(), res.content.decode())
        self.assertNotIn(row.token_hash, res.content.decode())
        self.assertEqual(row.token_hash, Invite.hash_token(self.token()))
        guest = Client()
        guest.post("/join/", {"token": self.token()})
        self.assertNotIn(self.token(), str(dict(guest.session)))

    def test_what_is_refused(self):
        for data, code in (({"email": "nope"}, 400), ({"role": "owner"}, 400), ({"role": None}, 400),
                           ({"all_sites": False}, 400), ({"all_sites": "yes"}, 400),
                           ({"all_sites": False, "sites": ["foreign.example"]}, 404),
                           ({"all_sites": False, "sites": ["nowhere.example"]}, 404),
                           ({"email": "boss@agency.example"}, 409)):
            self.invite(ok=code, **data)
        self.member()
        self.invite(ok=409)
        self.assertEqual((mail.outbox, Invite.objects.count()), ([], 0))

    def test_not_too_many(self):
        for _ in range(5):
            self.invite()
        self.assertEqual(self.invite(ok=429).json()["error"]["code"], "rate_limited")
        self.assertEqual(len(mail.outbox), 5)
        # ten mails a day to one person, from anyone
        with mock.patch("teams.actions.TO_ONE", 2):
            self.assertEqual(self.invite(by=self.stranger, ok=429).json()["error"]["code"], "rate_limited")

    def test_an_invite_that_could_not_be_sent_says_so(self):
        with mock.patch("teams.actions.mail.send", return_value={"sent": False, "note": "failed"}):
            self.assertEqual(self.invite(ok=503).json()["error"]["code"], "not_sent")
        invites = self.get(self.boss, "team/")["mine"]["invites"]
        self.assertEqual([(i["email"], i["sent"]) for i in invites], [("ann@work.example", None)])

    def test_a_team_name_cannot_carry_a_link(self):
        for name in ("Win at http://evil.example", "evil.example", "x" * 61, 5):
            self.send(self.boss, "PATCH", "team/", {"name": name}, 400)
        self.send(self.boss, "PATCH", "team/", {"name": " Acme  Agency "}, 200)
        self.invite()
        self.assertIn("Join Acme Agency", mail.outbox[0].body)

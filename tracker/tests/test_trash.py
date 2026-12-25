from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from tracker.models import Keyword, Site

User = get_user_model()


class TrashTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("owner", password="pw-owner-123", is_superuser=True)
        self.staff = User.objects.create_user("staff", password="pw-staff-123", is_staff=True)
        self.member = User.objects.create_user("member", password="pw-member-12")
        self.site = Site.objects.create(domain="a.com", gsc_property="sc-domain:a.com")
        Keyword.objects.create(site=self.site, text="a")

    def trash(self, user):
        self.client.force_login(user)
        return self.client.post("/api/s/a.com/settings/trash/", content_type="application/json")

    def test_member_cannot_trash(self):
        self.assertEqual(self.trash(self.member).status_code, 404)
        self.assertTrue(Site.objects.filter(domain="a.com").exists())

    def test_restore(self):
        self.trash(self.owner)
        pk = Site.all_objects.get(domain="a.com").pk
        self.client.post(f"/api/account/trash/{pk}/")
        site = Site.objects.get(domain="a.com")
        self.assertEqual((site.active, site.trashed_at, site.trashed_by), (True, None, None))

    def test_delete_for_good_runs_delete_job(self):
        self.trash(self.owner)
        pk = Site.all_objects.get(domain="a.com").pk
        with mock.patch("tracker.mcp.jobs.start_delete", return_value=True) as start:
            self.client.delete(f"/api/account/trash/{pk}/")
        self.assertEqual(start.call_args.args[0].domain, "a.com")
        call_command("delete_site", "--site", "a.com", stdout=mock.MagicMock())
        self.assertFalse(Site.all_objects.filter(domain="a.com").exists())
        self.assertFalse(Keyword.objects.exists())

    def test_live_site_not_purgeable(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.delete(f"/api/account/trash/{self.site.pk}/").status_code, 404)
        self.assertTrue(Site.objects.filter(pk=self.site.pk).exists())

    def test_discover_skips_trashed(self):
        self.trash(self.owner)
        with mock.patch("tracker.sources.gsc.list_properties", return_value=["sc-domain:a.com"]), \
                mock.patch("tracker.sources.bing.list_sites", return_value=[]), \
                mock.patch("tracker.sources.ga4.list_properties", return_value=[]), \
                mock.patch("tracker.sources.ga4.default_stream_hosts", return_value=[]):
            call_command("discover_sites", stdout=mock.MagicMock())
        self.assertEqual(Site.all_objects.filter(domain="a.com").count(), 1)
        self.assertFalse(Site.objects.filter(domain="a.com").exists())

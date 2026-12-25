import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from tracker import access
from tracker.models import GoogleConnection, Portfolio, Site

U = get_user_model()
PW = "pw-test-123-long"


class DataSourcePivot(TestCase):
    def setUp(self):
        self.admin = U.objects.create_user("boss", password=PW, is_staff=True)
        self.member = U.objects.create_user("m", password=PW)
        self.mine = Site.objects.create(domain="mine.com", name="m", gsc_property="sc-domain:mine.com")
        Site.objects.create(domain="victim.com", name="v", gsc_property="sc-domain:victim.com")
        p = Portfolio.objects.create(owner=self.admin, name="P")
        p.sites.add(self.mine)
        p.shared_with.add(self.member)

    def post(self, name, **data):
        body = {"name": "m", "gsc_property": "sc-domain:victim.com", "bing_site_url": "https://victim.com/",
                "ga4_property": "properties/999", **data}
        return self.client.post(reverse(name, args=["mine.com"]), body)

    def test_member_cannot_repoint_data_source(self):
        self.client.force_login(self.member)
        for name in ("rt:settings_data", "rt:settings"):
            self.post(name)
            self.mine.refresh_from_db()
            self.assertEqual(self.mine.gsc_property, "sc-domain:mine.com")
            self.assertEqual(self.mine.bing_site_url, "")
            self.assertEqual(self.mine.ga4_property, "")

    def test_member_cannot_switch_site_off(self):
        self.client.force_login(self.member)
        self.post("rt:settings_data", active="")
        self.mine.refresh_from_db()
        self.assertTrue(self.mine.active)


class DeletedConnection(TestCase):
    def test_delete_clears_properties_and_access(self):
        bob = U.objects.create_user("bob", password=PW)
        conn = GoogleConnection.objects.create(owner=bob, client_email="a@b.iam.gserviceaccount.com", secret="x")
        site = Site.objects.create(domain="bobs.com", name="b", gsc_property="sc-domain:bobs.com",
                                   ga4_property="properties/1", google_conn=conn)
        self.client.force_login(bob)
        r = self.client.post("/api/portfolios/", json.dumps({"name": "keep", "sites": ["bobs.com"]}),
                             content_type="application/json")
        self.assertIn(r.status_code, (200, 201))
        self.client.delete(f"/api/account/connections/google/{conn.pk}/")
        site.refresh_from_db()
        self.assertIsNone(site.google_conn_id)
        self.assertEqual((site.gsc_property, site.ga4_property), ("", ""))
        self.assertFalse(access.can_access(bob, site))
        self.assertEqual(self.client.get(reverse("rt:keywords", args=["bobs.com"])).status_code, 404)


class SharingAndRevocation(TestCase):
    def setUp(self):
        self.admin = U.objects.create_user("boss", password=PW, is_staff=True)
        self.r = U.objects.create_user("r", password=PW)
        self.t = U.objects.create_user("t", password=PW)
        self.site = Site.objects.create(domain="a.com", name="a")
        self.p = Portfolio.objects.create(owner=self.admin, name="P")
        self.p.sites.add(self.site)
        self.p.shared_with.add(self.r)

    def post(self, data):
        return self.client.post("/api/portfolios/", json.dumps(data), content_type="application/json")

    def test_recipient_cannot_reshare(self):
        self.client.force_login(self.r)
        r = self.post({"name": "mine", "sites": ["a.com"], "shared_with": [self.t.pk]})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(access.can_access(self.t, self.site))

    def test_revoke_removes_access_even_with_own_portfolio(self):
        self.client.force_login(self.r)
        self.assertIn(self.post({"name": "mine", "sites": ["a.com"]}).status_code, (200, 201))
        self.p.shared_with.remove(self.r)
        self.assertFalse(access.can_access(self.r, self.site))
        self.assertEqual(self.client.get(reverse("rt:keywords", args=["a.com"])).status_code, 404)

    def test_share_from_non_admin_owner_grants_nothing(self):
        p = Portfolio.objects.create(owner=self.r, name="Mine")
        p.sites.add(self.site)
        p.shared_with.add(self.t)
        self.assertFalse(access.can_access(self.t, self.site))

    def test_demoted_admin_loses_sites_and_shares(self):
        self.admin.is_staff = False
        self.admin.save()
        self.assertFalse(access.sites_for(self.admin).exists())
        self.assertFalse(access.can_access(self.r, self.site))

    def test_inactive_admin_share_grants_nothing(self):
        self.admin.is_active = False
        self.admin.save()
        self.assertFalse(access.can_access(self.r, self.site))

    def test_meta_hides_user_list_from_members(self):
        self.client.force_login(self.r)
        meta = self.client.get("/api/overview/meta/").json()
        self.assertEqual(meta.get("share_users"), [])
        self.assertNotIn("boss", json.dumps(meta.get("share_users")))

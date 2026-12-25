import json
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from PIL import Image

from reports import logo
from tracker.models import GoogleConnection, Site
from tracker.share import links
from tracker.tests.test_share import seed

User = get_user_model()
SHOP, TEA = "shop.example.co.uk", "tea.example"


def picture(size=(400, 120), color="#0F766E", kind="PNG", **extra):
    out = BytesIO()
    Image.new("RGB", size, color).save(out, kind, **extra)
    return out.getvalue()


@override_settings(SITE_URL="https://app.example")
class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.pat, self.sam = (User.objects.create_user(n, f"{n}@mail.example", "pw-test-123") for n in ("pat", "sam"))
        self.shop, self.tea = self.site(self.pat, SHOP), self.site(self.sam, TEA)
        seed(self.shop)
        self.client.force_login(self.pat)
        self.sams = Client()
        self.sams.force_login(self.sam)
        self.anon = Client()

    def site(self, user, domain):
        conn, _ = GoogleConnection.objects.get_or_create(owner=user, defaults={"client_email": f"{user}@g.example",
                                                                              "secret": "x"})
        return Site.objects.create(domain=domain, name=domain.split(".")[0].title(), google_conn=conn,
                                   gsc_property=f"sc-domain:{domain}")

    def send(self, method, path, data=None, client=None):
        return (client or self.client).generic(method.upper(), path, json.dumps(data or {}),
                                               content_type="application/json")

    def design(self, where="/api/report-design/", client=None, **over):
        data = {"on": True, "name": "Northway", "color": "#0F766E", "footer": "hello@northway.example", **over}
        return self.send("put", where, data, client)

    def share(self, site=None, params="range=28d&cmp=prev"):
        site = site or self.shop
        return f"/share/{links.create(site, site.google_conn.owner, params)[1]}/"

    def as_logo(self, raw):
        return logo.as_url(raw)

import csv
import io
import json
import tempfile
import zipfile
from pathlib import Path

from django.apps import apps
from django.core.management import call_command
from django.test import override_settings

from accounts import exports, removal
from accounts.models import DataExport, Removal

from reports.models import Portal, ReportDelivery, ReportHold, ReportReader, ReportSchedule

from .base import SHOP, TEA, Base, picture


class DataTests(Base):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        setting = override_settings(EXPORT_DIR=Path(folder.name) / "exports")
        setting.enable()
        self.addCleanup(setting.disable)
        for user, domain, client in ((self.pat, SHOP, self.client), (self.sam, TEA, self.sams)):
            self.fill(user, domain, client)

    def fill(self, user, domain, client):
        name = f"{user} studio"
        self.design(client=client, name=name, logo=self.as_logo(picture()))
        self.design(f"/api/s/{domain}/report-design/", client=client, name=f"{name}, one site")
        self.send("post", f"/api/s/{domain}/portals/", {"name": f"{user} client", "sites": [domain], "options": {},
                                                        "password": f"{user}-kettle-42"}, client)
        self.send("post", f"/api/s/{domain}/report-emails/", {"day": 0, "emails": [f"client@{user}.example"],
                                                              "options": {}, "message": f"Hi from {user}"}, client)
        schedule = ReportSchedule.objects.get(site__domain=domain)
        ReportDelivery.objects.create(schedule=schedule, reader=schedule.readers.get(), period="2026-11-09",
                                      start="2026-10-12", end="2026-11-08", note="failed: OSError")
        ReportHold.objects.create(schedule=schedule, period="2026-11-16", start="2026-10-19", end="2026-11-15",
                                  note=f"Note from {user}")

    def left(self):
        return {m.__name__: n for m in apps.get_app_config("reports").get_models() if (n := m.objects.count())}

    def test_download(self):
        name, _ = exports.build(DataExport.objects.create(user=self.pat))
        with zipfile.ZipFile(exports.settings.EXPORT_DIR / name) as zf:
            files = {n: zf.read(n) for n in zf.namelist()}
        account = json.loads(files["account.json"])
        self.assertEqual([(d["site__domain"], d["name"]) for d in account["report_designs"]],
                         [(None, "pat studio"), (SHOP, "pat studio, one site")])
        self.assertTrue(files["report-logos/all-sites.png"].startswith(b"\x89PNG"))
        self.assertIn(f"report-logos/{SHOP}.png", files)
        self.assertEqual([(p["name"], p["sites"], p["has_password"]) for p in account["client_portals"]],
                         [("pat client", [SHOP], True)])
        reader, schedule = ReportReader.objects.get(site=self.shop), ReportSchedule.objects.get(site=self.shop)
        self.assertEqual([r["email"] for r in self.rows(files, "report_reader")], ["client@pat.example"])
        self.assertEqual([(r["message"], r["day"]) for r in self.rows(files, "report_schedule")], [("Hi from pat", "0")])
        self.assertEqual([r["note"] for r in self.rows(files, "report_delivery")], ["failed: OSError"])
        self.assertEqual([r["note"] for r in self.rows(files, "report_hold")], ["Note from pat"])
        self.assertEqual([r["reportreader_id"] for r in self.rows(files, "report_schedule_readers")], [str(reader.pk)])
        everything = b"".join(files.values())
        portal = Portal.objects.get(created_by=self.pat)
        for secret in (b"sam", TEA.encode(), portal.password.encode(), portal.token_hash.encode(),
                       reader.secret.encode(), schedule.secret.encode()):
            self.assertNotIn(secret, everything)

    def rows(self, files, name):
        return list(csv.DictReader(io.StringIO(files[f"sites/{SHOP}/{name}.csv"].decode())))

    def test_gone_with_the_account(self):
        both = self.left()
        self.assertTrue(both)
        removal.close(Removal.objects.create(user=self.pat))
        call_command("account_cleanup", stdout=io.StringIO())
        self.assertEqual(self.left(), {name: n // 2 for name, n in both.items()})
        self.assertEqual(self.sams.get("/api/report-design/").json()["design"]["name"], "sam studio")

    def test_gone_with_the_site(self):
        removal.take_out(self.shop)
        for model in (Portal, ReportSchedule):
            self.assertFalse(model.objects.filter(created_by=self.pat).exists())
        removal.purge_sites()
        for model in apps.get_app_config("reports").get_models():
            for field in model._meta.concrete_fields:
                if field.name == "site":
                    self.assertFalse(model.objects.filter(site=self.shop.pk).exists(), model.__name__)

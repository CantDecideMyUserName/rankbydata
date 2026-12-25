import tempfile
from datetime import date
from io import StringIO
from pathlib import Path
from unittest import mock, skipUnless

from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.db import connection, connections
from django.db.migrations.recorder import MigrationRecorder
from django.test import TransactionTestCase

from tracker.management.commands.copy_sqlite import tables
from tracker.models import GscQueryDay, Keyword, LiveCache, Portfolio, Site


class CopySqliteTests(TransactionTestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = str(Path(self.dir.name) / "old.sqlite3")

    def run_copy(self, *args):
        out = StringIO()
        call_command("copy_sqlite", self.path, *args, stdout=out)
        return out.getvalue()

    def test_missing_file(self):
        with self.assertRaisesMessage(CommandError, "No file at"):
            self.run_copy()

    @skipUnless(connection.vendor == "sqlite", "SQLite only")
    def test_needs_postgresql(self):
        Path(self.path).touch()
        with self.assertRaisesMessage(CommandError, "Set DB_NAME"):
            self.run_copy()

    @skipUnless(connection.vendor == "postgresql", "PostgreSQL only")
    def test_copies_rows_links_and_ids(self):
        connections.settings["old"] = {**connections.settings["default"], "ENGINE": "django.db.backends.sqlite3",
                                       "NAME": self.path, "OPTIONS": {}}
        self.addCleanup(lambda: connections.settings.pop("old"))
        allow = mock.patch.object(type(self), "databases", frozenset({"default", "old", "copy_source"}))
        allow.start()
        self.addCleanup(allow.stop)
        with connections["old"].schema_editor() as editor:
            for model in tables():
                if not model._meta.auto_created:
                    editor.create_model(model)
        applied = MigrationRecorder(connections["old"])
        applied.ensure_schema()
        for app, name in MigrationRecorder(connection).applied_migrations():
            applied.record_applied(app, name)
        user = User.objects.using("old").create(username="owner")
        site = Site.objects.using("old").create(pk=41, name="Old", domain="old.example")
        Keyword.objects.using("old").create(site=site, text="trail pass")
        GscQueryDay.objects.using("old").create(site=site, date=date(2026, 11, 1), query="nul\x00here", clicks=3,
                                                impressions=9, position=2.5)
        LiveCache.objects.using("old").create(key="k", payload={"rows": [{"q": "a\x00b"}]})
        Portfolio.objects.using("old").create(owner=user, name="P").sites.add(site)
        connections["old"].close()
        Site.objects.create(name="In the way", domain="here.example")
        with self.assertRaisesMessage(CommandError, "Add --replace"):
            self.run_copy()
        with self.assertRaisesMessage(CommandError, "Totals differ"):
            self.run_copy("--check")
        self.assertIn("Totals match", self.run_copy("--replace"))
        self.assertEqual(list(Site.objects.values_list("pk", "domain")), [(41, "old.example")])
        self.assertEqual(GscQueryDay.objects.get().query, "nulhere")
        self.assertEqual(LiveCache.objects.get().payload, {"rows": [{"q": "ab"}]})
        self.assertEqual(Portfolio.objects.get().sites.get().pk, 41)
        self.assertEqual(Site.objects.create(name="Next", domain="next.example").pk, 42)
        self.assertIn("Totals match", self.run_copy("--replace"))
        self.assertEqual(Site.objects.count(), 1)

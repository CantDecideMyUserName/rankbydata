import io
import json
import tempfile
import zipfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone

from accounts import exports, removal
from accounts.models import DataExport, Removal
from datakeys import live
from datakeys.models import (
    DataChoice, DataJob, DataKey, DataMonth, DataResult, KeywordNumbers, LivePosition, LiveSetting,
)

from .test_system import Base

User = get_user_model()
ALL = (DataKey, DataChoice, DataMonth, DataJob, DataResult, KeywordNumbers, LivePosition, LiveSetting)


class LeaveTests(Base):
    def setUp(self):
        super().setUp()
        self.add_key(self.me)
        self.go("positions")
        self.go("volume")
        self.go("ideas", keyword="blue shoes")
        live.change(self.me, self.site, {"every": "daily"})
        DataChoice.objects.create(user=self.me, job="volume", tool="test_tool")

    def test_in_the_download(self):
        row = DataExport.objects.create(user=self.me, state="working", created=timezone.now())
        with tempfile.TemporaryDirectory() as folder, override_settings(EXPORT_DIR=Path(folder)):
            name, _ = exports.build(row)
            zf = zipfile.ZipFile(io.BytesIO((Path(folder) / name).read_bytes()))
        files = {n.rsplit("/", 1)[-1] for n in zf.namelist()}
        self.assertLessEqual({"data_job.csv", "data_result.csv", "keyword_numbers.csv", "live_position.csv",
                              "live_setting.csv"}, files)
        mine = json.loads(zf.read("account.json"))["data_keys"]
        self.assertEqual((mine["keys"][0]["tool"], mine["keys"][0]["monthly_limit"]), ("Test tool", 5))
        self.assertEqual(mine["chosen"], [{"job": "Search volume and difficulty", "tool": "Test tool"}])
        self.assertAlmostEqual(mine["used"][0]["used"], 0.012 + 0.012 + 0.024)
        every = b"".join(zf.read(n) for n in zf.namelist()).decode()
        self.assertNotIn("test-key-good", every)
        self.assertNotIn(DataKey.objects.get().secret, every)

    def test_someone_elses_rows_are_not_in_it(self):
        # rows paid by another person
        LivePosition.objects.filter(text="red shoes").update(user=self.other)
        row = DataExport.objects.create(user=self.me, state="working", created=timezone.now())
        with tempfile.TemporaryDirectory() as folder, override_settings(EXPORT_DIR=Path(folder)):
            name, _ = exports.build(row)
            zf = zipfile.ZipFile(io.BytesIO((Path(folder) / name).read_bytes()))
        text = zf.read("sites/mine.example/live_position.csv").decode()
        self.assertIn("blue shoes", text)
        self.assertNotIn("red shoes", text)

    def test_gone_after_leaving(self):
        gone = Removal.objects.create(user=self.me, asked=timezone.now())
        with mock.patch.object(removal, "start"):
            removal.close(gone)
        # the key goes at once
        self.assertFalse(DataKey.objects.exists())
        removal.cleanup()
        self.assertEqual([m.__name__ for m in ALL if m.objects.exists()], [])

    def test_gone_with_the_site(self):
        removal.take_out(self.site)
        removal.purge_sites()
        self.assertEqual({m for m in ALL if m.objects.exists()}, {DataKey, DataChoice, DataMonth})

    def test_a_site_in_the_bin_is_not_checked(self):
        LiveSetting.objects.update(next_run=timezone.now() - timedelta(hours=1))
        self.assertEqual(live.due().count(), 1)
        type(self.site).all_objects.update(trashed_at=timezone.now())
        self.assertEqual(live.due().count(), 0)

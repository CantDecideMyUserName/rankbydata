import importlib.util
import os
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.management import get_commands
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
spec = importlib.util.spec_from_file_location("docker_start", ROOT / "deploy/docker/start.py")
start = importlib.util.module_from_spec(spec)
spec.loader.exec_module(start)


def at(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=UTC)


class DockerTest(SimpleTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def jobs(self):
        return {job.name.removeprefix("rank-by-data-"): job for job in start.jobs(self.folder)}

    def test_every_timer_of_the_server_runs_here_too(self):
        jobs = self.jobs()
        timers = {f.stem.removeprefix("rank-by-data-") for f in (ROOT / "deploy/systemd").glob("*.timer")}
        self.assertEqual(set(jobs), timers - {"backup"})
        for job in jobs.values():
            self.assertGreaterEqual(job.limit, 900, job.name)
            for command in job.commands:
                self.assertIn(command.split()[0], get_commands(), job.name)

    def test_the_times_are_the_servers(self):
        # 2026-12-26 is a Saturday
        for name, after, wanted in [
            ("sync", "2026-12-26 03:00", "2026-12-26 08:30"), ("sync", "2026-12-26 20:30", "2026-12-27 02:30"),
            ("uptime", "2026-12-26 10:07", "2026-12-26 10:22"), ("uptime", "2026-12-26 10:52", "2026-12-26 11:07"),
            ("indexnow", "2026-12-26 10:01", "2026-12-26 10:10"), ("channels", "2026-12-26 10:00", "2026-12-26 10:02"),
            ("audit", "2026-12-26 10:20", "2026-12-26 10:45"), ("reports", "2026-12-26 20:20", "2026-12-27 05:20"),
            ("alerts", "2026-12-26 06:00", "2026-12-27 06:00"), ("weekly", "2026-12-26 10:00", "2026-12-28 01:30"),
        ]:
            self.assertEqual(self.jobs()[name].after(at(after)), at(wanted), (name, after))

    def test_a_missed_job_runs_once_and_never_twice_at_a_time(self):
        self.jobs()
        stamp = self.folder / "rank-by-data-sync"
        long_ago = at("2026-12-20 03:00").timestamp()
        os.utime(stamp, (long_ago, long_ago))
        job, now = self.jobs()["sync"], at("2026-12-26 10:00")
        with mock.patch.object(start.subprocess, "Popen") as popen:
            popen.return_value.poll.return_value = None
            job.tick(now)
            job.tick(now)
            job.tick(at("2026-12-26 14:30"))
            self.assertEqual(popen.call_count, 1)
            popen.return_value.poll.return_value = 0
            job.tick(at("2026-12-26 20:30"))
            self.assertEqual(popen.call_count, 2)
        self.assertIn("manage.py sync", popen.call_args.args[0][-1])

    def test_a_job_over_its_time_is_stopped(self):
        job = self.jobs()["channels"]
        job.process, job.started = mock.Mock(**{"poll.return_value": None}), start.time.monotonic() - job.limit - 5
        job.tick(at("2026-01-01 00:00"))
        job.process.terminate.assert_called_once()
        job.process.kill.assert_not_called()

    def test_keys_are_made_once(self):
        file = self.folder / "app.env"
        start.make_keys(file)
        first = file.read_text()
        start.make_keys(file)
        self.assertEqual(file.read_text(), first)
        self.assertEqual(file.stat().st_mode & 0o777, 0o600)

    def test_the_address_opens_the_app(self):
        env = {"SITE_URL": "https://rank.example.com"}
        start.use_address(env)
        self.assertEqual(env["ALLOWED_HOSTS"], "localhost,127.0.0.1,rank.example.com")
        self.assertEqual(env["CSRF_TRUSTED_ORIGINS"], "https://rank.example.com")

    def test_text_is_sorted_like_on_the_server(self):
        self.assertIn("--locale C.UTF-8", (ROOT / "deploy/setup.sh").read_text())
        self.assertIn("--locale=C.UTF-8", (ROOT / "compose.yaml").read_text())

    def test_only_an_http_address_gets_cookies_without_https(self):
        for url, secure in (("", "True"), ("https://rank.example.com", "True"), ("http://localhost:8000", "False")):
            got = subprocess.run(
                [sys.executable, "-c", "from config import settings as s; print(s.SESSION_COOKIE_SECURE, s.CSRF_COOKIE_SECURE)"],
                cwd=ROOT, env={**os.environ, "DEBUG": "0", "SECRET_KEY": "x", "SITE_URL": url}, capture_output=True, text=True, check=True)
            self.assertEqual(got.stdout.split(), [secure, secure], url)

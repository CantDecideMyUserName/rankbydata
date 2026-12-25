import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings

from tracker.connections import service

TURN = str(settings.BASE_DIR / "tracker" / "connections" / "turn.py")
# writes its name, ends when told
WORK = "import sys, time, pathlib as p; d = p.Path(sys.argv[1]); (d / sys.argv[2]).touch()\n" \
       "while not (d / 'stop').exists() and not (d / f'end-{sys.argv[2]}').exists(): time.sleep(.02)"


# what manage.py was asked to do
def app_args(cmd):
    return cmd[next(n for n, x in enumerate(cmd) if x.endswith("manage.py")) + 1:]


class TurnTests(SimpleTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir, self.running = Path(folder.name), []
        self.addCleanup(self.stop)

    def stop(self):
        (self.dir / "stop").touch()
        for p in self.running:
            p.wait(20)

    def go(self, name, places=2, kind="line", most=9):
        p = subprocess.Popen([sys.executable, "-I", "-S", TURN, str(self.dir / kind), str(places), str(self.dir / "all"), str(most),
                              "--", sys.executable, "-c", WORK, str(self.dir), name])
        self.running.append(p)
        return p

    def started(self, *names, wait=15):
        until = time.monotonic() + wait
        while time.monotonic() < until and not all((self.dir / n).exists() for n in names):
            time.sleep(0.02)
        return sorted(n for n in "abcde" if (self.dir / n).exists())

    def test_two_at_a_time_in_order(self):
        for n, name in enumerate("abcd", 1):
            self.go(name)
            # each one is in line first
            self.started(*"ab"[:n])
            time.sleep(0.3)
        self.assertEqual(self.started("a", "b", "c", wait=1), ["a", "b"])
        (self.dir / "end-a").touch()
        self.assertEqual(self.started("c"), ["a", "b", "c"])
        self.assertEqual(self.started("d", wait=1), ["a", "b", "c"])
        (self.dir / "end-b").touch()
        self.assertEqual(self.started("d"), ["a", "b", "c", "d"])

    def test_all_kinds_share_one_top(self):
        for name, kind in (("a", "audit"), ("b", "export"), ("c", "speed")):
            self.go(name, kind=kind, most=2)
            self.started(name, wait=1)
        self.assertEqual(self.started("a", "b"), ["a", "b"])
        # its kind is full, others pass
        self.go("d", places=1, kind="speed", most=2)
        (self.dir / "end-a").touch()
        self.assertEqual(self.started("c"), ["a", "b", "c"])
        self.go("e", kind="export", most=2)
        (self.dir / "end-b").touch()
        self.assertEqual(self.started("e"), ["a", "b", "c", "e"])

    def test_a_killed_one_frees_its_place(self):
        first = self.go("a", places=1)
        self.started("a")
        self.go("b", places=1)
        self.assertEqual(self.started("b", wait=1), ["a"])
        first.kill()
        self.assertEqual(self.started("b"), ["a", "b"])

    def test_a_killed_waiter_does_not_block_the_line(self):
        self.go("a", places=1)
        self.started("a")
        waiter = self.go("b", places=1)
        time.sleep(0.5)
        self.go("c", places=1)
        waiter.kill()
        (self.dir / "end-a").touch()
        self.assertEqual(self.started("c"), ["a", "c"])


class CommandTests(TestCase):
    def cmd(self, *args):
        with override_settings(IMPORTS_AT_ONCE=3, JOBS_AT_ONCE=2, JOBS_IN_ALL=6), mock.patch("tracker.connections.service.subprocess.Popen") as popen:
            service.spawn(list(args))
        return popen.call_args[0][0]

    def test_imports_wait_first_ones_apart(self):
        first, own = self.cmd("sync", "--pending", "--site", "a.com"), self.cmd("sync", "--source", "bing")
        self.assertEqual((first[3], first[5], first[-4:]), (TURN, "3", ["sync", "--pending", "--site", "a.com"]))
        self.assertNotEqual(first[4], own[4])

    def test_every_other_job_waits_in_its_own_line(self):
        export, audit = self.cmd("account_export", "--user", "1"), self.cmd("audit_sites", "--site", "a.com")
        self.assertEqual((export[3], export[5], app_args(export)), (TURN, "2", ["account_export", "--user", "1"]))
        self.assertNotEqual(export[4], audit[4])
        self.assertEqual((export[6:9], audit[6]), ([audit[6], "6", "--"], export[6]))

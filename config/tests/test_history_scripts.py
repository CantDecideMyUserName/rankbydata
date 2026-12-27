import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from getpass import getuser
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

DEPLOY = settings.REPO_DIR / "deploy"
# every program that would touch a server
FAKES = {
    "flock": "exit 0", "sleep": "exit 0", "pkill": "exit 1", "pgrep": "exit 1",
    "runuser": "echo runuser >> $LOG; exit 1",
    "systemctl": 'echo "systemctl $*" >> $LOG',
    "curl": '[ ! -e "$BOX/down" ]',
    "pg_dump": 'echo pg_dump >> $LOG; for f; do :; done; echo dump > "$f"',
    "pg_restore": 'case "$*" in *--list*) echo "1; 1259 1 TABLE public a x" ;; *) echo "pg_restore into $PGDATABASE" >> $LOG ;; esac',
    "vacuumdb": "exit 0", "dropdb": 'echo "dropdb $*" >> $LOG', "createdb": 'echo "createdb $*" >> $LOG',
    "psql": """for q; do :; done
case "$q" in
  *"SELECT id FROM tracker_site"*) echo sites >> $LOG; cat "$BOX/sites" ;;
  *information_schema*"count(*)"* | *"SELECT count(*) FROM information_schema"*) echo 1 ;;
  *pg_database*) echo 1 ;;
  *RENAME*) echo "$q" >> $LOG ;;
  *) echo "row" ;;
esac""",
}
# a folder is the other place
RCLONE = """
import fnmatch, json, os, shutil, sys
box, args = os.environ["BOX"], sys.argv[1:]
flags = {"--transfers": 1, "--files-from": 1, "--include": 1, "--size-only": 0, "-R": 0, "--files-only": 0}
opts, names = {}, []
while args:
    a = args.pop(0)
    if a.startswith("-"):
        opts.setdefault(a, []).append(args.pop(0) if flags[a] else True)
    else:
        names.append(a)
def real(p):
    return os.path.join(box, "away", p.split(":", 1)[1]) if p.startswith("far:") else p
def walk(top):
    if os.path.isfile(top):
        return [(top, os.path.basename(top))]
    return [(os.path.join(d, f), os.path.relpath(os.path.join(d, f), top)) for d, _, fs in os.walk(top) for f in fs]
def wanted(name):
    if "--files-from" in opts:
        return name in open(opts["--files-from"][0]).read().split()
    globs = opts.get("--include")
    return not globs or any(fnmatch.fnmatch("/" + name, g) and g.count("/") == name.count("/") + 1 for g in globs)
verb, here = names[0], real(names[1])
found = [(p, n) for p, n in walk(here) if wanted(n)]
if verb == "lsf":
    print("\\n".join(n for _, n in found))
elif verb == "delete":
    for p, n in found:
        os.remove(p)
elif verb == "copy":
    sent = []
    for p, n in found:
        to = os.path.join(real(names[2]), n)
        if not (os.path.exists(to) and os.path.getsize(to) == os.path.getsize(p)):
            os.makedirs(os.path.dirname(to), exist_ok=True)
            shutil.copy(p, to)
            sent.append(n)
    open(os.path.join(box, "sent"), "a").write(json.dumps([names[2], sent]) + "\\n")
else:
    sys.exit(9)
"""
MANAGE = """
import os, sys
folder = os.environ.get("HISTORY_DIR", "")
line = f"manage {' '.join(sys.argv[2:])} [{os.path.basename(folder)}]"
open(os.environ["LOG"], "a").write(line + "\\n")
if "--keep" in sys.argv and "--back" not in sys.argv:
    os.makedirs(os.path.join(folder, "7", "page"))
    open(os.path.join(folder, "7", "page", "2026-11.1.parquet"), "w").write("new")
sys.exit(os.path.exists(os.path.join(os.environ["BOX"], "broken")))
"""


def ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y%m%d")


class Box(SimpleTestCase):
    def setUp(self):
        self.box = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.box, ignore_errors=True)
        for name in ("bin", "conf", "backups", "away", "srv/shared/history", "srv/one/.venv/bin",
                     "srv/one/tracker/management/commands"):
            (self.box / name).mkdir(parents=True)
        for name, text in FAKES.items():
            self.program(self.box / "bin" / name, f"#!/bin/bash\n{text}\n")
        self.program(self.box / "bin/rclone", f"#!{sys.executable}\n{RCLONE}")
        self.program(self.box / "srv/one/.venv/bin/python", f"#!{sys.executable}\n{MANAGE}")
        (self.box / "srv/one/tracker/management/commands/move_history.py").touch()
        (self.box / "srv/current").symlink_to("one")
        (self.box / "srv/deploy.lock").touch()
        self.log = self.box / "log"
        self.env = {**os.environ, "PATH": f"{self.box}/bin:/usr/bin:/bin", "RBD_CONFIG": str(self.box / "conf"),
                    "BOX": str(self.box), "LOG": str(self.log), "PGHOST": "nowhere.invalid", "HEALTH_TRIES": "1"}
        text = (DEPLOY / "settings.example.env").read_text()
        for key, value in {"APP_USER": getuser(), "APP_DIR": self.box / "srv", "BACKUP_DIR": self.box / "backups",
                           "BACKUP_COPY_TO": "far:", "BACKUP_DAYS_HERE": 3}.items():
            text = re.sub(rf"(?m)^{key}=.*$", f"{key}={value}", text)
        (self.box / "conf/settings.env").write_text(text)
        self.app_env = self.box / "conf/app.env"
        self.use(self.box / "srv/shared/history")
        (self.box / "sites").write_text("7\n8\n")

    def program(self, path, text):
        path.write_text(text)
        path.chmod(0o755)

    def use(self, folder):
        self.app_env.write_text(f"DB_HOST=nowhere.invalid\nHISTORY_DIR={folder}\nLAST=1\n")

    def run_it(self, script, *args, ok=True, typed=""):
        self.log.write_text("")
        done = subprocess.run([DEPLOY / script, *args], env=self.env, input=typed, capture_output=True, text=True)
        self.assertEqual(done.returncode == 0, ok, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def lines(self):
        return self.log.read_text().splitlines()

    def put(self, name, text="x"):
        path = self.box / "srv/shared/history" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o600)
        return path


class BackupTests(Box):
    def setUp(self):
        super().setUp()
        for name in ("7/query/2026-10.1", "7/query/2026-11.2", "7/query/2026-11.10", "7/page/2026-11.1", "7/site/2026.4",
                     "8/ga4_source/2025.1", "8/ga4_source/2026.3"):
            self.put(f"{name}.parquet", name)
        self.put("7/query/.lock")
        self.put("7/query/.2026-11.5.tmp")
        self.put("9/page/2026-11.1.parquet", "a site the dump does not know")

    def pool(self, where="backups"):
        return sorted(self.short(p.name) for p in (self.box / where / "files").glob("*"))

    # without the part made from the content
    def short(self, name):
        return name.rsplit(".", 2)[0]

    def names(self, where="backups"):
        return sorted(p.name for p in (self.box / where).glob("db-*"))

    def sent(self):
        path = self.box / "sent"
        found = [n for line in path.read_text().splitlines() for to, ns in [json.loads(line)] if to == "far:files" for n in ns]
        path.unlink()
        return sorted(map(self.short, found))

    # as if they were made days ago
    def age(self, days):
        for where in ("backups", "away"):
            for p in list((self.box / where).glob("db-*")):
                day = datetime.strptime(p.name[3:11], "%Y%m%d").replace(tzinfo=timezone.utc) - timedelta(days=days)
                p.rename(p.with_name(p.name.replace(p.name[3:11], day.strftime("%Y%m%d"))))

    def test_only_the_newest_files_of_known_sites_are_kept(self):
        self.run_it("backup.sh")
        # files after the dump, sites before it
        self.assertEqual(self.lines(), ["sites", "pg_dump"])
        want = ["7.site.2026", "7.page.2026-11", "7.query.2026-10", "7.query.2026-11", "8.ga4_source.2025",
                "8.ga4_source.2026"]
        self.assertIn("7/query/2026-11.10", [p.read_text() for p in (self.box / "backups/files").iterdir()])
        self.assertEqual((self.pool(), self.pool("away")), (sorted(want), sorted(want)))
        # a sync goes on from the site's own days, they come first
        listed = (self.box / "backups" / self.names()[1]).read_text().split()
        self.assertEqual([self.short(n) for n in listed], want)
        self.assertEqual([Path(n).suffix for n in self.names()], [".dump", ".files"])
        self.assertEqual(self.names(), self.names("away"))
        self.assertEqual({stat.S_IMODE(p.stat().st_mode) & 0o077 for p in (self.box / "backups").glob("**/*")}, {0})

    def test_the_next_day_sends_only_what_changed(self):
        self.run_it("backup.sh")
        self.assertEqual(len(self.sent()), 6)
        self.age(1)
        self.put("7/query/2026-11.11.parquet", "more")
        self.put("8/ga4_source/2026.4.parquet", "more")
        self.run_it("backup.sh")
        self.assertEqual(self.sent(), ["7.query.2026-11", "8.ga4_source.2026"])
        self.assertEqual(len(self.names("away")), 4)

    def test_the_content_makes_the_name(self):
        self.run_it("backup.sh")
        self.sent()
        self.age(1)
        # written again with the same numbers
        self.put("7/page/2026-11.2.parquet", "7/page/2026-11.1")
        # the numbers start again after another property
        shutil.rmtree(self.box / "srv/shared/history/7/query")
        self.put("7/query/2026-11.10.parquet", "another property")
        self.run_it("backup.sh")
        self.assertEqual(self.sent(), ["7.query.2026-11"])
        self.assertEqual(self.pool("away").count("7.query.2026-11"), 2)
        # empty after a power cut
        broken = next((self.box / "backups/files").glob("8.*"))
        size = broken.stat().st_size
        broken.write_text("")
        self.run_it("backup.sh")
        self.assertEqual(broken.stat().st_size, size)

    def test_a_deleted_customer_is_gone_after_14_days(self):
        self.run_it("backup.sh")
        shutil.rmtree(self.box / "srv/shared/history/7")
        (self.box / "sites").write_text("8\n")
        for days, here, away in ((2, True, True), (1, False, True), (10, False, True), (1, False, False)):
            self.age(days)
            self.run_it("backup.sh", f"after-{days}")
            self.assertEqual(any(n.startswith("7.") for n in self.pool()), here, days)
            self.assertEqual(any(n.startswith("7.") for n in self.pool("away")), away, days)
            self.assertIn("8.ga4_source.2026", self.pool())
        self.assertEqual({n[3:11] for n in self.names()}, {ago(0), ago(1)})
        self.assertNotIn(ago(14), {n[3:11] for n in self.names("away")})
        self.assertIn(ago(12), {n[3:11] for n in self.names("away")})

    def test_a_backup_that_fails_removes_nothing(self):
        self.run_it("backup.sh")
        self.age(20)
        before = self.names(), self.pool(), self.pool("away")
        self.program(self.box / "bin/pg_dump", "#!/bin/bash\nexit 1\n")
        self.run_it("backup.sh", ok=False)
        self.assertEqual((self.names(), self.pool(), self.pool("away")), before)

    def test_a_missing_folder_stops_it(self):
        shutil.rmtree(self.box / "srv/shared/history")
        self.assertIn("There is no folder", self.run_it("backup.sh", ok=False))
        self.assertEqual([n for n in self.names() if n.endswith(".dump")], [])

    def test_without_files_it_is_only_the_database(self):
        self.use("")
        self.run_it("backup.sh")
        self.assertEqual([Path(n).suffix for n in self.names()], [".dump"])
        self.assertFalse((self.box / "backups/files").exists())

    def test_a_restore_puts_back_the_same_files(self):
        live = self.box / "srv/shared/history"
        self.run_it("backup.sh")
        dump = self.box / "backups" / self.names()[0]
        self.put("7/query/2026-11.11.parquet", "newer")
        # as after 3 days
        shutil.rmtree(self.box / "backups/files")
        said = self.run_it("restore.sh", "replace", str(dump), typed="rank_by_data\n")
        self.assertIn("Getting the files that are only in far:", said)
        self.assertEqual({str(p.relative_to(live)): p.read_text() for p in live.rglob("*.parquet")}, {
            "7/query/2026-10.1.parquet": "7/query/2026-10.1", "7/query/2026-11.1.parquet": "7/query/2026-11.10",
            "7/page/2026-11.1.parquet": "7/page/2026-11.1", "7/site/2026.1.parquet": "7/site/2026.4",
            "8/ga4_source/2025.1.parquet": "8/ga4_source/2025.1", "8/ga4_source/2026.1.parquet": "8/ga4_source/2026.3"})
        kept = next((self.box / "srv/shared").glob("history.before_*"))
        self.assertTrue((kept / "7/query/2026-11.11.parquet").exists())
        self.assertIn(f"rm -r {kept}", said)
        steps = [n for n in self.lines() if n.startswith("manage") or "web" in n or "RENAME" in n]
        self.assertEqual([re.sub(r"_before_\d+", "_before", s) for s in steps], [
            "manage move_history --check [history.new]", "systemctl stop rank-by-data-web-spare.service",
            "systemctl stop rank-by-data-web.service",
            'ALTER DATABASE "rank_by_data" RENAME TO "rank_by_data_before"',
            'ALTER DATABASE "rank_by_data_new" RENAME TO "rank_by_data"', "manage migrate --noinput [history]",
            "manage move_history [history]", "systemctl start rank-by-data-web.service"])

    def test_a_restore_that_is_not_wanted_changes_nothing(self):
        self.run_it("backup.sh")
        self.assertIn("Nothing was changed", self.run_it("restore.sh", "replace", str(self.box / "backups" / self.names()[0]),
                                                         typed="no\n", ok=False))
        self.assertNotIn("systemctl", "".join(self.lines()))
        self.assertEqual([p.name for p in (self.box / "srv/shared").iterdir()], ["history"])

    def test_a_backup_from_before_the_files(self):
        self.use("")
        self.run_it("backup.sh")
        self.use(self.box / "srv/shared/history")
        self.run_it("restore.sh", "replace", str(self.box / "backups" / self.names()[0]), typed="rank_by_data\n")
        self.assertEqual(list((self.box / "srv/shared/history").iterdir()), [])
        # its rows are in the database
        self.assertIn("manage move_history [history]", self.lines())

    def test_a_backup_with_files_after_going_back(self):
        self.run_it("backup.sh")
        self.use("")
        self.run_it("restore.sh", "replace", str(self.box / "backups" / self.names()[0]), typed="rank_by_data\n")
        self.assertIn("manage move_history --back [history.new]", self.lines())
        self.assertFalse((self.box / "srv/shared/history.new").exists())

    def test_check_finds_missing_files(self):
        self.run_it("backup.sh")
        self.assertIn("can be restored", self.run_it("restore.sh", "check"))
        self.assertIn("manage move_history --check [.check]", self.lines())
        self.assertFalse((self.box / "backups/.check").exists())
        lost = next((self.box / "backups/files").iterdir()).name
        # fetched again, then lost there too
        (self.box / "backups/files" / lost).unlink()
        self.assertIn("Getting the files", self.run_it("restore.sh", "check"))
        for where in ("backups", "away"):
            (self.box / where / "files" / lost).unlink()
        self.assertIn("lacks files of this backup", self.run_it("restore.sh", "check", ok=False))


class SwitchTests(Box):
    def setUp(self):
        super().setUp()
        self.live = self.box / "srv/shared/history"
        self.old = "DB_HOST=nowhere.invalid\nEXPORT_DIR=/x"
        self.app_env.write_text(self.old)
        self.app_env.chmod(0o640)

    def setting(self):
        found = re.findall(r"(?m)^HISTORY_DIR=(.*)$", self.app_env.read_text())
        self.assertLess(len(found), 2)
        return found[0] if found else None

    def steps(self):
        return [n for n in self.lines() if n.startswith("manage") or re.search("web|backup.service|sync.timer", n)]

    def test_on(self):
        self.run_it("history.sh", "on")
        self.assertEqual(self.steps(), [
            "systemctl start rank-by-data-backup.service",
            "systemctl stop rank-by-data-sync.timer rank-by-data-sync.service",
            "systemctl stop rank-by-data-backup.timer rank-by-data-backup.service",
            "systemctl stop rank-by-data-web-spare.service",
            "systemctl stop rank-by-data-web.service",
            "manage move_history --keep [history.new]",
            "systemctl restart rank-by-data-web.service",
            "systemctl start rank-by-data-sync.timer",
            "manage move_history [history]"])
        self.assertEqual(self.setting(), str(self.live))
        self.assertTrue(self.app_env.read_text().startswith(self.old + "\n"))
        self.assertEqual(stat.S_IMODE(self.app_env.stat().st_mode), 0o640)
        self.assertTrue((self.live / "7/page/2026-11.1.parquet").exists())
        # again: only what is left
        self.run_it("history.sh", "on")
        self.assertEqual(self.steps(), ["manage move_history [history]"])

    def test_on_when_the_copy_fails(self):
        (self.box / "broken").touch()
        self.assertIn("Nothing was changed", self.run_it("history.sh", "on", ok=False))
        self.assertEqual(self.app_env.read_text(), self.old)
        self.assertEqual(self.steps()[-2:], ["systemctl restart rank-by-data-web.service", "systemctl start rank-by-data-sync.timer"])
        # and once more
        (self.box / "broken").unlink()
        self.run_it("history.sh", "on")
        self.assertEqual(self.setting(), str(self.live))

    def test_on_when_the_app_does_not_answer(self):
        (self.box / "down").touch()
        self.assertIn("nothing is lost", self.run_it("history.sh", "on", ok=False))
        self.assertEqual(self.setting(), "")
        self.assertEqual(list(self.live.iterdir()), [])
        self.assertNotIn("manage move_history [history]", self.lines())
        self.assertEqual(self.steps()[-2:], ["systemctl restart rank-by-data-web.service", "systemctl start rank-by-data-sync.timer"])

    def test_on_needs_a_version_that_knows_it(self):
        (self.box / "srv/one/tracker/management/commands/move_history.py").unlink()
        self.assertIn("Deploy first", self.run_it("history.sh", "on", ok=False))
        self.assertEqual(self.lines(), [])

    def test_on_never_removes_files_it_did_not_make(self):
        self.put("7/page/2026-11.1.parquet", "real")
        self.assertIn("has files, but HISTORY_DIR", self.run_it("history.sh", "on", ok=False))
        self.assertEqual(self.lines(), [])

    def test_off(self):
        self.use(self.live)
        self.put("7/page/2026-11.1.parquet")
        self.run_it("history.sh", "off")
        self.assertEqual(self.setting(), "")
        self.assertEqual(self.app_env.read_text(), "DB_HOST=nowhere.invalid\nHISTORY_DIR=\nLAST=1\n")
        self.assertEqual(list(self.live.iterdir()), [])
        self.assertIn("manage move_history --back --keep [history]", self.lines())

    def test_off_when_the_app_does_not_answer(self):
        self.use(self.live)
        self.put("7/page/2026-11.1.parquet")
        (self.box / "down").touch()
        self.run_it("history.sh", "off", ok=False)
        self.assertEqual(self.setting(), str(self.live))
        self.assertTrue((self.live / "7/page/2026-11.1.parquet").exists())


class SetupTests(SimpleTestCase):
    def test_every_service_but_the_website_can_write_them(self):
        common = (DEPLOY / "systemd/common.conf").read_text()
        self.assertRegex(common, r"(?m)^ReadWritePaths=.* -@APP_DIR@/shared/history$")
        self.assertIn("HISTORY_DIR=@APP_DIR@/shared/history\n", (DEPLOY / "app.example.env").read_text())
        self.assertRegex((DEPLOY / "setup.sh").read_text(), r'as_app install -d -m 700 .*"\$APP_DIR/shared/history"')

    def test_an_older_version_is_not_built_while_files_are_on(self):
        text = (DEPLOY / "deploy.sh").read_text()
        rule = text.index('[ -n "$(app_env HISTORY_DIR)" ] && ! knows_files "$rel"')
        self.assertLess(text.index("tar -x"), rule)
        self.assertLess(rule, text.index("migrate --noinput"))
        self.assertLess(rule, text.index('go_live web "$APP_DIR" "$rel"'))

    def test_setup_moves_an_older_server_once(self):
        text = (DEPLOY / "setup.sh").read_text()
        # an empty line means: leave it
        self.assertIn("if ! grep -q '^HISTORY_DIR=' \"$CONFIG_DIR/app.env\"; then", text)
        self.assertLess(text.index("wait_until_up || die"), text.index('"$here/history.sh" on'))

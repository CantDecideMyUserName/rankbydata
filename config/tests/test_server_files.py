import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = settings.REPO_DIR
IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")


def server_files():
    return [f for f in (ROOT / "deploy").rglob("*")
            if f.is_file() and f.suffix != ".pyc"]


class ServerFilesTest(SimpleTestCase):
    def written(self, **changes):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        text = (ROOT / "deploy/settings.example.env").read_text()
        for key, value in changes.items():
            text = re.sub(rf"(?m)^{key}=.*$", f"{key}={value}", text)
        (Path(folder) / "settings.env").write_text(text)
        subprocess.run([ROOT / "deploy/render.sh", folder + "/out"], check=True,
                       env={**os.environ, "RBD_CONFIG": folder})
        out = Path(folder) / "out"
        return {str(f.relative_to(out)).replace(folder[1:], "etc/rank-by-data"):
                f.read_text().replace(folder, "/etc/rank-by-data") for f in out.rglob("*") if f.is_file()}

    def units(self, **changes):
        system = "etc/systemd/system/"
        return {n[len(system):]: text for n, text in self.written(**changes).items() if n.startswith(system)}

    # last one counts, drop-ins go by file name
    def setting(self, units, service, key):
        parts = [service, *sorted((n for n in units if n.startswith(("rank-by-data-.service.d/", service + ".d/"))),
                                  key=lambda n: n.rsplit("/", 1)[1])]
        return re.findall(rf"^{key}=(.*)$", "\n".join(units[n] for n in parts), re.M)[-1]

    def test_everything_runs_as_the_app_user(self):
        units = self.units()
        for service in (n for n in units if n.endswith(".service")):
            want = "rankbydata"
            self.assertEqual(self.setting(units, service, "User"), want, service)
            self.assertEqual(self.setting(units, service, "Group"), want, service)

    def test_no_server_is_written_in_the_repo(self):
        for f in server_files():
            # Cloudflare's public ranges
            if f.name == "cloudflare.conf":
                continue
            text = f.read_text()
            self.assertEqual(set(IPV4.findall(text)) - {"127.0.0.1"}, set(), f)
            self.assertNotRegex(text, r"/home/\w|\w@\d", f)

    def test_a_shared_server_keeps_its_own_settings(self):
        alone, shared = self.written(), self.written(SHARED_SERVER=1, DB_PORT=5433)
        site, hosts = "etc/nginx/sites-available/rank-by-data", "etc/rank-by-data/nginx/unknown-hosts.conf"
        self.assertIn("default_server", alone[hosts])
        self.assertEqual(shared[hosts].strip(), "")
        self.assertNotIn("default_server", shared[site])
        self.assertIn("etc/systemd/journald.conf.d/rank-by-data.conf", alone)
        self.assertNotIn("etc/systemd/journald.conf.d/rank-by-data.conf", shared)
        self.assertIn("MaxRetentionSec=14day", shared["etc/systemd/journald@rank-by-data.conf"])
        units = self.units(SHARED_SERVER=1, DB_PORT=5433)
        for service in (n for n in units if n.endswith(".service")):
            self.assertEqual(self.setting(units, service, "LogNamespace"), "rank-by-data", service)

    def test_visitor_addresses_are_only_changed_for_this_site(self):
        conf = (ROOT / "deploy/nginx/rank-by-data.conf").read_text()
        servers = re.findall(r"^server \{\n(.*?)^\}", conf, re.M | re.S)
        self.assertEqual(len(servers), 3)
        for block in servers:
            self.assertEqual(block.count("nginx/cloudflare.conf;"), 1)
        self.assertEqual(conf.count("cloudflare.conf"), 3)

    def test_a_shared_server_is_not_changed_for_others(self):
        rows = (ROOT / "deploy/setup.sh").read_text().split("\n")
        for part in ("apt-get install", "systemctl restart systemd-journald", "ufw --force enable", "mkswap",
                     "systemctl reload-or-restart nginx"):
            found = [n for n, row in enumerate(rows) if part in row]
            self.assertTrue(found, part)
            for n in found:
                # the last line without indent decides
                opened = [r for r in rows[:n] if re.match(r"(if|else|fi)\b", r)][-1]
                self.assertIn(opened, ("else", "if ! shared; then"), part)
        self.assertIn("shared || rm -f /etc/nginx/sites-enabled/default", rows)
        self.assertTrue(any(r.startswith("if ! shared && [") and "max_connections" in r for r in rows))

    def test_scripts_parse(self):
        for f in (ROOT / "deploy").glob("*.sh"):
            subprocess.run(["bash", "-n", f], check=True)

    def test_root_is_never_sent_to_the_apps_own_scripts(self):
        for f in [*server_files(), *(ROOT / "docs").glob("*.md"), ROOT / "README.md"]:
            self.assertNotRegex(f.read_text(), r"current/deploy/(setup|restore|history)\.sh", f)
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run(["bash", "-c", '. "$1"; root_only "$2"', "_", ROOT / "deploy/lib.sh", folder],
                                  capture_output=True, text=True)
        self.assertEqual(done.returncode, 1)
        self.assertIn("Others than root can change", done.stderr)
        for name in ("setup", "restore", "history"):
            text = (ROOT / f"deploy/{name}.sh").read_text()
            self.assertLess(text.index('root_only "$here"'), text.index("load_settings"))

    def test_nothing_can_use_all_the_memory(self):
        units = self.units()
        for service in (n for n in units if n.endswith(".service")):
            self.assertEqual(self.setting(units, service, "MemoryMax"), "2000M", service)
        self.assertEqual(self.setting(units, "rank-by-data-web.service", "Restart"), "always")

    def test_the_spare_copy_runs_like_the_main_one(self):
        units = self.units()
        for name, main, spare in (("web", "8030", "8031"),):
            one, two = (units[f"rank-by-data-{n}.service"] for n in (name, f"{name}-spare"))
            for key in ("ExecStart", "WorkingDirectory"):
                said = [re.search(rf"^{key}=(.*)$", text, re.M).group(1) for text in (one, two)]
                self.assertEqual(said[0].replace(main, spare), said[1])
            # never on its own
            self.assertNotRegex(two, r"\[Install\]|Restart=")
        conf = self.written()["etc/nginx/sites-available/rank-by-data"]
        self.assertEqual(re.findall(r"^    server 127\.0\.0\.1:(\d+) max_fails=0( backup)?;$", conf, re.M),
                         [("8030", ""), ("8031", " backup")])

    def test_the_app_is_loaded_before_its_port_opens(self):
        for name in ("web", "web-spare"):
            self.assertIn(" --preload", self.units()[f"rank-by-data-{name}.service"])
        # a fork loses threads and shares connections
        code = ("import threading, config.wsgi; from django.db import connections; "
                "print(threading.active_count(), [c.alias for c in connections.all(initialized_only=True) if c.connection])")
        said = subprocess.run([sys.executable, "-W", "ignore", "-c", code], cwd=settings.BASE_DIR, env={**os.environ, "DEBUG": "1"},
                              check=True, capture_output=True, text=True).stdout
        self.assertEqual(said.strip(), "1 []")

    def test_a_deploy_does_not_print_the_sites(self):
        text = (ROOT / "deploy/deploy.sh").read_text()
        self.assertRegex(text, r"systemd-cat -t \S+ \S+python manage.py prepare_reports")
        # the shared server's file is for the app user only
        self.assertIn('(umask 077 && nice -n 10 .venv/bin/python manage.py prepare_reports > "$read_it" 2>&1)', text)
        before = text.split("    $JOURNAL -u", 1)[0]
        self.assertTrue(before.rstrip().endswith("if [ -t 1 ]; then"))

    def test_nginx_streams_answers_and_keeps_the_app_out_of_search(self):
        conf = (ROOT / "deploy/nginx/rank-by-data.conf").read_text()
        api = conf.split("location ^~ /dashboard/api/ {", 1)[1].split("}", 1)[0]
        self.assertIn("proxy_buffering off;", api)
        for name in ("/dashboard/", "/dashboard/api/", "/dashboard/share/"):
            block = conf.split(f"location ^~ {name} {{", 1)[1].split("}", 1)[0]
            self.assertIn("app-headers.conf", block)
        self.assertIn("noindex", (ROOT / "deploy/nginx/app-headers.conf").read_text())

    def test_nginx_sends_only_the_sign_in_details_to_the_app(self):
        conf = (ROOT / "deploy/nginx/rank-by-data.conf").read_text()
        rule, block = re.search(r"location ~ (\S+oauth-\S+) \{(.*?)\n    \}", conf, re.S).groups()
        self.assertIn("proxy_pass http://rbd_app;", block)
        self.assertIn("app-headers.conf", block)
        root = "/.well-known/oauth-"
        for path in ("protected-resource", "protected-resource/dashboard/mcp/", "protected-resource/dashboard/mcp",
                     "authorization-server", "authorization-server/dashboard"):
            self.assertRegex(root + path, rule)
        for path in ("protected-resource/", "protected-resource/dashboard/", "authorization-server/dashboard/login/",
                     "protected-resource/dashboard/mcp/x"):
            self.assertNotRegex(root + path, rule)

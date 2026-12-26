# one container: the locks need one /tmp and one process list
import base64
import os
import re
import secrets
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
UNITS = ROOT / "deploy" / "systemd"
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
# made for the server only
SKIP = {"rank-by-data-backup"}
MINUTE = timedelta(minutes=1)


def numbers(text, top):
    found = set()
    for part in text.split(","):
        part, _, step = part.partition("/")
        start, _, end = part.partition("..")
        low = 0 if start == "*" else int(start)
        high = int(end) if end else top if step or start == "*" else low
        found.update(range(low, high + 1, int(step or 1)))
    return found


# OnCalendar, only the forms used here
def calendar(line):
    hit = re.fullmatch(r"(?:([A-Z][a-z]{2}) )?(?:\*-\*-\* )?([^ :]+):([^ :]+)(?::00)?(?: UTC)?", line)
    if not hit:
        raise ValueError(f"Cannot read the time {line!r}")
    day, hours, minutes = hit.groups()
    return {DAYS.index(day)} if day else set(range(7)), numbers(hours, 23), numbers(minutes, 59)


def seconds(text):
    number, unit = re.fullmatch(r"(\d+)(h|m|min)", text).groups()
    return int(number) * (3600 if unit == "h" else 60)


def lines(path, key):
    return re.findall(rf"^{key}=(.+)$", path.read_text(), re.M)


class Job:
    def __init__(self, timer, stamps):
        service = timer.with_suffix(".service")
        self.name = timer.stem
        self.days, self.hours, self.minutes = calendar(lines(timer, "OnCalendar")[0])
        self.limit = seconds(lines(service, "TimeoutStartSec")[0])
        self.commands = [x.split(" manage.py ")[1] for x in lines(service, "ExecStartPre") + lines(service, "ExecStart")]
        self.stamp, self.process, self.started = stamps / self.name, None, 0
        # a new timer waits for its time
        if not self.stamp.exists():
            self.stamp.touch()
        self.due = self.after(datetime.fromtimestamp(self.stamp.stat().st_mtime, UTC))

    def after(self, moment):
        moment = moment.replace(second=0, microsecond=0) + MINUTE
        while not (moment.minute in self.minutes and moment.hour in self.hours and moment.weekday() in self.days):
            moment += MINUTE
        return moment

    def running(self):
        return self.process is not None and self.process.poll() is None

    def tick(self, now):
        if self.running():
            late = time.monotonic() - self.started - self.limit
            if late > 60:
                self.process.kill()
            elif late > 0:
                self.process.terminate()
        if now < self.due:
            return
        self.due = self.after(now)
        if self.running():
            return
        self.stamp.touch()
        self.started = time.monotonic()
        *first, last = [f"{sys.executable} manage.py {x}" for x in self.commands]
        self.process = subprocess.Popen(["nice", "-n", "10", "sh", "-c", "; ".join([*first, f"exec {last}"])], cwd=ROOT)


def jobs(stamps):
    stamps.mkdir(parents=True, exist_ok=True)
    return [Job(x, stamps) for x in sorted(UNITS.glob("*.timer")) if x.stem not in SKIP]


# config/settings.py reads it as .env
def make_keys(file):
    if not file.exists():
        with open(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
            out.write(f"SECRET_KEY={secrets.token_hex(48)}\n"
                      f"CREDENTIALS_KEY={base64.urlsafe_b64encode(os.urandom(32)).decode()}\n")


def use_address(env):
    url = urlsplit(env.get("SITE_URL", ""))
    if url.hostname:
        env.setdefault("ALLOWED_HOSTS", ",".join(dict.fromkeys(["localhost", "127.0.0.1", url.hostname])))
        env.setdefault("CSRF_TRUSTED_ORIGINS", f"{url.scheme}://{url.netloc}")


def main():
    data = Path("/data")
    make_keys(data / "app.env")
    use_address(os.environ)
    for name in ("EXPORT_DIR", "HISTORY_DIR"):
        if os.environ.get(name):
            Path(os.environ[name]).mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, "manage.py", "migrate", "--noinput"], cwd=ROOT, check=True)
    web = subprocess.Popen(
        ["gunicorn", "config.wsgi:application", "--bind", ":8000", "--worker-class", "gthread",
         "--workers", os.environ.get("WEB_WORKERS") or "2", "--threads", os.environ.get("WEB_THREADS") or "16",
         "--timeout", "120", "--graceful-timeout", "30", "--worker-tmp-dir", "/dev/shm", "--no-control-socket"], cwd=ROOT)
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: web.terminate())
    timers = jobs(data / "timers")
    while True:
        try:
            code = web.wait(5)
            break
        except subprocess.TimeoutExpired:
            for job in timers:
                job.tick(datetime.now(UTC))
    for job in timers:
        if job.running():
            job.process.terminate()
    return code


if __name__ == "__main__":
    sys.exit(main())

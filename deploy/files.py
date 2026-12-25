# files.py save HISTORY POOL        sites on stdin, puts the newest file of each month or year into POOL, prints the names
# files.py put POOL FOLDER LIST     lays the files of a list out again
# files.py missing POOL LIST        prints what POOL lacks
# files.py old DAYS                 names on stdin, prints the backups that are too old
import contextlib
import hashlib
import os
import re
import shutil
import sys
from datetime import datetime, timedelta, timezone

FILE = re.compile(r"^(\d{4}(?:-\d{2})?)\.(\d+)\.parquet$")
KIND = re.compile(r"^[a-z0-9_]+$")
KEPT = re.compile(r"^(\d+)\.([a-z0-9_]+)\.(\d{4}(?:-\d{2})?)\.[0-9a-f]{32}\.parquet$")
BACKUP = re.compile(r"^db-(\d{8})-\d{6}")


def newest(folder):
    out = {}
    for name in os.listdir(folder):
        if m := FILE.match(name):
            out[m[1]] = max(out.get(m[1], 0), int(m[2]))
    return sorted((period, f"{period}.{n}.parquet") for period, n in out.items())


# a sync writes the site's own days last and goes on from there
def kinds(folder):
    found = [name for name in os.listdir(folder) if KIND.match(name)]
    return sorted(found, key=lambda kind: (not kind.endswith("site"), kind))


# named by content, a rewrite with the same numbers is not new
def keep(path, start, pool):
    with open(path, "rb") as f:
        data = f.read()
    name = f"{start}.{hashlib.sha256(data).hexdigest()[:32]}.parquet"
    kept = os.path.join(pool, name)
    # shorter after a power cut
    if not os.path.exists(kept) or os.path.getsize(kept) != len(data):
        with open(kept + ".part", "wb") as f:
            f.write(data)
        os.replace(kept + ".part", kept)
    print(name)


def save(history, pool):
    if not os.path.isdir(history):
        sys.exit(f"There is no folder {history}")
    os.makedirs(pool, mode=0o700, exist_ok=True)
    for site in sys.stdin.read().split():
        folder = os.path.join(history, str(int(site)))
        # removed while this runs
        with contextlib.suppress(FileNotFoundError):
            for kind in kinds(folder):
                for period, name in newest(os.path.join(folder, kind)):
                    with contextlib.suppress(FileNotFoundError):
                        keep(os.path.join(folder, kind, name), f"{int(site)}.{kind}.{period}", pool)


def lines(path):
    with open(path) as f:
        return f.read().split()


def put(pool, folder, names):
    for name in lines(names):
        m = KEPT.match(name)
        if not m:
            sys.exit(f"{names} has a line that is not a file name")
        to = os.path.join(folder, m[1], m[2])
        os.makedirs(to, mode=0o700, exist_ok=True)
        kept, live = os.path.join(pool, name), os.path.join(to, f"{m[3]}.1.parquet")
        # these files never change, a link will do
        try:
            os.link(kept, live)
        except OSError:
            shutil.copy2(kept, live)


def missing(pool, names):
    have = set(os.listdir(pool)) if os.path.isdir(pool) else set()
    for name in lines(names):
        if name not in have:
            print(name)


# the day in the name counts
def old(days):
    last = (datetime.now(timezone.utc) - timedelta(days=int(days))).strftime("%Y%m%d")
    for name in sys.stdin.read().split():
        m = BACKUP.match(name)
        if m and m[1] <= last:
            print(name)


if __name__ == "__main__":
    {"save": save, "put": put, "missing": missing, "old": old}[sys.argv[1]](*sys.argv[2:])

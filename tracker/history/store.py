import fcntl
import json
import os
import re
import shutil
import time
from contextlib import ExitStack, contextmanager, suppress
from datetime import date, timedelta
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError
from django.db.models import UniqueConstraint
from django.utils.functional import cached_property

TYPES = {"ForeignKey": "BIGINT", "CharField": "VARCHAR", "DateField": "DATE", "PositiveIntegerField": "BIGINT",
         "FloatField": "DOUBLE", "BooleanField": "BOOLEAN", "JSONField": "VARCHAR"}
NAME = re.compile(r"^(\d{4}(?:-\d{2})?)\.(\d+)\.parquet$")
# readers may still hold old ones
GRACE = 900
GONE = ".gone."
ROW_GROUP = 50000


def on():
    return bool(settings.HISTORY_DIR)


def root():
    return Path(settings.HISTORY_DIR)


# how a model looks in the files
class Table:
    def __init__(self, model, by):
        self.model, self.by = model, by
        words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", model.__name__).lower()
        self.folder = re.sub(r"^gsc_|_(day|week)$", "", words)

    @cached_property
    def fields(self):
        meta = self.model._meta
        found = {f.attname: f for f in meta.concrete_fields if not f.primary_key}
        first = ("site_id", self.day, *self.keys)
        return {name: found[name] for name in (*first, *(n for n in found if n not in first))}

    @cached_property
    def _unique(self):
        meta = self.model._meta
        rules = [*meta.unique_together, *(c.fields for c in meta.constraints if isinstance(c, UniqueConstraint))]
        return next(names for names in rules if "site" in names)

    @cached_property
    def day(self):
        return next(n for n in self._unique if n in ("date", "week"))

    @cached_property
    def keys(self):
        return tuple(n for n in self._unique if n not in ("site", self.day))

    @cached_property
    def types(self):
        return {name: TYPES[f.get_internal_type()] for name, f in self.fields.items()}


TABLES = {}


# HistoryManager calls it
def join(model, by):
    new = Table(model, by)
    if any(t.folder == new.folder for name, t in TABLES.items() if name != model._meta.db_table):
        raise ImproperlyConfigured(f"Two tables want the folder {new.folder}")
    TABLES[model._meta.db_table] = new


def models():
    return [t.model for t in TABLES.values()]


def columns(table):
    return tuple(TABLES[table].fields)


# one file per month or year
def period_of(table, day):
    return f"{day.year:04d}" if TABLES[table].by == "year" else f"{day.year:04d}-{day.month:02d}"


def period_days(period):
    y, m = int(period[:4]), int(period[5:] or 12)
    after = date(y + m // 12, m % 12 + 1, 1)
    return date(y, int(period[5:] or 1), 1), after - timedelta(days=1)


def folder(table, site_id):
    return root() / str(int(site_id)) / TABLES[table].folder


def _versions(path):
    out = {}
    try:
        names = os.listdir(path)
    except FileNotFoundError:
        return out
    for name in names:
        m = NAME.match(name)
        if m:
            out.setdefault(m[1], []).append(int(m[2]))
    return out


def site_ids():
    try:
        return sorted(int(n) for n in os.listdir(root()) if n.isdigit())
    except FileNotFoundError:
        return []


# newest file per period
def files(table, site_id, lo=None, hi=None):
    path = folder(table, site_id)
    lo, hi = lo and period_of(table, lo), hi and period_of(table, hi)
    return {p: str(path / f"{p}.{max(v)}.parquet") for p, v in sorted(_versions(path).items())
            if (lo is None or p >= lo) and (hi is None or p <= hi)}


def _make(path):
    if not path.is_dir():
        _make(path.parent)
        path.mkdir(exist_ok=True, mode=0o700)
        _sync_dir(path.parent)


def _still_there(path, handle):
    try:
        return os.path.samestat(os.stat(path / ".lock"), os.fstat(handle.fileno()))
    except FileNotFoundError:
        return False


# a deleted site stays deleted
def _check_site(site_id):
    from tracker.models import Site

    if not Site.all_objects.filter(pk=site_id).exists():
        raise IntegrityError(f"Site {site_id} does not exist")


@contextmanager
def locked(table, site_id, make=True):
    path = folder(table, site_id)
    while True:
        try:
            if make and not path.is_dir():
                _check_site(site_id)
                _make(path)
            handle = open(path / ".lock", "a")
        except FileNotFoundError:
            if make:
                continue
            raise
        with handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            # drop_site may have removed it
            if _still_there(path, handle):
                yield path
                return


# age counts from the replacement
def _tidy(path, period, versions):
    old = time.time() - GRACE
    versions = sorted(versions)
    for n, after in zip(versions, versions[1:]):
        if (path / f"{period}.{after}.parquet").stat().st_mtime < old:
            (path / f"{period}.{n}.parquet").unlink(missing_ok=True)


# left by a killed write
def _sweep(path):
    for tmp in path.glob(".*.tmp"):
        tmp.unlink(missing_ok=True)


def tidy():
    for left in root().glob(f"{GONE}*"):
        shutil.rmtree(left, ignore_errors=True)
    for site_id in site_ids():
        for table in TABLES:
            # the site may go meanwhile
            with suppress(FileNotFoundError), locked(table, site_id, make=False) as path:
                _sweep(path)
                for period, versions in _versions(path).items():
                    _tidy(path, period, versions)


def _sync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


# only inside locked(), empty periods too
def write(path, period, table, source, params=()):
    from .engine import run

    _sweep(path)
    versions = _versions(path).get(period, [])
    n = max(versions, default=0) + 1
    tmp = path / f".{period}.{os.getpid()}.tmp"
    order = ", ".join(f'"{c}"' for c in (*TABLES[table].keys, TABLES[table].day))
    try:
        rows = run(f"COPY (SELECT {_names(table)} FROM ({source}) ORDER BY {order}) TO '{_text(tmp)}' "
                   f"(FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE {ROW_GROUP})", params).fetchone()[0]
        with open(tmp, "rb") as handle:
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path / f"{period}.{n}.parquet")
        _sync_dir(path)
        _tidy(path, period, [*versions, n])
        return rows
    finally:
        tmp.unlink(missing_ok=True)


def _text(path):
    return str(path).replace("'", "''")


def relation(table, paths):
    types = TABLES[table].types
    if not paths:
        empty = ", ".join(f'NULL::{t} AS "{c}"' for c, t in types.items())
        return f"(SELECT 0::BIGINT AS id, {empty} WHERE false)"
    names = ", ".join(f"'{_text(p)}'" for p in paths)
    cols = ", ".join(f'"{c}"' for c in types)
    return f"(SELECT 0::BIGINT AS id, {cols} FROM read_parquet([{names}]))"


# rows as tuples without the site
def _incoming(table, site_id, rows):
    (_, *types), (_, *fields) = TABLES[table].types.items(), TABLES[table].fields.values()
    lists = [[json.dumps(v, cls=f.encoder) for v in c] if f.get_internal_type() == "JSONField" else list(c)
             for f, c in zip(fields, zip(*rows))]
    picks = ", ".join(f'unnest(?::{t}[]) AS "{c}"' for c, t in types)
    return f"SELECT {int(site_id)}::BIGINT AS site_id, {picks}", lists


def _check_rows(table, rows):
    t = TABLES[table]
    if len({r[:len(t.keys) + 1] for r in rows}) != len(rows):
        raise IntegrityError(f"{table}: two rows with the same key")
    needed = [n for n, f in enumerate(list(t.fields.values())[1:]) if not f.null]
    if any(r[n] is None for r in rows for n in needed):
        raise IntegrityError(f"{table}: a row with an empty value")


def _by_period(table, rows):
    out = {}
    for r in rows:
        out.setdefault(period_of(table, r[0]), []).append(r)
    return out


# only: SQL and values, other rows stay
def replace(table, site_id, start, end, rows, only=None):
    _check_rows(table, rows)
    if outside := [r[0] for r in rows if not start <= r[0] <= end]:
        raise ValueError(f"{outside[0]} is outside {start} to {end}")
    new, day = _by_period(table, rows), TABLES[table].day
    where, values = only or ("true", ())
    with locked(table, site_id) as path:
        _check_site(site_id)
        have, ready = files(table, site_id, start, end), []
        for period in sorted({*have, *new}):
            parts, params = [], []
            first, last = period_days(period)
            # a whole period needs no reading
            if period in have and (only or start > first or end < last):
                parts.append(f'SELECT {_names(table)} FROM {relation(table, [have[period]])} AS "{table}" '
                             f'WHERE ("{day}" BETWEEN ? AND ? AND ({where})) IS NOT TRUE')
                params += [start, end, *values]
            if period in new:
                sql, lists = _incoming(table, site_id, new[period])
                parts.append(sql)
                params += lists
            source = " UNION ALL ".join(parts) or f"SELECT * FROM {relation(table, [])}"
            if only and period in new and _twice(table, source, params):
                raise IntegrityError(f"{table}: a row that stays has the same key")
            ready.append((period, source, params))
        for period, source, params in ready:
            write(path, period, table, source, params)
    return len(rows)


def _names(table):
    return ", ".join(f'"{c}"' for c in columns(table))


def _twice(table, source, params):
    from .engine import run

    keys = ", ".join(f'"{c}"' for c in (TABLES[table].day, *TABLES[table].keys))
    return bool(run(f"SELECT 1 FROM ({source}) GROUP BY {keys} HAVING count(*) > 1 LIMIT 1", params).fetchone())


# False when a key exists twice
def add(table, site_id, rows):
    _check_rows(table, rows)
    with locked(table, site_id) as path:
        _check_site(site_id)
        ready = []
        for period, part in _by_period(table, rows).items():
            sql, params = _incoming(table, site_id, part)
            have = files(table, site_id, *period_days(period))
            if have:
                sql = f"SELECT {_names(table)} FROM {relation(table, have.values())} UNION ALL {sql}"
            if _twice(table, sql, params):
                return False
            ready.append((period, sql, params))
        for period, sql, params in ready:
            write(path, period, table, sql, params)
    return True


def remove(table, site_id, period, where, params):
    from .engine import run

    with locked(table, site_id) as path:
        have = files(table, site_id, *period_days(period))
        if not have:
            return 0
        rows = f'FROM {relation(table, have.values())} AS "{table}" WHERE ({where})'
        n = run(f"SELECT count(*) {rows}", params).fetchone()[0]
        if n:
            write(path, period, table, f"SELECT {_names(table)} {rows} IS NOT TRUE", params)
        return n


def _missing_ok(_, path, error):
    if not isinstance(error, FileNotFoundError):
        raise error


def drop_site(site_id):
    path = root() / str(int(site_id))
    gone = root() / f"{GONE}{path.name}.{time.time_ns()}"
    # another one may drop it first
    with suppress(FileNotFoundError), ExitStack() as held:
        # wait for running writes
        for table in TABLES:
            if folder(table, site_id).is_dir():
                held.enter_context(locked(table, site_id, make=False))
        path.rename(gone)
    shutil.rmtree(gone, onexc=_missing_ok)


def _bytes(path):
    try:
        return os.path.getsize(path)
    except FileNotFoundError:
        return 0


def size(site_id=None):
    base = root() if site_id is None else root() / str(int(site_id))
    return sum(_bytes(os.path.join(d, n)) for d, _, names in os.walk(base) for n in names)

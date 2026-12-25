import ctypes
import os
import threading
from types import SimpleNamespace

import duckdb
from django.conf import settings
from django.db.utils import DatabaseErrorWrapper

from . import store

_lock = threading.Lock()
_held = {}
# raise the errors Django knows
NAMES = ("DataError", "OperationalError", "IntegrityError", "InternalError", "ProgrammingError", "NotSupportedError",
         "DatabaseError", "InterfaceError", "Error")
errors = DatabaseErrorWrapper(SimpleNamespace(
    Database=SimpleNamespace(**{name: getattr(duckdb, name, duckdb.Error) for name in NAMES})))
# numbers behave like in PostgreSQL
LIKE_POSTGRES = ("integer_division=true", "ieee_floating_point_ops=false", "error_on_division_by_zero=false",
                 "default_null_order='NULLS_LAST_ON_ASC_FIRST_ON_DESC'")


def _connect(root):
    os.makedirs(root, exist_ok=True, mode=0o700)
    con = duckdb.connect(":memory:", config={
        "threads": settings.HISTORY_THREADS, "memory_limit": settings.HISTORY_MEMORY,
        # else 4 a core, 8 MB each
        "async_threads": settings.HISTORY_THREADS,
        "autoinstall_known_extensions": False, "autoload_known_extensions": False,
        "temp_directory": os.path.join(root, ".tmp"), "max_temp_directory_size": "2GB",
    })
    # plain SET never reaches cursors
    for change in ("parquet_metadata_cache=true", "TimeZone='UTC'", *LIKE_POSTGRES):
        con.execute(f"SET GLOBAL {change}")
    con.execute(f"SET allowed_directories=['{store._text(root)}']")
    con.execute("SET enable_external_access=false")
    con.execute("SET lock_configuration=true")
    return con


def connection():
    key = str(settings.HISTORY_DIR)
    con = _held.get(key)
    if con is None:
        with _lock:
            con = _held.get(key)
            if con is None:
                con = _connect(key)
                for old in list(_held):
                    _held.pop(old).close()
                _held[key] = con
    return con


def _plain(v):
    if isinstance(v, int) and type(v) not in (int, bool):
        return int(v)
    return v


@errors
def run(sql, params=()):
    return connection().cursor().execute(sql, [_plain(p) for p in params])


# closing the parent's connection would hang
def _after_fork():
    global _lock
    _lock = threading.Lock()
    for con in _held.values():
        ctypes.pythonapi.Py_IncRef(ctypes.py_object(con))
    _held.clear()


os.register_at_fork(after_in_child=_after_fork)

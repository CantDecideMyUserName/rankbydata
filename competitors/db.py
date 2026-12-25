import time

from django.db import OperationalError, connection, transaction

WAITS = (0.1, 0.3, 1, 3)


# SQLite refuses a reader that starts to write
def _take_turn():
    if connection.vendor == "sqlite":
        with connection.cursor() as cursor:
            cursor.execute("UPDATE competitors_checkrun SET id = id WHERE 0")


# one short transaction, asked again when locked
def write(call, *args, **kwargs):
    if connection.in_atomic_block:
        with transaction.atomic():
            return call(*args, **kwargs)
    for wait in (*WAITS, None):
        try:
            with transaction.atomic():
                _take_turn()
                return call(*args, **kwargs)
        except OperationalError as exc:
            if wait is None or "locked" not in str(exc):
                raise
            time.sleep(wait)

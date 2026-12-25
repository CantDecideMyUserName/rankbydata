import os
import shutil
import tempfile
from itertools import count

from django.conf import settings
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.test.runner import DiscoverRunner, ParallelTestSuite

from . import orm


# settings.HISTORY_DIR, a new one per test
class TestFolder(os.PathLike):
    top, levels, names = None, [], count()

    def __fspath__(self):
        if not self.levels:
            self.push()
        return self.levels[-1]

    __str__ = __fspath__

    def push(self, copy=None):
        new = os.path.join(self.top, f"{os.getpid()}-{next(self.names)}")
        if copy and os.path.isdir(copy):
            shutil.copytree(copy, new, copy_function=os.link, ignore=shutil.ignore_patterns(".tmp", ".lock"))
        self.levels.append(new)

    def pop(self):
        shutil.rmtree(self.levels.pop(), ignore_errors=True)


FOLDER = TestFolder()


# count file reads as queries too
def _log_reads():
    inner = orm._Cursor.execute

    def execute(self, sql, params=()):
        if connection.queries_logged:
            connection.queries_log.append({"sql": sql, "time": "0"})
        return inner(self, sql, params)

    orm._Cursor.execute = execute


# only tests change single rows
def _update(self, **values):
    rows = list(self)
    self.delete()
    for row in rows:
        for name, value in values.items():
            setattr(row, name, value)
    self.model.objects.bulk_create(rows)
    return len(rows)


# files have no rollback
def install(top):
    settings.HISTORY_DIR, FOLDER.top = FOLDER, top
    set_up_class = TestCase.setUpClass.__func__
    before, after = TransactionTestCase._pre_setup.__func__, TransactionTestCase._post_teardown

    def set_up(cls):
        FOLDER.push()
        cls.addClassCleanup(FOLDER.pop)
        set_up_class(cls)

    def pre_setup(cls):
        FOLDER.push(copy=FOLDER.levels[-1] if issubclass(cls, TestCase) else None)
        before(cls)

    def post_teardown(self):
        try:
            after(self)
        finally:
            FOLDER.pop()

    TestCase.setUpClass = classmethod(set_up)
    TransactionTestCase._pre_setup, TransactionTestCase._post_teardown = classmethod(pre_setup), post_teardown
    orm.HistoryQuerySet.update = _update
    _log_reads()


class Suite(ParallelTestSuite):
    process_setup = install


class Runner(DiscoverRunner):
    parallel_test_suite = Suite

    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        self.top = tempfile.mkdtemp(prefix="history-tests-")
        Suite.process_setup_args = (self.top,)
        install(self.top)

    def teardown_test_environment(self, **kwargs):
        super().teardown_test_environment(**kwargs)
        shutil.rmtree(self.top, ignore_errors=True)

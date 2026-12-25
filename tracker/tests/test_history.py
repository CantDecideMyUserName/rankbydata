import os
import random
import shutil
import tempfile
import threading
import time
from datetime import date, datetime, timedelta
from unittest import mock

from django.core.cache import cache
from django.db import DatabaseError, IntegrityError
from django.db.models import Count, Exists, F, FloatField, Max, Min, OuterRef, Q, QuerySet, Sum
from django.db.models.functions import Substr
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings

from tracker.analytics import context, sections
from tracker.analytics.bing import context as bing_context
from tracker.analytics.bing import sections as bing_sections
from tracker.analytics.ga4 import context as ga4_context
from tracker.analytics.ga4 import sections as ga4_sections
from tracker.analytics.state import ViewState
from tracker.history import engine, orm, store
from tracker.models import (
    BingPageWeek, BingSiteDay, Ga4PageDay, Ga4SiteDay, GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay, Site,
)

DAY = timedelta(days=1)
FIRST, LAST = date(2025, 12, 20), date(2026, 2, 10)
QUERIES = "tracker_gscqueryday"
WORDS = ["a", "b_c", "B_C", "100%", "it's", 'say "x"', "back\\slash", "new\nline", "%s", "🙂 é", " a", "a b", "zz"]


def row(day, query="a", clicks=1, site=None, **more):
    values = {"impressions": clicks * 2, "position": 1.5, **more}
    return GscQueryDay(site_id=site, date=day, query=query, clicks=clicks, **values)


class Files:
    def setUp(self):
        super().setUp()
        self.top = tempfile.mkdtemp(prefix="history-one-")
        self.addCleanup(shutil.rmtree, self.top, ignore_errors=True)
        self.root = os.path.join(self.top, "it's 100%s")
        self.enterContext(override_settings(HISTORY_DIR=self.root))
        self.site = Site.objects.create(name="One", domain="one.com")
        self.other = Site.objects.create(name="Two", domain="two.com")

    def put(self, start, end, rows, site=None, **more):
        site = site or self.site
        for r in rows:
            r.site_id = r.site_id or site.pk
        return GscQueryDay.objects.replace_days(site, start, end, rows, **more)

    def rows(self, *fields, **where):
        return list(GscQueryDay.objects.filter(**where).order_by("site_id", "date", "query")
                    .values_list(*fields or ("date", "query", "clicks")))

    def folder(self, site=None):
        return store.folder(QUERIES, (site or self.site).pk)


class WriteTests(Files, TestCase):
    def test_only_these_days_change(self):
        a, b, c = date(2026, 1, 30), date(2026, 1, 31), date(2026, 2, 1)
        self.put(a, c, [row(a), row(b), row(c)])
        self.put(b, c, [row(b, clicks=5)])
        self.assertEqual(self.rows(), [(a, "a", 1), (b, "a", 5)])
        self.put(date(2026, 1, 1), date(2026, 1, 31), [])
        self.assertEqual(self.rows(), [])

    def test_only_leaves_the_other_rows(self):
        self.put(FIRST, FIRST, [row(FIRST, "a"), row(FIRST, "b"), row(FIRST, "c")])
        self.put(date(2025, 12, 1), date(2025, 12, 31), [row(FIRST, "a", 9)], only={"query__in": ["a", "b"]})
        self.assertEqual(self.rows(), [(FIRST, "a", 9), (FIRST, "c", 1)])
        self.put(FIRST, FIRST, [row(FIRST, "d")], only={"query__in": []})
        self.assertEqual(self.rows("query"), [("a",), ("c",), ("d",)])
        with self.assertRaises(IntegrityError):
            self.put(FIRST, FIRST, [row(FIRST, "c", 9)], only={"query": "a"})
        self.assertEqual(self.rows("query"), [("a",), ("c",), ("d",)])

    def test_wrong_rows_change_nothing(self):
        self.put(FIRST, FIRST, [row(FIRST)])
        for error, bad in ((IntegrityError, [row(FIRST), row(FIRST, clicks=2)]),
                           (IntegrityError, [row(FIRST, impressions=None)]),
                           (DatabaseError, [row(FIRST, "\ud800")]),
                           (ValueError, [row(FIRST + DAY)]),
                           (ValueError, [row(FIRST, site=self.other.pk)])):
            with self.assertRaises(error):
                self.put(FIRST, FIRST, bad)
        with self.assertRaises(IntegrityError):
            GscQueryDay.objects.bulk_create([row(FIRST, site=self.site.pk), row(LAST, site=self.site.pk)])
        self.assertEqual(self.rows(), [(FIRST, "a", 1)])

    def test_odd_values_come_back(self):
        words = [*WORDS, "nul\0", "x" * 300]
        self.put(FIRST, FIRST, [row(FIRST, w, 5_000_000_000, position=0.1 + 0.2) for w in words])
        self.put(LAST, LAST, [row(LAST, position=0, clicks=0)])
        self.assertEqual(self.rows("query", "clicks", "position", date=FIRST),
                         [(w, 5_000_000_000, 0.1 + 0.2) for w in sorted(words)])
        self.assertEqual(self.rows("impressions", "position", date=LAST), [(0, 0.0)])
        for w in words:
            self.assertEqual(self.rows("query", query=w, date=FIRST), [(w,)])
        self.assertEqual(self.rows("query", query__contains="%"), [("%s",), ("100%",)])
        self.assertEqual(self.rows("query", query__icontains="b_"), [("B_C",), ("b_c",)])
        self.assertEqual(self.rows("query", query__startswith=Substr("query", 1, 2), date=FIRST),
                         [(w,) for w in sorted(words)])

    def test_days_as_text_and_time(self):
        self.put("2026-01-05", datetime(2026, 1, 6, 12), [row("2026-01-05"), row(date(2026, 1, 6))])
        self.assertEqual(GscQueryDay.objects.filter(date="2026-01-05").count(), 1)
        self.assertEqual(GscQueryDay.objects.filter(date__range=("2026-01-01", "2026-01-31")).count(), 2)

    def test_a_failed_write_keeps_the_old_rows(self):
        self.put(FIRST, FIRST, [row(FIRST)])
        with mock.patch.object(store.os, "replace", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(OSError):
                self.put(FIRST, FIRST, [row(FIRST, clicks=7)])
        self.assertEqual(self.rows("clicks"), [(1,)])
        self.assertEqual(list(self.folder().glob(".*.tmp")), [])

    def test_leftovers_of_a_killed_write_go(self):
        self.put(FIRST, FIRST, [row(FIRST)])
        left = self.folder() / ".2025-12.1.tmp"
        left.write_bytes(b"half")
        self.assertEqual(self.rows("clicks"), [(1,)])
        store.tidy()
        self.assertFalse(left.exists())

    def test_old_versions_stay_for_readers(self):
        self.put(FIRST, FIRST, [row(FIRST)])
        self.put(FIRST, FIRST, [])
        names = lambda: sorted(p.name for p in self.folder().glob("*.parquet"))
        store.tidy()
        self.assertEqual((names(), self.rows()), (["2025-12.1.parquet", "2025-12.2.parquet"], []))
        long_ago = time.time() - store.GRACE - 5
        os.utime(self.folder() / "2025-12.2.parquet", (long_ago, long_ago))
        store.tidy()
        self.assertEqual((names(), self.rows()), (["2025-12.2.parquet"], []))
        self.put(FIRST, FIRST, [row(FIRST)])
        self.assertIn("2025-12.3.parquet", names())

    def test_a_damaged_file_is_an_error_until_the_month_is_written(self):
        self.put(FIRST, FIRST, [row(FIRST)])
        path = self.folder() / "2025-12.1.parquet"
        for bad in (b"", path.read_bytes()[:-20]):
            path.write_bytes(bad)
            with self.assertRaises(DatabaseError):
                self.rows()
            with self.assertRaises(DatabaseError):
                self.put(FIRST, FIRST, [row(FIRST)])
        self.put(date(2025, 12, 1), date(2025, 12, 31), [row(FIRST, clicks=3)])
        self.assertEqual(self.rows("clicks"), [(3,)])

    def test_delete(self):
        self.put(FIRST, LAST, [row(FIRST), row(FIRST, "b"), row(LAST)])
        self.put(FIRST, FIRST, [row(FIRST)], site=self.other)
        self.assertEqual(GscQueryDay.objects.filter(site=self.site, query="a").exclude(date=LAST).delete()[0], 1)
        self.assertEqual(GscQueryDay.objects.filter(query__in=[]).delete(), (0, {}))
        self.assertEqual(self.rows("site_id", "date", "query"),
                         [(self.site.pk, FIRST, "b"), (self.site.pk, LAST, "a"), (self.other.pk, FIRST, "a")])

    def test_a_deleted_site_stays_deleted(self):
        self.put(FIRST, FIRST, [row(FIRST)])
        with self.captureOnCommitCallbacks(execute=True):
            pk, gone = self.site.pk, self.site
            Site.objects.get(pk=pk).delete()
        self.assertEqual(store.site_ids(), [])
        with self.assertRaises(IntegrityError):
            self.put(FIRST, FIRST, [row(FIRST)], site=gone)
        self.assertEqual(os.listdir(self.root), [])

    def test_nothing_goes_to_the_database_by_mistake(self):
        self.put(FIRST, FIRST, [row(FIRST)])
        with self.assertRaises(orm.HistoryError):
            row(FIRST, site=self.site.pk).save()
        mine = GscQueryDay.objects.filter(site_id=OuterRef("pk"))
        for wrong in (lambda: list(Site.objects.filter(Exists(mine))),
                      lambda: list(GscQueryDay.objects.filter(site__domain="one.com")),
                      lambda: list(GscQueryDay.objects.filter(site__in=Site.objects.all()))):
            with self.assertRaises(orm.HistoryError):
                wrong()


class ReadTests(Files, TestCase):
    def test_equal_rows_keep_their_order(self):
        rows = [row(FIRST + n // 700 * DAY, f"q{n % 700}") for n in range(28000)]
        self.put(FIRST, LAST, rows)
        for ask in (GscQueryDay.objects.values_list("query").annotate(n=Sum("clicks")),
                    GscQueryDay.objects.values_list("query").annotate(n=Sum("clicks")).order_by("-n")[:50],
                    GscQueryDay.objects.order_by("-clicks").values_list("query", "date")[:50],
                    GscQueryDay.objects.values_list("query", flat=True).distinct()):
            self.assertEqual(len({str(list(ask.all())) for _ in range(6)}), 1)

    def test_a_query_inside_finds_its_own_site(self):
        self.put(FIRST, FIRST, [row(FIRST)])
        self.put(FIRST, FIRST, [row(FIRST, "b")], site=self.other)
        GscPageDay.objects.replace_days(self.other, LAST, LAST, [
            GscPageDay(site=self.other, date=LAST, page="p", clicks=1, impressions=1, position=1)])
        top = GscQueryDay.objects.filter(site_id=OuterRef(OuterRef("site_id")), query="a")
        middle = GscPageDay.objects.filter(site=self.other).filter(Exists(top))
        self.assertEqual(self.rows("site_id"), [(self.site.pk,), (self.other.pk,)])
        found = GscQueryDay.objects.filter(site=self.site).filter(Exists(middle))
        self.assertEqual(found.count(), 1)
        self.assertEqual(GscQueryDay.objects.filter(site=self.other).filter(Exists(middle)).count(), 0)

    def test_filters_open_only_the_files_they_need(self):
        self.put(FIRST, LAST, [row(FIRST), row(LAST)])
        self.put(FIRST, LAST, [row(FIRST), row(LAST)], site=self.other)

        def opened(*args, **kwargs):
            with mock.patch.object(engine, "run", wraps=engine.run) as run:
                list(GscQueryDay.objects.filter(*args, **kwargs))
            return run.call_args[0][0].count(".parquet")

        one, both = Q(site=self.site), Q(site=self.site) | Q(site=self.other)
        self.assertEqual([opened(), opened(one), opened(one, date__gte=LAST), opened(both, date=FIRST),
                          opened(site__in=[self.site, None]), opened(~one), opened(one, ~Q(date=FIRST)),
                          opened(one | Q(clicks=1), date__lt=date(2026, 1, 1))],
                         [4, 2, 1, 2, 2, 4, 2, 2])

    def test_a_site_that_vanishes_while_it_is_read(self):
        self.put(FIRST, FIRST, [row(FIRST)])
        self.put(FIRST, FIRST, [row(FIRST)], site=self.other)
        real, left = engine.run, [lambda: store.drop_site(self.other.pk)]

        def late(sql, params=()):
            if left:
                left.pop()()
            return real(sql, params)

        with mock.patch.object(engine, "run", late):
            self.assertEqual(GscQueryDay.objects.count(), 1)

    def test_numbers_like_in_postgres(self):
        self.put(FIRST, FIRST, [row(FIRST, clicks=0, position=0), row(FIRST, "b", 7)])
        got = GscQueryDay.objects.order_by("query").values_list(F("impressions") / 4, F("position") / F("clicks"))
        self.assertEqual(list(got), [(0, None), (3, 1.5 / 7)])
        self.assertEqual(engine.run("SELECT current_setting('TimeZone'), current_setting('parquet_metadata_cache')")
                         .fetchone(), ("UTC", True))

    def test_other_errors_pass_through(self):
        with self.assertRaises(ZeroDivisionError), engine.errors:
            1 / 0

    def test_the_engine_sees_only_its_folder(self):
        for sql in ("SELECT * FROM read_text('/etc/hosts')", "SET threads=9", "SET enable_external_access=true",
                    f"COPY (SELECT 1) TO '{self.top}/x.csv'"):
            with self.assertRaises(DatabaseError):
                engine.run(sql).fetchall()


class ManyAtOnceTests(Files, TransactionTestCase):
    def test_readers_never_see_half_a_write(self):
        def rows(n):
            return [(FIRST, f"q{i}", n, n, 1.0) for i in range(300)]

        store.replace(QUERIES, self.site.pk, FIRST, FIRST, rows(1))
        end, wrong, reads = time.monotonic() + 1.5, [], []

        def read():
            while time.monotonic() < end:
                got = GscQueryDay.objects.aggregate(n=Count("*"), a=Min("clicks"), b=Max("clicks"))
                reads.append(1)
                if got["n"] != 300 or got["a"] != got["b"]:
                    wrong.append(got)

        def write():
            for n in range(2, 10_000):
                if time.monotonic() > end:
                    return
                store.replace(QUERIES, self.site.pk, FIRST, FIRST, rows(n))

        with mock.patch.object(store, "_check_site"):
            threads = [threading.Thread(target=t) for t in (read, read, read, write, write)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(wrong, [])
        self.assertGreater(len(reads), 10)

    def test_a_write_that_waited_for_a_dropped_folder(self):
        done = []

        def late():
            store.replace(QUERIES, self.site.pk, FIRST, FIRST, [(FIRST, "a", 1, 1, 1.0)])
            done.append(1)

        with mock.patch.object(store, "_check_site"):
            with store.locked(QUERIES, self.site.pk) as path:
                waiting = threading.Thread(target=late)
                waiting.start()
                time.sleep(0.2)
                path.parent.rename(os.path.join(self.top, "gone"))
            waiting.join()
        self.assertEqual((done, self.rows()), ([1], [(FIRST, "a", 1)]))

    def test_dropped_by_two_and_tidied_at_once(self):
        self.put(FIRST, FIRST, [row(FIRST)])
        pk, errors = self.site.pk, []

        def late(work, *args):
            try:
                work(*args)
            except Exception as e:
                errors.append(e)

        with mock.patch.object(store, "_check_site", side_effect=IntegrityError):
            with store.locked(QUERIES, pk) as path:
                waiting = [threading.Thread(target=late, args=a) for a in ((store.drop_site, pk), (store.tidy,))]
                for t in waiting:
                    t.start()
                time.sleep(0.2)
                path.parent.rename(os.path.join(self.top, "gone"))
            for t in waiting:
                t.join()
        self.assertEqual((errors, os.listdir(self.root)), ([], []))


# every table, both ways, same answer
class SameAnswerTests(Files, TestCase):
    def value(self, f, r):
        kind = f.get_internal_type()
        if f.null and r.random() < 0.3:
            return None
        if f.choices:
            return r.choice(f.choices)[0]
        if kind == "CharField":
            return r.choice([w for w in WORDS if len(w) <= f.max_length])
        return {"PositiveIntegerField": lambda: r.choice([0, 1, 2, 5, 90]), "BooleanField": lambda: r.random() < 0.5,
                "FloatField": lambda: r.choice([0, 0.25, 1, 3.5, 12]), "JSONField": lambda: {"é": [r.random(), 1]}}[kind]()

    def made_up(self, model, r):
        t, rows = store.TABLES[model._meta.db_table], {}
        for _ in range(250):
            values = {n: self.value(f, r) for n, f in t.fields.items() if n not in ("site_id", t.day)}
            values |= {"site_id": r.choice([self.site.pk, self.other.pk]), t.day: FIRST + r.randrange(53) * DAY}
            rows[tuple(values[n] for n in ("site_id", t.day, *t.keys))] = model(**values)
        return list(rows.values())

    def leaf(self, t, r):
        name, f = r.choice([(n, f) for n, f in t.fields.items() if f.get_internal_type() != "JSONField"])
        if name == "site_id":
            return Q(**r.choice([{"site": self.site}, {"site__in": [self.other, self.site]}, {"site_id__gt": self.site.pk}]))
        ops = {"DateField": ["exact", "gte", "lt", "in", "range", "month"], "BooleanField": ["exact"],
               "CharField": ["exact", "icontains", "istartswith", "iexact", "in", "gt"]}
        op = r.choice(ops.get(f.get_internal_type(), ["exact", "gt", "lte", "in", "range"]))
        if name == t.day:
            some = [FIRST + r.randrange(60) * DAY for _ in range(2)]
            return Q(**{f"{name}__{op}": r.randrange(1, 13) if op == "month" else some if op in ("in", "range") else some[0]})
        some = [v if (v := self.value(f, r)) is not None else 1 for _ in range(2)]
        some = [v.encode("ascii", "ignore").decode() for v in some] if isinstance(some[0], str) else some
        return Q(**{f"{name}__{op}": some if op in ("in", "range") else some[0]})

    def tree(self, t, r, depth=2):
        if not depth or r.random() < 0.3:
            q = self.leaf(t, r)
        else:
            a, b = self.tree(t, r, depth - 1), self.tree(t, r, depth - 1)
            q = a & b if r.random() < 0.6 else a | b
        return ~q if r.random() < 0.2 else q

    def question(self, model, r):
        t = store.TABLES[model._meta.db_table]
        names = ["site_id", t.day, *t.keys]
        numbers = [n for n, f in t.fields.items() if n not in names and t.types[n] in ("BIGINT", "DOUBLE")]
        qs = model.objects.filter(self.tree(t, r), self.tree(t, r, 1))
        shape = r.randrange(5)
        if shape == 0:
            return lambda: list(qs.order_by(*names).values_list(*t.fields))
        if shape == 1:
            order = [r.choice("- ").strip() + n for n in names]
            return lambda: list(qs.order_by(*order).values_list(*names)[3:20])
        some, n = r.sample(names, r.randrange(1, len(names) + 1)), r.choice(numbers)
        sums = {"s": Sum(n), "m": Max(numbers[0]), "c": Count("*"), "d": Count(t.day, distinct=True),
                "w": Sum(F(numbers[0]) * F(n), output_field=FloatField())}
        if shape == 2:
            return lambda: qs.aggregate(**sums)
        grouped = qs.values_list(*some).annotate(**sums).filter(c__gte=r.randrange(1, 3))
        if shape == 3:
            return lambda: grouped.count()
        return lambda: list(grouped.order_by("-c", *some))

    def test_random_questions(self):
        for number, model in enumerate(store.models()):
            r = random.Random(number)
            rows = self.made_up(model, r)
            model.objects.bulk_create(rows)
            with override_settings(HISTORY_DIR=""):
                model.objects.bulk_create(rows)
            for n in range(60):
                state = r.getstate()
                ask = self.question(model, r)
                files = ask()
                with override_settings(HISTORY_DIR=""):
                    self.assertEqual(files, ask(), (model.__name__, n))
                self.assertNotEqual(state, r.getstate())

    def test_random_writes(self):
        for number, model in enumerate(store.models()):
            r, t, seen = random.Random(number), store.TABLES[model._meta.db_table], 0
            for n in range(12):
                start = FIRST + r.randrange(50) * DAY
                end = start + r.choice([0, 3, 40]) * DAY
                name, f = r.choice([(k, t.fields[k]) for k in (*t.keys, t.day)])
                some = [start, end] if name == t.day else [self.value(f, r) for _ in range(3)]
                only = {f"{name}__in": some} if r.random() < 0.5 else None
                rows = [o for o in self.made_up(model, r) if o.site_id == self.site.pk
                        and start <= getattr(o, t.day) <= end and (not only or getattr(o, name) in some)]
                gone = Q(site=self.site) & self.leaf(t, r)

                def change():
                    if n % 4 == 3:
                        return model.objects.filter(gone).delete()[0]
                    return model.objects.replace_days(self.site, start, end, rows, only=only)

                def state():
                    return list(model.objects.order_by("site_id", t.day, *t.keys).values_list(*t.fields))

                files = change(), state()
                seen += len(files[1])
                with override_settings(HISTORY_DIR=""):
                    self.assertEqual(files, (change(), state()), (model.__name__, n))
            self.assertGreater(seen, 0, model.__name__)

    def test_equal_rows_of_a_page_come_in_the_same_order(self):
        Site.objects.update(gsc_property="x", bing_site_url="x", ga4_property="1")
        self.site.refresh_from_db()
        names, days = [f"https://one.com/{n}" for n in range(400)], [LAST - n * DAY for n in range(3)]
        random.Random(1).shuffle(names)

        def fill():
            numbers = {"site": self.site, "clicks": 1, "impressions": 2}
            visits = {"site": self.site, **dict.fromkeys(("sessions", "engaged", "key_events", "revenue", "users", "views"), 1)}
            GscSiteDay.objects.bulk_create(GscSiteDay(date=d, position=1, **numbers) for d in days)
            GscPageDay.objects.bulk_create(GscPageDay(date=d, page=p, position=1, **numbers) for d in days for p in names)
            BingSiteDay.objects.bulk_create(BingSiteDay(date=d, **numbers) for d in days)
            BingPageWeek.objects.bulk_create(BingPageWeek(week=LAST, page=p, position=1, **numbers) for p in names)
            Ga4SiteDay.objects.bulk_create(Ga4SiteDay(date=d, **visits) for d in days)
            Ga4PageDay.objects.bulk_create(Ga4PageDay(date=d, page=p, channel="Direct", **visits)
                                           for d in days for p in names)

        def shown():
            cache.clear()
            out = [[r["key"] for r in s.pages(c.build_context(self.site, ViewState()), limit=100)["rows"]]
                   for c, s in ((context, sections), (bing_context, bing_sections), (ga4_context, ga4_sections))]
            self.assertEqual([len(x) for x in out], [100, 100, 100])
            return out

        # as PostgreSQL may do
        def mixed(rows, *args, **kwargs):
            out = list(iterator(rows, *args, **kwargs))
            if not rows.ordered:
                random.Random(2).shuffle(out)
            return iter(out)

        fill()
        files, iterator = shown(), QuerySet.iterator
        with override_settings(HISTORY_DIR=""), mock.patch.object(QuerySet, "iterator", mixed):
            fill()
            for source, a, b in zip(("google", "bing", "ga4"), files, shown()):
                with self.subTest(source):
                    self.assertEqual(a, b)


class ThreadTests(Files, TestCase):
    # each one counts in CHECK_MEMORY
    def test_no_thread_for_every_core(self):
        with engine.connection().cursor() as cur:
            found = dict(cur.execute("SELECT name, value FROM duckdb_settings() WHERE name IN ('threads', 'async_threads')").fetchall())
        self.assertEqual(found, {"threads": "2", "async_threads": "2"})


class TableTests(SimpleTestCase):
    def test_periods(self):
        month, year = store.Table(GscQueryDay, "month"), store.Table(GscPageDay, "year")
        with mock.patch.dict(store.TABLES, {"m": month, "y": year}):
            self.assertEqual([store.period_of(t, date(2026, 12, 31)) for t in "my"], ["2026-12", "2026"])
        self.assertEqual(store.period_days("2026-12"), (date(2026, 12, 1), date(2026, 12, 31)))
        self.assertEqual(store.period_days("2026"), (date(2026, 1, 1), date(2026, 12, 31)))

    def test_shape_comes_from_the_model(self):
        t = store.Table(GscQueryPageDay, "month")
        self.assertEqual((t.folder, t.day, t.keys, list(t.fields)),
                         ("query_page", "date", ("query", "page"),
                          ["site_id", "date", "query", "page", "clicks", "impressions", "position"]))

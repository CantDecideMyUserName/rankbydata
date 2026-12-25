import re
from contextvars import ContextVar
from datetime import date

from django.core.exceptions import EmptyResultSet, FullResultSet
from django.db import IntegrityError, OperationalError, connections, models, transaction
from django.db.backends.postgresql.base import DatabaseWrapper
from django.db.models.expressions import Col, OrderBy
from django.db.models.sql import Query
from django.db.models.sql.compiler import PositionRef
from django.db.models.sql.where import AND, OR, WhereNode

from . import engine, store

ALIAS = "history"
FROM = re.compile(r'(?:FROM|JOIN) "(\w+)"(?: ([A-Z]+\d+))?(?=[\s)]|$)')
# the files are looked up last
READ = re.compile(r"<<(\w+) (all|[\d,]*) (\S+) (\S+)>>")
EVERYTHING = (None, date.min, date.max)
_outside = ContextVar("history_outside", default={})


class HistoryError(Exception):
    pass


class _Cursor:
    result = None

    def execute(self, sql, params=()):
        params = params or ()
        sql %= ("?",) * len(params)
        while True:
            ready = _with_files(sql)
            try:
                self.result = engine.run(ready, params)
                return
            except OperationalError:
                # again when the files changed
                if _with_files(sql) == ready:
                    raise

    # rows are read while fetching
    @engine.errors
    def _fetch(self, name, *args):
        return getattr(self.result, name)(*args)

    def fetchone(self):
        return self._fetch("fetchone")

    def fetchmany(self, size):
        return self._fetch("fetchmany", size)

    def fetchall(self):
        return self._fetch("fetchall")

    def close(self):
        if self.result is not None:
            self.result.close()
            self.result = None


# writes the SQL, the files answer it
class _Dialect(DatabaseWrapper):
    pg_version = 170000
    _like = "LIKE %s ESCAPE '\\'"
    _ilike = "LIKE UPPER(%s) ESCAPE '\\'"
    operators = {
        "exact": "= %s", "iexact": "= UPPER(%s)", "gt": "> %s", "gte": ">= %s", "lt": "< %s", "lte": "<= %s",
        "contains": _like, "startswith": _like, "endswith": _like,
        "icontains": _ilike, "istartswith": _ilike, "iendswith": _ilike,
    }
    pattern_ops = {op: f"{like} ESCAPE '\\'" for op, like in DatabaseWrapper.pattern_ops.items()}

    def connect(self):
        raise HistoryError("The history files are not a database")

    def cursor(self):
        return _Cursor()

    chunked_cursor = cursor


_dialect = _Dialect({
    "ENGINE": "django.db.backends.postgresql", "NAME": ALIAS, "USER": "", "PASSWORD": "", "HOST": "", "PORT": "",
    "OPTIONS": {}, "TIME_ZONE": None, "CONN_MAX_AGE": 0, "CONN_HEALTH_CHECKS": False, "AUTOCOMMIT": True,
    "ATOMIC_REQUESTS": False, "TEST": {},
}, ALIAS)


# sites and days a filter can reach
def reach(node, mine, outside):
    if not isinstance(node, WhereNode):
        return _reach_one(node, mine, outside)
    parts = [reach(c, mine, outside) for c in node.children]
    if node.negated or not parts or node.connector not in (AND, OR):
        return EVERYTHING
    sites = [p[0] for p in parts]
    if node.connector == OR:
        return (None if None in sites else set().union(*sites)), min(p[1] for p in parts), max(p[2] for p in parts)
    sites = [s for s in sites if s is not None]
    return (set.intersection(*sites) if sites else None), max(p[1] for p in parts), min(p[2] for p in parts)


def _role(col):
    table = store.TABLES.get(col.target.model._meta.db_table)
    return table and {"site_id": "site", table.day: "day"}.get(col.target.column)


def _reach_one(node, mine, outside):
    lhs, rhs, name = getattr(node, "lhs", None), getattr(node, "rhs", None), getattr(node, "lookup_name", "")
    field = _role(lhs) if isinstance(lhs, Col) and lhs.alias in mine else None
    if not field:
        return EVERYTHING
    if isinstance(rhs, Col):
        if name != "exact" or _role(rhs) != field or rhs.alias in mine:
            return EVERYTHING
        sites, lo, hi = outside.get(rhs.alias, EVERYTHING)
        return (sites, *EVERYTHING[1:]) if field == "site" else (None, lo, hi)
    if hasattr(rhs, "resolve_expression"):
        return EVERYTHING
    values = [v for v in rhs if v is not None] if name in ("in", "range") else [rhs]
    if any(hasattr(v, "resolve_expression") for v in values):
        return EVERYTHING
    if field == "site":
        return ({int(v) for v in values}, *EVERYTHING[1:]) if name in ("exact", "in") else EVERYTHING
    if name in ("in", "range"):
        return None, min(values, default=date.max), max(values, default=date.min)
    if name in ("exact", "gt", "gte", "lt", "lte"):
        return None, date.min if name in ("lt", "lte") else rhs, date.max if name in ("gt", "gte") else rhs
    return EVERYTHING


def _paths(table, sites, lo, hi):
    if lo > hi:
        return {}
    return {(s, period): path for s in sorted(store.site_ids() if sites is None else sites)
            for period, path in store.files(table, s, lo, hi).items()}


def _with_files(sql):
    def files(m):
        sites = None if m[2] == "all" else {int(s) for s in m[2].split(",") if s}
        return store.relation(m[1], _paths(m[1], sites, *map(date.fromisoformat, (m[3], m[4]))).values())

    return READ.sub(files, sql)


class _Reads:
    outermost = False

    def execute_sql(self, *args, **kwargs):
        self.outermost = True
        return super().execute_sql(*args, **kwargs)

    # equal rows never swap places
    def get_order_by(self):
        order, q = super().get_order_by(), self.query
        if self.outermost and (order or q.distinct or q.combinator or q.group_by is not None):
            for n, (expr, _, alias) in enumerate(self.select, 1):
                order.append((OrderBy(PositionRef(n, alias, expr)), (f"{n} ASC", (), True)))
        return order

    def as_sql(self, *args, **kwargs):
        outside, mine = _outside.get(), set(self.query.alias_map)
        sites, lo, hi = span = reach(self.query.where, mine, outside)
        token = _outside.set({**outside, **dict.fromkeys(mine, span)})
        try:
            sql, params = super().as_sql(*args, **kwargs)
        finally:
            _outside.reset(token)
        sites = "all" if sites is None else ",".join(map(str, sorted(sites)))

        def files(m):
            if m[1] not in store.TABLES or m[0][:4] == "JOIN":
                raise HistoryError(f"{self.query.model.__name__} is stored in files, {m[1]} can't be joined to it")
            return f'FROM <<{m[1]} {sites} {lo} {hi}>> AS "{m[2] or m[1]}"'

        return FROM.sub(files, sql), params


_made = {}


class HistoryQuery(Query):
    def get_compiler(self, using=None, connection=None, elide_empty=True):
        if not store.on():
            return super().get_compiler(using, connection, elide_empty)
        if connection is not None and connection is not _dialect:
            raise HistoryError(f"{self.model.__name__} is stored in files, a database query can't read it")
        base = _dialect.ops.compiler(self.compiler)
        made = _made.get(base) or _made.setdefault(base, type(f"History{base.__name__}", (_Reads, base), {}))
        return made(self, _dialect, using, elide_empty)

    def get_aggregation(self, using, aggregate_exprs):
        if store.on():
            connections[ALIAS] = _dialect
            using = ALIAS
        return super().get_aggregation(using, aggregate_exprs)


class HistoryQuerySet(models.QuerySet):
    def __init__(self, model=None, query=None, using=None, hints=None):
        super().__init__(model, query or HistoryQuery(model), using, hints)

    @property
    def _table(self):
        return self.model._meta.db_table

    @property
    def _day(self):
        return store.TABLES[self._table].day

    def _tuples(self, objs):
        fields, out = store.TABLES[self._table].fields.values(), {}
        for o in objs:
            site_id, *row = [f.to_python(getattr(o, f.attname)) for f in fields]
            out.setdefault(site_id, []).append(tuple(row))
        return out

    # SQL and values, None matches nothing
    def _where(self):
        compiler = self.query.get_compiler(self.db)
        try:
            sql, params = compiler.compile(self.query.where)
        except EmptyResultSet:
            return None
        except FullResultSet:
            return "true", ()
        return _with_files(sql % (("?",) * len(params))), params

    # these days are now exactly these rows
    def replace_days(self, site, start, end, objs, only=None, batch_size=5000):
        objs = list(objs)
        if store.on():
            rows = self._tuples(objs)
            if set(rows) - {site.pk}:
                raise ValueError("Rows of another site")
            start, end = map(self.model._meta.get_field(self._day).to_python, (start, end))
            where = only and (self.filter(**only)._where() or ("false", ()))
            return store.replace(self._table, site.pk, start, end, rows.get(site.pk, []), where)
        with transaction.atomic(using=self.db):
            self.filter(site=site, **{f"{self._day}__range": (start, end)}).filter(**only or {}).delete()
            self.bulk_create(objs, batch_size=batch_size)
        return len(objs)

    def bulk_create(self, objs, batch_size=None, **kwargs):
        if not store.on():
            return super().bulk_create(objs, batch_size, **kwargs)
        if any(kwargs.values()):
            raise HistoryError(f"bulk_create on the history files has no {', '.join(kwargs)}")
        objs = list(objs)
        for site_id, rows in self._tuples(objs).items():
            if not store.add(self._table, site_id, rows):
                raise IntegrityError(f"{self.model.__name__} has two rows with the same key")
        return objs

    def create(self, **kwargs):
        if not store.on():
            return super().create(**kwargs)
        return self.bulk_create([self.model(**kwargs)])[0]

    def delete(self):
        if not store.on():
            return super().delete()
        if self.query.is_sliced:
            raise TypeError("Cannot use 'limit' or 'offset' with delete().")
        where = self._where()
        if where is None:
            return 0, {}
        gone = 0
        for site_id, period in _paths(self._table, *reach(self.query.where, set(self.query.alias_map), {})):
            gone += store.remove(self._table, site_id, period, *where)
        self._result_cache = None
        return gone, {self.model._meta.label: gone} if gone else {}

    delete.alters_data = True
    delete.queryset_only = True

    def update(self, **kwargs):
        if store.on():
            raise HistoryError("Rows in the history files are replaced, not updated")
        return super().update(**kwargs)

    update.alters_data = True


def _no_save(sender, **kwargs):
    if store.on():
        raise HistoryError(f"{sender.__name__} is stored in files, use replace_days or bulk_create")


# by: one file per month or year
class HistoryManager(models.Manager.from_queryset(HistoryQuerySet)):
    def __init__(self, by="month"):
        super().__init__()
        self.by = by

    def contribute_to_class(self, cls, name):
        super().contribute_to_class(cls, name)
        store.join(cls, self.by)
        models.signals.pre_save.connect(_no_save, sender=cls)

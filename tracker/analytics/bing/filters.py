import hashlib
import json
import re
from dataclasses import dataclass, field

from django.core.cache import cache
from django.db.models import Q
from django.http import QueryDict

from tracker.analytics.errors import StateError
from tracker.analytics import state as gstate
from tracker.analytics.filters import (
    OP_LABELS, POS_RANGES, PRESET_REGEX, SLOW_LABEL, brand_key, brand_predicate, compile_rules,
    filter_label as google_label, foreign_label, memo, priority_items, rule_predicate, validate_rules,
)
from tracker.analytics.rx import SlowRegex
from tracker.models import (
    BingPageWeek, BingQueryPageWeek, BingQueryWeek, ContentGroup, SavedFilter, TopicCluster,
)

from .state import DIMS, ignored

CHIP_LEVEL = {"page": "page", "group": "page", "priority": "page"}
TTL = 600
SLOW = "slow"
UNIVERSE = {"query": (BingQueryWeek, BingQueryPageWeek), "page": (BingPageWeek, BingQueryPageWeek)}


def filter_label(site, f, user=None):
    return google_label(site, f, user)


def _universe(site, fld, stamp, memo_):
    key = f"rt:bing:uni:{site.pk}:{fld}:{stamp}"
    if key not in memo_:
        uni = cache.get(key)
        if uni is None:
            uni = frozenset()
            for model in UNIVERSE[fld]:
                uni |= frozenset(model.objects.filter(site=site).values_list(fld, flat=True).distinct())
            cache.set(key, uni, TTL)
        memo_[key] = uni
    return memo_[key]


def cached_pred(site, fld, rules, pred, stamp, memo_):
    if pred is None:
        return None
    digest = hashlib.sha1(json.dumps(rules, sort_keys=True, default=str).encode()).hexdigest()
    key = f"rt:bing:mem:{site.pk}:{fld}:{digest}:{stamp}"
    uni = _universe(site, fld, stamp, memo_)
    members = cache.get(key)
    if members == SLOW:
        raise SlowRegex()
    if members is None:
        try:
            members = frozenset(k for k in uni if pred(k))
        except SlowRegex:
            cache.set(key, SLOW, TTL)
            raise
        cache.set(key, members, TTL)

    def test(k):
        return k in members if k in uni else pred(k)

    return test


def _saved(site, f, user):
    qs = SavedFilter.objects.filter(pk=int(f.value)).filter(Q(site=site) | Q(site__isnull=True))
    if user is not None:
        qs = qs.filter(user=user) if getattr(user, "is_authenticated", False) else qs.none()
    sf = qs.first()
    if sf is None:
        raise StateError("Saved filter not found.", raw=f.raw)
    return sf


def _rules_obj(model, site, f, kind):
    obj = model.objects.filter(site=site, pk=int(f.value)).first()
    if obj is None:
        raise StateError(f"{kind} not found.", raw=f.raw)
    errors = validate_rules(obj.rules)
    if errors:
        raise StateError(f"{obj.name}: {errors[0]}", raw=f.raw)
    return obj


def field_rules(rules, fld):
    return [r for r in rules if r.get("field") == fld]


def pos_ok(ops, p):
    if not p:
        return False
    for op in ops:
        lo, hi = POS_RANGES[op]
        if p > hi or (lo is not None and p <= lo):
            return False
    return True


def pos_q(ops):
    q = Q(position__gt=0)
    for op in ops:
        lo, hi = POS_RANGES[op]
        q &= Q(position__lte=hi)
        if lo is not None:
            q &= Q(position__gt=lo)
    return q


@dataclass
class BingFilters:
    query: object = None
    page: object = None
    positions: tuple = ()
    levels: frozenset = frozenset()
    chips: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    @property
    def position(self):
        return self.positions[0] if self.positions else None

    @property
    def empty(self):
        return not self.levels

    def pos_q(self):
        return pos_q(self.positions)

    def pos_ok(self, p):
        return pos_ok(self.positions, p)


def priority_pages(site, rng):
    items = priority_items(site, "web")
    pure = [p for q, p in items if q is None and p is not None]
    data = [(q, p) for q, p in items if q is not None]
    pages = set()
    if data and rng is not None:
        pairs = (BingQueryPageWeek.objects.filter(site=site, week__gte=rng.start, week__lte=rng.end)
                 .values_list("query", "page").distinct())
        for q, p in pairs.iterator(chunk_size=20000):
            if p in pages:
                continue
            for qp, pp in data:
                if qp(q) and (pp is None or pp(p)):
                    pages.add(p)
                    break
    return memo(lambda p: p in pages or any(t(p) for t in pure))


class _Builder:
    def __init__(self, site, rng, stamp):
        self.site, self.rng, self.stamp = site, rng, stamp
        self.q, self.p, self.positions = [], [], []
        self.memo = {}

    def cached(self, fld, rules, pred, raw, label):
        try:
            return cached_pred(self.site, fld, rules, pred, self.stamp, self.memo)
        except SlowRegex:
            raise StateError(f"{label}: {SLOW_LABEL}", raw=raw) from None

    def rules(self, rules, raw, label):
        if not rules:
            self.q.append(lambda s: True)
            return {"query"}
        try:
            qp, pp = compile_rules(rules)
        except (re.error, ValueError) as e:
            raise StateError(str(e), raw=raw) from None
        levels = set()
        qp = self.cached("query", field_rules(rules, "query"), qp, raw, label)
        pp = self.cached("page", field_rules(rules, "page"), pp, raw, label)
        if qp:
            self.q.append(qp)
            levels.add("query")
        if pp:
            self.p.append(pp)
            levels.add("page")
        return levels

    def add(self, f):
        if f.dim in ("query", "page"):
            label = f"{f.dim.title()} {OP_LABELS.get(f.op, f.op)}"
            try:
                pred = rule_predicate(f.dim, f.op, f.value)
            except re.error as e:
                raise StateError(f"{label}: {e}", raw=f.raw) from None
            if f.op in ("regex", "not_regex"):
                pred = self.cached(f.dim, [{"field": f.dim, "op": f.op, "value": f.value}], pred, f.raw, label)
            (self.q if f.dim == "query" else self.p).append(pred)
            return {f.dim}, False
        if f.dim == "brand":
            pred = brand_predicate(self.site)
            if pred is None:
                raise StateError("Define your brand's keywords to use the brand filter.", raw=f.raw)
            pred = self.cached("query", brand_key(self.site), pred, f.raw, "Brand pattern")
            self.q.append(pred if f.op == "only" else memo(lambda s: not pred(s)))
            return {"query"}, False
        if f.dim == "pos":
            if f.op not in self.positions:
                self.positions.append(f.op)
            return {"query"}, False
        if f.dim == "preset":
            rx = re.compile(PRESET_REGEX[f.op])
            self.q.append(memo(lambda s: rx.search(s.lower()) is not None))
            return {"query"}, False
        if f.dim == "cluster":
            obj = _rules_obj(TopicCluster, self.site, f, "Topic")
            return self.rules(obj.rules, f.raw, obj.name), obj.priority
        if f.dim == "group":
            obj = _rules_obj(ContentGroup, self.site, f, "Section")
            return self.rules(obj.rules, f.raw, obj.name), obj.priority
        if f.dim == "priority":
            self.p.append(priority_pages(self.site, self.rng))
            return {"page"}, True
        raise StateError(f"Filter not supported: {f.raw}", raw=f.raw)


def _and(preds):
    preds = [p for p in preds if p is not None]
    if not preds:
        return None
    if len(preds) == 1:
        return preds[0]
    return memo(lambda s: all(p(s) for p in preds))


def _chip_level(levels):
    return "page" if "page" in levels and "query" not in levels else "query"


def compile_filters(site, filters, user=None, rng=None, stamp=None):
    b = _Builder(site, rng, stamp)
    chips, warnings = [], []
    for f in filters:
        expanded = [f]
        if f.dim == "saved":
            sf = _saved(site, f, user)
            expanded = []
            for raw in QueryDict(sf.params).getlist("f"):
                x = gstate.parse_filter(raw)
                if x is not None and x.dim == "saved":
                    continue
                if x is None or x.dim not in DIMS:
                    w = ignored(x) if x is not None else f"Filter ignored on Bing: {foreign_label(raw)}"
                    if w not in warnings:
                        warnings.append(w)
                    continue
                expanded.append(x)
            if not expanded:
                warnings.append(f"Saved filter {sf.name} has no filters for Bing.")
        levels, prio = set(), False
        for x in expanded:
            try:
                lv, pr = b.add(x)
            except StateError as e:
                raise StateError(str(e), raw=f.raw) from None
            levels |= lv
            prio = prio or pr
        chips.append({"f": f.raw, "label": filter_label(site, f, user), "level": _chip_level(levels),
                      "priority": bool(prio), "error": None})
    levels = set()
    if b.q or b.positions:
        levels.add("query")
    if b.p:
        levels.add("page")
    return BingFilters(query=_and(b.q), page=_and(b.p), positions=tuple(b.positions), levels=frozenset(levels),
                       chips=chips, warnings=warnings)


def compiled_rules(site, objs, warnings, kind, stamp, memo_):
    out = []
    for o in objs:
        errors = validate_rules(o.rules)
        if errors:
            warnings.append(f"{kind} {o.name} was skipped: {errors[0]}")
            continue
        qp, pp = compile_rules(o.rules)
        try:
            qp = cached_pred(site, "query", field_rules(o.rules, "query"), qp, stamp, memo_)
            pp = cached_pred(site, "page", field_rules(o.rules, "page"), pp, stamp, memo_)
        except SlowRegex:
            warnings.append(f"{kind} {o.name} was skipped: its regex is too slow.")
            continue
        out.append((o, qp, pp))
    return out


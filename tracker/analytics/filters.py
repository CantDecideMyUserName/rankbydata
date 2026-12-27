import hashlib
import json
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from django.core.cache import cache
from django.db.models import Max, Q
from django.http import QueryDict

from moved.join import moves_of
from tracker.models import ContentGroup, GscQueryPageDay, SavedFilter, SyncRun, TopicCluster

from .countries import country_name, device_label
from .data import among
from .dates import data_bounds
from .errors import StateError
from .membership import cached_pred, field_rules
from .rx import MAX_LEN, BadRegex, SlowRegex, check, safe_search
from .state import OPS, POSITION_FILTERS, Filter, parse_filter, split_items

__all__ = [
    "OPS", "POSITION_FILTERS", "PRESET_REGEX", "CompiledFilters", "Filter", "brand_predicate", "compile_filters",
    "compile_rules", "filter_label", "rule_predicate", "validate_rules",
]

PRESET_REGEX = {
    "paa": r"^(who|what|where|when|why|how|which|whose|whom|can|could|does|do|did|is|are|was|were|should|would|will|shall|may|might|has|have|had)\b",
    "longtail": r"^\s*(\S+\s+){4,}\S+",
    "llm": r"^(how|what|why|when|can|should|is|does)\b"
           r"|\b(best|top|vs|versus|compare|alternative|alternatives)\b"
           r"|\bfor\b.*\b(in|with|without|near|using)\b"
           r"|\b(chatgpt|ai|llm|assistant|prompt)\b",
}
PRESET_LABELS = {"paa": "People Also Ask", "longtail": "Long Tail Keywords", "llm": "LLM Queries"}
POS_LABELS = {"top3": "Top 3", "top10": "Top 10", "top20": "Top 20", "11to20": "Position 11 to 20"}
# (exclusive low, inclusive high)
POS_RANGES = {"top3": (None, 3), "top10": (None, 10), "top20": (None, 20), "11to20": (10, 20)}
OP_LABELS = {
    "contains": "contains", "not_contains": "doesn't contain", "equals": "is", "not_equals": "isn't",
    "regex": "matches regex", "not_regex": "doesn't match regex",
}
LIST_SEPS = "\n,|"
MAX_GSC_REGEX = 4000
# Python only regex syntax
_NOT_RE2 = re.compile(r"\(\?<?[=!]|\(\?P=|\\[1-9]|\(\?>|[*+?}]\+|\\Z|\(\?\(")
_HOST = re.compile(r"^https?://[^/]+", re.I)
# folder sections use these
_FOLDER = re.compile(r"\^https\?://(\[\^/\]\+/.+\(/\|\$\))?")
SLOW_LABEL = "too slow. Make the regex simpler."


class _Memo(dict):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def __missing__(self, s):
        r = self[s] = self.fn(s)
        return r


def memo(fn):
    return _Memo(fn).__getitem__


def url_path(url):
    parts = urlsplit(url)
    if not parts.scheme and not parts.netloc:
        return url
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "") + (
        f"#{parts.fragment}" if parts.fragment else "")


def url_rest(url):
    m = _HOST.match(url)
    return url[m.end():] if m else url


def re2_safe(pattern):
    return len(pattern) <= MAX_GSC_REGEX and not _NOT_RE2.search(pattern)


def _items(value):
    return split_items(value, LIST_SEPS) if isinstance(value, str) else split_items(value or [])


def _and(preds):
    preds = [p for p in preds if p is not None]
    if not preds:
        return None
    if len(preds) == 1:
        return preds[0]
    return memo(lambda s: all(p(s) for p in preds))


def rule_predicate(field, op, value):
    if field not in ("query", "page"):
        raise ValueError(f"unknown field {field}")
    if op not in OPS:
        raise ValueError(f"unknown condition {op}")
    neg = op.startswith("not_")
    base = op[4:] if neg else op
    if base == "any":
        items = _items(value)
        if not items:
            raise ValueError("empty list")
        rx = re.compile("|".join(re.escape(i.lower()) for i in items))

        def test(s):
            return rx.search(s.lower()) is not None
    elif base == "regex":
        test = safe_search(value)
    elif base == "contains":
        v = str(value).lower()

        def test(s):
            return v in s.lower()
    elif field == "page" and "://" in value:
        def test(s):
            return s == value
    elif field == "page" and value.startswith("/"):
        target = value.lower()

        def test(s):
            return url_rest(s).lower() == target
    else:
        v = str(value).lower()

        def test(s):
            return s.lower() == v
    if neg:
        return memo(lambda s: not test(s))
    return memo(test)


def compile_rules(rules):
    q, p = [], []
    for r in rules or []:
        pred = rule_predicate(r.get("field"), r.get("op"), r.get("value"))
        (q if r.get("field") == "query" else p).append(pred)
    return _and(q), _and(p)


def validate_rules(rules):
    if not isinstance(rules, list):
        return ["Rules must be a list."]
    if not rules:
        return ["Add at least one rule."]
    errors = []
    for n, r in enumerate(rules, 1):
        if not isinstance(r, dict):
            errors.append(f"Rule {n}: not a rule.")
            continue
        fld, op, value = r.get("field"), r.get("op"), r.get("value")
        if fld not in ("query", "page"):
            errors.append(f"Rule {n}: field must be query or page.")
        elif op not in OPS:
            errors.append(f"Rule {n}: unknown condition {op}.")
        elif op in ("any", "not_any"):
            if not isinstance(value, (str, list, tuple)) or not _items(value):
                errors.append(f"Rule {n}: add at least one value.")
        elif not isinstance(value, str) or not value.strip():
            errors.append(f"Rule {n}: value is empty.")
        elif op in ("regex", "not_regex"):
            if len(value) > MAX_LEN:
                errors.append(f"Rule {n}: regex can be {MAX_LEN} characters at most.")
                continue
            try:
                check(value)
            except re.error as e:
                errors.append(f"Rule {n}: regex is not valid ({e.msg})")
    return errors


def brand_predicate(site):
    terms = site.brand_terms()
    search = None
    if site.brand_regex:
        try:
            search = safe_search(site.brand_regex, re.I)
        except re.error:
            search = None
    if not terms and search is None:
        return None
    trx = re.compile("|".join(re.escape(t) for t in terms)) if terms else None

    def test(q):
        if trx is not None and trx.search(q.lower()):
            return True
        return search is not None and search(q)

    return memo(test)


def brand_key(site):
    return ["brand", site.brand_terms(), site.brand_regex]


def brand_gsc_regex(site):
    parts = [re.escape(t) for t in site.brand_terms()]
    if site.brand_pattern() is not None:
        if not re2_safe(site.brand_regex):
            return None
        parts.append(site.brand_regex)
    if not parts:
        return None
    expr = "(?i)(" + "|".join(parts) + ")"
    return expr if len(expr) <= MAX_GSC_REGEX else None


def _regex_filter(dim, neg, expr):
    return {"dimension": dim, "operator": "excludingRegex" if neg else "includingRegex", "expression": expr}


def gsc_text_filter(dim, op, value):
    neg = op.startswith("not_")
    base = op[4:] if neg else op
    if base == "contains":
        return {"dimension": dim, "operator": "notContains" if neg else "contains", "expression": value}
    if base == "equals":
        if dim == "query":
            return {"dimension": dim, "operator": "notEquals" if neg else "equals", "expression": value.lower()}
        if "://" in value:
            return {"dimension": dim, "operator": "notEquals" if neg else "equals", "expression": value}
        if value.startswith("/"):
            return _regex_filter(dim, neg, "(?i)^https?://[^/]+" + re.escape(value) + "$")
        return _regex_filter(dim, neg, "(?i)^" + re.escape(value) + "$")
    if base == "regex":
        return _regex_filter(dim, neg, value) if re2_safe(value) else None
    expr = "(?i)(" + "|".join(re.escape(i) for i in _items(value)) + ")"
    return _regex_filter(dim, neg, expr) if len(expr) <= MAX_GSC_REGEX else None


def _exactly(pages):
    return "^(" + "|".join(re.escape(p) for p in pages) + ")$"


def _as_regex(g):
    op, expr = g["operator"], g["expression"]
    if op == "contains":
        return "(?i:" + re.escape(expr) + ")"
    return "^" + re.escape(expr) + "$" if op == "equals" else f"(?:{expr})"


# live filter, redirects included
def joined_gsc(moves, g, plain, want):
    if g is None:
        return None
    adds = [old for old, new in moves.to.items() if want(old, new) and not plain(old)]
    drops = [old for old, new in moves.to.items() if not want(old, new) and plain(old)]
    out = [g]
    if adds:
        if g["operator"].startswith(("not", "excluding")):
            return None
        out = [_regex_filter("page", False, f"{_as_regex(g)}|{_exactly(adds)}")]
    if drops:
        out.append(_regex_filter("page", True, _exactly(drops)))
    return out if all(len(x["expression"]) <= MAX_GSC_REGEX for x in out) else None


def joined_pages(moves, texts, rules):
    if not moves:
        return _and([t for t, _ in texts] + rules), None

    def keep(page):
        new = moves.name(page)
        return (all((t(new) and t(page)) if neg else (t(new) or t(page)) for t, neg in texts)
                and all(t(new) for t in rules))

    def name(page):
        new = moves.name(page)
        return page if new != page and any(not neg and not t(new) and t(page) for t, neg in texts) else new

    return memo(keep) if texts or rules else None, memo(name) if texts else moves.name


@dataclass
class CompiledFilters:
    query: object = None
    page: object = None
    country: object = None
    device: object = None
    position: str | None = None
    levels: frozenset = frozenset()
    gsc: list = field(default_factory=list)
    chips: list = field(default_factory=list)
    positions: tuple = ()
    live_dims: frozenset = frozenset()
    warnings: list = field(default_factory=list)
    # where a row counts
    page_name: object = None

    def _ops(self):
        return self.positions or ((self.position,) if self.position else ())

    def pos_q(self):
        q = Q()
        for op in self._ops():
            lo, hi = POS_RANGES[op]
            q &= Q(position__lte=hi)
            if lo is not None:
                q &= Q(position__gt=lo)
        return q

    @property
    def empty(self):
        return not self.levels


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


def quiet(pred):
    if pred is None:
        return None
    dead = []

    def test(s):
        if dead:
            return False
        try:
            return pred(s)
        except SlowRegex:
            dead.append(True)
            return False

    return test


def priority_items(site, search_type="web"):
    objs = list(ContentGroup.objects.filter(site=site, priority=True))
    if search_type == "web":
        objs += list(TopicCluster.objects.filter(site=site, priority=True))
    out = []
    for o in objs:
        if not validate_rules(o.rules):
            qp, pp = compile_rules(o.rules)
            # slow rules stop matching
            out.append((quiet(qp), quiet(pp)))
    return out


def pages_of(rows, items, name=lambda page: page):
    rows = rows.order_by()
    queries = list(rows.values_list("query", flat=True).distinct())
    whole = [qp for qp, pp in items if pp is None]
    pages = set()
    for test, pp in [(lambda q: any(qp(q) for qp in whole), None), *((qp, pp) for qp, pp in items if pp)]:
        found = among(rows, "query", filter(test, queries)).values_list("page", flat=True).distinct()
        pages.update(p for p in map(name, found) if pp is None or pp(p))
    return pages


def priority_page_predicate(site, rng, search_type="web", moves=None):
    items = priority_items(site, search_type)
    pure = [p for q, p in items if q is None and p is not None]
    data = [(q, p) for q, p in items if q is not None]
    pages, name = set(), moves.name if moves else lambda page: page
    if data and rng is not None and search_type == "web":
        rules = list(TopicCluster.objects.filter(site=site, priority=True).values_list("rules", flat=True))
        rules += list(ContentGroup.objects.filter(site=site, priority=True).values_list("rules", flat=True))
        last = SyncRun.objects.filter(site=site).aggregate(m=Max("id"), n=Max("finished"))
        text = json.dumps([rules, last, rng.start, rng.end, moves.version if moves else ""], default=str)
        key = f"rt:prio:{site.pk}:{hashlib.sha1(text.encode()).hexdigest()}"
        pages = cache.get(key)
        if pages is None:
            pages = pages_of(GscQueryPageDay.objects.filter(site=site, date__gte=rng.start, date__lte=rng.end), data, name)
            cache.set(key, pages, 600)

    def test(page):
        page = name(page)
        return page in pages or any(t(page) for t in pure)

    return memo(test)


class _Builder:
    def __init__(self, site, rng, search_type):
        self.site, self.rng, self.search_type = site, rng, search_type
        self.q, self.p, self.c, self.d = [], [], [], []
        self.moves, self.page_texts = moves_of(site), []
        self.positions, self.gsc, self.live = [], [], set()
        self._through = None
        self.memo = {}

    def through(self):
        if self._through is None:
            self._through = data_bounds(self.site)[1]
        return self._through

    def cached(self, field, rules, pred, raw, label):
        if self.search_type != "web":
            return pred
        try:
            return cached_pred(self.site, field, rules, pred, self.through(), self.memo)
        except SlowRegex:
            raise StateError(f"{label}: {SLOW_LABEL}", raw=raw) from None

    def text(self, dim, op, value, raw, label):
        try:
            pred = rule_predicate(dim, op, value)
        except re.error as e:
            why = e if isinstance(e, BadRegex) else "this pattern is not valid"
            raise StateError(f"{label}: {why}", raw=raw) from None
        if op in ("regex", "not_regex"):
            # evaluate once, flag slow
            pred = self.cached(dim, [{"field": dim, "op": op, "value": value}], pred, raw, label)
        neg = op.startswith("not_")
        if dim == "query":
            self.q.append(pred)
        elif op.endswith("regex") and _FOLDER.fullmatch(value):
            self.p.append(pred)
            return self.push(dim, op, value, pred, lambda old, new: pred(new))
        else:
            self.page_texts.append((pred, neg))
        self.push(dim, op, value, pred, lambda old, new: pred(old) and pred(new) if neg else pred(old) or pred(new))

    def push(self, dim, op, value, plain, want):
        g = gsc_text_filter(dim, op, value)
        found = joined_gsc(self.moves, g, plain, want) if dim == "page" and self.moves else g and [g]
        if found:
            self.gsc += found
        else:
            self.live.add(dim)

    def codes(self, dim, op, codes):
        codes = frozenset(codes)
        if op == "include":
            pred = memo(lambda v: v in codes)
        else:
            pred = memo(lambda v: v not in codes)
        (self.c if dim == "country" else self.d).append(pred)
        if op == "include" and len(codes) == 1:
            self.gsc.append({"dimension": dim, "operator": "equals", "expression": next(iter(codes))})
        elif op == "exclude":
            self.gsc += [{"dimension": dim, "operator": "notEquals", "expression": c} for c in sorted(codes)]
        else:
            self.live.add(dim)

    def rules(self, rules, raw, label):
        levels = set()
        if not rules:
            self.q.append(lambda s: True)
            return {"query"}
        try:
            qp, pp = compile_rules(rules)
        except (re.error, ValueError) as e:
            raise StateError(str(e), raw=raw) from None
        qp = self.cached("query", field_rules(rules, "query"), qp, raw, label)
        pp = self.cached("page", field_rules(rules, "page"), pp, raw, label)
        if qp:
            self.q.append(qp)
            levels.add("query")
        if pp:
            self.p.append(pp)
            levels.add("page")
        for r in rules:
            test = rule_predicate(r["field"], r["op"], r["value"]) if self.moves else None
            self.push(r["field"], r["op"], r["value"], test, lambda old, new, test=test: test(new))
        return levels

    def add(self, f):
        if f.dim in ("query", "page"):
            label = f"{f.dim.title()} {OP_LABELS.get(f.op, f.op)}"
            self.text(f.dim, f.op, f.value, f.raw, label)
            return {f.dim}, False
        if f.dim in ("country", "device"):
            self.codes(f.dim, f.op, f.value)
            return {f.dim}, False
        if f.dim == "brand":
            pred = brand_predicate(self.site)
            if pred is None:
                raise StateError("Define your brand's keywords to use the brand filter.", raw=f.raw)
            pred = self.cached("query", brand_key(self.site), pred, f.raw, "Brand pattern")
            self.q.append(pred if f.op == "only" else memo(lambda s: not pred(s)))
            expr = brand_gsc_regex(self.site)
            if expr:
                self.gsc.append(_regex_filter("query", f.op != "only", expr))
            else:
                self.live.add("query")
            return {"query"}, False
        if f.dim == "pos":
            if f.op not in self.positions:
                self.positions.append(f.op)
            self.live.update(("date", "query"))
            return {"query"}, False
        if f.dim == "preset":
            rx = re.compile(PRESET_REGEX[f.op])
            self.q.append(memo(lambda s: rx.search(s.lower()) is not None))
            self.gsc.append(_regex_filter("query", False, PRESET_REGEX[f.op]))
            return {"query"}, False
        if f.dim == "cluster":
            obj = _rules_obj(TopicCluster, self.site, f, "Topic")
            return self.rules(obj.rules, f.raw, obj.name), obj.priority
        if f.dim == "group":
            obj = _rules_obj(ContentGroup, self.site, f, "Section")
            return self.rules(obj.rules, f.raw, obj.name), obj.priority
        if f.dim == "priority":
            self.p.append(priority_page_predicate(self.site, self.rng, self.search_type, self.moves))
            self.live.add("page")
            return {"page"}, True
        raise StateError(f"Filter not supported: {f.raw}", raw=f.raw)


def foreign_label(raw):
    # labels GA4 only conditions
    from tracker.analytics.ga4 import filters as ga4f, state as ga4s

    f = ga4s.parse_filter(raw)
    if f is None:
        return raw
    try:
        return ga4f.filter_label(None, f)
    except Exception:  # noqa: BLE001
        return raw


def _chip_level(levels):
    for lv in ("query", "page", "country", "device"):
        if lv in levels:
            return lv
    return "query"


def compile_filters(site, filters, user=None, rng=None, search_type="web"):
    b = _Builder(site, rng, search_type)
    chips, warnings = [], []
    for f in filters:
        expanded = [f]
        if f.dim == "saved":
            sf = _saved(site, f, user)
            expanded = []
            for r in QueryDict(sf.params).getlist("f"):
                x = parse_filter(r)
                if x is None:
                    w = f"Filter ignored on Google: {foreign_label(r)}"
                    if w not in warnings:
                        warnings.append(w)
                elif x.dim != "saved":
                    expanded.append(x)
            if not expanded:
                warnings.append(f"Saved filter {sf.name} has no filters.")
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
    page, page_name = joined_pages(b.moves, b.page_texts, b.p)
    levels = set()
    if b.q or b.positions:
        levels.add("query")
    if page:
        levels.add("page")
    if b.c:
        levels.add("country")
    if b.d:
        levels.add("device")
    return CompiledFilters(
        query=_and(b.q), page=page, country=_and(b.c), device=_and(b.d),
        position=b.positions[0] if b.positions else None, levels=frozenset(levels), gsc=b.gsc, chips=chips,
        positions=tuple(b.positions), live_dims=frozenset(b.live), warnings=warnings,
        page_name=page_name,
    )


def _names(codes, fn):
    return [fn(c) for c in codes]


def filter_label(site, f, user=None):
    if f.dim in ("query", "page"):
        name = f.dim.title()
        if f.op == "any":
            return f"{name} matches any of {len(f.value)}"
        if f.op == "not_any":
            return f"{name} matches none of {len(f.value)}"
        v = f.value
        if f.dim == "page" and f.op in ("equals", "not_equals") and "://" in v:
            v = url_path(v)
        return f"{name} {OP_LABELS.get(f.op, f.op)} {v}"
    if f.dim in ("country", "device"):
        name = f.dim.title()
        names = _names(f.value, country_name if f.dim == "country" else device_label)
        if f.op == "include":
            return f"{name} is {names[0]}" if len(names) == 1 else f"{name} is any of {len(names)}"
        return f"{name} isn't {names[0]}" if len(names) == 1 else f"{name} is none of {len(names)}"
    if f.dim == "brand":
        return "Branded Queries" if f.op == "only" else "Non-Branded Queries"
    if f.dim == "pos":
        return POS_LABELS.get(f.op, f.op)
    if f.dim == "preset":
        return PRESET_LABELS.get(f.op, f.op)
    if f.dim == "priority":
        return "Priority Pages"
    model = {"cluster": TopicCluster, "group": ContentGroup, "saved": SavedFilter}.get(f.dim)
    if model is not None:
        q = model.objects.filter(pk=int(f.value))
        if f.dim == "saved":
            q = q.filter(Q(site=site) | Q(site__isnull=True))
            if user is not None:
                q = q.filter(user=user) if getattr(user, "is_authenticated", False) else q.none()
        else:
            q = q.filter(site=site)
        name = q.values_list("name", flat=True).first()
        if name:
            return name
        return {"cluster": "Topic", "group": "Section", "saved": "Saved filter"}[f.dim] + f" {f.value}"
    return f.raw

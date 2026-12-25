import re
from dataclasses import dataclass, field

from django.core.cache import cache
from django.db.models import Q
from django.http import QueryDict

from tracker.analytics.errors import StateError
from tracker.analytics.filters import (
    OP_LABELS, compile_rules, memo, priority_page_predicate, re2_safe, rule_predicate, validate_rules,
)
from tracker.analytics.rx import SlowRegex
from tracker.models import ContentGroup, Ga4PageDay, Ga4SourceDay, SavedFilter

from .state import parse_filter, sort_filters

AI_RE = (r"\b(chatgpt|openai|perplexity|claude|anthropic|gemini|bard|copilot|deepseek|phind|grok|mistral"
         r"|you\.com|meta\.ai)\b")
SOCIAL_RE = (r"\b(facebook|fb|instagram|linkedin|lnkd|pinterest|reddit|twitter|t\.co|x\.com|youtube|tiktok|quora"
             r"|threads|snapchat|tumblr|whatsapp|telegram|discord|bsky|mastodon)\b")
SOCIAL_CHANNELS = ("Organic Social", "Paid Social")
SOCIAL_MEDIUMS = ("social", "social-network", "social-media", "sm", "social network", "social media")
SEO_SOURCES = (
    "google / organic", "chatgpt.com / (not set)", "duckduckgo / organic", "bing / organic", "yahoo / organic",
    "chatgpt.com / referral", "perplexity.ai / referral", "ntp.msn.com / referral", "yandex / organic",
    "search.brave.com / referral", "baidu / organic", "ecosia.org / referral", "qwant.com / referral",
    "seznam / organic",
)
PRESET_LABELS = {"organic": "Organic", "llm": "LLMs", "referral": "Referral", "social": "Social Media"}
DEVICE_LABELS = {"desktop": "Desktop", "mobile": "Mobile", "tablet": "Tablet", "smart tv": "Smart TV"}
CHIP_LEVEL = {"page": "page", "group": "page", "priority": "page", "country": "country", "device": "device",
              "source": "source", "event": "event", "preset": "source", "seo": "source", "saved": "page"}
_ai = re.compile(AI_RE, re.I)
_social = re.compile(SOCIAL_RE, re.I)
SEO_SET = frozenset(SEO_SOURCES)


def is_ai(source):
    return bool(source) and _ai.search(source) is not None


def device_label(code):
    return DEVICE_LABELS.get(code, (code or "").title())


def split_sm(sm):
    s, _, m = (sm or "").partition(" / ")
    return s, m


def gf(dim, match, value, cs=False):
    return {"filter": {"fieldName": dim, "stringFilter": {"matchType": match, "value": value, "caseSensitive": cs}}}


def inlist(dim, values, cs=True):
    return {"filter": {"fieldName": dim, "inListFilter": {"values": list(values), "caseSensitive": cs}}}


def g_not(e):
    return {"notExpression": e}


def g_or(es):
    return es[0] if len(es) == 1 else {"orGroup": {"expressions": list(es)}}


def g_and(es):
    return es[0] if len(es) == 1 else {"andGroup": {"expressions": list(es)}}


@dataclass
class Atom:
    raw: str
    tests: dict
    push: object = None

    def field_for(self, fields):
        return next((f for f in self.tests if f in fields), None)


def path_anchored(value):
    # ^/ with no top level |
    if not value.startswith("^/"):
        return False
    depth, cls, i = 0, False, 2
    while i < len(value):
        c = value[i]
        if c == "\\":
            i += 2
            continue
        if cls:
            cls = c != "]"
        elif c == "[":
            cls = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif c == "|" and depth <= 0:
            return False
        i += 1
    return True


def _text_push(field, op, value):
    neg = op.startswith("not_")
    base = op[4:] if neg else op

    def push(dims):
        dim = dims.get(field)
        if dim is None:
            return None
        if base == "contains":
            e = gf(dim, "CONTAINS", value)
        elif base == "equals":
            e = gf(dim, "EXACT", value)
        elif base == "any":
            e = g_or([gf(dim, "CONTAINS", v) for v in value])
        elif re2_safe(value) and (field != "page" or path_anchored(value)):
            e = gf(dim, "PARTIAL_REGEXP", value, cs=True)
        else:
            return None
        return g_not(e) if neg else e

    return push


def _const_push(field, make):
    return lambda dims: make(dims[field]) if field in dims else None


def page_url(domain, path):
    return f"https://{domain}{path}" if path and path.startswith("/") else None


def universe(site, field_):
    key = f"rt:ga4uni:{site.pk}:{field_}"
    uni = cache.get(key)
    if uni is None:
        if field_ == "page":
            uni = list(Ga4PageDay.objects.filter(site=site).values_list("page", flat=True).distinct())
        else:
            pairs = Ga4SourceDay.objects.filter(site=site).values_list("source", "medium").distinct()
            uni = [f"{s} / {m}" for s, m in pairs]
        cache.set(key, uni, 600)
    return uni


class _Builder:
    def __init__(self, site, rng, user):
        self.site, self.rng, self.user = site, rng, user
        self.atoms, self.warnings = [], []

    def trial(self, field_, pred, raw, label):
        # slow regex turns red early
        try:
            for v in universe(self.site, field_):
                pred(v)
        except SlowRegex:
            raise StateError(f"{label}: too slow. Make the regex simpler.", raw=raw) from None

    def url_pred(self, pred):
        domain = self.site.domain

        def test(p):
            u = page_url(domain, p)
            return u is not None and bool(pred(u))

        return memo(test)

    def text(self, f, label):
        try:
            base = rule_predicate("query", f.op, f.value)
        except re.error as e:
            raise StateError(f"{label}: {e}", raw=f.raw) from None
        if f.dim == "page" and f.op in ("regex", "not_regex"):
            # path or full URL
            hit = rule_predicate("query", "regex", f.value)
            domain = self.site.domain

            def both(p):
                u = page_url(domain, p)
                return hit(p) or (u is not None and hit(u))

            pred = memo(both) if f.op == "regex" else memo(lambda p: not both(p))
        else:
            pred = base
        field_ = "page" if f.dim == "page" else "sm"
        if f.op in ("regex", "not_regex"):
            self.trial(field_, pred, f.raw, label)
        self.atoms.append(Atom(f.raw, {field_: pred}, _text_push(field_, f.op, f.value)))

    def codes(self, f):
        codes = frozenset(f.value)
        inc = f.op == "include"
        pred = memo((lambda v: v in codes) if inc else (lambda v: v not in codes))
        dim_field = {"country": "country", "device": "device", "event": "event"}[f.dim]
        values = list(f.value)
        if f.dim == "country" and "ZZ" in codes:
            values.append("(not set)")
        cs = f.dim != "device"

        def make(dim):
            e = inlist(dim, values, cs)
            return e if inc else g_not(e)

        self.atoms.append(Atom(f.raw, {dim_field: pred}, _const_push(dim_field, make)))

    def preset(self, f):
        op = f.op
        if op in ("organic", "referral"):
            channel = {"organic": "Organic Search", "referral": None}[op]
            tests = {"medium": memo(lambda m: (m or "").lower() == op)}
            if channel:
                tests["channel"] = memo(lambda c: c == channel)
            self.atoms.append(Atom(f.raw, tests, _const_push("medium", lambda d: gf(d, "EXACT", op))))
        elif op == "llm":
            self.atoms.append(Atom(f.raw, {"source": memo(is_ai)},
                                   _const_push("source", lambda d: gf(d, "PARTIAL_REGEXP", "(?i)" + AI_RE))))
        else:
            def sm_test(sm):
                s, m = split_sm(sm)
                return _social.search(s) is not None or m.lower() in SOCIAL_MEDIUMS

            def push(dims):
                if not all(k in dims for k in ("channel", "source", "medium")):
                    return None
                return g_or([inlist(dims["channel"], SOCIAL_CHANNELS),
                             gf(dims["source"], "PARTIAL_REGEXP", "(?i)" + SOCIAL_RE),
                             inlist(dims["medium"], SOCIAL_MEDIUMS, False)])

            self.atoms.append(Atom(f.raw, {"channel": memo(lambda c: c in SOCIAL_CHANNELS), "sm": memo(sm_test)}, push))

    def seo(self, f):
        pred = memo(lambda sm: (sm or "").lower() in SEO_SET)
        self.atoms.append(Atom(f.raw, {"sm": pred}, _const_push("sm", lambda d: inlist(d, SEO_SOURCES, False))))

    def group(self, f):
        obj = ContentGroup.objects.filter(site=self.site, pk=int(f.value)).first()
        if obj is None:
            raise StateError("Section not found.", raw=f.raw)
        errors = validate_rules(obj.rules)
        if errors:
            raise StateError(f"{obj.name}: {errors[0]}", raw=f.raw)
        page_rules = [r for r in obj.rules if r.get("field") == "page"]
        if not page_rules:
            raise StateError(f"{obj.name} has query rules only. GA4 has no queries.", raw=f.raw)
        if len(page_rules) < len(obj.rules):
            self.warnings.append(f"{obj.name}: query rules don't apply to GA4.")
        try:
            _, pp = compile_rules(page_rules)
        except (re.error, ValueError) as e:
            raise StateError(f"{obj.name}: {e}", raw=f.raw) from None
        self.atoms.append(Atom(f.raw, {"page": self.url_pred(pp)}))
        return obj.priority

    def priority(self, f):
        pred = priority_page_predicate(self.site, self.rng)
        self.atoms.append(Atom(f.raw, {"page": self.url_pred(pred)}))

    def add(self, f):
        if f.dim in ("page", "source"):
            self.text(f, filter_label(self.site, f))
        elif f.dim in ("country", "device", "event"):
            self.codes(f)
        elif f.dim == "preset":
            self.preset(f)
        elif f.dim == "seo":
            self.seo(f)
        elif f.dim == "group":
            return self.group(f)
        elif f.dim == "priority":
            self.priority(f)
            return True
        return False


@dataclass
class Compiled:
    atoms: list = field(default_factory=list)
    chips: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    dims: frozenset = frozenset()

    @property
    def empty(self):
        return not self.atoms

    def ok_on(self, fields):
        return all(a.field_for(fields) for a in self.atoms)

    def tester(self, fields):
        pairs = [(a.field_for(fields), a.tests[a.field_for(fields)]) for a in self.atoms]
        if not pairs:
            return None

        def test(row):
            try:
                return all(t(row.get(k)) for k, t in pairs)
            except SlowRegex:
                raise StateError("This regex is too slow. Make it simpler.") from None

        return test

    def split(self, dims):
        pushed, python = [], []
        for a in self.atoms:
            e = a.push(dims) if a.push else None
            if e is not None:
                pushed.append(e)
            else:
                python.append(a)
        return pushed, python


def _saved(site, f, user):
    qs = SavedFilter.objects.filter(pk=int(f.value)).filter(Q(site=site) | Q(site__isnull=True))
    if user is not None:
        qs = qs.filter(user=user) if getattr(user, "is_authenticated", False) else qs.none()
    sf = qs.first()
    if sf is None:
        raise StateError("Saved filter not found.", raw=f.raw)
    return sf


def compile_filters(site, filters, user=None, rng=None):
    b = _Builder(site, rng, user)
    chips = []
    for f in filters:
        expanded = [f]
        if f.dim == "saved":
            sf = _saved(site, f, user)
            raws, ignored = sort_filters(QueryDict(sf.params).getlist("f"))
            expanded = [x for x in (parse_filter(r) for r in raws) if x is not None and x.dim != "saved"]
            b.warnings += [w for w in ignored if w not in b.warnings]
            if not expanded:
                b.warnings.append(f"Saved filter {sf.name} has no filters for GA4.")
        prio = False
        for x in expanded:
            try:
                prio = b.add(x) or prio
            except StateError as e:
                raise StateError(str(e), raw=f.raw) from None
        chips.append({"f": f.raw, "label": filter_label(site, f, user), "level": CHIP_LEVEL.get(f.dim, "page"),
                      "priority": bool(prio), "error": None})
    return Compiled(atoms=b.atoms, chips=chips, warnings=b.warnings, dims=frozenset(f.dim for f in filters))


def _country_names():
    from tracker.analytics.countries import COUNTRIES

    out = {a2.upper(): name for a2, name in COUNTRIES.values() if a2}
    out["ZZ"] = "Unknown Region"
    return out


COUNTRY_NAMES = _country_names()


def country_name(code):
    return COUNTRY_NAMES.get(code, code)


def filter_label(site, f, user=None):
    if f.dim in ("page", "source"):
        name = "Landing page" if f.dim == "page" else "Source / medium"
        if f.op == "any":
            return f"{name} matches any of {len(f.value)}"
        if f.op == "not_any":
            return f"{name} matches none of {len(f.value)}"
        return f"{name} {OP_LABELS.get(f.op, f.op)} {f.value}"
    if f.dim in ("country", "device", "event"):
        name = f.dim.title()
        fn = {"country": country_name, "device": device_label, "event": str}[f.dim]
        names = [fn(c) for c in f.value]
        if f.op == "include":
            return f"{name} is {names[0]}" if len(names) == 1 else f"{name} is any of {len(names)}"
        return f"{name} isn't {names[0]}" if len(names) == 1 else f"{name} is none of {len(names)}"
    if f.dim == "preset":
        return PRESET_LABELS.get(f.op, f.op)
    if f.dim == "seo":
        return "SEO only"
    if f.dim == "priority":
        return "Priority Pages"
    if f.dim == "group":
        name = ContentGroup.objects.filter(site=site, pk=int(f.value)).values_list("name", flat=True).first()
        return name or f"Section {f.value}"
    if f.dim == "saved":
        q = SavedFilter.objects.filter(pk=int(f.value)).filter(Q(site=site) | Q(site__isnull=True))
        if user is not None:
            q = q.filter(user=user) if getattr(user, "is_authenticated", False) else q.none()
        return q.values_list("name", flat=True).first() or f"Saved filter {f.value}"
    return f.raw

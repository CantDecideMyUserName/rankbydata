import re

from django.core.exceptions import ObjectDoesNotExist
from django.db import IntegrityError, transaction
from django.db.models import Max, Q
from django.http import JsonResponse, QueryDict

from moved.join import moves_of

from ..analytics.rx import MAX_LEN, check
from ..access import sites_for
from ..models import ContentGroup, SavedFilter, TopicCluster
from ..registry import SOURCES
from . import engine
from .common import BadInput, api, body, cached, digest, get_site, state_errors, sync_stamp

MODELS = {"clusters": TopicCluster, "groups": ContentGroup}
KIND = {"clusters": "cluster", "groups": "group"}
UNIT = {"cluster": "queries", "group": "pages", "brand": "queries"}
DEFAULT_FIELD = {"cluster": "query", "group": "page", "brand": "query"}
FIELDS = ("query", "page")
OPS = ("contains", "not_contains", "equals", "not_equals", "regex", "not_regex", "any", "not_any")
LIST_OPS = ("any", "not_any")
REGEX_OPS = ("regex", "not_regex")
FILTER_REGEX = re.compile(r"^(query|page|source):(not_)?regex:")
NAME_MAX = {"clusters": 120, "groups": 120, "filters": 80}


def split_list(value, label):
    if isinstance(value, str):
        items = re.split(r"[\n,|]", value)
    elif isinstance(value, list) and all(isinstance(v, str) for v in value):
        items = value
    else:
        raise BadInput(f"{label}: value must be text or a list of text.")
    out, seen = [], set()
    for item in items:
        item = item.strip()
        if item and item.lower() not in seen:
            seen.add(item.lower())
            out.append(item)
    return out


def clean_rules(eng, rules, kind):
    if not isinstance(rules, list):
        raise BadInput("Rules must be a list.")
    if not rules:
        raise BadInput("Add at least one rule.")
    out = []
    for i, rule in enumerate(rules, 1):
        label = f"Rule {i}"
        if not isinstance(rule, dict):
            raise BadInput(f"{label}: not a rule.")
        field = rule.get("field") or DEFAULT_FIELD[kind]
        op = rule.get("op")
        if field not in FIELDS:
            raise BadInput(f"{label}: field must be query or page.")
        if op not in OPS:
            raise BadInput(f"{label}: unknown condition.")
        value = rule.get("value", "")
        if op in LIST_OPS:
            value = split_list(value, label)
            if not value:
                raise BadInput(f"{label}: add at least one value.")
        else:
            if not isinstance(value, str):
                raise BadInput(f"{label}: value must be text.")
            if op not in REGEX_OPS:
                value = value.strip()
            if not value.strip():
                raise BadInput(f"{label}: add a value.")
        out.append({"field": field, "op": op, "value": value})
    errors = eng.filters.validate_rules(out)
    if errors:
        raise BadInput(errors[0])
    return out


def clean_name(data, kind, required=True):
    if "name" not in data and not required:
        return None
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise BadInput("Add a name.")
    name = " ".join(name.split())
    if len(name) > NAME_MAX[kind]:
        raise BadInput(f"Names can be {NAME_MAX[kind]} characters at most.")
    return name


def clean_bool(data, key):
    value = data[key]
    if not isinstance(value, bool):
        raise BadInput(f"{key} must be true or false.")
    return value


def item_json(obj):
    return {"id": obj.pk, "name": obj.name, "priority": obj.priority, "order": obj.order, "rules": obj.rules}


def preview(eng, site, kind, rules):
    key = f"rtapi:preview:{site.pk}:{digest([sync_stamp(site), moves_of(site).version, kind, rules])}"

    def compute():
        result = dict(eng.sections.preview_rules(site, kind, rules))
        result.setdefault("unit", UNIT[kind])
        result.setdefault("sample", [])
        warnings = list(result.get("warnings") or [])
        if not result.get("matches") and not warnings:
            warnings.append(f"These expressions do not match any {result['unit']}")
        result["warnings"] = warnings
        return result

    return cached(key, compute)


def _duplicate(model, site, name, exclude=None):
    qs = model.objects.filter(site=site, name__iexact=name)
    if exclude:
        qs = qs.exclude(pk=exclude)
    if qs.exists():
        raise BadInput(f"There is already one called {name}.", code="duplicate")


@api(("GET", "POST"))
def rule_sets(request, domain, kind):
    site = get_site(request.user, domain)
    model = MODELS[kind]
    if request.method == "GET":
        items = [item_json(o) for o in model.objects.filter(site=site)]
        if request.GET.get("counts") == "1" and items:
            eng = engine.load()
            with state_errors(eng):
                for item in items:
                    item["matches"] = preview(eng, site, KIND[kind], item["rules"])["matches"]
        return JsonResponse({"ok": True, "items": items})
    eng = engine.load()
    data = body(request)
    name = clean_name(data, kind)
    priority = clean_bool(data, "priority") if "priority" in data else False
    with state_errors(eng):
        rules = clean_rules(eng, data.get("rules"), KIND[kind])
    _duplicate(model, site, name)
    last = model.objects.filter(site=site).aggregate(m=Max("order"))["m"]
    try:
        obj = model.objects.create(site=site, name=name, priority=priority, rules=rules,
                                   order=0 if last is None else last + 1)
    except IntegrityError:
        raise BadInput(f"There is already one called {name}.", code="duplicate")
    return JsonResponse({"ok": True, "item": item_json(obj)}, status=201)


@api(("GET", "PATCH", "DELETE"))
def rule_set(request, domain, kind, pk):
    site = get_site(request.user, domain)
    model = MODELS[kind]
    obj = model.objects.filter(site=site, pk=pk).first()
    if obj is None:
        raise BadInput("Not found.", code="not_found", status=404)
    if request.method == "DELETE":
        obj.delete()
        return JsonResponse({"ok": True})
    if request.method == "PATCH":
        data = body(request)
        name = clean_name(data, kind, required=False)
        if name is not None:
            _duplicate(model, site, name, exclude=obj.pk)
            obj.name = name
        if "priority" in data:
            obj.priority = clean_bool(data, "priority")
        if "rules" in data:
            eng = engine.load()
            with state_errors(eng):
                obj.rules = clean_rules(eng, data["rules"], KIND[kind])
        try:
            obj.save()
        except IntegrityError:
            raise BadInput(f"There is already one called {obj.name}.", code="duplicate")
    return JsonResponse({"ok": True, "item": item_json(obj)})


@api(("POST",))
def rule_order(request, domain, kind):
    site = get_site(request.user, domain)
    model = MODELS[kind]
    ids = body(request).get("ids")
    if not isinstance(ids, list) or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
        raise BadInput("ids must be a list of numbers.")
    objs = {o.pk: o for o in model.objects.filter(site=site)}
    if any(i not in objs for i in ids):
        raise BadInput("Some ids do not belong to this site.")
    rest = [o.pk for o in sorted(objs.values(), key=lambda o: (o.order, o.name)) if o.pk not in ids]
    for n, pk in enumerate(list(dict.fromkeys(ids)) + rest):
        objs[pk].order = n
    with transaction.atomic():
        model.objects.bulk_update(objs.values(), ["order"])
    return JsonResponse({"ok": True})


def clean_brand_terms(value):
    if isinstance(value, list):
        if not all(isinstance(v, str) for v in value):
            raise BadInput("brand_keywords must be text or a list of text.")
        value = ",".join(value)
    if not isinstance(value, str):
        raise BadInput("brand_keywords must be text or a list of text.")
    out = []
    for term in re.split(r"[,\n]", value.lower()):
        term = " ".join(term.split())
        if term and term not in out:
            out.append(term)
    return out


def clean_brand_regex(value):
    if not isinstance(value, str):
        raise BadInput("brand_regex must be text.")
    value = value.strip()
    if len(value) > 300:
        raise BadInput("The brand pattern can be 300 characters at most.")
    try:
        check(value)
    except re.error as e:
        raise BadInput(f"The brand pattern is not a valid regular expression ({e}).")
    return value


def brand_json(site):
    return {"ok": True, "brand_keywords": site.brand_terms(), "brand_regex": site.brand_regex}


@api(("GET", "PUT"))
def brand(request, domain):
    site = get_site(request.user, domain)
    if request.method == "PUT":
        data = body(request)
        if "brand_keywords" in data:
            site.brand_keywords = ",".join(clean_brand_terms(data["brand_keywords"]))
        if "brand_regex" in data:
            site.brand_regex = clean_brand_regex(data["brand_regex"])
        site.save(update_fields=["brand_keywords", "brand_regex"])
    return JsonResponse(brand_json(site))


@api(("POST",))
def preview_view(request, domain):
    site = get_site(request.user, domain)
    data = body(request)
    kind = data.get("kind")
    if not isinstance(kind, str) or kind not in UNIT:
        raise BadInput("kind must be cluster, group or brand.")
    eng = engine.load()
    with state_errors(eng):
        if kind == "brand":
            terms = clean_brand_terms(data.get("brand_keywords", ""))
            regex = clean_brand_regex(data.get("brand_regex", ""))
            if not terms and not regex:
                return JsonResponse({"ok": True, "matches": 0, "unit": "queries", "sample": [], "warnings": []})
            result = preview(eng, site, "brand", {"brand_keywords": terms, "brand_regex": regex})
        else:
            rules = clean_rules(eng, data.get("rules"), kind)
            result = preview(eng, site, kind, rules)
    return JsonResponse({"ok": True, **result})


def parse_any(eng, raw, others=True):
    # saved filters are shared across sources
    first = None
    for e in (eng, *(engine.load(s) for s in SOURCES if others)):
        f = e.state.parse_filter(raw)
        if f is not None and f.raw == raw:
            return f
        first = first or f
    return first


def home_source(raws):
    best, most = "google", -1
    for s in SOURCES:
        parse = engine.load(s).state.parse_filter
        n = sum(1 for r in raws if parse(r) is not None)
        if n == len(raws):
            return s
        if n > most:
            best, most = s, n
    return best


def filter_raws(eng, data, others=False):
    if "filters" in data:
        raws = data["filters"]
        if not isinstance(raws, list) or not all(isinstance(r, str) for r in raws):
            raise BadInput("filters must be a list of text.")
    else:
        params = data.get("params", "")
        if not isinstance(params, str):
            raise BadInput("params must be text.")
        raws = QueryDict(params.lstrip("?")).getlist("f")
    kept = []
    for raw in raws:
        f = parse_any(eng, raw, others)
        if f is None or f.dim == "saved" or f.raw in [k.raw for k in kept]:
            continue
        if FILTER_REGEX.match(raw):
            if len(f.value) > MAX_LEN:
                raise BadInput(f"{raw[:60]}: regex can be {MAX_LEN} characters at most.")
            try:
                check(f.value if isinstance(f.value, str) else "")
            except re.error as e:
                raise BadInput(f"{raw}: regex is not valid ({e}).")
        kept.append(f)
    if not kept:
        raise BadInput("Add at least one filter to save.")
    return kept


def clean_scope(user, data):
    domain = data.get("site")
    if domain in (None, ""):
        return None
    if not isinstance(domain, str):
        raise BadInput("site must be a domain or null.")
    site = sites_for(user).filter(domain=domain).first()
    if site is None:
        raise BadInput("Unknown site.")
    return site


def _labels(eng, sf, raws, label_site):
    site = sf.site or label_site
    out = []
    for raw in raws:
        label = raw
        # saved filters are shared across sources
        for e in (eng, *(engine.load(s) for s in SOURCES)):
            f = e.state.parse_filter(raw)
            if f is None:
                continue
            try:
                label = e.filters.filter_label(site, f)
            except (ValueError, LookupError, AttributeError, TypeError, ObjectDoesNotExist):
                pass
            break
        out.append(label)
    return out


def saved_json(eng, sf, label_site=None):
    raws = QueryDict(sf.params).getlist("f")
    return {"id": sf.pk, "name": sf.name, "site": sf.site.domain if sf.site else None, "params": sf.params,
            "filters": raws, "labels": _labels(eng, sf, raws, label_site), "source": home_source(raws)}


def _saved_duplicate(user, site, name, exclude=None):
    qs = SavedFilter.objects.filter(user=user, site=site, name__iexact=name)
    if exclude:
        qs = qs.exclude(pk=exclude)
    if qs.exists():
        raise BadInput(f"There is already a saved filter called {name}.", code="duplicate")


def _engine(source):
    return engine.load(source if source in SOURCES else "google")


def _own_filters(user):
    return SavedFilter.objects.filter(Q(site__isnull=True) | Q(site__in=sites_for(user)), user=user)


@api(("GET", "POST"))
def saved_filters(request):
    data = body(request) if request.method == "POST" else {}
    eng = _engine(data.get("source") or request.GET.get("source"))
    if request.method == "GET":
        qs = _own_filters(request.user).select_related("site")
        site = None
        if request.GET.get("site"):
            site = get_site(request.user, request.GET["site"])
            qs = qs.filter(Q(site=site) | Q(site__isnull=True))
        return JsonResponse({"ok": True, "items": [saved_json(eng, sf, site) for sf in qs]})
    name = clean_name(data, "filters")
    site = clean_scope(request.user, data)
    filters = filter_raws(eng, data)
    _saved_duplicate(request.user, site, name)
    try:
        sf = SavedFilter.objects.create(user=request.user, site=site, name=name,
                                        params=eng.state.filters_to_query(filters))
    except IntegrityError:
        raise BadInput(f"There is already a saved filter called {name}.", code="duplicate")
    return JsonResponse({"ok": True, "item": saved_json(eng, sf, site)}, status=201)


@api(("GET", "PATCH", "DELETE"))
def saved_filter(request, pk):
    sf = _own_filters(request.user).filter(pk=pk).select_related("site").first()
    if sf is None:
        raise BadInput("Not found.", code="not_found", status=404)
    data = body(request) if request.method == "PATCH" else {}
    source = data.get("source") or request.GET.get("source")
    eng = _engine(source or home_source(QueryDict(sf.params).getlist("f")))
    if request.method == "DELETE":
        sf.delete()
        return JsonResponse({"ok": True})
    if request.method == "PATCH":
        name = clean_name(data, "filters", required=False)
        if name is not None:
            sf.name = name
        if "site" in data:
            sf.site = clean_scope(request.user, data)
        if "params" in data or "filters" in data:
            # no source: keep every tab's raws
            sf.params = eng.state.filters_to_query(filter_raws(eng, data, others=not source))
        _saved_duplicate(request.user, sf.site, sf.name, exclude=sf.pk)
        try:
            sf.save()
        except IntegrityError:
            raise BadInput(f"There is already a saved filter called {sf.name}.", code="duplicate")
    label_site = sites_for(request.user).filter(domain=request.GET.get("site", "")).first()
    return JsonResponse({"ok": True, "item": saved_json(eng, sf, label_site)})

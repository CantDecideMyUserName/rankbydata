import csv
import io
from dataclasses import replace
from urllib.parse import parse_qsl, quote, urlencode

from django.http import HttpResponse, JsonResponse
from django.urls import path

from . import engine
from .common import BadInput, api, cache_key, cached, get_site, state_errors
from .computed import answer

TABS = ("all", "growing", "decaying")
KINDS = ("queries", "pages")
DIRS = ("asc", "desc")
BRANDED_METRICS = ("clicks", "impressions")


def choice(qd, key, choices, default):
    value = qd.get(key, "")
    if value == "":
        return default
    if value not in choices:
        raise BadInput(f"Unknown {key}: {value}.")
    return value


def number(qd, key, default, lo, hi):
    value = qd.get(key, "")
    if value == "":
        return default
    try:
        n = int(value)
    except ValueError:
        raise BadInput(f"{key} must be a whole number.")
    return max(lo, min(hi, n))


def direction(qd):
    d = choice(qd, "dir", DIRS, None)
    return None if d is None else d == "desc"


def _default_metric(eng):
    return getattr(eng.state, "DEFAULT_METRIC", "clicks")


def list_params(eng, qd):
    return {"tab": choice(qd, "tab", TABS, "all"), "metric": choice(qd, "sm", eng.state.METRICS, _default_metric(eng)),
            "limit": number(qd, "limit", 10, 1, 100)}


def sorts(eng):
    return getattr(eng.sections, "SORTS", None) or ("label", *eng.state.METRICS, "change")


def cache_name(source, name):
    return name if source == "google" else f"{source}:{name}"


PARAMS = {
    "meta": lambda eng, qd: {},
    "chart": lambda eng, qd: {},
    "clusters": list_params,
    "groups": list_params,
    "queries": list_params,
    "pages": list_params,
    "branded": lambda eng, qd: {"metric": choice(qd, "sm", BRANDED_METRICS, "clicks")},
    "counting": lambda eng, qd: {},
    "countries": list_params,
    "devices": list_params,
    "new": lambda eng, qd: {"kind": choice(qd, "kind", KINDS, "queries"),
                            "metric": choice(qd, "sm", eng.state.METRICS, "clicks"),
                            "limit": number(qd, "limit", 10, 1, 100)},
    "tracked": list_params,
}
ENGINE_FN = {"counting": "query_counting", "new": "new_rankings"}


def _keep(body):
    gone = body.get("unavailable")
    return not (isinstance(gone, dict) and gone.get("code") == "live_error")


def _state(eng, qd):
    state = eng.state.parse_state(qd)
    return state, eng.state.state_to_query(state)


def section_data(user, site, qd, name, fn, params, source="google"):
    eng = engine.load(source)
    kwargs = params(eng, qd)
    with state_errors(eng):
        state, canonical = _state(eng, qd)
    return answer(user, site, eng, source, state, canonical, cache_name(source, name), fn, kwargs, keep=_keep)


def _run(request, domain, name, fn, params, source="google"):
    site = get_site(request.user, domain)
    return JsonResponse(section_data(request.user, site, request.GET, name, fn, params, source))


CHIP_LEVEL = {"page": "page", "country": "country", "device": "device", "group": "page", "priority": "page"}


def _meta(eng, site, state, user):
    # bad filters become red chips
    bad, st = {}, state
    while True:
        try:
            ctx = eng.context.build_context(site, st, user=user)
            break
        except eng.errors.StateError as e:
            raw = getattr(e, "raw", None)
            if not raw or raw in bad:
                raise
            bad[raw] = str(e)
            st = replace(st, filters=tuple(f for f in st.filters if f.raw != raw))
    out = eng.sections.meta(ctx)
    if not bad:
        return out
    chips = {c["f"]: c for c in out["chips"]}
    levels = getattr(eng.filters, "CHIP_LEVEL", CHIP_LEVEL)
    out["chips"] = [chips.get(f.raw) or {"f": f.raw, "label": eng.filters.filter_label(site, f, user),
                                          "level": levels.get(f.dim, "query"), "priority": False,
                                          "error": bad.get(f.raw)} for f in state.filters]
    q = [(k, v) for k, v in parse_qsl(out["query"], keep_blank_values=True) if k != "f"]
    out["query"] = urlencode(q + [("f", f.raw) for f in state.filters], quote_via=quote)
    out["state"]["f"] = [f.raw for f in state.filters]
    return out


@api(("GET",))
def meta(request, domain, source="google"):
    eng = engine.load(source)
    site = get_site(request.user, domain)
    with state_errors(eng):
        state, canonical = _state(eng, request.GET)

    def compute():
        with state_errors(eng):
            return {"ok": True, **_meta(eng, site, state, request.user)}

    key = cache_key(site, request.user, cache_name(source, "meta"), [canonical, list(getattr(state, "warnings", ()))])
    return JsonResponse(cached(key, compute, _keep))


def _section_view(name, params=PARAMS, engine_fn=ENGINE_FN, source="google"):
    fn_name = engine_fn.get(name, name)

    @api(("GET",))
    def view(request, domain):
        return _run(request, domain, name, fn_name, params[name], source)

    view.__name__ = name
    return view


SECTION_VIEWS = {name: meta if name == "meta" else _section_view(name) for name in PARAMS}


def _table_params(eng, qd):
    return {"tab": choice(qd, "tab", TABS, "all"), "metric": choice(qd, "sm", eng.state.METRICS, _default_metric(eng)),
            "sort": choice(qd, "sort", sorts(eng), None), "desc": direction(qd),
            "search": qd.get("search", "").strip()[:300]}


@api(("GET",))
def expand(request, domain, section, source="google"):
    def params(eng, qd):
        if section not in eng.sections.EXPAND_SECTIONS:
            raise BadInput("Unknown section.", code="not_found", status=404)
        return {"section": section, **_table_params(eng, qd), "page": number(qd, "page", 1, 1, 10 ** 6),
                "per": number(qd, "per", 100, 1, 500)}

    return _run(request, domain, f"expand:{section}", "expand", params, source)


# full width signs run too
FORMULA = ("=", "+", "-", "@", "\t", "\r", "\n", "\uff1d", "\uff0b", "\uff0d", "\uff20")


def _cell(head, value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        h = head.lower()
        if "ctr" in h:
            return f"{value * 100:.2f}%"
        if "position" in h:
            return f"{value:.1f}"
        if isinstance(value, float) and not value.is_integer():
            return f"{value:.1f}"
        return str(int(value))
    text = str(value)
    if text.startswith(FORMULA) and not _numeric(text):
        return "'" + text
    return text


def _numeric(text):
    try:
        float(text.rstrip("%"))
    except ValueError:
        return False
    return True


@api(("GET",))
def export(request, domain, section, source="google", skip=()):
    eng = engine.load(source)
    site = get_site(request.user, domain)
    if section not in eng.sections.EXPORT_SECTIONS:
        raise BadInput("Unknown section.", code="not_found", status=404)
    kwargs = _table_params(eng, request.GET)
    with state_errors(eng):
        state, _ = _state(eng, request.GET)
        ctx = eng.context.build_context(site, state, user=request.user)
        header, rows = eng.sections.export_rows(ctx, section, **kwargs)
        rows = list(rows)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([h for h in header if h not in skip])
    cell = getattr(eng.sections, "csv_cell", None)
    for row in rows:
        writer.writerow([_custom_cell(cell, h, v) for h, v in zip(header, row) if h not in skip])
    resp = HttpResponse(out.getvalue(), content_type="text/csv; charset=utf-8")
    prefix = "" if source == "google" else f"{source}-"
    name = f"{site.file_name}-{prefix}{section}-{ctx.range.start}-{ctx.range.end}.csv"
    resp["Content-Disposition"] = f'attachment; filename="{name}"'
    return resp


def _custom_cell(fn, head, value):
    if fn is not None:
        out = fn(head, value)
        if out is not None:
            return out
    return _cell(head, value)


def source_urls(source, params, engine_fn=None):
    engine_fn = engine_fn or {}
    out = []
    for name in params:
        view = meta if name == "meta" else _section_view(name, params, engine_fn, source)
        kwargs = {"source": source} if name == "meta" else {}
        out.append(path(f"{name}/", view, kwargs, name=name))
    return out + [
        path("expand/<str:section>/", expand, {"source": source}, name="expand"),
        path("export/<str:section>.csv", export, {"source": source}, name="export"),
    ]

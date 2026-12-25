from contextlib import contextmanager

from django.http import JsonResponse

from tracker.analytics import compare as cmp

from . import engine
from .common import BadInput, api, cache_key, cached, get_site
from .views import cache_name, choice, number

TWO = "Pick two filters to compare."


@contextmanager
def _errors(eng):
    try:
        yield
    except eng.errors.StateError as e:
        extra = {}
        if getattr(e, "raw", None):
            extra["filter"] = e.raw
        if getattr(e, "side", None):
            extra["side"] = e.side
        raise BadInput(str(e), code="bad_state", extra=extra) from e


def _keep(body):
    u = body.get("unavailable") or {}
    gone = [u] if "code" in u else list(u.values())
    return not any(isinstance(x, dict) and x.get("code") == "live_error" for x in gone)


def _prepare(request, domain, source):
    eng = engine.load(source)
    site = get_site(request.user, domain)
    with _errors(eng):
        state = eng.state.parse_state(request.GET)
    a, b, warnings = cmp.parse_sides(eng, request.GET)
    if not a or not b:
        raise BadInput(TWO)
    material = [eng.state.state_to_query(state), [f.raw for f in a], [f.raw for f in b],
                list(state.warnings), warnings]
    return eng, site, state, a, b, warnings, material


def _respond(request, site, source, name, material, compute):
    key = cache_key(site, request.user, cache_name(source, name), material)
    return JsonResponse(cached(key, compute, _keep))


@api(("GET",))
def summary(request, domain, source="google"):
    eng, site, state, a, b, warnings, material = _prepare(request, domain, source)

    def compute():
        with _errors(eng):
            body = cmp.summary(site, source, state, a, b, user=request.user)
        body["warnings"] = cmp.merge_lists(warnings, body["warnings"])
        return {"ok": True, **body}

    return _respond(request, site, source, "compare", material, compute)


@api(("GET",))
def split(request, domain, split, source="google"):
    if split not in cmp.SPLITS[source]:
        raise BadInput("Unknown section.", code="not_found", status=404)
    eng, site, state, a, b, warnings, material = _prepare(request, domain, source)
    metric = choice(request.GET, "sm", cmp.SPLIT_METRICS[source], getattr(eng.state, "DEFAULT_METRIC", "clicks"))
    limit = number(request.GET, "limit", 10, 1, cmp.MAX_SPLIT)

    def compute():
        with _errors(eng):
            body = cmp.split(site, source, state, a, b, split, metric, limit=limit, user=request.user)
        body["warnings"] = cmp.merge_lists(warnings, body["warnings"])
        return {"ok": True, **body}

    return _respond(request, site, source, f"compare:{split}", material + [metric, limit], compute)

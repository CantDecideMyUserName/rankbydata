import json
import time
from importlib import import_module

from django.http import QueryDict

from prepared import store
from tracker.analytics.dates import hold_days
from tracker.analytics.state import state_to_query
from tracker.sources import offline

from . import engine
from .common import cache_key, cached, digest, stamp, state_errors


# "module:name" or a section
def _call(eng, fn):
    if ":" not in fn:
        return getattr(eng.sections, fn)
    module, name = fn.split(":")
    if not module.startswith("tracker."):
        raise ValueError(f"Not a report: {fn}")
    return getattr(import_module(module), name)


def path_of(fn):
    return f"{fn.__module__}:{fn.__qualname__}"


def compute(eng, site, state, user, fn, kwargs):
    with state_errors(eng):
        ctx = eng.context.build_context(site, state, user=user)
        return {"ok": True, **_call(eng, fn)(ctx, **kwargs)}


# saved filters are personal
def _shared(eng, state, canonical):
    personal = "saved%3A" in canonical or "saved:" in canonical
    return not personal and eng.state.parse_state(QueryDict(canonical)) == state


def _ask(eng, source, state, canonical, name, fn, kwargs, material):
    try:
        if json.loads(json.dumps(kwargs)) != kwargs or not _shared(eng, state, canonical):
            return None
    except TypeError:
        return None
    return {"source": source, "name": name, "query": canonical, "fn": fn, "kwargs": kwargs,
            "material": path_of(material) if material else ""}


def version_of(site, ask):
    base = store.site_version(site)
    if base is None:
        return None
    return digest([base, _call(None, ask["material"])(site) if ask.get("material") else ""])


# Google answers are cached elsewhere
def _storable(body, asked):
    gone = body.get("unavailable")
    failed = isinstance(gone, dict) and gone.get("code") == "live_error"
    return not (asked or failed or body.get("live") or body.get("partial"))


def _work_out(site, ask, version, run, used=None, keep=lambda body: True):
    began = time.monotonic()
    with offline.watch() as asked:
        body = run()
    ms = int((time.monotonic() - began) * 1000)
    if version and ms >= store.MIN_MS and _storable(body, asked) and keep(body):
        # data may have moved meanwhile
        with store.fresh_versions(), hold_days(fresh=True):
            if not store.syncing(site) and version_of(site, ask) == version:
                store.save(site, ask, version, body, ms, used)
    return body


def answer(user, site, eng, source, state, canonical, name, fn, kwargs, material=None, keep=lambda body: True):
    extra = list(material(site)) if material else []
    warnings = list(getattr(state, "warnings", ()))
    key = cache_key(site, user, name, [canonical, sorted(kwargs.items()), warnings, extra])

    def find():
        ask = _ask(eng, source, state, canonical, name, fn, kwargs, material)
        version = version_of(site, ask) if ask else None
        body = store.load(site, ask, version) if version else None
        if body is None:
            body = _work_out(site, ask, version, lambda: compute(eng, site, state, user, fn, kwargs))
        return body

    return cached(key, find, keep)


# right after a sync
def prepare(site, ask, used):
    version = version_of(site, ask)
    if version is None or store.has(site, ask, version):
        return
    eng = engine.load(ask["source"])
    state = eng.state.parse_state(QueryDict(ask["query"]))
    _work_out(site, ask, version, lambda: compute(eng, site, state, None, ask["fn"], ask["kwargs"]), used)


# a part several answers use
def remember(ctx, name, work_out, keep=lambda out: True):
    site, eng = ctx.site, engine.load("google")
    query = state_to_query(ctx.state)
    ask = {"part": name, "query": query} if _shared(eng, ctx.state, query) else None
    version = version_of(site, ask) if ask else None
    key = f"rtapi:part:{site.pk}:{name}:{digest([version or stamp(site, ctx.user), query])}"

    def find():
        held = store.load(site, ask, version) if version else None
        # always as JSON returns it
        return held or _work_out(site, ask, version, lambda: json.loads(json.dumps({"part": work_out()})),
                                 keep=lambda body: keep(body["part"]))

    return cached(key, find, lambda body: keep(body["part"]))["part"]

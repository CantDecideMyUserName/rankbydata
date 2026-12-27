import json
import random
import re
from datetime import timedelta

from django.core.serializers.json import DjangoJSONEncoder
from django.http import HttpRequest, QueryDict
from django.utils import timezone

from teams import rules
from teams.models import VIEWER

from .. import profiles
from ..analytics import impact
from ..analytics import tracking as tr
from ..analytics.filters import url_path
from ..api import crud, opps_action, opps_cannibal, opps_ctr, opps_decay, opps_gems, opps_striking, tracking
from ..api import overview as ov
from ..api import views as V
from ..api.common import BadInput
from ..access import RANK, is_admin, role_on, sites_for
from ..models import ApiKey, IndexSetting, McpCall, UserSitePref
from . import member
from .hints import hints

READ_ONLY = "This key can only read. Make a key with Read and change in Account, Keys for AI apps."
NOT_FULL = "This needs a Full admin key. Make one in Account, Keys for AI apps."
DENIED = {"change": READ_ONLY, "full": NOT_FULL}
APP_READ_ONLY = "This app can only read. Change its access in Account, Keys for AI apps."
CONFIRM_NEXT = "Nothing changed. Call again with confirm: true to do it."
SECRET_ARGS = {"password", "key_json", "api_key", "secret", "private_key"}
LOG_STR = 300
LOG_JSON = 2000
LOG_DAYS = 30
RANGES = ("1d", "7d", "14d", "28d", "lw", "tm", "lm", "tq", "lq", "ytd", "3m", "6m", "8m", "12m", "16m", "2y", "3y")
COMPARES = ("prev", "yoy", "pm", "off")
METRICS = ("clicks", "impressions", "ctr", "position")
SORTS = ("clicks", "impressions", "ctr", "position", "change", "label")
GROUP_BY = {"query": "queries", "page": "pages", "country": "countries", "device": "devices",
            "content_group": "groups", "topic_cluster": "clusters"}
RULE_OPS = ("contains", "not_contains", "equals", "not_equals", "regex", "not_regex", "any", "not_any")
INDEX_STATUSES = ("indexed", "not_indexed", "crawled", "discovered", "unknown", "excluded", "error", "pending")
TIMELINE_KINDS = {"notes": "notes", "updates": "updates", "content_changes": "changes", "internal_links": "links"}
GA4_FILTERS = ("page:", "group:", "priority")
PAGE = 500


class BadParams(Exception):
    pass


class ToolError(Exception):
    pass


def S(desc, **kw):
    return {"type": "string", "description": desc, **kw}


def I(desc, default=None, lo=None, hi=None):
    out = {"type": "integer", "description": desc}
    if default is not None:
        out["default"] = default
    if lo is not None:
        out["minimum"] = lo
    if hi is not None:
        out["maximum"] = hi
    return out


def B(desc, default=None):
    out = {"type": "boolean", "description": desc}
    if default is not None:
        out["default"] = default
    return out


def E(desc, values, default=None):
    out = {"type": "string", "enum": list(values), "description": desc}
    if default is not None:
        out["default"] = default
    return out


def A(desc, item=None):
    return {"type": "array", "items": item or {"type": "string"}, "description": desc}


DOMAIN = S("Site domain from get_sites, for example example.com.")
RANGE = E("Date range preset: days (7d, 28d), last week, this or last month or quarter, year to date, or months "
          "(3m, 12m, 16m). Ignored when start and end are set.", RANGES, "28d")
START = S("First day, YYYY-MM-DD. Send with end.", pattern=r"^\d{4}-\d{2}-\d{2}$")
END = S("Last day, YYYY-MM-DD. Send with start.", pattern=r"^\d{4}-\d{2}-\d{2}$")
COMPARE = E("Comparison period: previous period, year over year, previous month, or off.", COMPARES, "prev")
FILTERS = A("Filters, all must match. Forms: query:contains:x, query:not_contains:x, query:equals:x, "
            "query:regex:x, page:contains:/blog/, page:equals:https://example.com/a, country:include:gbr,usa, "
            "device:include:MOBILE, brand:only, brand:exclude, cluster:<id>, group:<id>, priority, pos:top10.")
AI_ANSWERS = ("Google's AI answers (AI Overviews and AI Mode, one number for both). They are part of web, so never add "
              "the two. They have no searches and no position, and start on 18 May 2026.")
AI_DISCOVER = ("the AI features inside Google Discover. They are part of discover, so never add the two, and they are not in "
               "ai. They have no searches, positions or devices, and start on 18 May 2026.")
SEARCH_TYPE = E(f"Search type. ai is only {AI_ANSWERS} ai_disc is only {AI_DISCOVER} Image, news and video are not "
                "supported.", ("web", "ai", "ai_disc", "discover"), "web")
SORT = E("Sort by.", SORTS, "clicks")
GRANULARITY = E("Interval for date rows. Picked from the range when left out.", ("day", "week", "month"))
RULES = A("Rules, all must match. field is query or page, op is one of " + ", ".join(RULE_OPS) +
          ". value is text, or a list of text for any and not_any.",
          {"type": "object", "properties": {
              "field": E("query or page", ("query", "page")), "op": E("Condition", RULE_OPS),
              "value": {"description": "Text, or a list of text for any and not_any."}},
           "required": ["op", "value"]})
KIND = E("portfolio or migration (get_portfolios shows both).", ("portfolio", "migration"), "portfolio")


def schema(props, required=()):
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


def _type_ok(spec, value):
    t = spec.get("type")
    if t == "string":
        return isinstance(value, str)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "boolean":
        return isinstance(value, bool)
    if t == "array":
        return isinstance(value, list)
    if t == "object":
        return isinstance(value, dict)
    return True


def check(sch, args):
    props = sch["properties"]
    for key in args:
        if key not in props:
            raise ToolError(f"Unknown argument {key}.")
    out = {}
    for key, spec in props.items():
        if key not in args or args[key] is None:
            if key in sch["required"]:
                raise ToolError(f"{key} is required.")
            if "default" in spec:
                out[key] = spec["default"]
            continue
        value = args[key]
        if spec.get("type") == "integer" and isinstance(value, str) and value.strip().lstrip("-").isdigit():
            value = int(value)
        if not _type_ok(spec, value):
            raise ToolError(f"{key} must be {spec.get('type')}.")
        if "enum" in spec and value not in spec["enum"]:
            raise ToolError(f"{key} must be one of: {', '.join(spec['enum'])}.")
        if spec.get("type") == "integer":
            value = max(spec.get("minimum", value), min(spec.get("maximum", value), value))
        if spec.get("type") == "array":
            item = spec.get("items") or {}
            for v in value:
                if not _type_ok(item, v):
                    raise ToolError(f"Each item in {key} must be {item.get('type')}.")
                if "enum" in item and v not in item["enum"]:
                    raise ToolError(f"{key} items must be among: {', '.join(item['enum'])}.")
        if spec.get("pattern") and not re.match(spec["pattern"], value):
            raise ToolError(f"{key} must look like 2026-11-23.")
        out[key] = value
    return out


def _request(outer, method="GET", params=None, data=None):
    req = HttpRequest()
    req.method = method
    req.user = outer.user
    q = QueryDict(mutable=True)
    for k, v in (params or {}).items():
        if v is None or v == "":
            continue
        if isinstance(v, (list, tuple)):
            q.setlist(k, [str(x) for x in v])
        else:
            q[k] = str(v)
    req.GET = q
    req._body = json.dumps(data).encode() if data is not None else b""
    # skip CSRF, API checks stay
    req._dont_enforce_csrf_checks = True
    req.META = {"REQUEST_METHOD": method, "CONTENT_TYPE": "application/json",
                **{k: v for k, v in outer.META.items() if k in ("HTTP_HOST", "SERVER_NAME", "SERVER_PORT",
                                                                 "HTTP_X_FORWARDED_PROTO", "wsgi.url_scheme")}}
    return req


def call(request, view, method="GET", params=None, data=None, **kwargs):
    resp = view(_request(request, method, params, data), **kwargs)
    try:
        body = json.loads(resp.content)
    except ValueError:
        raise ToolError(f"Unexpected answer ({resp.status_code}).") from None
    if resp.status_code >= 400 or body.get("ok") is False:
        err = body.get("error") or {}
        raise ToolError(err.get("message") or f"Request failed ({resp.status_code}).")
    body.pop("ok", None)
    return body


def _site(request, domain):
    d = (domain or "").strip().lower()
    d = re.sub(r"^[a-z]+://", "", d).split("/", 1)[0]
    mine = sites_for(request.user)
    site = mine.filter(domain=d).first() or mine.filter(domain=d.removeprefix("www.")).first()
    if site is None:
        raise ToolError(f"Site not found: {domain}. Call get_sites for domains.")
    return site


def _state(a, filters=None):
    p = {}
    start, end = a.get("start"), a.get("end")
    if bool(start) != bool(end):
        raise ToolError("Send both start and end, or neither.")
    if start:
        p.update({"range": "custom", "start": start, "end": end})
    elif a.get("range"):
        p["range"] = a["range"]
    if a.get("compare"):
        p["cmp"] = a["compare"]
    if a.get("search_type") and a["search_type"] != "web":
        p["type"] = a["search_type"]
    if a.get("granularity"):
        p["g"] = a["granularity"]
    f = list(a.get("filters") or []) if filters is None else list(filters)
    if f:
        p["f"] = f
    return p


def _num(v, nd=4):
    return round(v, nd) if isinstance(v, float) else v


def _flat(cur, prev=None, keys=METRICS, suffix="_prev"):
    out = {k: _num((cur or {}).get(k)) for k in keys}
    if prev is not None:
        out.update({f"{k}{suffix}": _num(prev.get(k)) for k in keys})
    return out


def _period(body):
    rng, cmp = body.get("range") or {}, body.get("compare")
    out = {"range": {"start": rng.get("start"), "end": rng.get("end")}}
    if rng.get("granularity"):
        out["range"]["granularity"] = rng["granularity"]
    out["compare"] = {"start": cmp.get("start"), "end": cmp.get("end")} if cmp and cmp.get("start") else None
    return out


def _notes(*bodies):
    out = []
    for b in bodies:
        for w in list(b.get("warnings") or []) + [b.get("notice")]:
            if w and w not in out:
                out.append(w)
    return out


def _gone(body):
    u = body.get("unavailable")
    if isinstance(u, dict) and u.get("message"):
        raise ToolError(u["message"])


def _row(r):
    out = {"label": r.get("label")}
    if r.get("url"):
        out["url"] = r["url"]
    if r.get("id") is not None:
        out["id"] = r["id"]
    if r.get("priority"):
        out["priority"] = True
    out.update(_flat(r.get("cur"), r.get("prev")))
    if r.get("old"):
        out["old_pages"] = [{"url": o["url"], "redirect_added": o["added"], **_flat(o["cur"], o["prev"])} for o in r["old"]]
    return out


def _rows(request, site, section, params, limit, offset=0, sort=None):
    rows, body, total = [], {}, 0
    page = offset // PAGE + 1
    skip = offset % PAGE
    while len(rows) < limit:
        q = {**params, "page": page, "per": PAGE}
        if sort:
            if sort in METRICS:
                q["sm"] = sort
            else:
                q["sort"] = sort
        body = call(request, V.expand, params=q, domain=site.domain, section=section)
        _gone(body)
        total = body.get("total_rows", 0)
        chunk = body.get("rows") or []
        rows += chunk[skip:]
        skip = 0
        if page >= body.get("pages", 1) or not chunk:
            break
        page += 1
    return rows[:limit], total, body


def _totals(request, site, params):
    body = call(request, V.SECTION_VIEWS["chart"], params=params, domain=site.domain)
    _gone(body)
    t = body.get("totals") or {}
    out = {"totals": _flat(t.get("cur"), t.get("prev"))}
    if t.get("change"):
        out["change_pct"] = {m: (t["change"].get(m) or {}).get("pct") for m in METRICS}
    return body, out


def _ga4_params(chart_body, filters):
    rng, cmp = chart_body.get("range") or {}, chart_body.get("compare")
    p = {"range": "custom", "start": rng.get("start"), "end": rng.get("end"), "g": rng.get("granularity")}
    if cmp and cmp.get("start"):
        p.update({"cmp": "custom", "cstart": cmp["start"], "cend": cmp["end"]})
    else:
        p["cmp"] = "off"
    keep = [f for f in filters if f.startswith(GA4_FILTERS)]
    if keep:
        p["f"] = keep
    return p


GA4_KEYS = ("sessions", "engaged", "key_events")
GA4_MAX_PAGES = 20


def _ga4(request, site, chart_body, filters, group_by, rows):
    from django.urls import resolve

    if not site.ga4_property:
        return "GA4 is not connected for this site."
    if group_by not in ("none", "date", "page"):
        return "GA4 joins on page or date only."
    base = f"/api/s/{site.domain}/ga4/"
    p = _ga4_params(chart_body, filters)
    try:
        if group_by == "page":
            m = resolve(f"{base}expand/pages/")
            want = {url_path(r.get("url") or r.get("label") or "") for r in rows}
            by_path, page, done = {}, 1, False
            while page <= GA4_MAX_PAGES:
                body = call(request, m.func, params={**p, "per": PAGE, "sm": "sessions", "page": page}, **m.kwargs)
                for g in body.get("rows") or []:
                    by_path[g.get("key")] = g.get("cur") or {}
                if page >= body.get("pages", 1) or not body.get("rows"):
                    done = not body.get("capped")
                    break
                if want <= by_path.keys():
                    break
                page += 1
            for r in rows:
                cur = by_path.get(url_path(r.get("url") or r.get("label") or ""))
                # null when not fetched
                miss = 0 if done else None
                r.update({f"ga4_{k}": cur.get(k, 0) if cur is not None else miss for k in GA4_KEYS})
            return None
        m = resolve(f"{base}chart/")
        body = call(request, m.func, params=p, **m.kwargs)
    except ToolError as e:
        return f"GA4: {e}"
    series = (body.get("series") or {}).get("cur") or {}
    if group_by == "date":
        starts = [b.get("start") for b in body.get("buckets") or []]
        for r in rows:
            i = starts.index(r["date"]) if r["date"] in starts else None
            r.update({f"ga4_{k}": (series.get(k) or [])[i] if i is not None else None for k in GA4_KEYS})
        return None
    t = (body.get("totals") or {}).get("cur") or {}
    return {f"ga4_{k}": t.get(k) for k in GA4_KEYS}


def _date_rows(body):
    buckets = body.get("buckets") or []
    series = body.get("series") or {}
    cur, prev = series.get("cur") or {}, series.get("prev")
    out = []
    for i, b in enumerate(buckets):
        r = {"date": b.get("start")}
        if b.get("end") and b["end"] != b.get("start"):
            r["end"] = b["end"]
        r.update({m: _num((cur.get(m) or [None] * len(buckets))[i]) for m in METRICS})
        if prev:
            r.update({f"{m}_prev": _num((prev.get(m) or [None] * len(buckets))[i]) for m in METRICS})
        out.append(r)
    return out


def _branded_split(request, site, params):
    out = {}
    for metric in ("clicks", "impressions"):
        body = call(request, V.SECTION_VIEWS["branded"], params={**params, "sm": metric}, domain=site.domain)
        _gone(body)
        t = body.get("totals") or {}
        out[metric] = {"current": t.get("cur"), "previous": t.get("prev")}
    return out


def get_sites(request, a):
    sites = list(sites_for(request.user).filter(active=True).order_by("domain"))
    favs = set(UserSitePref.objects.filter(user=request.user, favourite=True).values_list("site_id", flat=True))
    index_on = set(IndexSetting.objects.filter(enabled=True, site__in=sites).values_list("site_id", flat=True))
    items = [{"domain": s.domain, "name": s.name, **profiles.described(s),
              "sources": {"google": bool(s.gsc_property), "bing": bool(s.bing_site_url), "ga4": bool(s.ga4_property)},
              "favourite": s.pk in favs, "index_enabled": s.pk in index_on}
             for s in sites if not a.get("priority_only") or s.pk in favs]
    return {"sites": items, "total": len(items)}


def get_search_traffic(request, a):
    site = _site(request, a["domain"])
    filters = list(a.get("filters") or [])
    if a.get("branded") == "branded":
        filters.append("brand:only")
    elif a.get("branded") == "non_branded":
        filters.append("brand:exclude")
    params = _state(a, filters)
    chart_body, out = _totals(request, site, params)
    group_by = a.get("group_by") or "none"
    result = {"domain": site.domain, **_period(chart_body), "group_by": group_by, **out}
    rows, bodies = [], [chart_body]
    if group_by == "date":
        rows = _date_rows(chart_body)
    elif group_by != "none":
        found, total, body = _rows(request, site, GROUP_BY[group_by], params, a["limit"], sort=a.get("sort"))
        rows = [_row(r) for r in found]
        result["total_rows"] = total
        bodies.append(body)
    if group_by != "none":
        result["rows"] = rows
    if a.get("branded") == "split":
        result["branded_split"] = _branded_split(request, site, params)
    if a.get("include_ga4"):
        extra = _ga4(request, site, chart_body, filters, group_by, rows)
        if isinstance(extra, dict):
            result["totals"].update(extra)
        elif extra:
            result.setdefault("notes", []).append(extra)
    notes = _notes(*bodies)
    if notes:
        result["notes"] = result.get("notes", []) + notes
    return result


def _listing(section):
    def fn(request, a):
        site = _site(request, a["domain"])
        params = _state(a)
        if a.get("search"):
            params["search"] = a["search"]
        found, total, body = _rows(request, site, section, params, a["limit"], a["offset"], a.get("sort"))
        return {"domain": site.domain, **_period(body), "total_rows": total, "offset": a["offset"],
                "rows": [_row(r) for r in found], "notes": _notes(body)}

    return fn


def get_discover_traffic(request, a):
    site = _site(request, a["domain"])
    params = _state({**a, "search_type": "ai_disc" if a["ai_only"] else "discover", "compare": a.get("compare")})
    chart_body, out = _totals(request, site, params)
    group_by = a["group_by"]
    result = {"domain": site.domain, **_period(chart_body), "group_by": group_by, **out}
    if group_by == "date":
        result["rows"] = [{k: v for k, v in r.items() if not k.startswith("position")} for r in _date_rows(chart_body)]
    else:
        section = {"page": "pages", "content_group": "groups"}[group_by]
        found, total, body = _rows(request, site, section, params, a["limit"])
        result["rows"] = [_row(r) for r in found]
        result["total_rows"] = total
    return result


def _timeline_item(it):
    out = {k: it.get(k) for k in ("id", "type", "date", "end_date", "title", "subtitle", "kind", "description",
                                  "url", "note_id") if it.get(k) not in (None, "")}
    scope = it.get("scope") or {}
    if scope:
        out["scope"] = scope.get("label")
        if scope.get("pages"):
            out["pages"] = scope["pages"]
    if it.get("change"):
        out["change"] = it["change"]
    t = it.get("test") or {}
    if t:
        out["test"] = {k: t.get(k) for k in ("state", "verdict", "message", "metric", "before", "after",
                                             "before_totals", "after_totals", "change") if t.get(k) is not None}
        out["test"]["compares"] = f"{t['window']} days before with {t['window']} days after"
    return out


def _by_month(got):
    # same as the panel
    v, main = got["verdict"], "clicks"
    return {"compares": "28 days before with each 28 days after, up to 3 months", "metric": main, "state": got["state"],
            "verdict": v["label"], **{k: v[k] for k in ("confidence", "change_pct", "expected_pct", "reasons")},
            "start": got["start"], "wait_days": got["wait_days"],
            "periods": [{"label": p["label"], "start": p["start"], "end": p["end"], "days_with_data": p["days"],
                         main: p[main]} for p in got["periods"] if p["days"]]}


def get_site_timeline(request, a):
    site = _site(request, a["domain"])
    kinds = a.get("kinds") or list(TIMELINE_KINDS)
    p = {}
    if bool(a.get("start")) != bool(a.get("end")):
        raise ToolError("Send both start and end, or neither.")
    if a.get("start"):
        p.update({"range": "custom", "start": a["start"], "end": a["end"]})
    p["kind"] = TIMELINE_KINDS[kinds[0]] if len(kinds) == 1 else "all"
    want = {TIMELINE_KINDS[k] for k in kinds}
    items, page, body = [], 1, {}
    while len(items) < a["limit"]:
        body = call(request, tracking.timeline, params={**p, "page": page, "per": 200}, domain=site.domain)
        for g in body.get("groups") or []:
            items += [_timeline_item(it) for it in g.get("items") or [] if tr.sort_of(it) in want]
        if page >= body.get("pages", 1):
            break
        page += 1
    items = items[:a["limit"]]
    months = impact.answers(site, [i["id"] for i in items if i["type"] != "update"], user=request.user)
    for i in items:
        if i["id"] in months:
            i["by_month"] = _by_month(months[i["id"]])
    return {"domain": site.domain, "range": body.get("range"), "counts": body.get("counts"), "items": items}


def _note_body(a, partial=False):
    data = {}
    for key in ("date", "end_date", "title", "description", "scope", "pages"):
        if key in a:
            data[key] = a[key]
    if "group_id" in a:
        data["group"] = a["group_id"]
    if not partial:
        data.setdefault("scope", "site")
    return data


def _note_out(item):
    keep = ("id", "date", "end_date", "title", "description", "scope", "scope_label", "pages", "group", "author")
    return {k: item.get(k) for k in keep if k in item}


def create_note(request, a):
    site = _site(request, a["domain"])
    body = call(request, tracking.notes, "POST", data=_note_body(a), domain=site.domain)
    return {"note": _note_out(body["item"])}


def update_note(request, a):
    site = _site(request, a["domain"])
    data = _note_body({k: v for k, v in a.items() if k not in ("domain", "id")}, partial=True)
    if not data:
        raise ToolError("Send at least one field to change.")
    body = call(request, tracking.note, "PATCH", data=data, domain=site.domain, pk=a["id"])
    return {"note": _note_out(body["item"])}


def delete_note(request, a):
    site = _site(request, a["domain"])
    call(request, tracking.note, "DELETE", domain=site.domain, pk=a["id"])
    return {"deleted": True}


def _indexing(fn_name, site, **kwargs):
    from ..analytics import indexing

    try:
        return getattr(indexing, fn_name)(site, **kwargs)
    except NotImplementedError:
        raise ToolError("Indexing reports are not available.") from None
    except ValueError as e:
        raise ToolError(str(e)) from None


def get_index_totals(request, a):
    site = _site(request, a["domain"])
    return {"domain": site.domain, **_indexing("mcp_overview", site)}


def list_index_status(request, a):
    site = _site(request, a["domain"])
    rows = _indexing("mcp_status", site, url=a.get("url"), status=a.get("status"), limit=a["limit"])
    return {"domain": site.domain, "pages": rows}


def _ai():
    from ..ai import setup

    return setup


def get_site_setup(request, a):
    site = _site(request, a["domain"])
    try:
        out = _ai().property_setup(site)
    except NotImplementedError:
        raise ToolError("AI setup is not available.") from None
    return {"domain": site.domain, **out}


def _start(request, site, kind):
    from ..ai import gate

    s = gate.status(request.user, site)
    if not s["ready"]:
        raise ToolError(f"{s['title']}. {s['body']}")
    try:
        run = _ai().start(site, request.user, kind)
    except NotImplementedError:
        raise ToolError("AI setup is not available.") from None
    except BadInput as e:
        raise ToolError(str(e)) from None
    except Exception as e:
        if type(e).__name__ in ("NotConfigured", "AiError"):
            raise ToolError(str(e) or s["title"]) from None
        raise
    return {"domain": site.domain, "run_id": run.pk, "kind": run.kind, "status": run.status,
            "next": "It runs in the background. Review and apply the result in Topics."}


def start_ai_setup(request, a):
    return _start(request, _site(request, a["domain"]), a["kind"])


def rank_groups_with_ai(request, a):
    return _start(request, _site(request, a["domain"]), "priorities")


def _rule_tools(kind):
    def list_fn(request, a):
        site = _site(request, a["domain"])
        body = call(request, crud.rule_sets, params={"counts": "1"}, domain=site.domain, kind=kind)
        return {"domain": site.domain, "items": body["items"]}

    def create_fn(request, a):
        site = _site(request, a["domain"])
        data = {"name": a["name"], "rules": a["rules"], "priority": bool(a.get("priority"))}
        body = call(request, crud.rule_sets, "POST", data=data, domain=site.domain, kind=kind)
        return {"item": body["item"]}

    def update_fn(request, a):
        site = _site(request, a["domain"])
        data = {k: a[k] for k in ("name", "rules", "priority") if k in a}
        if not data:
            raise ToolError("Send name, rules or priority.")
        body = call(request, crud.rule_set, "PATCH", data=data, domain=site.domain, kind=kind, pk=a["id"])
        return {"item": body["item"]}

    def delete_fn(request, a):
        site = _site(request, a["domain"])
        call(request, crud.rule_set, "DELETE", domain=site.domain, kind=kind, pk=a["id"])
        return {"deleted": True}

    return list_fn, create_fn, update_fn, delete_fn


def get_portfolios(request, a):
    return {"portfolios": call(request, ov.portfolios)["items"], "migrations": call(request, ov.migrations)["items"]}


MAX_PORTFOLIO_SITES = 20


def get_portfolio_report(request, a):
    view = ov.migration_view if a["kind"] == "migration" else ov.portfolio_view
    params = _state(a)
    params["m"] = ",".join(METRICS)
    body = call(request, view, params=params, pk=a["portfolio_id"])
    out = {"id": body.get("id"), "kind": body.get("kind"), "name": body.get("name"), **_period(body)}
    t = body.get("totals") or {}
    sites = body.get("sites") or []
    if a["combined"]:
        out["totals"] = _flat(t.get("cur"), t.get("prev"))
        out["sites"] = [s.get("domain") for s in sites[:MAX_PORTFOLIO_SITES]]
    else:
        out["rows"] = [{"domain": s.get("domain"), **_flat((s.get("totals") or {}).get("cur"),
                                                           (s.get("totals") or {}).get("prev"))}
                       for s in sites[:MAX_PORTFOLIO_SITES]]
    if len(sites) > MAX_PORTFOLIO_SITES:
        out["notes"] = [f"Showing the first {MAX_PORTFOLIO_SITES} of {len(sites)} sites."]
    return out


def add_portfolio(request, a):
    if a["kind"] == "migration":
        if not a.get("from_domain") or not a.get("to_domain"):
            raise ToolError("A migration needs from_domain and to_domain.")
        data = {"name": a["name"], "from": a["from_domain"], "to": a["to_domain"]}
        return {"item": call(request, ov.migrations, "POST", data=data)["item"]}
    if not a.get("domains"):
        raise ToolError("Send domains for the portfolio.")
    data = {"name": a["name"], "sites": a["domains"]}
    if a.get("color"):
        data["color"] = a["color"]
    return {"item": call(request, ov.portfolios, "POST", data=data)["item"]}


def _portfolio_sites(method):
    def fn(request, a):
        if not a["domains"]:
            raise ToolError("Send at least one domain.")
        body = {}
        for d in a["domains"]:
            body = call(request, ov.portfolio_site, method, pk=a["portfolio_id"], domain=d)
        return {"item": body.get("item")}

    return fn


def remove_portfolio(request, a):
    view = ov.migration if a["kind"] == "migration" else ov.portfolio
    call(request, view, "DELETE", pk=a["portfolio_id"])
    return {"deleted": True}


def _flat_cur(r):
    cur = r.get("cur")
    return {k: _num(cur.get(k)) for k in METRICS} if isinstance(cur, dict) else {}


def _pages(r):
    return [{"page": p.get("label"), **({"share": p["share"]} if "share" in p else {}),
             "position": (p.get("cur") or {}).get("position")} for p in (r.get("pages") or [])[:5]]


def _task(r):
    keep = ("kind", "key", "title", "why", "impact", "effort", "score", "status", "clicks", "impressions", "position",
            "new_page")
    return {**{k: r[k] for k in keep if r.get(k) not in (None, False)}, "page": (r.get("page") or {}).get("label"),
            "queries": [q["query"] for q in r.get("queries") or []], "query_count": r.get("query_count"),
            "steps": [{"do": s["title"], "how": s["text"], "why": s["why"], "extra_clicks": s["gain"]}
                      for s in r.get("steps") or []]}


OPPS = ("striking", "cannibalization", "decay", "ctr", "action_plan", "hidden_gems")


def get_opportunities(request, a):
    site = _site(request, a["domain"])
    params = _state(a)
    n = a["limit"]
    want = a.get("reports") or list(OPPS)
    out, notes = {"domain": site.domain}, []

    def run(view, extra=None):
        body = call(request, view, params={**params, "per": n, **(extra or {})}, domain=site.domain)
        notes.extend(w for w in _notes(body) if w not in notes)
        u = body.get("unavailable")
        return body, (u.get("message") if isinstance(u, dict) else None)

    if "striking" in want:
        body, gone = run(opps_striking.report)
        out["striking"] = {"about": "Queries in positions 3 to 10 with room to climb.", "unavailable": gone,
                           "totals": body.get("totals"),
                           "rows": [{"query": r.get("label"), **_flat_cur(r), "page_count": r.get("page_count"),
                                     "pages": _pages(r)} for r in body.get("rows") or []]}
    if "cannibalization" in want:
        body, gone = run(opps_cannibal.report)
        out["cannibalization"] = {"about": "Queries where several pages split clicks.", "unavailable": gone,
                                  "counts": body.get("counts"),
                                  "rows": [{"query": r.get("label"), **_flat_cur(r), "level": r.get("level"),
                                            "impact": r.get("impact"), "pages": _pages(r)}
                                           for r in body.get("rows") or []]}
    if "decay" in want:
        body, gone = run(opps_decay.table)
        out["decay"] = {"about": "Pages losing clicks, last 60 days against the 60 before.", "unavailable": gone,
                        "windows": body.get("windows"), "counts": body.get("counts"),
                        "rows": [{"page": r.get("label"), "url": r.get("url"), "clicks": r.get("clicks"),
                                  "clicks_before": r.get("before"), "lost": r.get("lost"), "change_pct": r.get("d2"),
                                  "status": r.get("status")} for r in body.get("rows") or []]}
    if "ctr" in want:
        body, gone = run(opps_ctr.report)
        out["ctr"] = {"about": "Queries whose CTR is below the benchmark for their position.", "unavailable": gone,
                      "summary": body.get("summary"), "counts": body.get("counts"),
                      "rows": [{"query": r.get("label"), "page": (r.get("page") or {}).get("label"), **_flat_cur(r),
                                "expected_ctr": r.get("expected"), "missed_clicks": r.get("missed"),
                                "status": r.get("status"), "hint": r.get("hint")} for r in body.get("rows") or []]}
    if "action_plan" in want:
        body, gone = run(opps_action.report)
        out["action_plan"] = {"about": "One task per page with its queries. impact is the likely extra clicks in 28 days.",
                              "unavailable": gone, "counts": body.get("counts"), "how": body.get("how"),
                              "left_out": body.get("left_out"),
                              "this_week": [_task(r) for r in (body.get("week") or [])[:n]]}
    if "hidden_gems" in want:
        body, gone = run(opps_gems.report)
        out["hidden_gems"] = {"about": "Queries that gain impressions and that no page is made for.",
                              "unavailable": gone, "totals": body.get("totals"),
                              "rows": [{"query": r.get("label"), **_flat_cur(r),
                                        "impressions_before": r["prev"]["impressions"], "gained": r.get("gained"),
                                        "closest_page": (r.get("closest") or {}).get("label"),
                                        "queries": [q["label"] for q in r.get("queries") or []]}
                                       for r in body.get("rows") or []]}
    if notes:
        out["notes"] = notes
    return out


_groups = _rule_tools("groups")
_clusters = _rule_tools("clusters")
PERIOD = {"range": RANGE, "start": START, "end": END, "compare": COMPARE}
LIST_ARGS = {"domain": DOMAIN, **PERIOD, "filters": FILTERS, "search_type": SEARCH_TYPE, "sort": SORT,
             "search": S("Only rows whose label contains this text."),
             "limit": I("Rows to return.", 100, 1, 1000), "offset": I("Rows to skip.", 0, 0, 100000)}
NOTE_FIELDS = {"date": S("Day of the change, YYYY-MM-DD.", pattern=r"^\d{4}-\d{2}-\d{2}$"),
               "end_date": S("Last day for a change that ran over several days, YYYY-MM-DD.",
                             pattern=r"^\d{4}-\d{2}-\d{2}$"),
               "title": S("Short title, up to 200 characters."), "description": S("Details."),
               "scope": E("What the note covers: all pages, some pages, or a content group.",
                          ("site", "pages", "group")),
               "pages": A("Pages for scope pages, full URL or /path."),
               "group_id": I("Content group id for scope group.")}
RULE_FIELDS = {"name": S("Name."), "rules": RULES, "priority": B("Mark as a priority.")}


CONFIRM = B("Set true to do it. Without it nothing changes and the answer says what would happen.")


# confirm returns preview text or None
def T(desc, props, fn, required=("domain",), write=False, destructive=False, level=None, confirm=None, secret=()):
    level = level or ("change" if write else "read")
    if confirm:
        props = {**props, "confirm": CONFIRM}
    return {"description": desc, "inputSchema": schema(props, required), "fn": fn, "level": level,
            "write": level != "read", "destructive": destructive, "confirm": confirm, "secret": tuple(secret)}


TOOLS = {
    "get_sites": T("List the sites in Rank by Data with the data sources each one has.",
                   {"priority_only": B("Only favourite sites.", False)}, get_sites, required=()),
    "get_search_traffic": T(
        "Google Search performance for one site: totals with the comparison period, optionally grouped by date, "
        "query, page, country, device, section or topic. Can split branded and non-branded and join "
        "GA4 sessions on page or date. With search_type ai, only what Google's AI answers brought.",
        {"domain": DOMAIN, **PERIOD, "group_by": E("How to group rows.", ("none", "date", *GROUP_BY), "none"),
         "granularity": GRANULARITY, "search_type": SEARCH_TYPE, "filters": FILTERS,
         "branded": E("all, only branded, only non-branded, or split for branded vs non-branded totals.",
                      ("all", "branded", "non_branded", "split"), "all"),
         "include_ga4": B("Add GA4 sessions, engaged sessions and key events (page and date only).", False),
         "sort": SORT, "limit": I("Rows to return.", 100, 1, 1000)},
        get_search_traffic),
    "list_queries": T("Search queries for one site with clicks, impressions, CTR and position.", LIST_ARGS,
                      _listing("queries")),
    "list_pages": T("Pages for one site with clicks, impressions, CTR and position. old_pages are the redirected "
                    "pages counted in a row.", LIST_ARGS,
                    _listing("pages")),
    "get_discover_traffic": T(
        "Google Discover performance for one site, by date, page or section.",
        {"domain": DOMAIN, **PERIOD, "granularity": GRANULARITY,
         "group_by": E("How to group rows.", ("date", "page", "content_group"), "date"),
         "ai_only": B(f"Only {AI_DISCOVER}", False),
         "limit": I("Rows to return.", 100, 1, 1000)},
        get_discover_traffic),
    "get_site_timeline": T(
        "One timeline of notes, Google updates, content changes and pages of the site that gained or lost internal "
        "links (kind internal_links, change.links has the numbers). Defaults to the last 90 days. Each has "
        "up to two answers, over different days, so they can differ. test compares the same number of days before and "
        "after the date (56 unless the site is set to another number). by_month, for notes and changes of your own "
        "pages, is Results by month in the app: the 28 days before with each 28 days after, up to 3 months, against "
        "similar unchanged pages. Its verdict is better, worse, not_sure (moved by half or more or stopped, but not "
        "proven), no_clear_change (a small move), too_early or too_little_data.",
        {"domain": DOMAIN, "start": START, "end": END,
         "kinds": A("Which kinds to include.", E("Kind", tuple(TIMELINE_KINDS))),
         "limit": I("Items to return.", 100, 1, 500)},
        get_site_timeline),
    "create_note": T("Add a note to the site's chart, for all pages, some pages or a section.",
                     {"domain": DOMAIN, **NOTE_FIELDS}, create_note,
                     required=("domain", "date", "title"), write=True),
    "update_note": T("Change a note. Send only the fields to change.",
                     {"domain": DOMAIN, "id": I("Note id."), **NOTE_FIELDS}, update_note,
                     required=("domain", "id"), write=True),
    "delete_note": T("Delete a note.", {"domain": DOMAIN, "id": I("Note id.")}, delete_note,
                     required=("domain", "id"), write=True, destructive=True),
    "get_index_totals": T("Index coverage for a site: totals by Google's coverage state and pages at risk of "
                          "dropping out (not crawled for 90 days or more).", {"domain": DOMAIN},
                          get_index_totals),
    "list_index_status": T("Per page index status: coverage, verdict, last crawl and rich results. Filter by URL "
                           "or status.",
                           {"domain": DOMAIN, "url": S("Full URL or part of it."),
                            "status": E("Status. not_indexed means crawled, discovered, unknown or error.",
                                        INDEX_STATUSES), "limit": I("Rows.", 100, 1, 1000)},
                           list_index_status),
    "get_site_setup": T("Brand summary, branded keywords, sections, topics and whether "
                        "priorities are set.", {"domain": DOMAIN}, get_site_setup),
    "start_ai_setup": T("Start AI setup for a site. It suggests branded keywords, a brand summary, "
                        "topics and sections for the owner to review and apply.",
                        {"domain": DOMAIN, "kind": E("What to set up.", ("full", "brand", "clusters", "groups",
                                                                          "summary"), "full")},
                        start_ai_setup, write=True),
    "list_sections": T("Sections (groups of pages) for a site with their rules and matching pages.", {"domain": DOMAIN},
                       _groups[0]),
    "create_section": T("Add a section (pages that match the rules).", {"domain": DOMAIN, **RULE_FIELDS},
                        _groups[1], required=("domain", "name", "rules"), write=True),
    "update_section": T("Change a section. Send only the fields to change.",
                        {"domain": DOMAIN, "id": I("Section id."), **RULE_FIELDS}, _groups[2],
                        required=("domain", "id"), write=True),
    "delete_section": T("Delete a section.", {"domain": DOMAIN, "id": I("Section id.")},
                        _groups[3], required=("domain", "id"), write=True, destructive=True),
    "list_topics": T("Topics (groups of queries) for a site with their rules and matching queries.", {"domain": DOMAIN},
                     _clusters[0]),
    "create_topic": T("Add a topic (queries that match the rules).", {"domain": DOMAIN, **RULE_FIELDS},
                      _clusters[1], required=("domain", "name", "rules"), write=True),
    "update_topic": T("Change a topic. Send only the fields to change.",
                      {"domain": DOMAIN, "id": I("Topic id."), **RULE_FIELDS}, _clusters[2],
                      required=("domain", "id"), write=True),
    "delete_topic": T("Delete a topic.", {"domain": DOMAIN, "id": I("Topic id.")},
                      _clusters[3], required=("domain", "id"), write=True, destructive=True),
    "rank_groups_with_ai": T("Ask AI to rank the site's sections and topics by business "
                             "importance. The owner reviews and applies it in Topics.",
                             {"domain": DOMAIN}, rank_groups_with_ai, write=True),
    "get_portfolios": T("Portfolios (groups of sites) and site migrations you can see.", {}, get_portfolios,
                        required=()),
    "get_portfolio_report": T(
        "Google Search totals for a portfolio or migration, combined or one row per site (up to 20 sites).",
        {"portfolio_id": I("Portfolio or migration id."), "kind": KIND, **PERIOD,
         "combined": B("One combined row, or one row per site.", True)},
        get_portfolio_report, required=("portfolio_id",)),
    "add_portfolio": T("Make a portfolio of sites, or a migration from one site to another.",
                       {"name": S("Name, up to 60 characters."), "kind": KIND,
                        "domains": A("Sites in the portfolio."), "color": S("Colour like #3b6fe8."),
                        "from_domain": S("Old site, for a migration."), "to_domain": S("New site, for a migration.")},
                       add_portfolio, required=("name",), write=True),
    "add_to_portfolio": T("Add sites to a portfolio.", {"portfolio_id": I("Portfolio id."),
                                                        "domains": A("Sites to add.")},
                          _portfolio_sites("PUT"), required=("portfolio_id", "domains"), write=True),
    "take_from_portfolio": T("Remove sites from a portfolio.", {"portfolio_id": I("Portfolio id."),
                                                                "domains": A("Sites to remove.")},
                             _portfolio_sites("DELETE"), required=("portfolio_id", "domains"), write=True,
                             destructive=True),
    "remove_portfolio": T("Delete a portfolio or migration.", {"portfolio_id": I("Portfolio or migration id."),
                                                                "kind": KIND},
                          remove_portfolio, required=("portfolio_id",), write=True, destructive=True),
    "get_opportunities": T(
        "Summaries from the Opportunities tab: striking distance queries, cannibalization, content decay, CTR below "
        "benchmark, this week's action plan and hidden gems (queries that gain impressions without a page for them).",
        {"domain": DOMAIN, **PERIOD, "reports": A("Which reports. All when left out.", E("Report", OPPS)),
         "limit": I("Rows per report.", 10, 1, 100)},
        get_opportunities),
}


def _level(key):
    return key.level if isinstance(key, ApiKey) else "read"


def list_audit_log(request, a):
    qs = McpCall.objects.filter(level="full").select_related("key", "user")
    if a.get("tool"):
        qs = qs.filter(tool=a["tool"])
    if a.get("status"):
        qs = qs.filter(status=a["status"])
    rows = qs[a["offset"]:a["offset"] + a["limit"]]
    return {"calls": [{"id": c.pk, "created": c.created, "tool": c.tool, "status": c.status, "error": c.error,
                       "args": c.args, "user": c.user.username if c.user else None,
                       "key": c.key.prefix if c.key else None} for c in rows]}


TOOLS["list_audit_log"] = T(
    "The log of every Full admin call (who, tool, arguments with secrets hidden, result), newest first.",
    {"tool": S("Only this tool."), "status": E("Only this result.", ("done", "preview", "error")),
     "limit": I("Rows.", 50, 1, 500), "offset": I("Rows to skip.", 0, 0)},
    list_audit_log, required=(), level="full")


def _extend():
    # after helpers; modules import them
    from . import tools_admin, tools_checks, tools_keywords, tools_reports, tools_site, tools_tasks, tools_visits, tools_write

    for mod in (tools_reports, tools_site, tools_keywords, tools_tasks, tools_admin, tools_checks, tools_visits, tools_write):
        clash = TOOLS.keys() & mod.TOOLS.keys()
        if clash:
            raise RuntimeError(f"Duplicate MCP tools: {sorted(clash)}")
        TOOLS.update(mod.TOOLS)


_extend()


def listing(user, level="full"):
    out = []
    for name, t in TOOLS.items():
        if ApiKey.RANK[level] < ApiKey.RANK[t["level"]] or not member.offers(user, name, t):
            continue
        out.append({"name": name, "description": t["description"], "inputSchema": t["inputSchema"],
                    "annotations": hints(name, t)})
    return out


def _result(data, error=False):
    if error:
        return {"content": [{"type": "text", "text": data}], "isError": True}
    clean = json.loads(json.dumps(data, cls=DjangoJSONEncoder))
    return {"content": [{"type": "text", "text": json.dumps(clean, ensure_ascii=False)}],
            "structuredContent": clean, "isError": False}


def _log_value(v):
    if isinstance(v, str):
        return v if len(v) <= LOG_STR else v[:LOG_STR] + "..."
    if isinstance(v, (list, dict)) and len(json.dumps(v, default=str)) > LOG_JSON:
        return "[too long]"
    return v


def _audit_start(request, name, tool, args):
    hide = SECRET_ARGS | set(tool["secret"])
    known = tool["inputSchema"]["properties"]
    # unknown names may hold secrets
    clean = {k: "[hidden]" if k in hide else ("[unknown]" if k not in known else _log_value(v))
             for k, v in (args or {}).items()}
    key = getattr(request, "api_key", None)
    if tool["level"] != "full" and random.random() < 0.01:
        old = timezone.now() - timedelta(days=LOG_DAYS)
        McpCall.objects.filter(created__lt=old).exclude(level="full").delete()
    return McpCall.objects.create(key=key if isinstance(key, ApiKey) else None, user=request.user, tool=name,
                                  args=clean, status="error", level=tool["level"], error="Did not finish.")


def _audit_end(row, status, error=""):
    if row is not None:
        McpCall.objects.filter(pk=row.pk).update(status=status, error=error[:300])


def _role(request, name, tool, a):
    need = rules.for_tool(name, tool["write"])
    if a.get("domain") and need != VIEWER and RANK[role_on(request.user, _site(request, a["domain"]))] < RANK[need]:
        raise ToolError(rules.TOO_LOW)


# a profile says what it is
def _social(request, body):
    if isinstance(body, dict) and profiles.is_key(body.get("domain") or ""):
        return {"domain": body["domain"], **profiles.described(_site(request, body["domain"])), **body}
    return body


def run(request, name, args):
    tool = TOOLS.get(name)
    if tool is None or not member.offers(request.user, name, tool):
        raise BadParams(f"Unknown tool {name}.")
    # logged before acting
    logged = tool["level"] == "full" or not is_admin(request.user)
    row = _audit_start(request, name, tool, args) if logged else None
    try:
        key = getattr(request, "api_key", None)
        if ApiKey.RANK[_level(key)] < ApiKey.RANK[tool["level"]]:
            from_app = tool["level"] == "change" and getattr(key, "via", "") == "app"
            raise ToolError(APP_READ_ONLY if from_app else DENIED[tool["level"]])
        a = check(tool["inputSchema"], args)
        _role(request, name, tool, a)
        if profiles.no_tool(name, a) and _site(request, a["domain"]):
            raise ToolError(profiles.WEBSITES_ONLY)
        if tool["confirm"] and a.pop("confirm", None) is not True:
            would = tool["confirm"](request, a)
            if would:
                _audit_end(row, "preview")
                return _result({"needs_confirm": True, "would": would, "next": CONFIRM_NEXT})
        a.pop("confirm", None)
        out = _result(_social(request, tool["fn"](request, a)))
    except ToolError as e:
        _audit_end(row, "error", str(e))
        return _result(str(e), error=True)
    except Exception:
        _audit_end(row, "error", "Internal error.")
        raise
    _audit_end(row, "done")
    return out

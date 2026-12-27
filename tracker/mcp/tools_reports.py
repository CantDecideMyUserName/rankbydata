from django.urls import get_script_prefix, resolve, reverse

from score import store as score

from .. import profiles
from ..access import is_admin, owns_site, sites_for
from ..api import (
    compare as cmp, crud, indexing, opps_action, opps_cannibal, opps_ctr, opps_decay, opps_gems, opps_noclicks,
    opps_striking, tracking,
)
from ..api import engine
from ..api import overview as ov
from ..clarity import api as clarity
from ..models import SyncRun
from .tools import (
    A, B, DOMAIN, E, FILTERS, I, PERIOD, RULES, S, T, ToolError, _gone, _notes, _num, _period, _site, _state,
    call,
)

PER = 500
MAX_PAGES = 100
DECAY_QUERIES_MAX = 500
SOURCES = ("google", "bing", "ga4")
REPORTS = {
    "google": ("chart", "clusters", "groups", "queries", "pages", "branded", "counting", "new", "countries",
               "devices", "tracked"),
    "bing": ("chart", "clusters", "groups", "queries", "pages", "branded", "counting", "new", "tracked"),
    "ga4": ("chart", "groups", "pages", "sources", "countries", "devices", "events", "notfound", "ai"),
}
ALL_REPORTS = tuple(dict.fromkeys(r for src in SOURCES for r in REPORTS[src]))
TABLES = ("clusters", "groups", "queries", "pages", "countries", "devices", "tracked", "sources", "events",
          "notfound")
NAMESPACE = {"google": "rt:api:", "bing": "rt:api:bing:", "ga4": "rt:api:ga4:"}
OPP_REPORTS = ("striking", "cannibalization", "decay", "decay_heatmap", "decay_queries", "ctr", "no_clicks",
               "hidden_gems", "action", "action_lowvalue")
INDEX_REPORTS = ("summary", "chart", "pages", "movements", "history")
INDEX_RANGES = ("7d", "28d", "3m", "6m", "12m", "all")
SETTING_SECTIONS = ("brand", "tracking", "indexing", "alerts", "sharing", "data")
LIMIT = I("Rows to return.", 100, 1, 1000)
OFFSET = I("Rows to skip.", 0, 0, 100000)


def _pager(request, view, params, key, limit, offset, page_param="page", per=PER, **kw):
    rows, body = [], {}
    page, skip = offset // per + 1, offset % per
    while len(rows) < limit:
        q = {**params, page_param: page}
        if per:
            q["per"] = per
        body = call(request, view, params=q, **kw)
        _gone(body)
        pg = body.get("pagination") or {}
        # views clamp past-end pages
        if pg.get("page", body.get("page", page)) != page:
            rows = []
            break
        chunk = body.get(key) or []
        rows += chunk[skip:]
        skip = 0
        if page >= pg.get("pages", body.get("pages", 1)) or not chunk:
            break
        page += 1
    return rows[:limit], body


def _total(body):
    pg = body.get("pagination") or {}
    for v in (pg.get("total"), body.get("total_rows"), body.get("total")):
        if isinstance(v, int):
            return v
    return None


def _flat_row(r):
    out = {k: r[k] for k in ("label", "url", "key") if r.get(k)}
    if r.get("id") is not None:
        out["id"] = r["id"]
    if r.get("priority"):
        out["priority"] = True
    cur, prev = r.get("cur"), r.get("prev")
    if isinstance(cur, dict):
        out.update({k: _num(v) for k, v in cur.items() if not isinstance(v, (dict, list))})
    if isinstance(prev, dict):
        out.update({f"{k}_prev": _num(v) for k, v in prev.items() if not isinstance(v, (dict, list))})
    return out


def _series_rows(body):
    buckets = body.get("buckets") or []
    series = body.get("series") or {}
    cur, prev = series.get("cur") or {}, series.get("prev")
    out = []
    for i, b in enumerate(buckets):
        r = {"date": b.get("start")}
        if b.get("end") and b["end"] != b.get("start"):
            r["end"] = b["end"]
        r.update({m: _num(v[i]) for m, v in cur.items() if i < len(v)})
        if prev:
            r.update({f"{m}_prev": _num(v[i]) for m, v in prev.items() if i < len(v)})
        out.append(r)
    return out


def _totals(t):
    out = {k: _num(v) for k, v in ((t or {}).get("cur") or {}).items() if not isinstance(v, (dict, list))}
    prev = (t or {}).get("prev")
    if isinstance(prev, dict):
        out.update({f"{k}_prev": _num(v) for k, v in prev.items() if not isinstance(v, (dict, list))})
    return out


def _clean(body, *extra):
    drop = {"source", "live", "section", "query", "chips", *extra}
    return {k: v for k, v in body.items() if k not in drop}


def _no_serp(rows):
    return [{k: v for k, v in r.items() if k != "serp"} if isinstance(r, dict) else r for r in rows]


def _resolve(source, name, domain, *args):
    path = reverse(NAMESPACE[source] + name, args=[domain, *args])
    return resolve(path[len(get_script_prefix()) - 1:])


def get_report(request, a):
    site = _site(request, a["domain"])
    source, report = a["source"], a["report"]
    if report not in REPORTS[source]:
        raise ToolError(f"{source} has no report {report}. Pick one of: {', '.join(REPORTS[source])}.")
    params = _state(a)
    out = {"domain": site.domain, "source": source, "report": report}
    if report in TABLES or report == "new":
        section = f"new_{a['kind']}" if report == "new" else report
        if a.get("sort"):
            metrics = engine.load(source).state.METRICS
            params["sm" if a["sort"] in metrics else "sort"] = a["sort"]
        m = _resolve(source, "expand", site.domain, section)
        found, body = _pager(request, m.func, params, "rows", a["limit"], a["offset"], **m.kwargs)
        return {**out, **_period(body), "total_rows": _total(body), "offset": a["offset"],
                "rows": [_flat_row(r) for r in found], "notes": _notes(body)}
    m = _resolve(source, report, site.domain)
    if report == "branded" and a.get("sort") in ("clicks", "impressions"):
        params["sm"] = a["sort"]
    body = call(request, m.func, params=params, **m.kwargs)
    _gone(body)
    if report == "chart":
        return {**out, **_period(body), "totals": _totals(body.get("totals")), "rows": _series_rows(body)}
    return {**_clean(body, "range", "compare"), **out, **_period(body)}


def get_comparison(request, a):
    site = _site(request, a["domain"])
    source = a["source"]
    params = _state(a)
    if a.get("filters_a"):
        params["f1"] = a["filters_a"]
    if a.get("filters_b"):
        params["f2"] = a["filters_b"]
    if a.get("metric"):
        params["sm"] = a["metric"]
    if a.get("limit"):
        params["limit"] = a["limit"]
    if a.get("split"):
        body = call(request, cmp.split, params=params, domain=site.domain, split=a["split"], source=source)
    else:
        body = call(request, cmp.summary, params=params, domain=site.domain, source=source)
    return {**_clean(body), "domain": site.domain, "source": source}


def get_site_scores(request, a):
    if a.get("domain"):
        site = _site(request, a["domain"])
        return {"sites": [{"domain": site.domain, **profiles.described(site), **score.for_site(site)}]}
    sites = list(sites_for(request.user).filter(active=True))
    found = score.for_sites(sites)
    rows = [{"domain": s.domain, **profiles.described(s), **found[s.pk]} for s in sites]
    rows.sort(key=lambda r: (r["now"] is None, r["now"] or 0, r["domain"]))
    return {"sites": rows, "total": len(rows)}


def get_sites_overview(request, a):
    params = _state(a)
    if a.get("source") and a["source"] != "google":
        params["source"] = a["source"]
    meta = call(request, ov.meta, params=params)
    cards = call(request, ov.cards, params=params)
    keep = ("source", "through", "earliest", "range", "compare", "state", "sources")
    return {"meta": {k: meta[k] for k in keep if k in meta}, **{k: v for k, v in cards.items() if k != "query"}}


def _low_value_groups(request, params, kw):
    # server pages split groups
    groups, body, page = [], {}, 1
    while page <= MAX_PAGES:
        body = call(request, opps_action.lowvalue, params={**params, "lp": page, "per": PER}, **kw)
        _gone(body)
        for g in body.get("groups") or []:
            last = groups[-1] if groups else None
            if last and (last.get("id"), last.get("name")) == (g.get("id"), g.get("name")):
                last["pages"] = last["pages"] + g["pages"]
            else:
                groups.append(dict(g))
        if page >= (body.get("pagination") or {}).get("pages", 1):
            break
        page += 1
    return groups, body


def get_opportunity_report(request, a):
    site = _site(request, a["domain"])
    report, params = a["report"], _state(a)
    limit, offset = a["limit"], a["offset"]
    kw = {"domain": site.domain}
    out = {"domain": site.domain, "report": report}
    if report == "decay_queries":
        if not a.get("url"):
            raise ToolError("decay_queries needs url, a full page URL.")
        params["url"] = a["url"]
        if limit + offset > DECAY_QUERIES_MAX:
            raise ToolError(f"decay_queries returns up to {DECAY_QUERIES_MAX} rows. Lower offset or limit.")
        body = call(request, opps_decay.queries, params={**params, "limit": limit + offset}, **kw)
        _gone(body)
        rows = (body.get("rows") or [])[offset:offset + limit]
        return {**_clean(body, "rows"), **out, "offset": offset, "rows": _no_serp(rows)}
    if report == "action_lowvalue":
        groups, body = _low_value_groups(request, params, kw)
        return {**_clean(body, "groups", "pagination"), **out, "total": len(groups), "offset": offset,
                "groups": groups[offset:offset + limit], "notes": _notes(body)}
    if report == "ctr" and a.get("dim"):
        params["dim"] = a["dim"]
    views = {"striking": (opps_striking.report, "rows", "page"), "cannibalization": (opps_cannibal.report, "rows", "page"),
             "decay": (opps_decay.table, "rows", "page"), "decay_heatmap": (opps_decay.heatmap, "rows", "hp"),
             "ctr": (opps_ctr.report, "rows", "page"), "no_clicks": (opps_noclicks.report, "rows", "page"),
             "hidden_gems": (opps_gems.report, "rows", "page"), "action": (opps_action.report, "items", "page"),
             "action_lowvalue": (opps_action.lowvalue, "groups", "lp")}
    view, key, page_param = views[report]
    found, body = _pager(request, view, params, key, limit, offset, page_param, **kw)
    return {**_clean(body, key, "pagination"), **out, "total": _total(body), "offset": offset,
            key: _no_serp(found), "notes": _notes(body)}


def get_indexing_report(request, a):
    site = _site(request, a["domain"])
    report = a["report"]
    kw = {"domain": site.domain}
    out = {"domain": site.domain, "report": report}
    params = {"range": a["range"]} if a.get("range") else {}
    if report == "summary":
        return {**out, **call(request, indexing.summary, **kw)}
    if report == "chart":
        return {**out, **call(request, indexing.chart, params=params, **kw)}
    if report == "history":
        if not a.get("url"):
            raise ToolError("history needs url, a full page URL.")
        return {**out, **call(request, indexing.history, params={"url": a["url"]}, **kw)}
    if report == "movements":
        params["critical"] = "1" if a["critical"] else "0"
        found, body = _pager(request, indexing.movements, params, "rows", a["limit"], a["offset"], per=100, **kw)
    else:
        if a.get("url"):
            params["q"] = a["url"]
        if a.get("status"):
            params["st"] = a["status"]
        found, body = _pager(request, indexing.pages, params, "rows", a["limit"], a["offset"], **kw)
    return {**_clean(body, "rows", "pagination"), **out, "total": _total(body), "offset": a["offset"],
            "rows": found}


def list_sitemaps(request, a):
    site = _site(request, a["domain"])
    return {"domain": site.domain, **call(request, indexing.sitemaps, domain=site.domain)}


def list_google_updates(request, a):
    if bool(a.get("start")) != bool(a.get("end")):
        raise ToolError("Send both start and end, or neither.")
    params = {k: a[k] for k in ("start", "end") if a.get(k)}
    out = {"updates": call(request, tracking.google_updates, params=params)["items"]}
    if a.get("domain"):
        site = _site(request, a["domain"])
        state = {"range": "custom", **params} if params else {}
        out["domain"] = site.domain
        out["markers"] = call(request, tracking.markers, params=state, domain=site.domain)
    return out


def _data(site, user):
    # raw errors are for admins
    runs = SyncRun.objects.filter(site=site)[:20] if is_admin(user) else ()
    ids = {"gsc_property": site.gsc_property, "bing_site_url": site.bing_site_url, "ga4_property": site.ga4_property}
    return {"name": site.name, "domain": site.domain, **profiles.described(site), "active": site.active,
            "connected": {"google": bool(site.gsc_property), "bing": bool(site.bing_site_url), "ga4": bool(site.ga4_property)},
            # the owner's account, not theirs
            **(ids if owns_site(user, site) else {}),
            "sync_runs": [{"source": r.source, "dataset": r.dataset, "started": r.started, "finished": r.finished,
                           "start_date": r.start_date, "end_date": r.end_date, "rows": r.rows, "ok": r.ok,
                           "error": r.error} for r in runs]}


def get_site_settings(request, a):
    from ..notify import api as notify
    from ..share import api as share

    site = _site(request, a["domain"])
    kw = {"domain": site.domain}
    want = a.get("sections") or list(SETTING_SECTIONS)
    reads = {"brand": lambda: call(request, crud.brand, **kw),
             "tracking": lambda: call(request, tracking.settings_view, **kw),
             "indexing": lambda: call(request, indexing.settings_view, **kw),
             "alerts": lambda: call(request, notify.alert_settings, **kw),
             "sharing": lambda: call(request, share.link, **kw),
             "data": lambda: _data(site, request.user)}
    return {"domain": site.domain, **{s: reads[s]() for s in SETTING_SECTIONS if s in want}}


def preview_rules(request, a):
    site = _site(request, a["domain"])
    data = {"kind": a["kind"].removesuffix("s"), "rules": a["rules"]}
    return {"domain": site.domain, **call(request, crud.preview_view, "POST", data=data, domain=site.domain)}


def list_saved_filters(request, a):
    params = {}
    if a.get("domain"):
        params["site"] = _site(request, a["domain"]).domain
    return call(request, crud.saved_filters, params=params)


def list_alert_events(request, a):
    from ..notify import api as notify

    site = _site(request, a["domain"])
    return {"domain": site.domain, **call(request, notify.alert_events, params={"page": a["page"]},
                                          domain=site.domain)}


def get_email_prefs(request, a):
    from ..notify import api as notify

    out = call(request, notify.email_prefs)
    # other users' emails stay out
    out.pop("users", None)
    return out


def list_ai_runs(request, a):
    from ..ai import api as ai

    site = _site(request, a["domain"])
    return {"domain": site.domain, **call(request, ai.runs, domain=site.domain)}


def get_ai_run(request, a):
    from ..ai import api as ai

    site = _site(request, a["domain"])
    return {"domain": site.domain, **call(request, ai.run, domain=site.domain, pk=a["run_id"])}


def list_setup_sites(request, a):
    from ..ai import api as ai

    body = call(request, ai.setup_sites)
    return {"sites": [{"domain": s["domain"], "name": s["name"]} for s in body["sites"]], "empty": body["empty"],
            "setup": body["setup"]}


SOURCE = E("Data source tab.", SOURCES, "google")
SORT_ANY = S("Sort column: label, change or a metric such as clicks, impressions, ctr, position or sessions.")
SUB = {"limit": LIMIT, "offset": OFFSET}

def get_clarity_report(request, a):
    site = _site(request, a["domain"])
    params = {k: a.get(k) for k in ("range", "start", "end")}
    body = call(request, clarity.report_view, params=params, domain=site.domain)
    body.pop("can_manage", None)
    for name in ("pages", "devices", "countries", "sources"):
        body[name]["rows"] = body[name]["rows"][:a["limit"]]
    return body


TOOLS = {
    "get_report": T(
        "One section of the Google, Bing or GA4 tab as rows or chart data, with paging. report picks the section; "
        "each source has its own set.",
        {"domain": DOMAIN, "source": SOURCE, "report": E("Section.", ALL_REPORTS), **PERIOD, "filters": FILTERS,
         "kind": E("For report new: new queries or new pages.", ("queries", "pages"), "queries"),
         "sort": SORT_ANY, **SUB},
        get_report, required=("domain", "report")),
    "get_comparison": T(
        "Compare two sets of filters on one site, side by side: totals, or rows split by query, page, country, "
        "device or source. filters_a and filters_b are the two sides.",
        {"domain": DOMAIN, "source": SOURCE, **PERIOD, "filters": FILTERS,
         "filters_a": A("Filters for side A, same forms as filters."),
         "filters_b": A("Filters for side B, same forms as filters."),
         "split": S("Split rows by this: queries, pages, countries, devices or sources. Totals when left out."),
         "metric": S("Metric to rank split rows by, for example clicks or sessions."),
         "limit": I("Rows per split.", 10, 1, 500)},
        get_comparison),
    "get_sites_overview": T(
        "The Sites overview: one card per site with totals for the period and the comparison period. Google cards also "
        "have score, see get_site_scores.",
        {**PERIOD, "source": SOURCE}, get_sites_overview, required=()),
    "get_site_scores": T(
        "How each site does against its own best, from 0 to 100, lowest first, and its trend: growing, steady or "
        "falling. Counts daily Google clicks. before is the score 28 days earlier, starred counts only starred page "
        "groups, and reason says why there is no score. With domain it also has the four lengths of time behind the "
        "score: clicks now, the best level the site has held, and the percent of it.",
        {"domain": S("Site domain. Leave out for all sites.")}, get_site_scores, required=()),
    "get_clarity_report": T(
        "Microsoft Clarity for one site: sessions, rage clicks, dead clicks, quick backs, scroll depth, time on "
        "site and errors, by day, page, device, country and source. Stored daily since Clarity was connected.",
        {"domain": DOMAIN, "range": PERIOD["range"], "start": PERIOD["start"], "end": PERIOD["end"],
         "limit": I("Rows per table.", 10, 1, 50)}, get_clarity_report),
    "get_opportunity_report": T(
        "Full rows from one Opportunities report: striking distance, cannibalization, content decay (table, "
        "heatmap or the queries behind one page), CTR below benchmark, no_clicks (queries with impressions but no "
        "clicks, and what to change), hidden_gems (queries that gain impressions and that no page is made for), the "
        "action plan or low value pages.",
        {"domain": DOMAIN, "report": E("Report.", OPP_REPORTS), **PERIOD,
         "url": S("Full page URL. Needed for decay_queries."),
         "dim": E("ctr only: queries or pages.", ("queries", "pages")), **SUB},
        get_opportunity_report, required=("domain", "report")),
    "get_indexing_report": T(
        "Indexing data for a site: summary, daily chart, per page status, status movements or one page's check "
        "history.",
        {"domain": DOMAIN, "report": E("Report.", INDEX_REPORTS), "range": E("Range for chart and movements.",
                                                                             INDEX_RANGES, "28d"),
         "url": S("For history a full page URL. For pages, part of a URL to search for."),
         "status": S("Pages only: a status, not_indexed or pending."),
         "critical": B("movements only: just the moves that matter (indexed to not indexed and back).", True),
         **SUB},
        get_indexing_report, required=("domain", "report")),
    "list_sitemaps": T("Sitemaps Rank by Data reads for the site's index checks.", {"domain": DOMAIN},
                       list_sitemaps),
    "list_google_updates": T(
        "Google algorithm updates in a period. With a domain it also returns the markers drawn "
        "on that site's chart.",
        {"domain": S("Site domain from get_sites. Adds the chart markers."), "start": PERIOD["start"],
         "end": PERIOD["end"]},
        list_google_updates, required=()),
    "get_site_settings": T(
        "Settings for one site: brand, tracking window, index checks, alerts, share link and data (sources, "
        "active and the last 20 syncs). All sections when sections is left out.",
        {"domain": DOMAIN, "sections": A("Which sections.", E("Section", SETTING_SECTIONS))}, get_site_settings),
    "preview_rules": T(
        "Count and sample the queries or pages that content group or topic cluster rules would match. Nothing is "
        "saved.",
        {"domain": DOMAIN, "kind": E("What the rules are for.", ("groups", "clusters")), "rules": RULES},
        preview_rules, required=("domain", "kind", "rules")),
    "list_saved_filters": T(
        "Your saved filters, for all sites or one. Each has the filter strings that filters accepts.",
        {"domain": S("Site domain. Includes filters for all sites too.")}, list_saved_filters, required=()),
    "list_alert_events": T("Drop alerts that fired for the site, newest first.",
                           {"domain": DOMAIN, "page": I("Page number.", 1, 1, 100000)}, list_alert_events),
    "get_email_prefs": T("Your email settings: which emails you get.", {}, get_email_prefs, required=()),
    "list_ai_runs": T("Recent AI setup runs for a site and whether one is running.", {"domain": DOMAIN},
                      list_ai_runs),
    "get_ai_run": T("One AI setup run with its suggested output.", {"domain": DOMAIN, "run_id": I("Run id.")},
                    get_ai_run, required=("domain", "run_id")),
    "list_setup_sites": T("Sites with data that AI setup can run on, and sites still empty.", {},
                          list_setup_sites, required=()),
}

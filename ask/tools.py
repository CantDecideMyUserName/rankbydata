import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.core.serializers.json import DjangoJSONEncoder
from django.utils import timezone

from competitors import feed
from tracker.api import views as V
from tracker.api.common import BadInput
from tracker.mcp import tools as mcp
from tracker.mcp import tools_keywords as keywords
from tracker.mcp import tools_reports as reports
from tracker.mcp.tools import A, E, I, S, ToolError

from .links import page
from .scrub import hide_emails

MAX_ROWS = 25
MAX_CHARS = 14000
MAX_STR = 300
NESTED = 3
FILTER = re.compile(
    r"(query|page):(contains|not_contains|equals|not_equals):.{1,200}|country:(include|exclude):[a-z,]{3,80}"
    r"|device:(include|exclude):[A-Z,]{3,40}|brand:(only|exclude)|(cluster|group):\d{1,12}|priority|pos:top\d{1,3}")
# links and view state, not facts
DROP = {"key", "filter", "serp", "inspect_url", "benchmark", "curve", "points", "params", "sort", "dir", "query",
        "source_urls", "report", "chips", "note_id", "rich_results", "better", "branded", "tracked",
        "buckets", "prev_buckets", "series", "assistants", "connection", "unavailable", "week_start", "bucket",
        "confidence", "score"}
PERIOD = {
    "range": E("Date range ending on the last day of data.", mcp.RANGES, "28d"),
    "start": S("First day, YYYY-MM-DD. Send with end, in place of range.", pattern=r"^\d{4}-\d{2}-\d{2}$"),
    "end": S("Last day, YYYY-MM-DD. Send with start.", pattern=r"^\d{4}-\d{2}-\d{2}$"),
    "compare": E("What to compare with: the period before, the same days last year, or off.", ("prev", "yoy", "off"),
                 "prev"),
}
FILTERS = A("Filters, all must match. Forms: query:contains:x, query:equals:x, page:contains:/blog/, "
            "page:equals:https://example.com/a, country:include:gbr, device:include:MOBILE, brand:only, "
            "brand:exclude, pos:top10.")
TYPE = E(f"web: all Google Search. ai: only {mcp.AI_ANSWERS} ai_disc: only {mcp.AI_DISCOVER}", ("web", "ai", "ai_disc"), "web")
LIMIT = I("Rows to return.", 10, 1, MAX_ROWS)
ORDER = E("clicks: most clicks. impressions: most seen. lost: biggest falls in clicks. gained: biggest rises. "
          "new: not seen in the period before.", ("clicks", "impressions", "lost", "gained", "new"), "clicks")


@dataclass
class Tool:
    name: str
    status: str
    description: str
    props: dict
    fn: object
    source: str = ""
    required: tuple = ()

    @property
    def spec(self):
        return {"name": self.name, "description": self.description, "schema": mcp.schema(self.props, self.required)}


def _filters(a):
    out = a.get("filters") or []
    for f in out:
        if not FILTER.fullmatch(f):
            raise ToolError(f"Unknown filter {f[:80]}. Use one of the forms in the description.")
    return out


def _span(a):
    if a.get("start") and a.get("end"):
        try:
            return (date.fromisoformat(a["end"]) - date.fromisoformat(a["start"])).days + 1
        except ValueError:
            raise ToolError("Dates must be real days, like 2026-11-23.") from None
    return {"1d": 1, "7d": 7, "14d": 14, "28d": 28, "lw": 7, "tm": 31, "lm": 31}.get(a.get("range"), 92)


def _interval(a):
    days = _span(a)
    return "day" if days <= 45 else "week" if days <= 200 else "month"


def _args(site, a, **extra):
    return {**{k: a.get(k) for k in ("range", "start", "end", "compare")}, "domain": site.domain,
            "search_type": a.get("type"), "filters": _filters(a), **extra}


def _google(a):
    return "google", {"ai": "Google AI answers", "ai_disc": "AI in Discover"}.get(a["type"], "Performance")


def performance(request, site, a):
    split = a["split"]
    group = {"day": "date", "topic": "topic_cluster", "section": "content_group"}.get(split, split)
    out = mcp.get_search_traffic(request, _args(
        site, a, group_by="none" if split == "brand" else group, limit=a["limit"], sort="clicks",
        granularity=_interval(a) if split == "day" else None, branded="split" if split == "brand" else None))
    slug, label = ("topics", "Topics") if split in ("topic", "section") and a["type"] == "web" else _google(a)
    return out, [page(site, slug, label, out, a["compare"], _filters(a), a["type"])]


def _table(request, site, a, source, what, metric="clicks"):
    params = mcp._state(_args(site, a))
    if a.get("search"):
        params["search"] = a["search"]
    section, order = what, a.get("order")
    if order == "new":
        section = f"new_{what}"
    elif order in ("lost", "gained"):
        # by clicks, the app's own list goes by percent
        params |= {"tab": "decaying", "dir": "asc"} if order == "lost" else {"tab": "growing", "dir": "desc"}
        params |= {"sort": "change", "chg": "abs"}
    elif order == "impressions":
        metric = "impressions"
    body = mcp.call(request, V.expand, params={**params, "sm": metric, "per": a["limit"]}, domain=site.domain,
                    section=section, source=source)
    mcp._gone(body)
    return {**mcp._period(body), "total_rows": body.get("total_rows"), "notes": mcp._notes(body),
            "rows": [reports._flat_row(r) for r in (body.get("rows") or [])[:a["limit"]]]}


def top(request, site, a):
    out = _table(request, site, a, "google", a["what"])
    return out, [page(site, *_google(a), out, a["compare"], _filters(a), a["type"])]


OPPS = {
    "close": ("striking", "opportunities/close", "Close to the top"),
    "competing": ("cannibalization", "opportunities/competing", "Competing pages"),
    "losing": ("decay", "opportunities/losing", "Losing clicks"),
    "ctr": ("ctr", "opportunities/ctr", "Low CTR"),
    "plan": ("action", "today", "What to do next"),
}


def opportunities(request, site, a):
    report, slug, label = OPPS[a["kind"]]
    out = reports.get_opportunity_report(request, _args(site, a, report=report, limit=a["limit"], offset=0))
    if a["kind"] == "plan":
        out["this_week"] = (out.pop("week", None) or [])[:a["limit"]]
        out.pop("items", None)
    return out, [page(site, slug, label, out, a["compare"], _filters(a))]


def indexing(request, site, a):
    base = {"domain": site.domain, "critical": True, "limit": a["limit"], "offset": 0}
    if a.get("url"):
        out = reports.get_indexing_report(request, {**base, "report": "pages", "url": a["url"]})
        return out, [page(site, "indexing", "Indexing")]
    out = {"summary": reports.get_indexing_report(request, {**base, "report": "summary"})}
    if out["summary"].get("enabled"):
        rows = reports.get_indexing_report(request, {**base, "report": "pages", "status": "not_indexed"})
        moves = reports.get_indexing_report(request, {**base, "report": "movements", "range": "28d"})
        out["not_indexed"] = {"total": rows["total"], "rows": rows["rows"]}
        out["changes_last_28_days"] = {"total": moves["total"], "rows": moves["rows"]}
    else:
        out["note"] = "Index checks are off for this site."
    return out, [page(site, "indexing", "Indexing")]


def competitors(request, site, a):
    who = keywords.guard(keywords.list_competitors)(request, {"domain": site.domain})
    out = {"competitors": [{k: c.get(k) for k in ("name", "domain", "own_site", "active", "pages_checked",
                                                  "check_status")} | {"last_check": (c.get("last_check") or {}).get("finished")}
                           for c in who["competitors"]]}
    if not out["competitors"]:
        out["note"] = "No competitors are being watched for this site."
        return out, [page(site, "competitors", "Competitors")]
    found = keywords.guard(keywords.list_competitor_changes)(request, {
        "domain": site.domain, "status": "all", "date": a["days"], "type": a["type"], "limit": a["limit"], "offset": 0})
    out.update(total=found["total"], changes=found["changes"])
    return out, [page(site, "competitors", "Competitors")]


def bing(request, site, a):
    if not site.bing_site_url:
        raise ToolError("Bing is not connected for this site.")
    if a["what"] == "totals":
        out = reports.get_report(request, _args(site, a, source="bing", report="chart", granularity=_interval(a)))
    else:
        out = _table(request, site, a, "bing", a["what"])
    return out, [page(site, "bing", "Bing", out, a["compare"], _filters(a))]


def analytics(request, site, a):
    if not site.ga4_property:
        raise ToolError("Google Analytics is not connected for this site.")
    what = a["what"]
    if what == "totals":
        out = reports.get_report(request, _args(site, a, source="ga4", report="chart", granularity=_interval(a)))
    elif what == "ai_assistants":
        out = reports.get_report(request, _args(site, a, source="ga4", report="ai"))
    else:
        out = _table(request, site, a, "ga4", {"not_found": "notfound"}.get(what, what),
                     "event_count" if what == "events" else "sessions")
    slug, label = ("ai-traffic", "AI traffic") if what == "ai_assistants" else ("analytics", "Analytics")
    return out, [page(site, slug, label, out, a["compare"], _filters(a))]


def clarity(request, site, a):
    out = reports.get_clarity_report(request, {**{k: a.get(k) for k in ("range", "start", "end")},
                                               "domain": site.domain, "limit": a["limit"]})
    if not out.get("has_data"):
        out = {"note": "Clarity is not connected for this site, or has no data for these days yet."}
    return out, [page(site, "clarity", "Clarity", out)]


def timeline(request, site, a):
    today = timezone.localdate()
    span = {"start": a.get("start"), "end": a.get("end")}
    if not any(span.values()):
        span = {"start": (today - timedelta(days=90)).isoformat(), "end": today.isoformat()}
    out = mcp.get_site_timeline(request, {"domain": site.domain, "kinds": a.get("kinds"), "limit": a["limit"], **span})
    return out, [page(site, "notes", "Notes and Google updates", out)]


TOOLS = {t.name: t for t in (
    Tool("get_performance", "Reading Google clicks",
         "Google Search clicks, impressions, CTR and average position for the site, with the period before next to "
         "it. Start here for any question about traffic. split adds rows by day, country, device, topic, site "
         "section, or brand and non brand searches. With type ai, what Google's AI answers brought, with type ai_disc "
         "what AI in Discover brought.",
         {**PERIOD, "type": TYPE, "filters": FILTERS, "limit": I("Rows to return when split is set.", 10, 1, 200),
          "split": E("Rows to add.", ("none", "day", "country", "device", "topic", "section", "brand"), "none")},
         performance, "Google Search"),
    Tool("get_top", "Reading searches and pages",
         "Google searches or pages, ranked. Use order lost to find what caused a fall and gained for a rise.",
         {"what": E("What to list.", ("queries", "pages"), "queries"), "order": ORDER, **PERIOD, "type": TYPE,
          "filters": FILTERS, "search": S("Only rows that contain this text.", maxLength=100), "limit": LIMIT}, top, "Google Search"),
    Tool("get_opportunities", "Checking what to fix",
         "What can be improved. plan: this week's to do list across all kinds, best first. close: searches ranking "
         "just below the top. competing: searches where several pages of the site compete. losing: pages losing "
         "clicks, its last and before windows are two months each. ctr: high rankings with few clicks. A search's position "
         "is the average over all its pages, the position of each page is inside pages.",
         {"kind": E("Which list.", tuple(OPPS), "plan"), **PERIOD, "filters": FILTERS, "limit": LIMIT}, opportunities, "Google Search"),
    Tool("get_indexing", "Checking indexing",
         "How many pages Google has indexed, pages it has not, and pages that changed in the last 28 days. With url, "
         "the status of pages whose address contains it.",
         {"url": S("Part of a page address.", maxLength=300), "limit": LIMIT}, indexing),
    Tool("get_competitor_changes", "Reading competitor changes",
         "The competitors watched for this site and what they changed on their pages.",
         {"days": E("How many days back.", [k for k, _ in feed.DATE_CHOICES], "30"),
          "type": E("Kind of change.", [k for k, _ in feed.TYPE_CHOICES], "all"), "limit": LIMIT}, competitors),
    Tool("get_bing", "Reading Bing data", "Bing clicks and impressions: totals over time, or ranked searches or pages.",
         {"what": E("What to read.", ("totals", "queries", "pages"), "totals"), "order": ORDER, **PERIOD,
          "limit": LIMIT}, bing, "Bing"),
    Tool("get_analytics", "Reading Google Analytics",
         "Google Analytics visits: totals over time, or rows by page, source, country, device, key event, AI "
         "assistant such as ChatGPT, or pages that were not found.",
         {"what": E("What to read.", ("totals", "pages", "sources", "countries", "devices", "events", "ai_assistants",
                                      "not_found"), "totals"),
          "order": E("sessions: most visits. lost: biggest falls. gained: biggest rises.",
                     ("sessions", "lost", "gained"), "sessions"), **PERIOD, "limit": LIMIT}, analytics, "Google Analytics"),
    Tool("get_clarity", "Reading Clarity data",
         "Microsoft Clarity: sessions, rage clicks, dead clicks, scroll depth and time on site, by page, device, "
         "country and source.",
         {k: PERIOD[k] for k in ("range", "start", "end")} | {"limit": LIMIT}, clarity, "Clarity"),
    Tool("get_timeline", "Reading notes and Google updates",
         "Dated events that can explain a change: Google updates, notes people wrote, page changes the app saw, and pages "
         "that gained or lost internal links. "
         "The last 90 days when no dates are sent.",
         {"start": PERIOD["start"], "end": PERIOD["end"], "limit": LIMIT,
          "kinds": A("Which events. All when left out.", E("Kind", tuple(mcp.TIMELINE_KINDS)))}, timeline),
)}


def specs():
    return [t.spec for t in TOOLS.values()]


def _slim(value, depth=0):
    if isinstance(value, dict):
        return {k: _slim(v, depth + 1) for k, v in value.items() if k not in DROP and v not in (None, "", [], {})}
    if isinstance(value, (list, tuple)):
        # rows sit near the top
        return [_slim(v, depth + 1) for v in (value if depth < 3 else value[:NESTED])]
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, (datetime, date)):
        return value.isoformat()[:10]
    if isinstance(value, str):
        value = hide_emails(value)
        return value[:MAX_STR] + "..." if len(value) > MAX_STR else value
    return value


def _dump(value):
    return json.dumps(value, cls=DjangoJSONEncoder, ensure_ascii=False, separators=(",", ":"))


def _lists(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from _lists(v)
    elif isinstance(value, list):
        yield value
        for v in value:
            yield from _lists(v)


def _fit(data):
    text = _dump(data)
    while len(text) > MAX_CHARS:
        longest = max(_lists(data), key=lambda v: len(_dump(v)), default=[])
        if len(longest) < 2:
            return _dump({"error": "Too much data. Ask for fewer rows or a shorter period."}), False
        del longest[(len(longest) + 1) // 2:]
        data["cut"] = "Some rows were left out."
        text = _dump(data)
    return text, True


def run(request, site, name, args):
    # returns text, sources, ok
    tool = TOOLS.get(name)
    try:
        if tool is None:
            raise ToolError("There is no such tool.")
        if args is None:
            raise ToolError("The arguments were not valid JSON.")
        clean = mcp.check(tool.spec["schema"], args)
        if any(isinstance(v, str) and len(v) > MAX_STR for v in clean.values()):
            raise ToolError("An argument is too long.")
        data, sources = tool.fn(request, site, clean)
    except (ToolError, BadInput) as e:
        return _dump({"error": str(e)[:MAX_STR]}), [], False
    text, ok = _fit({"tool": name, "data": _slim(data)})
    return text, sources, ok

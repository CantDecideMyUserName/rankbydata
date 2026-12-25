import re
from datetime import timedelta
from urllib.parse import urlsplit

from django.db.models import Max, Q, Sum

from competitors.models import Competitor, LinkTarget, MonitoredPage
from tracker.analytics.ga4.filters import AI_RE
from tracker.models import Ga4NotFoundDay, Ga4SourceDay, IndexPage

from . import asks, providers, saved, shapes, site
from .models import DataResult

BROKEN, MOVED = "broken", "moved"
FETCH = {"NOT_FOUND": (404, "Not found (404)"), "SOFT_404": (404, "Looks empty to Google"), "SERVER_ERROR": (500, "Server error"),
         "REDIRECT_ERROR": (None, "Redirects in a circle"), "BLOCKED_4XX": (None, "Refused Google")}
STATUS = {404: "Not found (404)", 410: "Gone (410)"}
GOOGLE_MOVED = "Page with redirect"
SEARCH = re.compile(r"(^|\.)(google|bing|yahoo|duckduckgo|ecosia|brave|yandex|baidu|startpage|qwant|aol|ask|search|privacywall)\.")
# phone and link addresses of one site
FRONT = re.compile(r"^(l|lm|m|mobile|out)\.(?=[^.]+\.)")
AI = re.compile(AI_RE, re.IGNORECASE)
DAYS = 90
SHOWN = 50
FROM = 5


# one name for a page's addresses
def key(url):
    try:
        p = urlsplit(url if "://" in url else f"https://{url}")
        host = (p.hostname or "").removeprefix("www.")
    except ValueError:
        return url
    return f"{host}{p.path or '/'}{'?' + p.query if p.query else ''}"


def _state(status, to="", why=""):
    if to:
        return {"state": MOVED, "status": status, "to": to, "why": "Moved"}
    return {"state": BROKEN, "status": status, "to": "", "why": why or STATUS.get(status) or (
        f"Server error ({status})" if (status or 0) >= 500 else f"Answers {status}" if status else "Not found")}


# our broken and moved pages
def page_states(where):
    out = {}
    for url, fetched, cover in IndexPage.objects.filter(site=where, active=True).filter(
            Q(latest__page_fetch_state__in=FETCH) | Q(latest__coverage_state=GOOGLE_MOVED)).values_list(
            "url", "latest__page_fetch_state", "latest__coverage_state"):
        out[key(url)] = {"url": url, **(_state(*FETCH[fetched][:1], why=FETCH[fetched][1]) if fetched in FETCH else
                                        {"state": MOVED, "status": None, "to": "", "why": "Moved"})}
    own = Competitor.objects.filter(site=where, is_own_site=True).first()
    if own is None:
        return out
    links = LinkTarget.objects.filter(competitor=own, internal=True, ignored=False,
                                      state__in=(LinkTarget.BROKEN, LinkTarget.REDIRECT))
    for url, status, to in links.values_list("url", "status", "redirect_to"):
        out[key(url)] = {"url": url, **_state(status, to)}
    pages = MonitoredPage.objects.filter(competitor=own, is_file=False)
    for url, status, to in pages.values_list("url", "last_status", "last_redirect_to"):
        if to or (status or 0) >= 400:
            out[key(url)] = {"url": url, **_state(status, to)}
        elif status and status < 300:
            # our own look is newer
            out.pop(key(url), None)
    return out


def _host(url):
    return (urlsplit(url).hostname or "").removeprefix("www.")


# links that arrive nowhere, by page
def to_fix(where, rows, known=None):
    known, pages, seen = page_states(where) if known is None else known, {}, set()
    for r in rows:
        at = key(r["to"])
        if (r["from"], at) in seen or r["lost"]:
            continue
        seen.add((r["from"], at))
        state = known.get(at)
        if state is None and (r["status"] or 0) >= 400:
            state = _state(r["status"])
        if state is None:
            continue
        page = pages.setdefault(at, {"url": r["to"], "state": state["state"], "why": state["why"], "to": state["to"], "links": 0,
                                     "score": None, "sites": set(), "from": []})
        page["links"] += 1
        page["sites"].add(_host(r["from"]))
        if r["score"] is not None:
            page["score"] = max(page["score"] or 0, r["score"])
        page["from"].append({"url": r["from"], "title": r["title"], "score": r["score"]})
    out = []
    for p in pages.values():
        p["from"].sort(key=lambda f: -(f["score"] or 0))
        out.append({**p, "sites": len(p["sites"]), "from": p["from"][:FROM]})
    return sorted(out, key=lambda p: (p["state"] != BROKEN, -p["sites"], -p["links"], p["url"]))


def _tool(where, slug):
    rows = DataResult.objects.filter(site=where, job="backlinks", ask__domain=where.domain).order_by("-got")
    tools = list(rows.values_list("tool", flat=True)[:100])
    return slug if slug in tools else tools[0] if tools else None


def _parts(where, tool):
    return {p: row for p in shapes.PARTS if (row := saved.find(where, "backlinks", {"domain": where.domain, "part": p}, tool, only=True))}


def _name(slug):
    cls = providers.tools().get(slug)
    return cls.name if cls else slug


def _own(where, known):
    # what is known without a key
    last = Ga4SourceDay.objects.filter(site=where).aggregate(m=Max("date"))["m"]
    out = {"analytics": bool(where.ga4_property), "referrals": [], "lost": [],
           "pages": sorted(known.values(), key=lambda p: (p["state"] != BROKEN, p["url"]))[:SHOWN]}
    if last is None:
        return out
    start, before = last - timedelta(days=DAYS - 1), last - timedelta(days=2 * DAYS - 1)
    rows = Ga4SourceDay.objects.filter(site=where, medium="referral", date__gte=before)
    sites = {}
    for r in rows.values("source").annotate(now=Sum("sessions", filter=Q(date__gte=start)), old=Sum("sessions", filter=Q(date__lt=start)),
                                            last=Max("date")).order_by("source"):
        name = FRONT.sub("", shapes.host(r["source"]))
        if "." in name and not SEARCH.search(name) and not AI.search(name) and not shapes.ours(name, where.domain):
            one = sites.setdefault(name, {"site": name, "visits": 0, "before": 0, "last": ""})
            one.update(visits=one["visits"] + (r["now"] or 0), before=one["before"] + (r["old"] or 0),
                       last=max(one["last"], r["last"].isoformat()))
    out["referrals"] = sorted((r for r in sites.values() if r["visits"]), key=lambda r: (-r["visits"], r["site"]))[:SHOWN]
    lost = Ga4NotFoundDay.objects.filter(site=where, date__gte=start).exclude(source_medium__startswith="(")
    out["lost"] = [{"path": r["page_path"], "from": r["source_medium"].split(" / ")[0], "visits": r["n"]} for r in
                   lost.values("page_path", "source_medium").annotate(n=Sum("sessions")).order_by("-n", "page_path")[:SHOWN]]
    return out


def board(user, where):
    state = site.state(user, where, "backlinks", "authority")
    chosen = state["tools"]["backlinks"]
    tool = _tool(where, chosen and chosen["slug"])
    parts, known = _parts(where, tool) if tool else {}, page_states(where)
    totals = (parts["summary"].data["totals"] if "summary" in parts else None) or {}
    score = None
    if totals.get("score") is not None:
        score = {"score": totals["score"], "max": totals["score_max"], "name": totals["score_name"], "link": ""}
    better = state["tools"]["authority"]
    row = saved.find(where, "authority", {"domain": where.domain}, better and better["slug"])
    if row and (score is None or better and row.tool == better["slug"]):
        score = {**row.data, "got": row.got.isoformat()}
    linked = [r for p in ("broken", "links", "new") if p in parts for r in parts[p].data["links"]]
    return {"keys": state, "tool": _name(tool) if tool else None, "score": score, "totals": totals or None,
            "got": max((r.got for r in parts.values()), default=None), "trend": parts["trend"].data["trend"] if "trend" in parts else [],
            "parts": {p: {"rows": len(next(v for k, v in r.data.items() if k != "total") or []), "total": r.data["total"],
                          "got": r.got.isoformat()} for p, r in parts.items() if p not in ("summary", "trend")},
            "fix": to_fix(where, linked, known), "own": _own(where, known)}


def rows(user, where, part):
    asks.pick(part, shapes.PARTS, "Pick a list.", "links")
    chosen = site.state(user, where, "backlinks")["tools"]["backlinks"]
    tool = _tool(where, chosen and chosen["slug"])
    row = saved.find(where, "backlinks", {"domain": where.domain, "part": part}, tool, only=True) if tool else None
    if row is None:
        return {"rows": [], "total": None}
    known, out = page_states(where), row.data[shapes.PARTS[part]]
    if shapes.PARTS[part] == "links":
        for r in out:
            state = known.get(key(r["to"]))
            r["page"] = state["why"] if state else STATUS.get(r["status"], "")
    return {"rows": out, "total": row.data["total"], "got": row.got.isoformat()}

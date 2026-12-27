from competitors import actions as ca
from competitors import feed
from competitors.models import Change, ExclusionRule
from competitors.review import build_fields, status_rows

from .. import keyword_actions as ka
from ..access import sites_for
from ..api.common import BadInput
from ..models import Keyword
from .tools import A, B, DOMAIN, E, I, S, T, ToolError, _num, _site

SOURCES = ("google", "bing")
SCOPES = ("all", "prefixes")
KINDS = ("url", "selector")
CID = I("Competitor id from list_competitors.", lo=1)
CHANGE = I("Change id from list_competitor_changes.", lo=1)
SECTIONS = A("Paths to check when scope is prefixes, like /blog/.")
RUN_KEYS = ("id", "source", "baseline", "pages_found", "pages_checked", "pages_failed", "partial", "capped", "note")


def guard(fn):
    def wrapped(request, a):
        try:
            return fn(request, a)
        except BadInput as e:
            raise ToolError(str(e)) from None

    return wrapped


def _group(site, a):
    return ka.resolve_group(site, a.get("group_id")) if a.get("group_id") else None


def _kw(k):
    return {"id": k.pk, "keyword": k.text, "volume": k.volume,
            "group": {"id": k.group_id, "name": k.group.name} if k.group_id else None}


def _grp(g):
    return {"id": g.pk, "name": g.name, "priority": g.priority}


def get_keyword_detail(request, a):
    site = _site(request, a["domain"])
    d = ka.keyword_detail(site, a["source"], a["query"])
    hist = d["hist"]
    weeks = []
    for start, cur, prev in d["weeks"][:a["weeks"]]:
        weeks.append({"week_start": start,
                      "position": _num(cur.position if cur else None, 1), "clicks": cur.clicks if cur else None,
                      "impressions": cur.impressions if cur else None,
                      "position_last_year": _num(prev.position if prev else None, 1),
                      "clicks_last_year": prev.clicks if prev else None,
                      "impressions_last_year": prev.impressions if prev else None})
    out = {"query": d["query"], "source": a["source"], "tracked": _kw(d["keyword"]) if d["keyword"] else None,
           "weeks": weeks}
    if hist is None:
        out["note"] = "No data yet for this source."
    return out


def list_tracked_keywords(request, a):
    site = _site(request, a["domain"])
    return {"keywords": [_kw(k) for k in ka.keyword_rows(site)],
            "groups": [{**_grp(g), "keywords": g.n} for g in ka.group_rows(site)],
            "ungrouped": Keyword.objects.filter(site=site, group__isnull=True).count()}


def list_keyword_suggestions(request, a):
    site = _site(request, a["domain"])
    rows = ka.suggestions(site, a["limit"])
    return {"suggestions": [{"query": q, "clicks": s.clicks, "impressions": s.impressions,
                             "position": _num(s.position, 1)} for q, s in rows]}


def add_tracked_keywords(request, a):
    site = _site(request, a["domain"])
    if not a["keywords"]:
        raise ToolError("Send at least one keyword.")
    added = ka.add_keywords(site, "\n".join(a["keywords"]), _group(site, a))
    return {"added": added, "tracked": Keyword.objects.filter(site=site).count()}


def move_tracked_keywords(request, a):
    site = _site(request, a["domain"])
    return {"moved": ka.move_keywords(site, a["ids"], _group(site, a))}


def delete_tracked_keywords(request, a):
    site = _site(request, a["domain"])
    return {"removed": ka.delete_keywords(site, a["ids"])}


def set_keyword_volume(request, a):
    site = _site(request, a["domain"])
    return {"keyword": _kw(ka.set_volume(site, a["id"], a.get("volume")))}


def create_keyword_group(request, a):
    site = _site(request, a["domain"])
    return {"group": _grp(ka.add_group(site, a["name"], a.get("priority")))}


def update_keyword_group(request, a):
    site = _site(request, a["domain"])
    if a.get("name") is None and a.get("priority") is None:
        raise ToolError("Send a name, a priority, or both.")
    return {"group": _grp(ka.update_group(site, a["id"], a.get("name"), a.get("priority")))}


def delete_keyword_group(request, a):
    site = _site(request, a["domain"])
    ka.delete_group(site, a["id"])
    return {"deleted": True, "note": "Its keywords are kept with no group."}


def accept_keyword_suggestions(request, a):
    site = _site(request, a["domain"])
    return {"tracking": ka.accept_suggestions(site, a["queries"], _group(site, a))}


def dismiss_keyword_suggestions(request, a):
    site = _site(request, a["domain"])
    return {"hidden": ka.dismiss_suggestions(site, a["queries"])}


def choose_sites(request, a):
    mine = {s.domain: s for s in sites_for(request.user).filter(active=True)}
    ids = []
    for raw in a["domains"]:
        d = raw.strip().lower().split("//")[-1].split("/")[0]
        site = mine.get(d) or mine.get(d.removeprefix("www."))
        if site is None:
            raise ToolError(f"Site not found: {raw}. Call get_sites for domains.")
        ids.append(site.pk)
    shown, total = ka.choose_sites(request.user, ids)
    return {"shown": shown, "total": total}


def _run(r):
    if r is None:
        return None
    return {**{k: getattr(r, k) for k in RUN_KEYS}, "started": r.started, "finished": r.finished}


def _comp(c):
    return {"id": c.pk, "name": c.name, "domain": c.domain, "own_site": c.is_own_site, "active": c.active,
            "scope": c.scope, "sections": list(c.scope_prefixes or []), "max_pages": c.max_pages}


def _rule(r):
    return {"id": r.pk, "kind": r.kind, "value": r.value,
            "competitor_id": r.competitor_id, "competitor": r.competitor.name if r.competitor_id else None}


def _change(c, pages=1):
    return {"id": c.pk, "competitor_id": c.competitor_id, "competitor": c.competitor.name, "kind": c.kind,
            "url": c.page.url, "detected_at": c.detected_at, "label": c.triage_label, "summary": c.triage_summary,
            "reviewed": c.reviewed_at is not None, "pages_in_group": pages, "field_stats": c.field_stats,
            **({"links": (c.detail or {}).get("links")} if c.kind == Change.LINKS else {})}


def list_competitors(request, a):
    site = _site(request, a["domain"])
    comps = ca.competitor_rows(site)
    rows = []
    for c in comps:
        st = ca.run_state(c.last_run, c.running)
        rows.append({**_comp(c), "pages_checked": c.pages_n, "unreviewed_changes": c.badge,
                     "check_status": st["state"], "last_check": _run(c.last_run)})
    rules = ExclusionRule.objects.filter(site=site).select_related("competitor").order_by("kind", "value")
    return {"monitoring_own_site": any(c.is_own_site for c in comps), "competitors": rows,
            "check_running": any(c.running for c in comps), "exclusions": [_rule(r) for r in rules]}


def get_competitor(request, a):
    site = _site(request, a["domain"])
    c = ca.find_competitor(site, a["competitor_id"])
    running = feed.running_runs(competitor=c).first()
    done = c.runs.filter(finished__isnull=False).order_by("-started").first()
    st = ca.run_state(done)
    return {**_comp(c), "pages_checked": c.live_pages().count(),
            "check_status": "running" if running else st["state"], "last_check": _run(done),
            "recent_checks": [_run(r) for r in c.runs.order_by("-started")[:10]],
            "exclusions": [_rule(r) for r in c.rules().select_related("competitor")],
            "unreviewed_changes": feed.badge_counts(site).get(c.pk, 0)}


def list_competitor_changes(request, a):
    site = _site(request, a["domain"])
    params = {k: a[k] for k in ("status", "date", "type", "triage", "q") if a.get(k)}
    comp = None
    if a.get("competitor_id"):
        comp = ca.find_competitor(site, a["competitor_id"])
        params["c"] = comp.pk
    items = feed.items(site, feed.Filters(params))
    page = feed.load(items[a["offset"]:a["offset"] + a["limit"]])
    return {"total": len(items), "changes": [_change(i.change, i.pages) for i in page]}


def get_competitor_change(request, a):
    site = _site(request, a["domain"])
    change = ca.find_change(site, a["change_id"])
    return {**_change(change), "page_status": change.page.last_status,
            "fields": build_fields(change, expand=a.get("expand")), "status_changes": status_rows(change),
            "sitewide": ca.sitewide_group(change)}


def get_competitor_check(request, a):
    site = _site(request, a["domain"])
    c = ca.find_competitor(site, a["competitor_id"])
    run = ca.find_run(c, a["run_id"])
    d = ca.run_detail(c, run, a.get("reason") or "")
    return {"competitor": c.name, "check": _run(run), "state": d["state"]["state"], "took": d["took"],
            "failures": d["failures"], "failure_reasons": [{"reason": r, "count": n} for r, n in d["reasons"]],
            "changes_by_kind": [{"kind": k, "count": n} for k, n in d["kinds"]]}


def _form_data(a, base=None):
    data = dict(base or {})
    for key in ("name", "scope", "max_pages"):
        if a.get(key) is not None:
            data[key] = a[key] or "" if key == "max_pages" else a[key]
    if a.get("sections") is not None:
        data["sections"] = "\n".join(a["sections"])
    return data


def add_competitor(request, a):
    site = _site(request, a["domain"])
    data = _form_data(a, {"scope": "all", "domain": a["competitor_domain"]})
    return {"competitor": _comp(ca.add_competitor(site, data))}


def update_competitor(request, a):
    site = _site(request, a["domain"])
    c = ca.find_competitor(site, a["competitor_id"])
    base = {"name": c.name, "scope": c.scope, "sections": "\n".join(c.scope_prefixes or []),
            "max_pages": c.max_pages or ""}
    active = a["active"] if a.get("active") is not None else c.active
    data = _form_data(a, base)
    if active:
        data["active"] = "on"
    return {"competitor": _comp(ca.update_competitor(c, data))}


def delete_competitor(request, a):
    site = _site(request, a["domain"])
    return {"deleted": ca.delete_competitor(ca.find_competitor(site, a["competitor_id"])),
            "note": "Removed with its history."}


def start_competitor_check(request, a):
    site = _site(request, a["domain"])
    c = ca.find_competitor(site, a["competitor_id"]) if a.get("competitor_id") else None
    started, message = ca.start_check(site, c)
    return {"started": started, "message": message}


def monitor_own_site(request, a):
    site = _site(request, a["domain"])
    return {"competitor": _comp(ca.monitor_own(site))}


def set_change_reviewed(request, a):
    site = _site(request, a["domain"])
    change = ca.find_change(site, a["change_id"])
    fn = ca.mark_reviewed if a["reviewed"] else ca.mark_unreviewed
    return {"updated": fn(change, a["scope"])}


def add_competitor_exclusion(request, a):
    site = _site(request, a["domain"])
    data = {"kind": a["kind"], "value": a["value"]}
    if a.get("competitor_id"):
        data["competitor"] = a["competitor_id"]
    rule = ca.add_exclusion(site, data)
    return {"exclusion": _rule(ExclusionRule.objects.select_related("competitor").get(pk=rule.pk))}


def delete_competitor_exclusion(request, a):
    site = _site(request, a["domain"])
    ca.delete_exclusion(site, a["id"])
    return {"deleted": True}


GROUP_ID = I("Keyword group id from list_tracked_keywords. Leave out for no group.", lo=1)
IDS = A("Tracked keyword ids from list_tracked_keywords.", {"type": "integer"})
GNAME = S("Group name, up to 80 characters.")
PRIORITY = B("Mark the group as a priority.")

TOOLS = {
    "get_keyword_detail": T(
        "Weekly position, clicks and impressions for one search query, with the same weeks a year earlier, and "
        "whether it is tracked.",
        {"domain": DOMAIN, "query": S("The search query."), "source": E("Data source.", SOURCES, "google"),
         "weeks": I("Most recent weeks to return.", 70, 1, 70)},
        guard(get_keyword_detail), required=("domain", "query")),
    "list_tracked_keywords": T("Tracked keywords with their group and search volume, plus the keyword groups with "
                               "priority and keyword counts.", {"domain": DOMAIN}, guard(list_tracked_keywords)),
    "list_keyword_suggestions": T(
        "Queries from the last 13 weeks that are not tracked or hidden, best first, as ideas for new tracked "
        "keywords.", {"domain": DOMAIN, "limit": I("Suggestions to return.", 50, 1, 100)},
        guard(list_keyword_suggestions)),
    "list_competitors": T(
        "Competitors with tracking settings, last check, check status, unreviewed changes, whether your own site "
        "is monitored, and the exclusion rules.", {"domain": DOMAIN}, guard(list_competitors)),
    "get_competitor": T("One competitor with its tracking settings, status, exclusion rules and recent checks.",
                        {"domain": DOMAIN, "competitor_id": CID}, guard(get_competitor),
                        required=("domain", "competitor_id")),
    "list_competitor_changes": T(
        "The competitor change feed, newest first. Unreviewed and meaningful changes by default. Type links is for your "
        "own site: which page gained or lost internal links, with the number of linking pages before and after.",
        {"domain": DOMAIN, "competitor_id": CID,
         "status": E("Review status.", [k for k, _ in feed.STATUS_CHOICES]),
         "date": E("How far back, in days.", [k for k, _ in feed.DATE_CHOICES]),
         "type": E("Kind of change.", [k for k, _ in feed.TYPE_CHOICES]),
         "triage": E("Meaningful only, or include automated changes.", [k for k, _ in feed.TRIAGE_CHOICES]),
         "q": S("Only changes whose page URL, summary or competitor matches this text."),
         "limit": I("Changes to return.", 50, 1, 200), "offset": I("Changes to skip.", 0, 0, 100000)},
        guard(list_competitor_changes)),
    "get_competitor_change": T(
        "One competitor change with the before and after diff by field (title, description, headings, text). A change of "
        "kind links lists the pages that started or stopped linking, as anchor text -> page.",
        {"domain": DOMAIN, "change_id": CHANGE,
         "expand": S("Field name to show in full instead of collapsed, from the fields in this answer.")},
        guard(get_competitor_change), required=("domain", "change_id")),
    "get_competitor_check": T(
        "One check of a competitor: pages found, checked and failed, why pages failed, and changes by kind.",
        {"domain": DOMAIN, "competitor_id": CID, "run_id": I("Check id from get_competitor.", lo=1),
         "reason": S("Only failures with this reason label.")},
        guard(get_competitor_check), required=("domain", "competitor_id", "run_id")),
    "add_tracked_keywords": T(
        "Start tracking keywords. Existing keywords move to the group when one is given.",
        {"domain": DOMAIN, "keywords": A("Keywords to track."), "group_id": GROUP_ID},
        guard(add_tracked_keywords), required=("domain", "keywords"), write=True),
    "move_tracked_keywords": T(
        "Move tracked keywords to a group, or out of any group when group_id is left out.",
        {"domain": DOMAIN, "ids": IDS, "group_id": GROUP_ID}, guard(move_tracked_keywords),
        required=("domain", "ids"), write=True),
    "delete_tracked_keywords": T("Stop tracking keywords.", {"domain": DOMAIN, "ids": IDS},
                                 guard(delete_tracked_keywords), required=("domain", "ids"), write=True,
                                 destructive=True),
    "set_keyword_volume": T(
        "Set the monthly search volume of a tracked keyword. Leave volume out to clear it.",
        {"domain": DOMAIN, "id": I("Tracked keyword id.", lo=1), "volume": I("Monthly searches.", lo=0)},
        guard(set_keyword_volume), required=("domain", "id"), write=True),
    "create_keyword_group": T("Add a keyword group.", {"domain": DOMAIN, "name": GNAME, "priority": PRIORITY},
                              guard(create_keyword_group), required=("domain", "name"), write=True),
    "update_keyword_group": T(
        "Rename a keyword group or change its priority. Send only the fields to change.",
        {"domain": DOMAIN, "id": I("Keyword group id.", lo=1), "name": GNAME, "priority": PRIORITY},
        guard(update_keyword_group), required=("domain", "id"), write=True),
    "delete_keyword_group": T("Delete a keyword group. Its keywords stay tracked with no group.",
                              {"domain": DOMAIN, "id": I("Keyword group id.", lo=1)}, guard(delete_keyword_group),
                              required=("domain", "id"), write=True, destructive=True),
    "accept_keyword_suggestions": T(
        "Track suggested queries, in a group if one is given.",
        {"domain": DOMAIN, "queries": A("Queries from list_keyword_suggestions."), "group_id": GROUP_ID},
        guard(accept_keyword_suggestions), required=("domain", "queries"), write=True),
    "dismiss_keyword_suggestions": T(
        "Hide suggested queries so they stop appearing.",
        {"domain": DOMAIN, "queries": A("Queries from list_keyword_suggestions.")},
        guard(dismiss_keyword_suggestions), required=("domain", "queries"), write=True),
    "choose_sites": T(
        "Choose which active sites show on the sites page and in the site switcher. Sites not listed are hidden.",
        {"domains": A("Domains to show.")}, guard(choose_sites), required=("domains",), write=True),
    "add_competitor": T(
        "Add a competitor to monitor. The first check saves a baseline.",
        {"domain": DOMAIN, "competitor_domain": S("Competitor domain, like example.com."),
         "name": S("Name. Defaults to the domain."), "scope": E("Entire website or chosen sections.", SCOPES, "all"),
         "sections": SECTIONS}, guard(add_competitor), required=("domain", "competitor_domain"), write=True),
    "update_competitor": T(
        "Change a competitor's name, scope, sections, page limit or daily check. Send only the fields to change.",
        {"domain": DOMAIN, "competitor_id": CID, "name": S("Name."), "scope": E("Scope.", SCOPES),
         "sections": SECTIONS, "max_pages": I("Most pages per check. 0 for the default.", lo=0, hi=100000),
         "active": B("Check this site every day.")},
        guard(update_competitor), required=("domain", "competitor_id"), write=True),
    "delete_competitor": T("Remove a competitor with its history.", {"domain": DOMAIN, "competitor_id": CID},
                           guard(delete_competitor), required=("domain", "competitor_id"), write=True,
                           destructive=True),
    "start_competitor_check": T(
        "Start a competitor check in the background, for one competitor or all of the site's competitors.",
        {"domain": DOMAIN, "competitor_id": I("One competitor. All when left out.", lo=1)},
        guard(start_competitor_check), write=True),
    "monitor_own_site": T("Monitor your own site like a competitor, to see what changes on it.",
                          {"domain": DOMAIN}, guard(monitor_own_site), write=True),
    "set_change_reviewed": T(
        "Mark a competitor change reviewed or unreviewed. Scope group covers every page in the same site-wide "
        "change.",
        {"domain": DOMAIN, "change_id": CHANGE, "reviewed": B("True for reviewed, false for unreviewed."),
         "scope": E("This change only, or its site-wide group.", ("change", "group"), "change")},
        guard(set_change_reviewed), required=("domain", "change_id", "reviewed"), write=True),
    "add_competitor_exclusion": T(
        "Ignore URLs or page parts in competitor checks. URL rules use a path like /tag/ with * as a wildcard. "
        "CSS rules use a selector like .reviews-widget.",
        {"domain": DOMAIN, "kind": E("URL pattern or CSS selector.", KINDS), "value": S("The rule."),
         "competitor_id": I("One competitor. All when left out.", lo=1)},
        guard(add_competitor_exclusion), required=("domain", "kind", "value"), write=True),
    "delete_competitor_exclusion": T("Remove an exclusion rule.", {"domain": DOMAIN, "id": I("Exclusion id.", lo=1)},
                                     guard(delete_competitor_exclusion), required=("domain", "id"), write=True,
                                     destructive=True),
}

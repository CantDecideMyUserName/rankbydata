from audit import run
from audit.catalog import BY_KIND, ORDER
from audit.report import PER, SHOW

from .tools import B, DOMAIN, E, I, S, T, ToolError, _site, call
from .tools_reports import LIMIT, OFFSET, _pager

METRICS = ("lcp", "inp", "cls", "fcp", "ttfb")
DEVICE = E("Phones or desktop.", ("phone", "desktop"), "phone")
KIND = S("Kind of problem from get_site_audit, for example title_none.")
NO_CLICKS = "There are no Google clicks for this site, so clicks and impressions are left out."


# dash loads this file too
def _views():
    from dash.api import audit, speed, uptime
    return audit, speed, uptime


def _pick(row, *keys):
    return {k: row[k] for k in keys}


def _clicks(row, known):
    return _pick(row, "clicks", "impressions") if known else {}


def _bots(b):
    out = {"robots_txt": b["state"]}
    if b["bots"]:
        out["let_in"] = [x["name"] for x in b["bots"] if x["state"] == "in"]
        out["kept_out"] = [{**_pick(x, "name", "company", "job"), "pages": x["out"], "of": b["pages"]}
                           for x in b["bots"] if x["state"] != "in"]
    return out


def get_site_audit(request, a):
    site = _site(request, a["domain"])
    b = call(request, _views()[0].summary, domain=site.domain)
    out = {"domain": site.domain, "state": b["state"], "running": b["running"]}
    if b["state"] == "off":
        return {**out, "next": "The pages of this site are not read yet. Call monitor_own_site, then start_site_audit."}
    if b["state"] == "waiting":
        return {**out, "next": "The problems show after the next check of the pages."}
    known, by = bool(b["end"]), {}
    for c in b["checks"]:
        by.setdefault(c["state"], []).append(c)
    out.update(_pick(b, "checked", "pages_read", "pages"), pages_in_order=b["clean"], problems=b["levels"],
               new=b["new"], fixed=b["fixed"], ignored=b["ignored"], broken_links=b["broken_links"],
               open=[{**_pick(c, "kind", "title", "level", "why", "fix", "pages"), **_clicks(c, known),
                      **_pick(c, "new", "fixed", "ignored")} for c in by.get("open", ())],
               nothing_wrong=[c["kind"] for c in by.get("good", ())],
               not_checked=[_pick(c, "kind", "title", "reason") for c in by.get("skipped", ())],
               ignored_for_the_whole_site=[c["kind"] for c in by.get("ignored", ())], ai_bots=_bots(b["bots"]))
    if known:
        out["clicks_from"] = {"start": b["start"], "end": b["end"]}
    notes = [] if known else [NO_CLICKS]
    if b["notes"].get("sections"):
        notes.append("Only the sections you watch were read.")
    if notes:
        out["notes"] = notes
    return out


def list_audit_problems(request, a):
    site = _site(request, a["domain"])
    last = run.last_audit(site)
    if last is None:
        raise ToolError("There is no audit of this site yet. Call get_site_audit to see why.")
    params = {"show": a["show"], "kind": a.get("kind"), "level": a.get("level"), "q": a.get("search")}
    rows, body = _pager(request, _views()[0].pages, params, "rows", a["limit"], a["offset"], page_param="p", per=PER,
                        domain=site.domain)
    kinds = {r["kind"] for r in rows}
    out = {"domain": site.domain, "checked": last.finished, "total_rows": body["total"], "offset": a["offset"],
           "rows": [{"page": r["url"], **_pick(r, "kind", "level"), "found": r["value"],
                     **_clicks(r, last.end), **_pick(r, "new"), "since": r["found"],
                     **({"fixed": r["fixed"]} if r["fixed"] else {})} for r in rows],
           "kinds": {k: {"title": c.title, "why": c.why, "fix": c.fix} for k, c in BY_KIND.items() if k in kinds}}
    notes = [] if last.end else [NO_CLICKS]
    if body["whole"]:
        notes.append("This kind is ignored for the whole site.")
    if notes:
        out["notes"] = notes
    return out


def start_site_audit(request, a):
    site = _site(request, a["domain"])
    b = call(request, _views()[0].check, "POST", domain=site.domain)
    return {"started": True, "running": b["running"],
            "next": "The pages are read in the background. Follow it with get_site_audit."}


def set_audit_ignored(request, a):
    site, audit = _site(request, a["domain"]), _views()[0]
    data = {"kind": a["kind"], "url": a.get("page") or ""}
    call(request, audit.ignore, "POST" if a["ignored"] else "DELETE", data=data, domain=site.domain)
    out = {"kind": a["kind"], "page": a.get("page") or None, "ignored": a["ignored"]}
    if out["page"] and not a["ignored"] \
            and call(request, audit.pages, params={"kind": a["kind"]}, domain=site.domain)["whole"]:
        out.update(ignored=True, note="This kind is ignored for the whole site. Call again without page to undo that.")
    return out


def _numbers(now, parts=True):
    if not now:
        return None
    return {m: {"p75": n["p75"], "rate": n["rate"], "before": n["was"],
                **(dict(zip(("good", "middling", "slow"), n["parts"])) if parts else {})} for m, n in now.items()}


def _weeks(series, n):
    if not series or not n:
        return []
    weeks = [{"end": end, **{m: series[m][i][0] for m in METRICS if series[m][i]}}
             for i, end in enumerate(series["ends"])]
    return weeks[-n:]


def _speed(part, weeks):
    return {"until": part["until"], "passes": part["pass"], "numbers": _numbers(part["now"]),
            "weeks": _weeks(part["series"], weeks)}


def _speed_notes(b):
    out = []
    if not b["on"]:
        out.append("Speed numbers are not switched on here.")
    if b["waiting"]:
        out.append("Google is being asked now. This takes a few minutes.")
    elif b["error"]:
        out.append("The last check did not finish. It is tried again tomorrow.")
    elif b["on"] and not b["checked"]:
        out.append("This site was not checked yet. start_speed_check asks Google.")
    if b["checked"] and not b["site"]["now"]:
        other = " It has numbers for the other device." if b["site"]["other"] else ""
        out.append(f"Google has no numbers for the whole site on this device. It needs more visits from Chrome.{other}")
    return out


def get_page_speed(request, a):
    site, speed = _site(request, a["domain"]), _views()[1]
    if a.get("page"):
        b = call(request, speed.page, params={"url": a["page"]}, domain=site.domain)
        return {"domain": site.domain, "page": b["url"],
                "devices": {name: _speed(part, a["weeks"]) for name, part in b["devices"].items()}}
    b = call(request, speed.report, params={"device": a["device"]}, domain=site.domain)
    n = a["limit"]
    out = {"domain": site.domain, "device": b["device"], "checked": b["checked"], "waiting": b["waiting"],
           "site": _speed(b["site"], a["weeks"]), "visits_by_device": b["split"],
           "limits": {m: {"good_up_to": good, "slow_above": slow} for m, (good, slow) in b["limits"].items()},
           "total_pages": len(b["pages"]),
           "pages": [{"page": p["url"], "clicks": p["clicks"], "clicks_before": p["before"],
                      "slow_and_losing_clicks": p["both"], "passes": p["pass"], "until": p["until"],
                      "numbers": _numbers(p["now"], parts=False)} for p in b["pages"][:n]],
           "total_without_numbers": len(b["none"]),
           "pages_without_numbers": [{"page": p["url"], "clicks": p["clicks"], "on_the_other_device": p["other"]}
                                     for p in b["none"][:n]]}
    notes = _speed_notes(b)
    if notes:
        out["notes"] = notes
    return out


def start_speed_check(request, a):
    site = _site(request, a["domain"])
    b = call(request, _views()[1].check, "POST", domain=site.domain)
    return {"waiting": b["waiting"], "next": "This takes a few minutes. Follow it with get_page_speed."}


def _uptime(site, b):
    mail = b["email"]
    out = {"domain": site.domain, "on": b["on"], "emails_to_me": b["emails"] and not mail["none"]}
    if not b["on"]:
        return {**out, "next": "The site is not watched. update_uptime_settings with on true starts it."}
    cert, name = b["certificate"], b["domain"]
    out.update(
        state=b["state"] or None, reason=b["reason"] or None, checked=b["checked"], last_answer=b["answered"],
        first_bad_check=b["failed"], checks=b["pace"], last_30_days=b["tally"],
        certificate={"ends": cert["end"], "days_left": cert["days"], "from": cert["by"], "note": cert["note"]},
        registration={"name": name["name"], "ends": name["end"], "days_left": name["days"], "note": name["note"]},
        times_down=b["outages"]["total"], last_times_down=b["outages"]["rows"])
    notes = []
    if not b["checked"]:
        notes.append("The first check can take a few minutes.")
    elif b["late"]:
        notes.append("The site was not checked lately. state is from the last check.")
    elif b["failed"] and b["state"] != "down":
        notes.append("The last check failed. A second check decides, within 20 minutes.")
    if out["emails_to_me"] and not mail["ready"]:
        notes.append("Emails are off on this server.")
    elif out["emails_to_me"] and not mail["address"]:
        notes.append("Add your email address in Account, Emails.")
    if notes:
        out["notes"] = notes
    return out


def get_uptime(request, a):
    site = _site(request, a["domain"])
    return _uptime(site, call(request, _views()[2].uptime, domain=site.domain))


def update_uptime_settings(request, a):
    site = _site(request, a["domain"])
    data = {key: a[name] for name, key in (("on", "on"), ("emails_to_me", "emails")) if a.get(name) is not None}
    if not data:
        raise ToolError("Send on, emails_to_me, or both.")
    return _uptime(site, call(request, _views()[2].uptime, "PUT", data=data, domain=site.domain))


TOOLS = {
    "get_site_audit": T(
        "Site audit: problems on your own pages, worst first, each with why it matters, how to fix it, and its number "
        "of pages. Also what was not checked, and which AI bots robots.txt keeps out. fixed and new count since the "
        "last check. state is off when nobody reads the pages yet, waiting before the first check, else ready.",
        {"domain": DOMAIN}, get_site_audit),
    "list_audit_problems": T(
        "The pages behind the site audit, one row for each problem on a page, worst first. found is what is on the "
        "page now. kinds has why and how to fix it.",
        {"domain": DOMAIN, "kind": KIND, "level": E("Only this level.", tuple(ORDER)),
         "show": E("Open problems, those new or fixed since the last check, or the ignored ones.", SHOW, "open"),
         "search": S("Only pages whose address has this text."), "limit": LIMIT, "offset": OFFSET},
        list_audit_problems),
    "start_site_audit": T(
        "Read the site's own pages again now and look for problems. It runs by itself every day. Needs "
        "monitor_own_site first.", {"domain": DOMAIN}, start_site_audit, write=True),
    "set_audit_ignored": T(
        "Ignore a kind of problem in the site audit, on one page or on the whole site, or count it again.",
        {"domain": DOMAIN, "kind": KIND,
         "page": S("Full address of the page from list_audit_problems. The whole site when left out."),
         "ignored": B("True to ignore it, false to count it again.")},
        set_audit_ignored, required=("domain", "kind", "ignored"), write=True),
    "get_page_speed": T(
        "Page speed from real Chrome visits, by Google: the whole site and the pages with the most clicks or the "
        "biggest loss of clicks, slow pages that lose clicks first. p75 means 3 of 4 visits were at least this fast. "
        "lcp, inp, fcp and ttfb are milliseconds, cls has no unit. before is 4 weeks earlier. passes is Google's Core "
        "Web Vitals. Each number covers the 28 days up to until.",
        {"domain": DOMAIN, "device": DEVICE,
         "page": S("Full address of one page from this tool, for its numbers on both devices."),
         "weeks": I("Weeks of history to add, for the whole site or the one page.", 12, 0, 104),
         "limit": I("Pages to return.", 20, 1, 100)},
        get_page_speed),
    "start_speed_check": T(
        "Ask Google for new speed numbers now. It runs by itself every week, and can be asked once a day.",
        {"domain": DOMAIN}, start_speed_check, write=True),
    "get_uptime": T(
        "Is the site up? The last check, the times it was down, and when its certificate and domain run out. The home "
        "page is opened every 4 hours, so a short outage can be missed.", {"domain": DOMAIN}, get_uptime),
    "update_uptime_settings": T(
        "Turn the uptime checks of a site on or off, and your own emails about them. The email comes when the site is "
        "down, when it is back, and before the certificate or domain runs out. Send only what changes.",
        {"domain": DOMAIN, "on": B("Check the site every 4 hours. Turning it on also turns on your emails."),
         "emails_to_me": B("Send you emails about this site.")},
        update_uptime_settings, write=True),
}

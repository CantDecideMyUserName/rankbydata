from django.db import transaction

from reports import schedules
from tracker.share.options import KEYS

from .tools import A, B, DOMAIN, E, I, S, T, ToolError, _num, _site, call
from .tools_admin import guarded

DRAFT = I("Draft id from list_editor_pages.", lo=1)
PAGE = S("Full address of a page of this site, from list_editor_pages.")
QUERY = S("For a page that does not exist yet: the search it is written for.")
TEXT = {"title": S("Title for Google, up to 300 characters."),
        "description": S("Description for Google, up to 600 characters."),
        "html": S("The whole text as HTML, not only the part that changed. Headings, paragraphs, lists, tables, quotes, "
                  "links, bold and italic stay, everything else is dropped.")}
NOT_READ = "The pages of this site are not read yet. monitor_own_site starts that, then they are read once a day."
MOVED = "Most of the text of this page could not be read, so html and the counts are not complete."

REPORT = I("Report id from list_client_reports.", lo=1)
PERIOD = S("The period under ready_to_send in list_client_reports.")
RANGES, COMPARES = dict(schedules.RANGES), dict(schedules.COMPARES)
FIELDS = {
    "every": E("How often it goes out.", ("weekly", "monthly")),
    "day": I("Weekly: 0 is Monday and 6 is Sunday. Monthly: day 1 to 31, where 31 is the last day of the month.", lo=0,
             hi=31),
    "range": E("Dates in the report: " + ", ".join(f"{k} is {v.lower()}" for k, v in RANGES.items()) + ".", RANGES),
    "compare": E("Compared with: prev is the period before, yoy the same days a year before, off is nothing.", COMPARES),
    "emails": A("Email addresses of everyone who gets it, up to 20. This is the whole list, so also send the ones that "
                "stay."),
    "subject": S("Subject, up to 120 letters, without a web address. Site name and dates when empty."),
    "message": S("Your words on top of every email, up to 600 letters."),
    "cards": A("What the report shows below the totals and the chart.", E("Card", KEYS)),
    "attach_pdf": B("Attach the report as a PDF."),
    "show_notes": B("Let the client see the notes on the chart."),
    "fixed_dates": B("Keep the client from changing the dates on the full report."),
    "ask_first": B("Wait for an OK before each one goes out. You get an email when it is ready."),
    "on": B("Send it on its day. Off also closes the links in old emails."),
}
# our name: the form's name
FORM = {"every": "every", "day": "day", "range": "range", "compare": "cmp", "emails": "emails", "subject": "subject",
        "message": "message", "attach_pdf": "attach", "ask_first": "ask", "on": "on"}
OPTIONS = {"cards": "show", "show_notes": "notes", "fixed_dates": "fixed"}
WAITING = {"late": "Waiting for Google's numbers.", "no_data": "Waiting for data."}


# dash loads this file too
def _editor():
    from dash.api import editor
    return editor


def _reports():
    from dash.api import report_emails
    return report_emails


def _moved(request, a, method="GET", data=None):
    from dash.api import redirects
    return call(request, redirects.redirects, method, data=data, domain=_site(request, a["domain"]).domain)


def _redirects(out):
    rows = [{**{k: r[k] for k in ("id", "old", "new")}, "added": r["added"][:10],
             **({"counts_under": r["counts_under"]} if r["counts_under"] != r["new"] else {})} for r in out["rows"]]
    return {"redirects": rows, "total": out["total"], "limit": out["limit"]}


def list_redirects(request, a):
    return _redirects(_moved(request, a))


def add_redirects(request, a):
    for r in a["redirects"]:
        if set(r) != {"old", "new"} or not all(isinstance(v, str) for v in r.values()):
            raise ToolError("Each redirect needs old and new, two addresses as text.")
    # one pair on each line
    text = "\n".join("\t".join(" ".join(r[k].split()) for k in ("old", "new")) for r in a["redirects"])
    out = _moved(request, a, "POST", {"text": text})
    return {"added": out["added"], "already_there": out["had"], "problems": out["problems"], "total": out["total"],
            "limit": out["limit"]}


def delete_redirects(request, a):
    out = _moved(request, a, "DELETE", {"ids": a["ids"]})
    return {"removed": out["removed"], "total": out["total"]}


def list_editor_pages(request, a):
    site = _site(request, a["domain"])
    out = call(request, _editor().start, params={"q": a.get("search"), "p": a["page"]}, domain=site.domain)
    rows = [{**{k: r[k] for k in ("page", "title", "clicks", "impressions", "queries")}, "queries_missed": r["missing"],
             "impressions_missed": r["missed"]} for r in out["rows"]]
    return {"domain": site.domain, "range": {"start": out["start"], "end": out["end"]}, "drafts": out["drafts"],
            "rows": rows, "total_rows": out["total"], "page": out["page"], "pages": out["pages"],
            **({} if out["watched"] else {"notes": [NOT_READ]})}


def _pick(a, *names):
    asked = {name.removesuffix("_id"): a[name] for name in names if a.get(name)}
    if len(asked) != 1:
        raise ToolError(f"Send one of {', '.join(names)}.")
    return asked


def _counts(state):
    return {"queries": state["queries"], "queries_covered": state["covered"],
            "impressions_share_covered": _num(state["share"]), "words": state["words"], "headings": state["headings"],
            "links": state["links"], "add_marks_left": state["facts"], "title_too_long": state["title"]["long"],
            "description_too_long": state["description"]["long"]}


def get_editor_page(request, a):
    views, site, asked = _editor(), _site(request, a["domain"]), _pick(a, "draft_id", "page", "query")
    opened = call(request, views.opened, params=asked, domain=site.domain)
    facts = call(request, views.data, params=asked, domain=site.domain)
    draft, live, state = opened["draft"], opened["live"], facts["state"]
    out = {"domain": site.domain, "range": {"start": facts["start"], "end": facts["end"]},
           "draft": None, "page": draft["page"], "query": draft["query"], "title": draft["title"],
           "description": draft["description"]}
    if a["text"]:
        out["html"] = draft["html"]
    if draft["id"]:
        saved = call(request, views.versions, domain=site.domain, pk=draft["id"])["versions"]
        out["draft"] = {**{k: draft[k] for k in ("id", "rev", "updated", "by", "change")}, "versions": saved}
    elif opened["other"]:
        out["saved_draft_id"] = opened["other"]
    if live:
        out["live"] = {k: live[k] for k in ("title", "description", "read")}
    out.update({
        "counts": _counts(state), "click_rate": facts["rate"],
        "queries": [{**r, "missing": state["missing"].get(r["query"], [])} for r in facts["queries"]],
        "questions": [{**r, "missing": state["missing"].get(r["query"], []), "answered_in": state["asked"][r["query"]]}
                      for r in facts["questions"]],
        "other_pages": facts["others"], "links_to_add": state["links_out"], "links_from_other_pages": facts["links_in"]})
    if live and live["moved"]:
        out["notes"] = [MOVED]
    return out


def _changes(a):
    return {k: a[k] for k in TEXT if a.get(k) is not None}


def _draft_out(site, body):
    draft, state = body["draft"], body["state"]
    return {"domain": site.domain, "draft": {k: draft[k] for k in ("id", "rev", "page", "query", "title", "description")},
            "counts": _counts(state), "missing": state["missing"]}


def create_draft(request, a):
    views, site, asked = _editor(), _site(request, a["domain"]), _pick(a, "page", "query")
    # one draft for a page
    if "page" in asked:
        there = call(request, views.opened, params=asked, domain=site.domain)["other"]
        if there:
            raise ToolError(f"This page has a draft already, id {there}. Change that one with update_draft.")
    return _draft_out(site, call(request, views.create, "POST", data={**asked, **_changes(a)}, domain=site.domain))


def update_draft(request, a):
    views, site, data = _editor(), _site(request, a["domain"]), _changes(a)
    if not data:
        raise ToolError("Send a title, description or html.")
    where = {"domain": site.domain, "pk": a["id"]}
    with transaction.atomic():
        now = call(request, views.one, **where)["draft"]
        # a way back
        if not now["saved"] and (now["title"] or now["html"]):
            call(request, views.versions, "POST", **where)
        body = call(request, views.one, "PATCH", data={**data, "rev": a["rev"]}, **where)
    return _draft_out(site, body)


def restore_draft(request, a):
    site = _site(request, a["domain"])
    return _draft_out(site, call(request, _editor().restore, "POST", data={"version": a["version"]}, domain=site.domain,
                                 pk=a["id"]))


def delete_draft(request, a):
    site = _site(request, a["domain"])
    call(request, _editor().one, "DELETE", domain=site.domain, pk=a["id"])
    return {"deleted": True}


def _day(row):
    if row["every"] == "weekly":
        return f"every {schedules.DAYS[row['day']]}"
    return "on the last day of every month" if row["day"] == 31 else f"every month on day {row['day']}"


def _getting(row):
    return [e for e in row["emails"] if e not in row["stopped"]]


def _to(row):
    to = _getting(row)
    text = f"{len(to)} {'person' if len(to) == 1 else 'people'}: {', '.join(to)}." if to else "nobody."
    return text + (f" {', '.join(row['stopped'])} stopped these emails." if row["stopped"] else "")


def _report_out(row):
    held = row["held"]
    return {
        "id": row["id"], **{k: row[f] for k, f in FORM.items()}, **{k: row["options"][f] for k, f in OPTIONS.items()},
        "goes_out": _day(row), "next": row["next"], "waiting": WAITING.get(row["waiting"], ""), "people": row["people"],
        "stopped": row["stopped"], "last": row["last"], "last_not_sent": row["closed"],
        # its link opens without login
        "ready_to_send": held and {k: held[k] for k in ("period", "start", "end", "until", "people")}}


def _listed(request, site):
    return call(request, _reports().report_list, domain=site.domain)


def _row(request, site, pk):
    row = next((r for r in _listed(request, site)["reports"] if r["id"] == pk), None)
    if row is None:
        raise ToolError("Report not found.")
    return row


def list_client_reports(request, a):
    site = _site(request, a["domain"])
    out = _listed(request, site)
    notes = [s["title"] for s in (out["setup"], out["mail"]) if not s["ready"]]
    return {"domain": site.domain, "can_edit": out["edit"], "reports": [_report_out(r) for r in out["reports"]],
            "cards": [{"id": c["id"], "name": c["label"], "has_data": c["ready"]} for c in out["sections"]],
            **({"notes": notes} if notes else {})}


def _with(form, a):
    out = {**form, **{f: a[k] for k, f in FORM.items() if a.get(k) is not None}}
    out["options"] = {**form["options"], **{f: a[k] for k, f in OPTIONS.items() if a.get(k) is not None}}
    if out["every"] != form["every"] and a.get("day") is None:
        out["day"] = 0 if out["every"] == "weekly" else 1
    return out


def _form(row):
    return {k: row[k] for k in (*FORM.values(), "options")}


def _save(request, site, a):
    views, pk = _reports(), a.get("id")
    if pk:
        if not any(a.get(k) is not None for k in FIELDS):
            raise ToolError("Send something to change.")
        form = _with(_form(_row(request, site, pk)), a)
        return call(request, views.one_report, "PATCH", data=form, domain=site.domain, pk=pk)["report"]
    # starts like the page does
    cards = [c["id"] for c in _listed(request, site)["sections"] if c["id"] != "tracked"]
    form = _with({"every": "weekly", "day": 0, "options": {"show": cards, "notes": False, "fixed": False}}, a)
    return call(request, views.report_list, "POST", data=form, domain=site.domain)["report"]


def save_client_report(request, a):
    site = _site(request, a["domain"])
    return {"domain": site.domain, "report": _report_out(_save(request, site, a))}


def would_save(request, a):
    site = _site(request, a["domain"])
    # saved, read and taken back
    with transaction.atomic():
        row = _save(request, site, a)
        transaction.set_rollback(True)
    if not row["on"]:
        return None
    first = f", next on {row['next']}" if row["next"] else ""
    than = "" if row["cmp"] == "off" else f", compared with {COMPARES[row['cmp']].lower()}"
    return (f"Would email a report of {site.domain} {_day(row)}{first}, to {_to(row)} It covers the "
            f"{RANGES[row['range']].lower()}{than}."
            + (" You are asked first each time, and it only goes out after your OK." if row["ask"] else ""))


def delete_client_report(request, a):
    site = _site(request, a["domain"])
    call(request, _reports().one_report, "DELETE", domain=site.domain, pk=a["id"])
    return {"deleted": True}


def _held(request, site, a):
    row = _row(request, site, a["id"])
    if not row["held"]:
        after = f" The next one is due on {row['next']}." if row["next"] else ""
        raise ToolError("No finished report waits for your OK." + after)
    if not a.get("period"):
        raise ToolError(f"Send period {row['held']['period']}, the report that waits for your OK.")
    return row


def _answer(request, site, a, do):
    return call(request, _reports().answer, "POST", data={"do": do, "period": a["period"], "note": a.get("note") or ""},
                domain=site.domain, pk=a["id"])


@guarded
def would_send(request, a):
    if a["test"]:
        return None
    views, site = _reports(), _site(request, a["domain"])
    row = _held(request, site, a)
    views.may_send(request, views._one(request, site, a["id"]))
    subject = _answer(request, site, a, "look")["subject"]
    return (f"Would email the report of {site.domain} for {row['held']['start']} to {row['held']['end']} to {_to(row)} "
            f"Subject: {subject}")


def send_client_report(request, a):
    site = _site(request, a["domain"])
    if a["test"]:
        form = _form(_row(request, site, a["id"]))
        return {"test_sent_to": call(request, _reports().test, "POST", data=form, domain=site.domain)["to"]}
    row = _held(request, site, a)
    _answer(request, site, a, "send")
    return {"domain": site.domain, "start": row["held"]["start"], "end": row["held"]["end"], "sending_to": _getting(row),
            "next": "It goes out in the background. last in list_client_reports says who got it."}


def skip_client_report(request, a):
    site = _site(request, a["domain"])
    row = _held(request, site, a)
    _answer(request, site, a, "skip")
    return {"skipped": True, "start": row["held"]["start"], "end": row["held"]["end"]}


TOOLS = {
    "list_redirects": T(
        "Pages that moved to a new address. The Google numbers of the old page count under the new one in every report. "
        "counts_under is there when the new page moved again.", {"domain": DOMAIN}, list_redirects),
    "add_redirects": T(
        "Count the Google numbers of old pages under the page they redirect to. This changes the reports only, not the "
        "website. Paths like /old-page work. Pairs with a problem are left out and come back with the reason.",
        {"domain": DOMAIN, "redirects": A("The pairs, up to 1,000 for a site.", {
            "type": "object", "properties": {"old": S("Address of the old page."), "new": S("Address of the new page.")},
            "required": ["old", "new"], "additionalProperties": False})},
        add_redirects, required=("domain", "redirects"), write=True),
    "delete_redirects": T(
        "Take redirects off the list. The old pages show with their own numbers again.",
        {"domain": DOMAIN, "ids": A("Ids from list_redirects.", {"type": "integer"})}, delete_redirects,
        required=("domain", "ids"), write=True, destructive=True),
    "list_editor_pages": T(
        "Where to start in the AI editor: the saved drafts, and the pages of the site with the most Google impressions "
        "for queries their text never mentions (last 90 days, worst first).",
        {"domain": DOMAIN, "search": S("Only pages whose address or title contains this."),
         "page": I("Page of results.", 1, 1)}, list_editor_pages),
    "get_editor_page": T(
        "All you need to write or improve one page: its title, description and text, the queries it shows for with the "
        "words the text misses, questions people ask, other pages of the site that show for the same queries, and "
        "internal links to add. A question with here false is asked about the subject, but this page does not show for it. "
        "ahead counts the queries where the other page shows more than this one. Send a page, a saved draft, or a query "
        "for a new page. Write with these facts and save with create_draft or update_draft.",
        {"domain": DOMAIN, "page": PAGE, "draft_id": DRAFT, "query": QUERY,
         "text": B("Include the whole text as html.", True)}, get_editor_page),
    "create_draft": T(
        "Save a new draft in the AI editor, for a page of the site or for a new one. Nothing is published. What you "
        "leave out is copied from the live page. Where a fact is missing, write [ADD: what the owner must fill in].",
        {"domain": DOMAIN, "page": PAGE, "query": QUERY, **TEXT}, create_draft, write=True),
    "update_draft": T(
        "Change a draft. Send only what changes. The draft as it was is kept as a version. Refused when someone else "
        "changed the draft after you read it. Nothing is published.",
        {"domain": DOMAIN, "id": DRAFT, "rev": I("rev of the draft you read, so nobody's work is lost.", lo=1), **TEXT},
        update_draft, required=("domain", "id", "rev"), write=True),
    "restore_draft": T(
        "Put an older version back in a draft. The draft as it was is kept as a version too.",
        {"domain": DOMAIN, "id": DRAFT,
         "version": S("Number from versions in get_editor_page, or live for the text of the live page.")},
        restore_draft, required=("domain", "id", "version"), write=True),
    "delete_draft": T("Delete a draft and its versions. The live page stays as it is.", {"domain": DOMAIN, "id": DRAFT},
                      delete_draft, required=("domain", "id"), write=True, destructive=True),
    "list_client_reports": T(
        "Client reports that go out by email: when, the next send date, dates covered, who gets them, how the last one "
        "went, and ready_to_send when one waits for an OK.", {"domain": DOMAIN}, list_client_reports),
    "create_client_report": T(
        "Make a report of a site that is emailed to a client every week or month. Weekly on Monday with the last 28 days "
        "when you leave that out. Real people get it, so it needs confirm unless on is false.",
        {"domain": DOMAIN, **FIELDS}, save_client_report, required=("domain", "emails"), write=True, confirm=would_save,
        secret=("emails",)),
    "update_client_report": T(
        "Change a client report. Send only what changes. Needs confirm unless the report is off afterwards.",
        {"domain": DOMAIN, "id": REPORT, **FIELDS}, save_client_report, required=("domain", "id"), write=True,
        confirm=would_save, secret=("emails",)),
    "delete_client_report": T("Delete a client report. It is not sent again and links in old emails stop working.",
                              {"domain": DOMAIN, "id": REPORT}, delete_client_report, required=("domain", "id"),
                              write=True, destructive=True),
    "send_client_report": T(
        "Send a finished report that waits for your OK to everyone on it, or with test only to your own address. "
        "Reports without ask_first go out by themselves on their day.",
        {"domain": DOMAIN, "id": REPORT, "period": PERIOD,
         "note": S("Your words on top of this one, up to 600 letters."),
         "test": B("Send it only to the email address of your own account, with today's numbers.", False)},
        send_client_report, required=("domain", "id"), write=True, confirm=would_send),
    "skip_client_report": T("Do not send the report that waits for your OK. The next one comes on its usual day.",
                            {"domain": DOMAIN, "id": REPORT, "period": PERIOD}, skip_client_report,
                            required=("domain", "id", "period"), write=True, destructive=True),
}

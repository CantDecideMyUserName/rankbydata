from tracker.analytics.opps.common import ACTION_KINDS

from .tools import B, DOMAIN, E, I, S, T, ToolError, _site, call

ID = I("Task id from list_tasks.", lo=1)
PERSON = I("Id of the person who does it, from people in list_tasks with a domain. 0 for nobody.", lo=0)
DUE = S("Due date, YYYY-MM-DD. Empty for none.")
STATE = E("Where it stands.", ("todo", "doing", "done"))
FIELDS = ("title", "note", "page", "query", "due", "state")


# dash loads this file too
def _views():
    from dash.api import tasks
    return tasks


def _data(a):
    data = {k: a[k] for k in FIELDS if a.get(k) is not None}
    if a.get("person_id") is not None:
        data["person"] = a["person_id"] or None
    return data


def list_tasks(request, a):
    params = {"show": a["show"], "page": a["page"], "q": a.get("search") or ""}
    if a["mine"]:
        params["person"] = "me"
    if a.get("domain"):
        return call(request, _views().site_tasks, params=params, domain=_site(request, a["domain"]).domain)
    return call(request, _views().all_tasks, params=params)


def create_task(request, a):
    site, data = _site(request, a["domain"]), _data(a)
    if bool(a.get("opportunity_kind")) != bool(a.get("opportunity_key")):
        raise ToolError("Send opportunity_kind and opportunity_key together.")
    if a.get("opportunity_kind"):
        data["opportunity"] = {"kind": a["opportunity_kind"], "key": a["opportunity_key"]}
    for key in ("link", "change"):
        if a.get(f"{key}_id") is not None:
            data[key] = a[f"{key}_id"]
    return call(request, _views().site_tasks, "POST", data=data, domain=site.domain)


def update_task(request, a):
    site = _site(request, a["domain"])
    data = _data(a)
    if not data:
        raise ToolError("Send something to change.")
    return call(request, _views().site_task, "PATCH", data=data, domain=site.domain, pk=a["id"])


def delete_task(request, a):
    site = _site(request, a["domain"])
    call(request, _views().site_task, "DELETE", domain=site.domain, pk=a["id"])
    return {"deleted": True}


TOOLS = {
    "list_tasks": T(
        "Tasks of one site or of all your sites: title, note, page or keyword, person, due date and state. Finished "
        "tasks have clicks before and after. With a domain it also lists the people a task can go to.",
        {"domain": S("Website domain. All your sites when left out."),
         "show": E("Open tasks, late ones or finished ones.", ("open", "late", "done"), "open"),
         "mine": B("Only your own tasks.", False),
         "search": S("Words in the task."), "page": I("Page of results.", 1, 1)}, list_tasks, required=()),
    "create_task": T(
        "Add a task on a site. Write it by hand with a title, or make it from an opportunity, a broken link or a page "
        "change. The person gets an email when it goes to someone else.",
        {"domain": DOMAIN, "title": S("What to do. Made up from the opportunity, link or change when left out."),
         "note": S("More detail."), "page": S("The page it is about, as a path or full address."),
         "query": S("The keyword it is about."), "person_id": PERSON, "due": DUE,
         "opportunity_kind": E("From get_opportunity_report.", ACTION_KINDS),
         "opportunity_key": S("Key of the opportunity."),
         "link_id": I("Id of a broken link.", lo=1), "change_id": I("Id from list_competitor_changes.", lo=1)},
        create_task, write=True),
    "update_task": T(
        "Change a task: finish it with state done, give it to someone, move the due date. Send only what changes. "
        "Finishing a task from an opportunity marks the opportunity done too.",
        {"domain": DOMAIN, "id": ID, "title": S("What to do."), "note": S("More detail."),
         "page": S("The page it is about."), "query": S("The keyword it is about."), "person_id": PERSON, "due": DUE,
         "state": STATE}, update_task, required=("domain", "id"), write=True),
    "delete_task": T("Delete a task. An opportunity it came from stays as it is.", {"domain": DOMAIN, "id": ID},
                     delete_task, required=("domain", "id"), write=True, destructive=True),
}

from django.http import JsonResponse
from django.urls import path

from teams import tasks
from teams.models import Task
from tracker.access import can_contribute, sites_for
from tracker.api.common import BadInput, api, body, get_site
from tracker.api.views import choice

SHOW = ("open", "late", "done")


def _pick(qd):
    raw, person = qd.get("page", "1"), qd.get("person", "")
    if person not in ("", "me", "none") and not (person.isdecimal() and len(person) < 12):
        raise BadInput("Pick a person from the list.", extra={"field": "person"})
    return {"show": choice(qd, "show", SHOW, "open"), "person": person, "q": qd.get("q", "")[:200],
            "page": int(raw) if raw.isdecimal() and len(raw) < 7 else 1}


@api(("GET", "POST"))
def site_tasks(request, domain):
    site = get_site(request.user, domain)
    if request.method == "POST":
        task, told = tasks.create(request, site, body(request))
        return JsonResponse({"ok": True, "item": tasks.task_json(request.user, task), "mail": told}, status=201)
    return JsonResponse({"ok": True, **tasks.listing(request.user, [site], **_pick(request.GET)),
                         "people": tasks.people_json(request.user, site), "given": tasks.given_json(request.user, site),
                         "can_change": can_contribute(request.user, site)})


@api(("GET", "PATCH", "DELETE"))
def site_task(request, domain, pk):
    site = get_site(request.user, domain)
    task = Task.objects.filter(site=site, pk=pk).select_related("site", "person", "made_by").first()
    if task is None:
        raise tasks.gone()
    if request.method == "DELETE":
        task.delete()
        return JsonResponse({"ok": True})
    told = tasks.change(request, task, body(request)) if request.method == "PATCH" else ""
    result = tasks.results([task]).get(tasks.key_of(task)) if task.state == Task.DONE else None
    return JsonResponse({"ok": True, "item": tasks.task_json(request.user, task, result), "mail": told})


@api(("GET",))
def all_tasks(request):
    return JsonResponse({"ok": True, **tasks.listing(request.user, sites_for(request.user), **_pick(request.GET))})


urlpatterns = [
    path("tasks/", all_tasks, name="tasks_all"),
    path("s/<str:domain>/tasks/", site_tasks, name="tasks"),
    path("s/<str:domain>/tasks/<int:pk>/", site_task, name="task"),
]

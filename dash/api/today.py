from collections import Counter
from datetime import timedelta

from django.http import JsonResponse, QueryDict
from django.urls import path

from teams import tasks as team_tasks
from tracker import registry
from tracker.analytics import overview as ov
from tracker.analytics.opps.action import STEPS
from tracker.api.common import api
from tracker.api.opps_action import action_data, results_data
from tracker.api.views import choice, number
from tracker.sitechoice import visible_sites

# days a site may lag behind
LATE = 5
PLAN = {"kind": "all", "page": 1, "per": 500}
DONE = {"kind": "all", "page": 1, "per": 500}
KINDS = ("all", *STEPS, "lowvalue")
PER = 10


def _fresh(user):
    sites = [s for s in visible_sites(user) if registry.connected(s, "google")]
    view = ov.parse_overview(QueryDict("source=google"), user).view
    ends = {k: b for k, (_, b) in ov.site_bounds("google", view, sites).items() if b}
    since = max(ends.values()) - timedelta(days=LATE) if ends else None
    return [s for s in sites if ends.get(s.pk) and ends[s.pk] >= since]


# a portfolio with no fresh site is left out
def _portfolios(user, sites):
    own = {s.pk for s in sites}
    rows = [(p, own & {s.pk for s in p.sites.all()}) for p in ov.visible_portfolios(user)]
    return [(p, keys) for p, keys in rows if keys]


def _kinds(item):
    return {s["kind"] for s in item["steps"]} if "steps" in item else {item["kind"]}


def _gain(item, kind):
    return (item["impact"] or 0) if kind == "all" else sum(s["gain"] for s in item["steps"] if s["kind"] == kind)


@api(("GET",))
def tasks(request):
    user, qd, rows = request.user, request.GET, []
    show, kind = choice(qd, "show", ("todo", "done", "dismissed"), "todo"), choice(qd, "kind", KINDS, "all")
    start, only = number(qd, "from", 0, 0, 10 ** 6), qd.get("site")
    every, sites = list(visible_sites(user)), _fresh(user)
    groups, ask = _portfolios(user, sites), qd.get("portfolio")
    # the first one unless told otherwise
    at = next((g for g in groups if str(g[0].pk) == ask), groups[0] if groups and ask != "all" else None)
    if at is not None:
        inside = {s.pk for s in at[0].sites.all()}
        every, sites = [s for s in every if s.pk in inside], [s for s in sites if s.pk in at[1]]
    for site in sites:
        out = (results_data(user, site, DONE) if show == "done" else
               action_data(user, site, QueryDict(""), {**PLAN, "tab": show}))
        rows += [{**i, "domain": site.domain} for i in out.get("items") or []]
    if show == "done":
        rows.sort(key=lambda i: i["done_on"] or "", reverse=True)
    elif kind == "all":
        rows.sort(key=lambda i: (-(i["score"] or 0), -_gain(i, kind)))
    else:
        rows.sort(key=lambda i: (-_gain(i, kind), -(i["score"] or 0)))
    if show == "todo":
        rows = team_tasks.join(user, every, rows)
    else:
        may = team_tasks.workable(user, every)
        rows = [{**i, "can": i["domain"] in may} for i in rows]
    fits = [i for i in rows if kind == "all" or kind in _kinds(i)]
    here = Counter(i["domain"] for i in fits)
    # own tasks on sites without fresh numbers
    sites = sites + [s for s in every if here[s.domain] and s not in sites]
    mine = [i for i in fits if not only or i["domain"] == only]
    seen = [i for i in rows if not only or i["domain"] == only]
    jobs = {k: {"total": sum(k == "all" or k in _kinds(i) for i in seen),
                "gain": round(sum(_gain(i, k) for i in seen if i.get("steps")))} for k in KINDS}
    return JsonResponse({
        "ok": True, "total": len(mine), "items": mine[start:start + PER],
        "sites": sorted(({"domain": s.domain, "total": here[s.domain]} for s in sites), key=lambda s: -s["total"]),
        "kinds": {k: v for k, v in jobs.items() if v["total"]}, "portfolio": at[0].pk if at else None,
        "portfolios": [{"id": p.pk, "name": p.name, "color": p.color, "sites": len(ov.portfolio_sites(p, user))}
                       for p, _ in groups]})


urlpatterns = [path("today/tasks/", tasks, name="today_tasks")]

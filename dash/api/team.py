from django.http import JsonResponse
from django.urls import path

from teams import actions
from teams.actions import CAN, DAYS, LABELS, Scope
from teams.models import Team, TeamSite, label_of
from tracker import setup_status
from tracker.access import owns_site, places_of, sites_for
from tracker.api.common import BadInput, api, body, get_site

SHOWN = 200


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z") if dt else None


def _place(scope, row):
    shown = [s for s in row.sites.all() if s.pk in scope.ids]
    return {"id": row.pk, "role": row.role, "all_sites": row.all_sites,
            "sites": sorted(s.domain for s in shown), "hidden_sites": 0 if scope.whole or row.all_sites else len(actions.linked(row)) - len(shown),
            "can_change": scope.over(row)}


def _seen(scope, rows):
    # people on other sites stay unseen
    for row in rows:
        place = _place(scope, row)
        if scope.whole or place["all_sites"] or place["sites"]:
            yield row, place


def _team_json(user, team):
    scope = Scope(team, user)
    out = {"id": team.pk, "name": team.name, "label": str(team), "owner": label_of(team.owner),
           "mine": team.owner_id == user.pk, "can_manage": scope.leads}
    if not scope.leads:
        return out
    people = team.members.select_related("user").prefetch_related("sites").order_by("created")[:SHOWN]
    invites = team.invites.select_related("invited_by").prefetch_related("sites").order_by("-created")[:SHOWN]
    added = TeamSite.objects.filter(TeamSite.still_theirs(), team=team, site__in=scope.ids)
    out.update({
        "whole": scope.whole, "sites": sorted(s.domain for s in scope.sites),
        "people": [{**place, "email": label_of(row.user), "you": row.user_id == user.pk,
                    "joined": _iso(row.created)} for row, place in _seen(scope, people)],
        "invites": [{**place, "email": row.email, "sent": _iso(row.sent), "expires": _iso(row.expires), "live": row.live}
                    for row, place in _seen(scope, invites)],
        "added_sites": [{"site": t.site.domain, "by": label_of(t.added_by)}
                        for t in added.select_related("site", "added_by").order_by("site__domain")],
    })
    return out


def _mine(user):
    team = actions.own_team(user)
    if team:
        return _team_json(user, team)
    sites = sorted(actions.team_sites(Team(owner=user)).values_list("domain", flat=True))
    return {"id": None, "name": "", "label": "", "owner": label_of(user), "mine": True,
            "can_manage": True, "whole": True, "sites": sites, "people": [], "invites": [], "added_sites": []}


def _joined(user, place):
    can_add = place.role in ("admin", "member")
    sites = sites_for(user).filter(pk__in=actions.team_sites(place.team).values("pk"))
    if not place.all_sites:
        sites = sites.filter(pk__in=place.sites.values("pk"))
    return {**_team_json(user, place.team), "place": place.pk, "role": place.role, "all_sites": place.all_sites,
            "my_sites": sorted(sites.values_list("domain", flat=True)), "can_add": can_add}


def team_json(user):
    places = places_of(user).select_related("team__owner").prefetch_related("sites").order_by("created")
    joined = [_joined(user, p) for p in places]
    out = {"ok": True, "mine": _mine(user), "joined": joined, "days": DAYS,
           "email_on": setup_status.email(user)["ready"],
           "roles": [{"id": k, "label": v, "can": CAN[k]} for k, v in LABELS.items()], "own_sites": []}
    if any(j["can_add"] for j in joined):
        added = dict(TeamSite.objects.filter(TeamSite.still_theirs(), added_by=user).values_list("site", "team"))
        out["own_sites"] = [{"domain": s.domain, "team": added.get(s.pk)}
                            for s in sites_for(user).select_related("google_conn", "bing_conn").order_by("domain")
                            if owns_site(user, s)]
    return out


def _answer(user, status=200, **extra):
    return JsonResponse({**team_json(user), **extra}, status=status)


@api(("GET", "PATCH"))
def team(request):
    if request.method == "PATCH":
        actions.rename(request.user, body(request).get("name"))
    return _answer(request.user)


@api(("POST",))
def invites(request):
    data = body(request)
    row = actions.invite(request, actions.team_for(request.user, data.get("team")), data)
    return _answer(request.user, 201, sent=row.email)


@api(("POST", "DELETE"))
def invite(request, pk):
    row = actions.find_invite(request.user, pk)
    if request.method == "DELETE":
        row.delete()
        return _answer(request.user)
    actions.resend(request, row)
    return _answer(request.user, sent=row.email)


@api(("PATCH", "DELETE"))
def member(request, pk):
    row = actions.find_member(request.user, pk)
    if request.method == "PATCH":
        actions.change(request.user, row, body(request))
    else:
        actions.remove(row)
    return _answer(request.user)


@api(("PUT", "DELETE"))
def site(request, domain):
    found = get_site(request.user, domain)
    if request.method == "DELETE":
        actions.take_back(request.user, found)
    else:
        pk = body(request).get("team")
        if type(pk) is not int:
            raise BadInput("Pick a team.")
        actions.move_in(request.user, found, actions.team_to_add(request.user, pk))
    return _answer(request.user)


urlpatterns = [
    path("team/", team, name="team"),
    path("team/invites/", invites, name="team_invites"),
    path("team/invites/<int:pk>/", invite, name="team_invite"),
    path("team/people/<int:pk>/", member, name="team_member"),
    path("team/sites/<str:domain>/", site, name="team_site"),
]

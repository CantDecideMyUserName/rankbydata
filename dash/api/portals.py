from django.http import JsonResponse
from django.urls import path, reverse

from reports import portals
from reports.common import READ_ONLY, edit_site
from reports.design import holder_of
from tracker import setup_status
from tracker.access import can_edit
from tracker.analytics.dates import google_days
from tracker.api.common import BadInput, api, body, error, get_site
from tracker.share import links, options
from tracker.sitechoice import visible_sites


def _choices(user, site):
    # one account in each portal
    holder = getattr(holder_of(site), "pk", None)
    found = [s for s in visible_sites(user, site).select_related("google_conn__owner", "bing_conn__owner")
             if getattr(holder_of(s), "pk", None) == holder and can_edit(user, s)]
    days = google_days([s.pk for s in found], "web")
    # sites with numbers come first
    found.sort(key=lambda s: (s != site, s.pk not in days, s.domain))
    return [{"domain": s.domain, "name": s.name, "has_data": s.pk in days} for s in found]


def _portal(user, site, pk, write=True):
    portal = portals.visible(user).filter(sites=site, pk=pk).first()
    if portal is None:
        raise BadInput("Portal not found.", code="not_found", status=404)
    if write and not portals.editable(user, portal):
        raise BadInput(READ_ONLY, code="read_only", status=403)
    return portal


def _need_owner(user, portal):
    if not portals.owns(user, portal):
        raise BadInput("Only the person who made this portal or the owner of its sites can change its link or "
                       "password. Ask one of them.", code="not_yours", status=403)


def _need_maker(portal, sites):
    # the portal opens as its maker
    if len(portals._live(portal.created_by, [s.pk for s in sites])) != len(sites):
        raise BadInput("The person who made this portal cannot open one of these sites. Make a new portal.")


def _wanted(request, site, now=None):
    data, out = body(request), {}
    try:
        out["name"] = portals.clean_name(data["name"]) if "name" in data or now is None else now.name
        out["sites"] = portals.clean_sites(request.user, data.get("sites"))
        chosen = options.clean(data.get("options", {}))
        params = data.get("params", "")
        if not isinstance(params, str):
            raise ValueError("params must be text.")
        out["params"], out["warnings"] = portals.clean_params(params, chosen)
        out["password"] = portals.clean_password(data["password"]) if "password" in data else None
    except KeyError:
        raise BadInput("Type the name of your client.") from None
    except ValueError as e:
        raise BadInput(str(e)) from None
    if site not in out["sites"]:
        raise BadInput("Keep the site you are on in the portal.")
    return out


def _one(request, portal, **extra):
    return JsonResponse({"ok": True, "portal": portals.as_json(portal, request.user), **extra})


@api(("GET", "POST"))
def portal_list(request, domain):
    if request.method == "GET":
        site = get_site(request.user, domain)
        found = portals.visible(request.user).filter(sites=site)
        return JsonResponse({"ok": True, "portals": [portals.as_json(p, request.user) for p in found],
                             "sites": _choices(request.user, site), "sections": options.ready(site),
                             "setup": setup_status.share(request.user), "edit": can_edit(request.user, site)})
    site = edit_site(request.user, domain)
    setup = setup_status.share(request.user)
    if not setup["ready"]:
        return error(503, "not_configured", setup["title"], setup=setup)
    want = _wanted(request, site)
    portal, token = portals.create(request.user, want["name"], want["sites"], want["params"], want["password"] or "")
    resp = _one(request, portal, url=links.url_for(token, "", request), warnings=want["warnings"])
    resp.status_code = 201
    return resp


@api(("PATCH", "DELETE"))
def one_portal(request, domain, pk):
    portal = _portal(request.user, get_site(request.user, domain), pk)
    if request.method == "DELETE":
        portal.delete()
        return JsonResponse({"ok": True})
    want = _wanted(request, get_site(request.user, domain), portal)
    # only when it really changes
    if want["password"] or want["password"] is not None and portal.password:
        _need_owner(request.user, portal)
    _need_maker(portal, want["sites"])
    portal.name, portal.params = want["name"], want["params"]
    if want["password"] is not None:
        portal.password = portals.make_password(want["password"]) if want["password"] else ""
    portal.save(update_fields=["name", "params", "password"])
    portal.sites.set(want["sites"])
    return _one(request, portal, warnings=want["warnings"])


@api(("POST",))
def portal_link(request, domain, pk):
    site = get_site(request.user, domain)
    portal = _portal(request.user, site, pk)
    _need_owner(request.user, portal)
    _need_maker(portal, portal.sites.filter(active=True))
    url = links.url_for(portals.new_link(portal), "", request)
    return _one(request, portal, url=url)


@api(("POST",))
def draft(request, domain):
    # the owner looks before sharing
    site = get_site(request.user, domain)
    want = _wanted(request, site)
    request.session[portals.DRAFT] = {"name": want["name"], "params": want["params"],
                                      "sites": [s.pk for s in want["sites"]]}
    return JsonResponse({"ok": True, "url": reverse("rt:share", args=["portal-draft"]), "warnings": want["warnings"]})


urlpatterns = [
    path("s/<str:domain>/portals/", portal_list, name="portals"),
    path("s/<str:domain>/portals/preview/", draft, name="portal_preview"),
    path("s/<str:domain>/portals/<int:pk>/", one_portal, name="portal"),
    path("s/<str:domain>/portals/<int:pk>/link/", portal_link, name="portal_link"),
]

import logging

from django.conf import settings
from django.http import HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import csrf_exempt

from tracker.analytics import overview
from tracker.models import ShareLink
from tracker.share import options
from tracker.sources import offline

from . import design, portals

log = logging.getLogger(__name__)
METRICS = ("clicks", "impressions", "ctr", "position")


def _protect(resp, portal):
    from tracker.share.api import protect

    if portal.password:
        resp["Cache-Control"] = "private, no-store"
    return protect(resp, framed=not portal.password)


def look(request, opened, token):
    found = design.look_for_sites(opened.sites)
    return {"client": found, "logo": reverse("rt:share_logo", args=[token])}


def _boot(token, root, portal, embed):
    _, chosen = options.split(portal.params)
    return {"base": root, "site": "", "name": portal.name, "page": "portal", "section": "", "admin": False, "csrf": "",
            "login": root, "flags": settings.STATIC_URL + "dash/flags/",
            "toImage": static("dash/vendor/html-to-image.min.js"), "messages": [], "fixed": chosen.fixed,
            "embed": embed, "query": options.split(portal.params)[0].urlencode()}


def home(request, token, opened):
    root, embed = reverse("rt:share", args=[token]), request.GET.get("embed") == "1"
    return _protect(render(request, "dash/portal.html", {
        "portal": opened.portal, "sites": opened.sites, "embed": embed, "icon": f"{root}s/{opened.sites[0].domain}/icon/",
        "boot": _boot(token, root, opened.portal, embed), **look(request, opened, token)}), opened.portal)


def locked(request, token, opened, wrong="", status=200, to=""):
    root = reverse("rt:share", args=[token])
    return _protect(render(request, "dash/portal_lock.html", {
        "portal": opened.portal, "root": root, "wrong": wrong, "next": to or request.POST.get("next", ""),
        **look(request, opened, token)}, status=status), opened.portal)


# the right password is the proof
def unlock(request, token, opened):
    portal = opened.portal
    answer = portals.unlock(request, portal, request.POST.get("password", ""))
    if answer is None:
        return locked(request, token, opened, "Too many tries. Wait 15 minutes.", 429)
    if not answer:
        return locked(request, token, opened, "That password is not right.", 403)
    root, to = reverse("rt:share", args=[token]), request.POST.get("next", "")
    if not (to.startswith(root) and url_has_allowed_host_and_scheme(to, None)):
        to = root
    resp = HttpResponseRedirect(to)
    resp.status_code = 303
    portals.let_in(request, resp, token, portal)
    return _protect(resp, portal)


def _site(site, nums, frame):
    totals, series = nums.get("totals"), nums.get("series")
    keep = lambda part: {m: part[m] for m in METRICS} if part else None  # noqa: E731
    return {
        "domain": site.domain, "name": site.name, "has_data": bool(nums["has_data"] and totals),
        "through": nums.get("through"), "comparable": nums["comparable"],
        "totals": {"cur": keep(totals["cur"]), "prev": keep(totals.get("prev"))} if totals else None,
        "clicks": series["cur"]["clicks"] if series else [],
        "before": series["prev"]["clicks"] if series and series.get("prev") else None,
    }


def numbers(opened, query):
    q = options.guard(query, ShareLink(params=opened.portal.params))
    # dates only, for every site
    for key in set(q) - set(portals.DATES):
        del q[key]
    q["source"], q["m"] = "google", "clicks"
    state = overview.parse_overview(q, None)
    frame, bounds = overview._frame_for(state, opened.sites)
    frames = overview.own_frames(state, frame, bounds)
    with offline.no_live(offline.SHARED):
        nums = overview.numbers_for(opened.sites, state, opened.portal.created_by, frame, bounds, frames=frames)
    rows = [_site(s, nums[s.pk], frame) for s in opened.sites]
    rows.sort(key=lambda r: (not r["has_data"], -(r["totals"]["cur"]["clicks"] or 0) if r["totals"] else 0, r["domain"]))
    used = [nums[s.pk] for s in opened.sites if nums[s.pk].get("totals") and nums[s.pk]["has_data"]]
    view = state.view
    return {
        "ok": True, "sites": rows, "totals": overview.combine_totals(used, "google"),
        "series": overview.combine(used, ["clicks", "impressions"], "google"),
        "buckets": overview.bucket_json(frame), "prev_buckets": overview.prev_bucket_json(frame),
        "range": overview.range_info(frame), "compare": overview.compare_info(frame),
        "through": overview._iso(frame.through), "earliest": overview._iso(frame.earliest),
        "min_date": overview._iso(frame.floor), "presets": overview._presets(frame),
        "compare_options": overview._compare_options(frame), "granularities": frame.granularities,
        "state": {"range": view.range_id, "cmp": view.compare, "f": []}, "warnings": overview._warnings(state, frame),
    }


@csrf_exempt
def sites(request, token):
    from tracker.share.api import _fail, not_found

    if request.method not in ("GET", "HEAD"):
        resp = _fail(405, "method", "This link is read only.")
        resp["Allow"] = "GET, HEAD"
        return resp
    try:
        opened = portals.find(request, token)
    except portals.Locked:
        return _fail(401, "locked", "Type the password again.")
    if opened is None:
        return not_found(request)
    try:
        data = numbers(opened, request.GET)
    except Exception:
        log.exception("Portal %s failed", opened.portal.prefix)
        return _fail(500, "server", "Something went wrong. Try again.")
    return _protect(JsonResponse(data), opened.portal)

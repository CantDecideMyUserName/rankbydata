import json
import logging

from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt

from reports import portals

from .. import setup_status
from ..access import can_edit
from ..api import engine
from ..api.common import BadInput, api, body, error, get_site, state_errors
from ..sources import offline
from . import links, options
from . import preview as previews

log = logging.getLogger(__name__)

READ = ("GET", "HEAD")


def protect(resp, framed=True):
    resp["Referrer-Policy"] = "no-referrer"
    resp["X-Robots-Tag"] = "noindex, nofollow"
    resp.setdefault("Cache-Control", "private, no-cache")
    if framed:
        resp.xframe_options_exempt = True
    else:
        # behind a password, never framed
        resp["X-Frame-Options"] = "DENY"
        resp["Content-Security-Policy"] = "frame-ancestors 'none'"
    if resp.status_code >= 400:
        # keep token out of logs
        resp._has_been_logged = True
    return resp


def _fail(status, code, message):
    return protect(JsonResponse({"ok": False, "error": {"code": code, "message": message}}, status=status))


# csrf logging would print token
@csrf_exempt
def not_found(request, token=None, rest=""):
    return _fail(404, "not_found", "Not found.")


def shared(view, name="", force=None):
    @csrf_exempt
    def wrapped(request, token, **kwargs):
        if request.method not in READ:
            resp = _fail(405, "method", "This link is read only.")
            resp["Allow"] = "GET, HEAD"
            return resp
        try:
            link = previews.find(request, token, kwargs["domain"])
        except portals.Locked:
            return _fail(401, "locked", "Type the password again.")
        section = name or kwargs["section"]
        if link is None or kwargs["domain"] != link.site.domain:
            return not_found(request)
        if not options.allowed(options.split(link.params)[1], section):
            return not_found(request)
        user = link.created_by
        if user is None or not user.is_active:
            return not_found(request)
        head = request.method == "HEAD"
        request.method = "GET"
        request.user = user
        q = options.guard(request.GET, link)
        for k, v in (force or {}).items():
            q[k] = v
        request.GET = q
        try:
            # no live Google calls
            with offline.no_live(offline.SHARED):
                resp = view(request, **kwargs)
        except Exception:
            log.exception("Share API failed on %s for link %s", view.__name__, link.prefix)
            return _fail(500, "server", "Something went wrong. Try again.")
        if resp.status_code == 200 and resp.get("Content-Type", "").startswith("application/json"):
            resp = JsonResponse(options.scrub(json.loads(resp.content), section, link))
        if head:
            resp.content = b""
        return protect(resp)

    wrapped.__name__ = getattr(view, "__name__", "shared")
    return wrapped


def wanted(request, site, now=None):
    # (stored text, warnings) from the page
    data = body(request)
    raw = data.get("params", "")
    if not isinstance(raw, str):
        raise BadInput("params must be text.")
    try:
        picked = options.clean(data["options"]) if "options" in data else now
        params, state, dropped = links.clean_params(raw, site, request.user)
    except ValueError as e:
        raise BadInput(str(e)) from None
    eng = engine.load("google")
    with state_errors(eng):
        eng.context.build_context(site, state, user=request.user)
    warnings = list(state.warnings)
    if dropped:
        warnings.append("A saved filter was not found and was left out.")
    return options.join(params, picked) if picked else params, warnings


def _password(request):
    # None: leave it as it is
    data = body(request)
    try:
        return portals.clean_password(data["password"]) if "password" in data else None
    except ValueError as e:
        raise BadInput(str(e)) from None


def _link_json(request, site, **extra):
    return JsonResponse({"ok": True, "link": links.link_json(links.live(site), request.user), **extra})


@api(("GET", "POST", "PATCH", "DELETE"))
def link(request, domain):
    site = get_site(request.user, domain)
    if request.method != "GET" and not can_edit(request.user, site):
        raise BadInput("You can look at this site, not change it.", code="read_only", status=403)
    if request.method == "GET":
        return _link_json(request, site, setup=setup_status.share(request.user), sections=options.ready(site))
    if request.method == "DELETE":
        links.revoke(site)
        return JsonResponse({"ok": True, "link": None})
    if request.method == "PATCH":
        now = links.live(site)
        if now is None:
            raise BadInput("There is no link to change. Make a new one.", code="not_found", status=404)
        params, warnings = wanted(request, site, options.split(now.params)[1])
        links.change(site, params, _password(request))
        return _link_json(request, site, warnings=warnings)
    setup = setup_status.share(request.user)
    if not setup["ready"]:
        return error(503, "not_configured", setup["title"], setup=setup)
    params, warnings = wanted(request, site)
    _, token = links.create(site, request.user, params, _password(request))
    resp = _link_json(request, site, url=links.url_for(token, "", request), warnings=warnings)
    resp.status_code = 201
    return resp


@api(("POST",))
def preview(request, domain):
    site = get_site(request.user, domain)
    params, warnings = wanted(request, site)
    token = previews.keep(request, site, params)
    return JsonResponse({"ok": True, "url": reverse("rt:share", args=[token]), "warnings": warnings})

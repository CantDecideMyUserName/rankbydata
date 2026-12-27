from django.conf import settings
from django.db.models import F
from django.http import HttpResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_safe

from competitors.views import icon_response
from dash import shell
from reports import files, portal_views, portals
from reports.design import look_for, look_for_sites

from ..models import ShareLink
from . import options
from . import preview as previews
from .api import not_found, protect



def _gone(request):
    return protect(render(request, "dash/share_gone.html", status=404))


def _shut(resp, password):
    if password:
        resp["Cache-Control"] = "private, no-store"
    return protect(resp, framed=not password)


def _boot(link, root, embed, preview):
    view, chosen = options.split(link.params)
    return {
        "base": root, "site": link.site.domain, "name": link.site.name, "page": "share", "section": "", "admin": False,
        "csrf": "", "login": root, "flags": settings.STATIC_URL + "dash/flags/",
        "toImage": static("dash/vendor/html-to-image.min.js"), "messages": [],
        "show": list(chosen.show), "fixed": chosen.fixed, "embed": embed, "preview": preview,
        "metrics": view.get("m", ""), "profiles": shell.named([link.site]),
    }


def _open_portal(request, token):
    # (opened, locked)
    try:
        return portals.find(request, token), None
    except portals.Locked as e:
        return None, e.opened


def _open_link(request, token):
    # (link, locked)
    try:
        return previews.find(request, token), None
    except portals.Locked as e:
        return None, e.opened


@csrf_exempt
def viewer(request, token, domain=None):
    opened, closed = _open_portal(request, token)
    link = None
    if not (opened or closed or domain):
        link, closed = _open_link(request, token)
    if request.method == "POST" and closed and domain is None:
        return portal_views.unlock(request, token, closed)
    if request.method not in ("GET", "HEAD"):
        resp = HttpResponse("This link is read only.", status=405, content_type="text/plain")
        resp["Allow"] = "GET, HEAD"
        return protect(resp)
    if closed:
        return portal_views.locked(request, token, closed, to=request.path if domain else "")
    if opened and domain is None:
        if not opened.preview:
            portals.seen(opened.portal)
        return portal_views.home(request, token, opened)
    if opened:
        return _portal_page(request, token, opened, domain)
    if link is None:
        return _gone(request)
    preview = previews.is_preview(token)
    if not preview:
        ShareLink.objects.filter(pk=link.pk).update(views=F("views") + 1, last_viewed=timezone.now())
    root, embed = reverse("rt:share", args=[token]), request.GET.get("embed") == "1"
    resp = render(request, "dash/share_view.html", {
        "site": link.site, "embed": embed, "boot": _boot(link, root, embed, preview), "client": look_for(link.site),
        "files": files.links(token),
        "icon": reverse("rt:share_icon", args=[token]), "logo": reverse("rt:share_logo", args=[token]),
    })
    return _shut(resp, link.password)


def _portal_page(request, token, opened, domain):
    site = opened.site(domain)
    if site is None:
        return _gone(request)
    link, embed = opened.link(site), request.GET.get("embed") == "1"
    root = reverse("rt:share", args=[token])
    boot = _boot(link, root, embed, opened.preview)
    has = {c["id"] for c in options.ready(site) if c["ready"]}
    boot["show"] = [k for k in boot["show"] if k in has]
    resp = render(request, "dash/share_view.html", {
        "site": site, "embed": embed, "boot": boot, "client": look_for_sites(opened.sites),
        "icon": reverse("rt:portal_icon", args=[token, site.domain]), "logo": reverse("rt:share_logo", args=[token]),
        "back": root, "portal": opened.portal, "files": files.links(token, site.domain),
    })
    return _shut(resp, opened.portal.password)


def _link_or_none(request, token, domain):
    try:
        return previews.find(request, token, domain)
    except portals.Locked:
        return None


@require_safe
def icon(request, token, domain=None):
    link = _link_or_none(request, token, domain)
    if link is None or (domain and link.site.domain != domain):
        return not_found(request)
    return protect(icon_response(link.site.domain, link.site))


@require_safe
def logo(request, token):
    # the password page shows it too
    opened, closed = _open_portal(request, token)
    link = None
    if not (opened or closed):
        link, closed = _open_link(request, token)
    found = opened or closed
    if found:
        data = look_for_sites(found.sites).logo()
    else:
        data = look_for(link.site).logo() if link else None
    if data is None:
        return not_found(request)
    resp = protect(HttpResponse(data, content_type="image/png"))
    resp["X-Content-Type-Options"] = "nosniff"
    resp["Content-Security-Policy"] = "default-src 'none'"
    return resp

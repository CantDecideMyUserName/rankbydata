from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_safe

from competitors.views import competitor_favicon, site_favicon
from tracker import profiles
from tracker.access import get_site_or_404, is_admin

from . import shell
from .pages import ADMIN_ONLY, OWNER_ONLY


@require_safe
@login_required
@cache_control(private=True, no_cache=True)
def site_page(request, domain, page, section=""):
    site = get_site_or_404(request.user, domain)
    template = "websites_only" if profiles.no_page(site, page, section) else page
    return render(request, f"dash/{template}.html", shell.context(request, page, site, section))


@require_safe
@login_required
@cache_control(private=True, no_cache=True)
def all_page(request, page, section=""):
    name = f"{page}/{section}"
    if (name in ADMIN_ONLY and not is_admin(request.user)) or (name in OWNER_ONLY and not request.user.is_superuser):
        raise Http404("Page not found.")
    return render(request, f"dash/{page}.html", shell.context(request, page, section=section))


@require_safe
@login_required
def site_home(request, domain):
    return redirect("dash:today", domain=get_site_or_404(request.user, domain).domain)


def _icon(resp):
    # a letter until the icon arrives
    if resp.get("Content-Type") == "image/svg+xml":
        resp["Cache-Control"] = "private, no-cache"
    return resp


def site_icon(request, domain):
    return _icon(site_favicon(request, domain))


def competitor_icon(request, domain, pk):
    return _icon(competitor_favicon(request, domain, pk))

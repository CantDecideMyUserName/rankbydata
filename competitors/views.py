from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import get_object_or_404

from tracker import profiles
from tracker.access import get_site_or_404

from . import favicon
from .models import Competitor


def _site(request, domain):
    return get_site_or_404(request.user, domain)


def _competitor(site, pk):
    return get_object_or_404(Competitor, site=site, pk=pk)


def icon_response(domain, site):
    icon = profiles.icon(site) if site.platform and site.domain == domain else favicon.get_icon(domain)
    if icon:
        ctype, data = icon
    else:
        ctype, data = "image/svg+xml", favicon.letter_svg(domain)
    resp = HttpResponse(data, content_type=ctype)
    resp["Cache-Control"] = "private, max-age=86400"
    resp["X-Content-Type-Options"] = "nosniff"
    resp["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    return resp


@login_required
def site_favicon(request, domain):
    site = _site(request, domain)
    return icon_response(site.domain, site)


@login_required
def competitor_favicon(request, domain, pk):
    site = _site(request, domain)
    return icon_response(_competitor(site, pk).domain, site)

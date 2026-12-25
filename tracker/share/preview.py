import re

from reports import portals, schedules

from ..access import sites_for
from ..models import ShareLink
from . import links

TOKEN = re.compile(r"preview-(\d{1,18})")
SESSION_KEY = "share_preview"


def keep(request, site, params):
    request.session[SESSION_KEY] = {**request.session.get(SESSION_KEY, {}), str(site.pk): params}
    return f"preview-{site.pk}"


def is_preview(token):
    return bool(TOKEN.fullmatch(token or "")) or portals.is_preview(token)


def _shared(request, token):
    link = links.resolve(token)
    if link and link.password and not portals.unlocked(request, link):
        raise portals.Locked(portals.Opened(link, [link.site]))
    return link


def find(request, token, domain=None):
    if not TOKEN.fullmatch(token or ""):
        return _shared(request, token) or schedules.find(token) or portals.page_link(request, token, domain)
    # the owner looks before sharing
    pk = TOKEN.fullmatch(token)[1]
    params = request.session.get(SESSION_KEY, {}).get(pk)
    site = sites_for(request.user).filter(pk=pk, active=True).first() if params is not None else None
    return ShareLink(site=site, params=params, created_by=request.user, prefix="preview") if site else None

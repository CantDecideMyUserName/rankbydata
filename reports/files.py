import logging
import re
import threading

from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_safe

from accounts.ratelimit import client_ip, network, too_many
from tracker.api.common import BadInput
from tracker.share import preview as previews

from . import content, design, portal_views, portals

log = logging.getLogger(__name__)
KINDS = {"pdf": "application/pdf",
         "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
NAMES = (("PDF", "pdf"), ("Excel", "xlsx"))
PER_MINUTE = 5
# one per process, each takes seconds
making = threading.BoundedSemaphore()
PATIENCE = 4


def links(token, domain=None):
    args = [token, domain] if domain else [token]
    return [(name, reverse("rt:portal_file" if domain else "rt:share_file", args=[*args, kind])) for name, kind in NAMES]


def name_of(site, dates, kind, search=content.KINDS["web"]):
    what = "" if search == content.KINDS["web"] else search.replace("Google ", "").lower()
    name = re.sub(r"[^\w.-]+", "-", f"{site.file_name} {what}".strip())
    return f"{name}-{dates['start']}-to-{dates['end']}.{kind}"


def make(link, look, kind, query=None):
    # (file name, bytes), heavy parts loaded late
    if kind == "xlsx":
        from . import sheets

        dates, data = sheets.make(link, look, query)
        return name_of(link.site, dates, kind), data
    from . import pdf

    report = content.build(link, query)
    return name_of(link.site, report.range, kind, report.kind), pdf.make(report, look)


def _said(request, words, status):
    from tracker.share.api import protect

    return protect(render(request, "dash/share_gone.html", {"words": words}, status=status))


# (link, look) or a page to show
def _open(request, token, domain):
    from tracker.share.views import _gone

    try:
        opened = portals.find(request, token)
    except portals.Locked as e:
        # never tells what is inside
        if not domain:
            return None, _gone(request)
        back = reverse("rt:portal_site", args=[token, domain])
        return None, portal_views.locked(request, token, e.opened, status=401, to=back)
    if opened:
        site = opened.site(domain or "")
        return ((opened.link(site), design.look_for_sites(opened.sites)), None) if site else (None, _gone(request))
    try:
        link = None if domain else previews.find(request, token)
    except portals.Locked as e:
        return None, portal_views.locked(request, token, e.opened, status=401)
    if link is None or link.created_by is None or not link.created_by.is_active:
        return None, _gone(request)
    return (link, design.look_for(link.site)), None


def _later(request, words, status=429):
    said = _said(request, words, status)
    said["Retry-After"] = "60"
    return said


@csrf_exempt
@require_safe
def report(request, token, kind, domain=None):
    from tracker.share.api import not_found, protect

    if kind not in KINDS:
        return not_found(request)
    found, page = _open(request, token, domain)
    if page:
        return page
    link, look = found
    if too_many("share-file", network(client_ip(request)), PER_MINUTE, 60):
        return _later(request, f"You can download {PER_MINUTE} files a minute. Try again in a minute.")
    if not making.acquire(timeout=PATIENCE):
        return _later(request, "Other files are being made right now. Try again in a minute.", 503)
    try:
        name, data = make(link, look, kind, request.GET)
    except BadInput as e:
        return _said(request, str(e), 400)
    except OverflowError:
        return _said(request, "Those dates are out of range.", 400)
    except Exception:
        log.exception("Report file failed for link %s", link.prefix)
        return _said(request, "This file could not be made. Try again in a minute.", 500)
    finally:
        making.release()
    resp = HttpResponse(data, content_type=KINDS[kind])
    resp["Content-Disposition"] = f'attachment; filename="{name}"'
    resp["Cache-Control"] = "private, no-store"
    resp["X-Content-Type-Options"] = "nosniff"
    return protect(resp)

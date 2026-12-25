import logging
import re
import threading
from datetime import date

from django.db import connection as db
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone

from .. import sync_clarity
from ..access import is_admin, owns_site
from ..api.common import BadInput, api, body, get_site
from ..crypto import encrypt
from ..models import ClarityConnection
from ..sources import clarity, creds
from . import report

log = logging.getLogger(__name__)
PROJECT = re.compile(r"[a-z0-9]{4,40}")
IN_URL = re.compile(r"/view/([a-z0-9]{4,40})(?:[/?#]|$)", re.I)
MAX_TOKEN = 4000


def conn_json(conn, manage, user=None):
    if conn is None:
        return None
    out = {"project_id": conn.project_id, "created": conn.created, "last_ok": conn.last_ok,
           "last_error": conn.last_error if is_admin(user) else creds.public_error(conn.last_error),
           "open_url": f"https://clarity.microsoft.com/projects/view/{conn.project_id}/"}
    if manage:
        left = clarity.DAILY_LIMIT
        if conn.calls_day == sync_clarity.utc_today():
            left -= conn.calls
        out["requests_left"] = max(0, left)
    return out


def clean_project(value):
    value = value.strip() if isinstance(value, str) else ""
    found = IN_URL.search(value)
    value = (found.group(1) if found else value).lower()
    if not PROJECT.fullmatch(value):
        raise BadInput("Enter the project ID from the address of your Clarity project.")
    return value


def clean_token(value):
    value = value.strip() if isinstance(value, str) else ""
    if not value:
        raise BadInput("Enter your Clarity API token.")
    if len(value) > MAX_TOKEN or not re.fullmatch(r"[\x21-\x7e]+", value):
        raise BadInput("That does not look like a Clarity API token.")
    return value


def _rest(site):
    try:
        sync_clarity.sync(site, dims=[d for d in clarity.DIMS if d != "site"], log=log.info)
    except Exception:
        log.exception("First Clarity sync for %s failed", site.domain)
    finally:
        db.close()


def _launch(site):
    threading.Thread(target=_rest, args=(site,), name=f"clarity-{site.pk}", daemon=True).start()


def connect(user, site, project_id, token):
    project_id, token = clean_project(project_id), clean_token(token)
    # check before replacing a working token
    try:
        rows = clarity.parse(clarity.fetch(token, "site"), "site")
    except clarity.LimitReached as e:
        raise BadInput(str(e), code="limit", status=429) from None
    except clarity.ClarityError as e:
        raise BadInput(str(e), code="clarity") from None
    today = sync_clarity.utc_today()
    with transaction.atomic():
        conn = ClarityConnection.objects.select_for_update().filter(site=site).first()
        used = conn.calls if conn and conn.project_id == project_id and conn.calls_day == today else 0
        conn = conn or ClarityConnection(site=site)
        conn.owner, conn.project_id, conn.secret = user, project_id, encrypt(token)
        conn.calls_day, conn.calls = today, min(used + 1, clarity.DAILY_LIMIT)
        conn.last_ok, conn.last_error = timezone.now(), ""
        conn.save()
        sync_clarity.store(conn, "site", rows)
        transaction.on_commit(lambda: _launch(site))
    return conn


def _date(params, name):
    value = params.get(name)
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise BadInput(f"{name} must be a date like 2026-01-31.") from None


@api(("GET",))
def report_view(request, domain):
    site = get_site(request.user, domain)
    params = {"range": request.GET.get("range"), "start": _date(request.GET, "start"),
              "end": _date(request.GET, "end")}
    manage = owns_site(request.user, site)
    conn = ClarityConnection.objects.filter(site=site).first()
    return JsonResponse({"ok": True, "can_manage": manage, "connection": conn_json(conn, manage, request.user),
                         **report.build(site, params)})


@api(("POST", "DELETE"))
def connection_view(request, domain):
    site = get_site(request.user, domain)
    if not owns_site(request.user, site):
        raise BadInput("Only the owner of this site can change the Clarity connection.", code="forbidden", status=403)
    if request.method == "DELETE":
        ClarityConnection.objects.filter(site=site).delete()
        return JsonResponse({"ok": True})
    data = body(request)
    conn = connect(request.user, site, data.get("project_id"), data.get("token"))
    return JsonResponse({"ok": True, "connection": conn_json(conn, True, request.user)}, status=201)

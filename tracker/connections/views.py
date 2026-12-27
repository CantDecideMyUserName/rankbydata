from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.http import require_GET

from tracker import profiles
from tracker.api.common import BadInput
from tracker.models import GoogleConnection

from . import actions, bing_oauth, oauth

SCAN_KEY = "google_scan"
FROM_KEY = "google_from"
# known pages only, never an address
STARTS = {"setup": "dash:setup"}


def _account_page(pick=None):
    url = reverse("dash:account_connections")
    return redirect(f"{url}?choose={pick}" if pick else url)


def _start(request):
    return STARTS.get(request.session.pop(FROM_KEY, None))


def _return(request):
    start = _start(request)
    return redirect(start) if start else _account_page()


@login_required
@require_GET
def google_connect(request):
    request.session.pop(FROM_KEY, None)
    if request.GET.get("from") in STARTS:
        request.session[FROM_KEY] = request.GET["from"]
    pk = request.GET.get("account", "")
    conn = actions.find_conn("google", request.user, int(pk)) if pk.isascii() and pk.isdigit() else None
    again = conn is not None and conn.kind == GoogleConnection.OAUTH
    try:
        url = oauth.begin(request, consent=again, email=conn.client_email if again else "")
    except oauth.OAuthError as e:
        messages.error(request, str(e))
        return _return(request)
    return redirect(url)


@require_GET
def google_callback(request):
    if not request.user.is_authenticated:
        return redirect_to_login(reverse("dash:account_connections"))
    try:
        pending = oauth.claim(request)
        problem = request.GET.get("error")
        if problem == "access_denied":
            messages.warning(request, "You cancelled at Google, so nothing was connected.")
            return _return(request)
        if problem:
            raise oauth.OAuthError(oauth.REFUSED)
        conn = oauth.finish(request, pending)
    except oauth.ConsentNeeded as e:
        return redirect(oauth.begin(request, consent=True, email=e.email))
    except oauth.OAuthError as e:
        messages.error(request, str(e))
        return _return(request)
    request.session.pop(SCAN_KEY, None)
    messages.success(request, f"{conn.client_email} is connected.")
    if not conn.has_scope(oauth.ANALYTICS) and oauth.asks_analytics(request.user):
        messages.warning(request, oauth.NO_ANALYTICS)
    start = _start(request)
    if start:
        return redirect(f"{reverse(start)}?step=sites&account={conn.pk}")
    return _account_page(conn.pk)


def scan(request, pk, fresh=False):
    conn = actions.get_conn("google", request.user, pk)
    seen = request.session.get(SCAN_KEY)
    if not fresh and seen and seen["conn"] == conn.pk and conn.live:
        return conn, profiles.unpack(seen["props"]), seen["ga4"], []
    conn, props, ga4_props, errors = actions.google_sites(request.user, pk)
    request.session[SCAN_KEY] = {"conn": conn.pk, "props": profiles.pack(props), "ga4": ga4_props}
    return conn, props, ga4_props, errors


@login_required
@require_GET
def bing_connect(request):
    request.session.pop(FROM_KEY, None)
    if request.GET.get("from") in STARTS:
        request.session[FROM_KEY] = request.GET["from"]
    try:
        return redirect(bing_oauth.begin(request))
    except oauth.OAuthError as e:
        messages.error(request, str(e))
        return _bing_return(request)


def _bing_return(request):
    start = _start(request)
    return redirect(f"{reverse(start)}?step=more") if start else _account_page()


@require_GET
def bing_callback(request):
    if not request.user.is_authenticated:
        return redirect_to_login(reverse("dash:account_connections"))
    try:
        bing_oauth.claim(request)
        problem = request.GET.get("error")
        if problem == "access_denied":
            messages.warning(request, "You cancelled at Bing, so nothing was connected.")
            return _bing_return(request)
        if problem:
            raise oauth.OAuthError(bing_oauth.REFUSED)
        done = bing_oauth.finish(request)
    except (oauth.OAuthError, BadInput) as e:
        now = actions.bing_of(request.user)
        if str(e) == bing_oauth.EXPIRED and now and now.live:
            # Back button or a second tab
            messages.info(request, "Bing is already connected.")
        else:
            messages.error(request, str(e))
        return _bing_return(request)
    n = len(done["added"]) + len(done["linked"])
    messages.success(request, f"Bing is connected, {n} site{'' if n == 1 else 's'} added." if n else "Bing is connected.")
    for text in done["notes"]:
        messages.warning(request, text)
    return _bing_return(request)

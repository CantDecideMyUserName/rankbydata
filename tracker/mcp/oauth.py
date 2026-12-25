import json
from functools import wraps
from urllib.parse import urlencode, urlsplit

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_safe

from accounts.ratelimit import client_ip, network, too_many

from .. import setup_status
from ..access import sites_for
from ..api.common import BadInput
from . import auth, clients, grants
from .api import APP_LEVELS, check_room, mcp_url

BODY_MAX = 10 * 1024
STATE_MAX = 2000
SCOPES = list(APP_LEVELS)
TOO_MANY = "Too many tries. Wait a while, then try again."


def issuer(request):
    return mcp_url(request).removesuffix("/mcp/")


def challenge_header(request, sent):
    parts = ['error="invalid_token"'] if sent else []
    base = setup_status.base_url(request)
    if base:
        # names the address asked for
        parts += [f'resource_metadata="{base}/.well-known/oauth-protected-resource{request.path}"',
                  f'scope="{" ".join(SCOPES)}"']
    return f"Bearer {', '.join(parts)}".strip()


def _metadata(data):
    resp = JsonResponse(data)
    resp["Cache-Control"] = "public, max-age=300"
    return resp


@require_safe
def resource_metadata(request, tail="/mcp/"):
    at = issuer(request)
    if not at:
        return JsonResponse({"error": "not_found"}, status=404)
    return _metadata({"resource": at + tail, "authorization_servers": [at], "scopes_supported": SCOPES,
                      "bearer_methods_supported": ["header"], "resource_name": "Rank by Data"})


@require_safe
def server_metadata(request):
    at = issuer(request)
    if not at:
        return JsonResponse({"error": "not_found"}, status=404)
    base = setup_status.base_url(request)
    return _metadata({
        "issuer": at,
        "authorization_endpoint": base + reverse("rt:oauth_authorize"),
        "token_endpoint": base + reverse("rt:oauth_token"),
        "registration_endpoint": base + reverse("rt:oauth_register"),
        "revocation_endpoint": base + reverse("rt:oauth_revoke"),
        "scopes_supported": [*SCOPES, grants.OFFLINE],
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "code_challenge_methods_supported": ["S256"],
        "client_id_metadata_document_supported": True,
        "authorization_response_iss_parameter_supported": True,
    })


def _is_ours(request, resource):
    def plain(url):
        parts = urlsplit(url)
        return parts.scheme.lower(), parts.netloc.lower(), parts.path.removesuffix("/"), parts.query, parts.fragment
    try:
        return plain(resource) == plain(mcp_url(request))
    except ValueError:
        return False


class Problem(Exception):
    def __init__(self, text, back="", host=""):
        super().__init__(text)
        self.text, self.back, self.host = text, back, host


def _back_to(request, url, **answer):
    answer = {k: v for k, v in answer.items() if v} | {"iss": issuer(request)}
    return f"{url}{'&' if '?' in url else '?'}{urlencode(answer)}"


def _read_ask(request):
    given = request.GET
    if any(len(v) > 1 for _, v in given.lists()):
        raise Problem("The app sent the same thing twice.")
    if not issuer(request):
        raise Problem("The server's public address is not set yet.")

    def may_fetch():
        return not too_many("oauth-document", request.user.pk, 20, 600)

    try:
        client = clients.find(given.get("client_id", ""), may_fetch)
    except clients.BadClient as e:
        raise Problem(e.message)
    if client is None:
        raise Problem("This app is not registered here. Remove Rank by Data from the app, then add it again.")
    url, state = given.get("redirect_uri", ""), given.get("state", "")
    if not clients.returns_to(client, url):
        raise Problem("The app wants to go back to an address it did not register.")
    if len(state) > STATE_MAX:
        raise Problem("The app sent too much data.")

    def refuse(code, text):
        # never an automatic redirect
        raise Problem(text, _back_to(request, url, error=code, state=state), clients.host_of(url))

    if given.get("response_type") != "code":
        refuse("unsupported_response_type", "The app asked for a kind of sign-in this server does not have.")
    if given.get("code_challenge_method") != "S256" or not grants.CHALLENGE.fullmatch(given.get("code_challenge", "")):
        refuse("invalid_request", "The app did not send an S256 code challenge.")
    if "resource" in given and not _is_ours(request, given["resource"]):
        refuse("invalid_target", "The app asked for a different server.")
    return {"client": client, "url": url, "state": state, "challenge": given["code_challenge"],
            "offline": grants.OFFLINE in given.get("scope", "").split()}


def _picked(request, sites):
    level, which = request.POST.get("level"), request.POST.get("which")
    if level not in APP_LEVELS:
        raise BadInput("Choose what the app can do.")
    if which == "all":
        return level, ()
    asked = set(request.POST.getlist("sites"))
    if which != "some" or not asked:
        raise BadInput("Choose at least one site.")
    found = [s for s in sites if s.domain in asked]
    if len(found) != len(asked):
        raise BadInput("Site not found.")
    return level, found


def _page(request, name, ctx, status=200):
    resp = render(request, f"rt/{name}.html", ctx, status=status)
    resp["X-Frame-Options"] = "DENY"
    resp["Content-Security-Policy"] = "frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
    return resp


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def authorize(request):
    try:
        ask = _read_ask(request)
        if not auth.may_connect(request.user):
            raise Problem("This account cannot connect AI apps.")
        check_room(request.user)
    except Problem as e:
        return _page(request, "connect_problem", {"text": e.text, "back": e.back, "host": e.host}, 400)
    except BadInput as e:
        return _page(request, "connect_problem", {"text": str(e)}, e.status)
    client, url = ask["client"], ask["url"]
    sites, wrong = list(sites_for(request.user).order_by("domain")), ""
    if request.method == "POST":
        try:
            level, only = _picked(request, sites)
        except BadInput as e:
            wrong = str(e)
        else:
            code = grants.open_code(request.user, client, url, ask["challenge"], level, only, ask["offline"])
            resp = HttpResponseRedirect(_back_to(request, url, code=code, state=ask["state"]))
            resp.status_code = 303
            return resp
    chosen = set(request.POST.getlist("sites"))
    home = clients.host_of(client.client_id)
    return _page(request, "connect_app", {
        "app": client, "app_host": home if home != clients.host_of(url) else "", "host": urlsplit(url).netloc,
        "local": clients.is_local(url), "wrong": wrong,
        "level": "change" if request.POST.get("level") == "change" else "read",
        "some": request.POST.get("which") == "some", "sites": [(s.domain, s.domain in chosen) for s in sites],
        "cancel": _back_to(request, url, error="access_denied", state=ask["state"]),
    }, 400 if wrong else 200)


def _answer(data, status=200):
    resp = JsonResponse(data, status=status)
    resp["Cache-Control"] = "no-store"
    resp["Pragma"] = "no-cache"
    return resp


def _no(code, message, status=400):
    return _answer({"error": code, "error_description": message}, status)


def endpoint(scope, limit, seconds):
    def wrap(view):
        @csrf_exempt
        @wraps(view)
        def inner(request):
            if request.method != "POST":
                resp = HttpResponse(status=405)
                resp["Allow"] = "POST"
                return resp
            if too_many(scope, network(client_ip(request)), limit, seconds):
                resp = _no("rate_limited", TOO_MANY, 429)
                resp["Retry-After"] = str(seconds)
                return resp
            if int(request.META.get("CONTENT_LENGTH") or 0) > BODY_MAX:
                return _no("invalid_request", "The request is too big.", 413)
            return view(request)
        return inner
    return wrap


@endpoint("oauth-register", 30, 600)
def register(request):
    try:
        client = clients.register(json.loads(request.body))
    except (ValueError, RecursionError):
        return _no("invalid_client_metadata", "Send a JSON object.")
    except clients.BadClient as e:
        return _no(e.code, e.message)
    return _answer({"client_id": client.client_id, "client_id_issued_at": int(client.created.timestamp()),
                    "client_name": client.name, "redirect_uris": client.redirect_uris,
                    "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                    "token_endpoint_auth_method": "none"}, 201)


@endpoint("oauth-token", 300, 60)
def token(request):
    given = request.POST
    kind = given.get("grant_type")
    if any(len(v) > 1 for _, v in given.lists()):
        return _no("invalid_request", "Send each field once.")
    if kind not in ("authorization_code", "refresh_token"):
        return _no("unsupported_grant_type", "Use authorization_code or refresh_token.")
    needed = ("code", "redirect_uri", "code_verifier") if kind == "authorization_code" else ("refresh_token",)
    missing = [k for k in ("client_id", *needed) if not given.get(k)]
    if missing:
        return _no("invalid_request", f"Missing: {', '.join(missing)}.")
    if "resource" in given and not _is_ours(request, given["resource"]):
        return _no("invalid_target", "These tokens only work on this server.")
    client = clients.known(given["client_id"])
    if client is None:
        return _no("invalid_client", "Register this app again.", 401)
    try:
        if kind == "refresh_token":
            return _answer(grants.swap_refresh(given["refresh_token"], client))
        return _answer(grants.swap_code(given["code"], client, given["redirect_uri"], given["code_verifier"]))
    except grants.Refused as e:
        return _no(e.code, e.message)


@endpoint("oauth-revoke", 300, 60)
def revoke(request):
    if not request.POST.get("token"):
        return _no("invalid_request", "Missing: token.")
    # same answer for unknown tokens
    grants.revoke(request.POST["token"], request.POST.get("client_id", ""))
    return _answer({})

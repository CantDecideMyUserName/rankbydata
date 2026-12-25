import base64
import binascii
import json
import logging

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from .. import setup_status
from . import auth, oauth, tools

log = logging.getLogger(__name__)

# these start with initialize
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
# these describe themselves per request
MODERN_VERSIONS = ("2026-07-28",)
CAPABILITIES = {"tools": {"listChanged": False}}
SERVER_INFO = {"name": "rank-by-data", "version": "1.0"}
INSTRUCTIONS = (
    "Rank by Data holds Google Search Console, Bing and GA4 data for the owner's sites, stored daily. "
    "Start with get_sites to get domains. Dates are YYYY-MM-DD. range takes presets like 7d, 28d, 3m, 12m "
    "or start and end. Filters look like query:contains:trail or page:equals:https://example.com/a. "
    "Group by content_group or topic_cluster to read whole sections of a site at once. "
    "Risky admin tools change nothing until called again with confirm: true; the first answer says what would "
    "happen."
)

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
HEADER_MISMATCH = -32020
UNSUPPORTED_VERSION = -32022

META = "io.modelcontextprotocol/"
LIST_TTL = 5 * 60 * 1000


def _reply(mid, result):
    return JsonResponse({"jsonrpc": "2.0", "id": mid, "result": result})


def _error(mid, code, message, status=200, data=None):
    error = {"code": code, "message": message, **({"data": data} if data else {})}
    return JsonResponse({"jsonrpc": "2.0", "id": mid, "error": error}, status=status)


def _unauthorized(request):
    resp = JsonResponse({"error": "invalid_token"}, status=401)
    resp["WWW-Authenticate"] = oauth.challenge_header(request, "HTTP_AUTHORIZATION" in request.META)
    return resp


def _origin_ok(request):
    origin = request.META.get("HTTP_ORIGIN", "").lower()
    # desktop apps send their own schemes
    if not origin.startswith(("http://", "https://")) and origin != "null":
        return True
    return origin in {f"{request.scheme}://{request.get_host()}".lower(), setup_status.base_url(request).lower(),
                      *settings.MCP_ORIGINS}


def _initialize(params):
    asked = params.get("protocolVersion") if isinstance(params, dict) else None
    version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
    return {"protocolVersion": version, "capabilities": CAPABILITIES, "serverInfo": SERVER_INFO,
            "instructions": INSTRUCTIONS}


def _call(request, params):
    if not isinstance(params, dict) or not isinstance(params.get("name"), str):
        raise tools.BadParams("Send the tool name.")
    args = params.get("arguments", {})
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise tools.BadParams("arguments must be an object.")
    return tools.run(request, params["name"], args)


def _tools(request):
    return {"tools": tools.listing(request.user, request.api_key.level)}


def _version(request, params):
    meta = params.get("_meta") if isinstance(params, dict) else None
    inside = meta.get(META + "protocolVersion") if isinstance(meta, dict) else None
    return request.META.get("HTTP_MCP_PROTOCOL_VERSION"), inside


def _header(request, name):
    value = request.META.get(name, "")
    if value.startswith("=?base64?") and value.endswith("?="):
        try:
            return base64.b64decode(value[9:-2], validate=True).decode()
        except (binascii.Error, ValueError):
            return None
    return value


def _mismatch(request, method, params, header, inside):
    if header != inside:
        return "MCP-Protocol-Version does not match _meta."
    if request.META.get("HTTP_MCP_METHOD") != method:
        return "Mcp-Method does not match the body."
    if method == "tools/call" and _header(request, "HTTP_MCP_NAME") != params.get("name"):
        return "Mcp-Name does not match the body."
    return ""


def _finished(result, **extra):
    return {"resultType": "complete", **result, **extra, "_meta": {META + "serverInfo": SERVER_INFO}}


def _nothing_to_listen_to(mid):
    about = {"_meta": {META + "subscriptionId": mid}}
    lines = ({"jsonrpc": "2.0", "method": "notifications/subscriptions/acknowledged",
              "params": {**about, "notifications": {}}},
             {"jsonrpc": "2.0", "id": mid, "result": {"resultType": "complete", **about}})
    resp = HttpResponse("".join(f"event: message\ndata: {json.dumps(m)}\n\n" for m in lines),
                        content_type="text/event-stream")
    resp["X-Accel-Buffering"] = "no"
    return resp


def _modern(request, mid, method, params, header, inside):
    if not isinstance(params, dict) or not isinstance(params.get("_meta"), dict) or inside is None \
            or not isinstance(params["_meta"].get(META + "clientCapabilities"), dict):
        return _error(mid, INVALID_PARAMS, "_meta needs protocolVersion and clientCapabilities.", status=400)
    wrong = _mismatch(request, method, params, header, inside)
    if wrong:
        return _error(mid, HEADER_MISMATCH, wrong, status=400)
    if method == "server/discover":
        return _reply(mid, _finished({"supportedVersions": [*MODERN_VERSIONS, *PROTOCOL_VERSIONS],
                                      "capabilities": CAPABILITIES, "instructions": INSTRUCTIONS},
                                     ttlMs=LIST_TTL, cacheScope="private"))
    if method == "tools/list":
        return _reply(mid, _finished(_tools(request), ttlMs=LIST_TTL, cacheScope="private"))
    if method == "tools/call":
        return _reply(mid, _finished(_call(request, params)))
    if method == "subscriptions/listen":
        return _nothing_to_listen_to(mid)
    return _error(mid, METHOD_NOT_FOUND, f"Unknown method {method}.", status=404)


@csrf_exempt
def endpoint(request):
    if not _origin_ok(request):
        return _error(None, INVALID_REQUEST, "This web page may not call this server.", status=403)
    if request.method != "POST":
        resp = HttpResponse(status=405)
        resp["Allow"] = "POST"
        return resp
    key = auth.authenticate(request)
    if key is None:
        return _unauthorized(request)
    wait = auth.over_limit(key)
    if wait:
        resp = JsonResponse({"error": "rate_limited"}, status=429)
        resp["Retry-After"] = str(wait)
        return resp
    try:
        msg = json.loads(request.body or b"")
    except (ValueError, UnicodeDecodeError):
        return _error(None, PARSE_ERROR, "Parse error.", status=400)
    if isinstance(msg, list):
        return _error(None, INVALID_REQUEST, "Send one message per request.", status=400)
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return _error(None, INVALID_REQUEST, "Not a JSON-RPC 2.0 message.", status=400)
    method = msg.get("method")
    if "method" not in msg or "id" not in msg:
        # notifications and client replies
        return HttpResponse(status=202)
    mid = msg["id"]
    if not isinstance(method, str) or not isinstance(mid, (str, int)) or isinstance(mid, bool):
        return _error(None, INVALID_REQUEST, "Bad method or id.", status=400)
    params = msg.get("params") or {}
    header, inside = _version(request, params)
    asked = inside or header
    known = (*MODERN_VERSIONS, *PROTOCOL_VERSIONS)
    if asked and asked not in known and method != "initialize":
        return _error(mid, UNSUPPORTED_VERSION, "Unsupported protocol version", status=400,
                      data={"supported": known, "requested": asked})
    try:
        if method == "initialize":
            return _reply(mid, _initialize(params))
        if asked in MODERN_VERSIONS or header in MODERN_VERSIONS:
            return _modern(request, mid, method, params, header, inside)
        if method == "ping":
            return _reply(mid, {})
        if method == "tools/list":
            return _reply(mid, _tools(request))
        if method == "tools/call":
            return _reply(mid, _call(request, params))
        return _error(mid, METHOD_NOT_FOUND, f"Unknown method {method}.")
    except tools.BadParams as e:
        return _error(mid, INVALID_PARAMS, str(e))
    except Exception:
        log.exception("MCP %s failed", method)
        return _error(mid, INTERNAL_ERROR, "Internal error.")

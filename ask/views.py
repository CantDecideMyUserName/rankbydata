from django.http import JsonResponse, StreamingHttpResponse
from django.views.decorators.debug import sensitive_variables

from tracker.access import is_admin
from tracker.api.common import BadInput, api, body, get_site

from . import free, keys, limits
from .chat import Answer


def _state(user, site=None):
    resp = JsonResponse(keys.state(user, site))
    resp["Cache-Control"] = "no-store"
    return resp


@api(("GET", "PUT", "DELETE"))
@sensitive_variables()
def ai_key(request):
    if request.method == "PUT":
        data = body(request)
        limits.rate(request.user, "ai-key", limits.KEY_CHECKS, "Too many tries. Wait a few minutes, then try again.")
        keys.save(request.user, data.get("provider"), data.get("key"), data.get("model"))
    elif request.method == "DELETE":
        keys.remove(request.user)
    elif request.GET.get("site"):
        return _state(request.user, get_site(request.user, request.GET["site"]))
    return _state(request.user)


@api(("POST", "DELETE"))
def agree(request):
    if request.method == "DELETE":
        free.withdraw(request.user)
        return _state(request.user)
    if not free.offered(request.user):
        raise keys.no_key()
    # the name they saw, if sent
    if body(request).get("provider") not in (None, free.host_name()):
        raise keys.need_consent()
    free.agree(request.user)
    return _state(request.user)


@api(("POST",))
def ask(request, domain):
    site = get_site(request.user, domain)
    data = body(request)
    question, history = limits.question(data), limits.history(data)
    key = keys.choose(request.user, site, counted=True)
    limits.rate(request.user, "ask", limits.ASKS,
                "You have asked a lot of questions. Wait a few minutes, then ask again.")
    holder = keys.holder(request.user, site)
    limits.team_rate(request.user, holder)
    provider = keys.connect(key)
    try:
        slot = limits.take_slot(request.user, counted=key is None and not is_admin(request.user),
                                holder=holder)
    except BadInput:
        provider.close()
        raise
    resp = StreamingHttpResponse(Answer(request, site, key, provider, slot, question, history),
                                 content_type="application/x-ndjson")
    resp["Cache-Control"] = "no-store"
    # nginx would hold the stream back
    resp["X-Accel-Buffering"] = "no"
    return resp

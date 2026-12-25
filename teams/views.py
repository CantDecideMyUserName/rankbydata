from django.contrib import messages
from django.shortcuts import redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from accounts import services
from accounts.views import HOUR, TOO_MANY, limited, page
from tracker.api.common import BadInput

from . import actions


@sensitive_post_parameters("token")
@never_cache
@require_http_methods(["GET", "POST"])
def join(request):
    # the link carries #token, out of logs
    if request.method == "POST":
        if limited(request, "team-join", 30, HOUR):
            return page(request, "join", {"problem": TOO_MANY}, 429)
        raw = request.POST.get("token", "")[:200]
        if actions.open_invite(raw) is None:
            return page(request, "join", {"problem": actions.OVER}, 400)
        services.keep_invite(request, raw)
        return redirect("accounts:join")
    raw = services.kept_invite(request)
    if not raw:
        return page(request, "join")
    invite = actions.open_invite(raw)
    if invite is None:
        services.forget_invite(request)
        return page(request, "join", {"problem": actions.OVER}, 400)
    if not request.user.is_authenticated:
        return page(request, "join", {"invite": invite, "role": actions.LABELS[invite.role],
                                      "to": actions.hidden_email(invite.email), "team": str(invite.team)})
    services.forget_invite(request)
    try:
        team = actions.join(request, raw)
    except BadInput as e:
        return page(request, "join", {"problem": str(e), "wrong_login": e.status == 403}, e.status)
    messages.success(request, f"You joined {team}.")
    return redirect(services.home_url())

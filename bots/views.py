from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.debug import sensitive_variables
from django.views.decorators.http import require_GET

from accounts.ratelimit import too_many
from tracker import access
from tracker.connections.oauth import OAuthError

from . import cloudflare, engine, signin


def _own(user, domain):
    site = access.sites_for(user).filter(domain=domain).first()
    if site is None or not access.owns_site(user, site):
        raise Http404
    return site


@login_required
@require_GET
def start(request):
    site = _own(request.user, request.GET.get("site", ""))
    if not signin.available(request):
        raise Http404
    if too_many("bots-token", request.user.pk, 10, 600):
        messages.error(request, "You have tried this many times. Wait 10 minutes, then try again.")
        return redirect("dash:bots", site.domain)
    return redirect(signin.begin(request, site))


@sensitive_variables()
@require_GET
def callback(request):
    if not request.user.is_authenticated:
        return redirect_to_login(reverse("dash:home"))
    try:
        pending = signin.claim(request)
    except OAuthError as e:
        messages.error(request, str(e))
        return redirect("dash:home")
    site, problem = _own(request.user, pending["site"]), request.GET.get("error")
    try:
        if problem == "access_denied":
            messages.warning(request, "You cancelled at Cloudflare, so nothing was connected.")
        elif problem or not request.GET.get("code") or request.GET.get("iss", signin.HOME) != signin.HOME:
            raise cloudflare.CloudflareError("app")
        else:
            engine.connect_login(site, signin.finish(request, pending))
            messages.success(request, f"Connected. Reading the last {cloudflare.MOST_DAYS} days")
    except cloudflare.CloudflareError as e:
        messages.error(request, cloudflare.say(e.code, site.domain, e.zone, login=True))
    return redirect("dash:bots", site.domain)

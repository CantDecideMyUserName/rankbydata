from django.http import JsonResponse
from django.urls import path

from aisearch import report
from tracker.analytics import state as gstate
from tracker.api import engine
from tracker.api.common import api, cache_key, cached, get_site, state_errors
from tracker.api.views import section_data

PARTS = {"": "overview", "pages/": "pages", "events/": "events"}


def _view(part):
    @api(("GET",))
    def view(request, domain):
        site = get_site(request.user, domain)
        return JsonResponse(section_data(request.user, site, request.GET, f"ai-traffic:{part}",
                                         f"tracker.analytics.ga4.ai_traffic:{part}", lambda eng, qd: {}, "ga4"))

    return view


def _google(fn):
    @api(("GET",))
    def view(request, domain):
        site, user = get_site(request.user, domain), request.user
        with state_errors(engine.load()):
            state = gstate.parse_state(request.GET)

        def compute():
            with state_errors(engine.load()):
                return {"ok": True, **fn(site, state, user)}

        key = cache_key(site, user, f"google-ai:{fn.__name__}", [gstate.state_to_query(state), list(state.warnings)])
        # a failed answer is asked again
        return JsonResponse(cached(key, compute, lambda r: (r["unavailable"] or {}).get("code") != "live_error"))

    return view


urlpatterns = [path(f"s/<str:domain>/ai-traffic/{end}", _view(part), name=f"ai_traffic_{part}")
               for end, part in PARTS.items()]
urlpatterns += [path(f"s/<str:domain>/google-ai/{end}", _google(fn), name=f"google_ai_{fn.__name__}")
                for end, fn in report.PARTS.items()]

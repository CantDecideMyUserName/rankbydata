from .views import list_params, source_urls

app_name = "ga4"


def event_params(eng, qd):
    return {**list_params(eng, qd), "key_only": qd.get("key", "1") != "0"}


PARAMS = {
    "meta": lambda eng, qd: {},
    "chart": lambda eng, qd: {},
    "groups": list_params,
    "pages": list_params,
    "sources": list_params,
    "countries": list_params,
    "devices": list_params,
    "events": event_params,
    "notfound": list_params,
    "ai": lambda eng, qd: {},
}

urlpatterns = source_urls("ga4", PARAMS)

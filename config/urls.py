from django.urls import include, path

from .health import health

urlpatterns = [
    path("healthz/", health),
    path("", include("accounts.urls")),
    path("", include("ask.urls")),
    path("api/", include("dash.api")),
    path("", include("dash.urls")),
    path("", include("tracker.urls")),
    path("s/<str:domain>/competitors/", include("competitors.urls")),
]

from django.urls import path

from reports import portal_views

from ..api import tracking
from ..api import views as V
from . import api, options

app_name = "share"

S = "s/<str:domain>/"

urlpatterns = [path(f"{S}{name}/", api.shared(view, name), name=name) for name, view in V.SECTION_VIEWS.items()] + [
    path(f"{S}expand/<str:section>/", api.shared(V.expand), name="expand"),
    path(f"{S}export/<str:section>.csv", api.shared(V.export), {"skip": options.SKIP}, name="export"),
    path(f"{S}markers/", api.shared(tracking.markers, "markers", {"source": "google"}), name="markers"),
    path("sites/", portal_views.sites, name="portal_sites"),
    path("<path:rest>", api.not_found, name="api"),
]

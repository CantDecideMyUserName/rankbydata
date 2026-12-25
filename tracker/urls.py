from django.contrib.auth.views import LogoutView
from django.urls import include, path

from accounts.views import LoginView
from reports import files as report_files
from reports import readers as report_readers

from .mcp import oauth
from .mcp import server as mcp_server
from .share import api as share_api
from .share import views as share_views
from .views import elsewhere


app_name = "rt"
urlpatterns = [
    path("login/", LoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(next_page="rt:login"), name="logout"),
    path("", elsewhere, name="sites"),
    path("p/<int:pk>/", elsewhere, name="portfolio"),
    path("m/<int:pk>/", elsewhere, name="migration"),
    path("api/", include("tracker.api.urls")),
    path("s/<str:domain>/", elsewhere, name="board"),
    path("s/<str:domain>/bing/", elsewhere, {"source": "bing"}, name="board_bing"),
    path("s/<str:domain>/ga4/", elsewhere, {"source": "ga4"}, name="board_ga4"),
    path("s/<str:domain>/indexing/", elsewhere, name="indexing"),
    path("s/<str:domain>/opportunities/", elsewhere, name="opps"),
    path("s/<str:domain>/opportunities/striking/", elsewhere, {"report": "striking"}, name="opps_striking"),
    path("s/<str:domain>/opportunities/cannibalization/", elsewhere, {"report": "cannibal"}, name="opps_cannibal"),
    path("s/<str:domain>/opportunities/decay/", elsewhere, {"report": "decay"}, name="opps_decay"),
    path("s/<str:domain>/opportunities/ctr/", elsewhere, {"report": "ctr"}, name="opps_ctr"),
    path("s/<str:domain>/opportunities/action/", elsewhere, {"report": "action"}, name="opps_action"),
    path("s/<str:domain>/keywords/", elsewhere, name="keywords"),
    path("s/<str:domain>/settings/", elsewhere, name="settings"),
]

urlpatterns += [
    path("s/<str:domain>/settings/brand/", elsewhere, name="settings_brand"),
    path("s/<str:domain>/settings/clusters/", elsewhere, name="settings_clusters"),
    path("s/<str:domain>/settings/groups/", elsewhere, name="settings_groups"),
    path("s/<str:domain>/settings/data/", elsewhere, name="settings_data"),
]

urlpatterns += [
    path("s/<str:domain>/settings/ai/", elsewhere, name="settings_ai"),
    path("sites/choose/", elsewhere, name="choose_sites"),
    path("settings/connections/", include("tracker.connections.urls")),
    path("share/<str:token>/", share_views.viewer, name="share"),
    path("share/<str:token>/icon/", share_views.icon, name="share_icon"),
    path("share/<str:token>/logo/", share_views.logo, name="share_logo"),
    path("share/<str:token>/stop/", report_readers.stop, name="share_stop"),
    path("share/<str:token>/report.<str:kind>", report_files.report, name="share_file"),
    path("share/<str:token>/s/<str:domain>/", share_views.viewer, name="portal_site"),
    path("share/<str:token>/s/<str:domain>/report.<str:kind>", report_files.report, name="portal_file"),
    path("share/<str:token>/s/<str:domain>/icon/", share_views.icon, name="portal_icon"),
    path("share/<str:token>/api/", include("tracker.share.urls")),
    path("share/<str:token>/<path:rest>", share_api.not_found),
    path("mcp/", mcp_server.endpoint, name="mcp"),
    # clients drop the slash; POST can't redirect
    path("mcp", mcp_server.endpoint, name="mcp_bare"),
    path("oauth/authorize/", oauth.authorize, name="oauth_authorize"),
    path("oauth/token/", oauth.token, name="oauth_token"),
    path("oauth/register/", oauth.register, name="oauth_register"),
    path("oauth/revoke/", oauth.revoke, name="oauth_revoke"),
    # root addresses, see config/wsgi.py
    path(".well-known/oauth-authorization-server", oauth.server_metadata, name="oauth_server"),
    path(".well-known/oauth-protected-resource", oauth.resource_metadata, name="oauth_resource"),
    path(".well-known/oauth-protected-resource/mcp/", oauth.resource_metadata),
    path(".well-known/oauth-protected-resource/mcp", oauth.resource_metadata, {"tail": "/mcp"}),
]

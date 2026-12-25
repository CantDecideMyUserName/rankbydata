from django.urls import path

from teams.address import confirm as confirm_address
from teams.views import join

from . import api

app_name = "accounts"
urlpatterns = [
    path("join/", join, name="join"),
    path("confirm-address/", confirm_address, name="confirm_address"),
    path("api/setup/status/", api.setup_status, name="setup_status"),
    path("api/setup/retry/", api.setup_retry, name="setup_retry"),
    path("api/account/", api.account, name="account"),
    path("api/account/password/", api.password, name="account_password"),
    path("api/account/connections/", api.connections, name="account_connections"),
    path("api/account/connections/bing/", api.bing_key, name="account_bing"),
    path("api/account/connections/google/<int:pk>/sites/", api.google_sites, name="account_google_sites"),
    path("api/account/connections/google/<int:pk>/properties/", api.google_properties, name="account_google_properties"),
    path("api/account/connections/<str:kind>/<int:pk>/", api.connection, name="account_connection"),
    path("api/account/sites/", api.sites, name="account_sites"),
    path("api/account/sites/<str:domain>/", api.site, name="account_site"),
    path("api/account/export/", api.export, name="account_export"),
    path("api/account/export/file/", api.export_file, name="account_export_file"),
    path("api/account/delete/", api.delete, name="account_delete"),
]

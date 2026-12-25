from django.urls import path

from bots import views as bots_views
from tracker.views import elsewhere

from . import views

urlpatterns = [
    path("", elsewhere, name="connections"),
    path("google/start/", views.google_connect, name="google_connect"),
    path("google/callback/", views.google_callback, name="google_callback"),
    path("bing/start/", views.bing_connect, name="bing_connect"),
    path("bing/callback/", views.bing_callback, name="bing_callback"),
    path("cloudflare/start/", bots_views.start, name="cloudflare_connect"),
    path("cloudflare/callback/", bots_views.callback, name="cloudflare_callback"),
]

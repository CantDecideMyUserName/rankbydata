from django.urls import path

from tracker.share.api import preview

urlpatterns = [path("s/<str:domain>/share/preview/", preview, name="share_preview")]

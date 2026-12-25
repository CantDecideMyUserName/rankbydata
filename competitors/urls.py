from django.urls import path

from . import views
from tracker.views import elsewhere

app_name = "competitors"
urlpatterns = [
    path("favicon/", views.site_favicon, name="site_favicon"),
    path("c/<int:pk>/favicon/", views.competitor_favicon, name="favicon"),
    path("changes/<int:pk>/", elsewhere, name="review"),
]

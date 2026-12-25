from django.urls import path

from . import converters, views  # noqa: F401
from .legacy import redirects
from .pages import ALL, SITE

app_name = "dash"
urlpatterns = [
    path("", views.all_page, {"page": "today_all"}, name="home"),
    path("<site:domain>/", views.site_home, name="site"),
    path("<site:domain>/favicon/", views.site_icon, name="favicon"),
    path("<site:domain>/competitors/<int:pk>/favicon/", views.competitor_icon, name="competitor_favicon"),
]
for pages, view, start in ((SITE, views.site_page, "<site:domain>/"), (ALL, views.all_page, "")):
    for key, page in pages.items():
        urlpatterns.append(path(f"{start}{page.path}", view, {"page": key}, name=key))
        urlpatterns += [path(f"{start}{page.path}{s}/", view, {"page": key, "section": s}, name=f"{key}_{s}")
                        for s in page.sections]
urlpatterns += redirects

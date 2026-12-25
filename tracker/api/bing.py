from .views import PARAMS, source_urls

app_name = "bing"
SECTIONS = ("meta", "chart", "clusters", "groups", "queries", "pages", "branded", "counting", "new", "tracked")

urlpatterns = source_urls("bing", {name: PARAMS[name] for name in SECTIONS},
                          {"counting": "query_counting", "new": "new_rankings"})

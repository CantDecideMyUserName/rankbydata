from django.http import Http404, HttpResponseRedirect
from django.urls import NoReverseMatch, path, reverse
from django.views.decorators.http import require_safe

from . import converters  # noqa: F401

# after s/<domain>/, new page
OLD = (
    ("", "performance"), ("bing/", "bing"), ("ga4/", "analytics"),
    ("legacy/", "performance"), ("legacy/bing/", "bing"), ("legacy/ga4/", "analytics"),
    ("indexing/", "indexing"), ("tracking/", "notes"),
    ("opportunities/", "opportunities"), ("opportunities/action/", "opportunities"),
    ("opportunities/striking/", "opportunities_close"), ("opportunities/cannibalization/", "opportunities_competing"),
    ("opportunities/decay/", "opportunities_losing"), ("opportunities/ctr/", "opportunities_ctr"),
    ("keyword/", "keyword"), ("keywords/", "keywords"), ("groups/", "keywords"), ("suggestions/", "keywords"),
    ("settings/", "settings"), ("settings/brand/", "settings_brand"), ("settings/clusters/", "topics"),
    ("settings/groups/", "topics"), ("settings/filters/", "settings_filters"),
    ("settings/data/", "settings_data"), ("settings/indexing/", "settings_indexing"),
    ("settings/alerts/", "alerts"), ("settings/sharing/", "settings_sharing"),
    ("settings/ai/", "topics"), ("settings/api-keys/", "account_keys"),
    ("competitors/", "competitors"), ("competitors/exclusions/", "competitors"), ("competitors/add/", "competitors"),
    ("competitors/c/<int:c>/", "competitors"), ("competitors/c/<int:c>/edit/", "competitors"),
    ("competitors/c/<int:c>/checks/<int:check>/", "competitors"), ("competitors/changes/<int:change>/", "competitors"),
)
TAB = {"bing": "bing", "ga4": "analytics"}


@require_safe
def move(request, domain, to, **ids):
    query = request.GET.copy()
    if to == "performance":
        # links from before tabs
        to = TAB.get((query.pop("tab", None) or [""])[-1], to)
        query.pop("period", None)
    for key, value in ids.items():
        query[key] = str(value)
    try:
        url = reverse(f"dash:{to}", args=[] if to.startswith("account") else [domain])
    except NoReverseMatch:
        # not a domain
        raise Http404 from None
    return HttpResponseRedirect(url + (f"?{query.urlencode()}" if query else ""))


MOVED = (("clusters", "topics"), ("groups", "topics"), ("ai", "topics"), ("alerts", "alerts"))
ACCOUNT = ("connections", "users", "trash")


@require_safe
def account(request, to):
    query = request.GET.urlencode()
    return HttpResponseRedirect(reverse(f"dash:account_{to}") + (f"?{query}" if query else ""))


# whole pages, new page, name of the id
PAGES = (("p/<int:pk>/", "portfolios", "p"), ("m/<int:pk>/", "portfolios", "m"), ("how-it-works/", "home", ""),
         ("sites/choose/", "sites", ""))


@require_safe
def page(request, to, key, pk=None):
    query = request.GET.copy()
    if key:
        query[key] = str(pk)
    return HttpResponseRedirect(reverse(f"dash:{to}") + (f"?{query.urlencode()}" if query else ""))


redirects = [path(f"s/<str:domain>/{old}", move, {"to": to}) for old, to in OLD]
redirects += [path(f"<site:domain>/settings/{old}/", move, {"to": to}) for old, to in MOVED]
redirects.append(path("<site:domain>/performance/", move, {"to": "performance"}))
redirects += [path(f"settings/{to}/", account, {"to": to}) for to in ACCOUNT]
redirects += [path(old, page, {"to": to, "key": key}) for old, to, key in PAGES]

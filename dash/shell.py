from django.conf import settings
from django.contrib import messages
from django.middleware.csrf import get_token
from django.templatetags.static import static
from django.urls import reverse

from teams.models import CONTRIBUTOR, MEMBER
from tracker import profiles
from tracker.access import RANK, is_admin, role_on, sites_for, team_names
from tracker.notify.page_alerts import unseen

from .pages import ALL, ALL_NAV, HEADS, PHONE, SHORT, SITE, SITE_NAV, TABS, TITLES


# lowest role for the main button
MAIN = {"notes": CONTRIBUTOR, "topics": CONTRIBUTOR, "keywords": CONTRIBUTOR, "keyword": CONTRIBUTOR,
        "competitors": MEMBER, "links": MEMBER, "settings": MEMBER}
LISTS = {"bing": "?src=bing", "analytics": "?src=ga4"}


def address(place, domain=None):
    key, _, section = place.partition("/")
    return reverse(f"dash:{key}", args=[domain] if domain else []) + (f"{section}/" if section else "")


def menu(request, key, section, site, new=0):
    domain = site.domain if site else ""
    now = (SITE if domain else ALL)[key].nav or key
    if section:
        now = f"{now}/{section}"

    def item(icon, label, place):
        return {"icon": icon, "label": label, "short": SHORT.get(place, label), "href": address(place, domain),
                "on": place == now or place == now.partition("/")[0], "main": place in PHONE,
                "alerts": icon == "alert"}

    groups = [[item(*i) for i in items if not profiles.no_page(site, i[2])]
              for items in (SITE_NAV if domain else ALL_NAV)]
    seen = [i for g in groups for i in g]
    for g in groups:
        g[0]["first"] = True
    # one place lit, most exact
    if sum(i["on"] for i in seen) > 1:
        seen[-1]["on"] = False
    return {"groups": groups, "side": list(zip(HEADS, groups[:-1])), "foot": groups[-1], "new": new,
            "more_alerts": any(i["alerts"] and not i["main"] for i in seen),
            "more": len(seen) > 5, "more_on": not any(i["on"] and i["main"] for i in seen)}


# profiles have no tabs
def tabs(key, domain):
    if profiles.is_key(domain):
        return []
    return [{"icon": i, "label": label, "href": address(k, domain), "on": k == key} for i, label, k in TABS]


def back(request, key, domain):
    if key == "setup":
        return {"label": "Sites", "href": address("sites")}
    if key == "portfolios" and (request.GET.get("p") or request.GET.get("m")):
        return {"label": "Portfolios", "href": address("portfolios")}
    if key == "competitors" and request.GET.get("c"):
        return {"label": "Competitors", "href": address("competitors", domain)}
    if domain and key != "keyword":
        return {"label": "Sites", "href": address("sites") + LISTS.get(key, ""), "last": True}
    return None


# names for the made-up domains
def named(sites):
    return {s.domain: {"name": s.name, "platform": s.platform} for s in sites if s.platform}


def context(request, key, site=None, section=""):
    page = (SITE if site else ALL)[key]
    domain = site.domain if site else ""
    switch = page.switch or key
    title = TITLES.get(f"{key}/{section}", page.title)
    new = unseen(request.user, site).count()
    tab = next((label for _, label, k in TABS if site and k == key), "")
    role = role_on(request.user, site) if site else ""
    boot = {
        "base": reverse("rt:sites"), "site": domain, "page": key, "section": section, "title": title,
        "profiles": named(sites_for(request.user).exclude(platform="").only("domain", "name", "platform")),
        "path": (SITE[switch].path + (f"{section}/" if section else "")) if site
        else ("today/" if key == "today_all" else "google/"),
        # what the buttons may offer
        "role": role, "team": team_names(request.user, [site])[site.pk] if site else "",
        "admin": is_admin(request.user), "csrf": get_token(request), "new": new, "login": reverse("rt:login"),
        "privacy": settings.PRIVACY_URL,
        "flags": settings.STATIC_URL + "dash/flags/", "toImage": static("dash/vendor/html-to-image.min.js"),
        "messages": [{"text": str(m), "bad": m.level_tag == "error", "keep": m.level_tag in ("error", "warning")} for m in messages.get_messages(request)],
    }
    return {
        "page": page, "title": title, "full_title": f"{title}, {tab}" if tab else title, "key": key, "site": site, "section": section, "boot": boot,
        "may_change": not site or RANK.get(role, -1) >= RANK[MAIN.get(key, "viewer")],
        "menu": menu(request, key, section, site, new), "tabs": tabs(key, domain) if page.tabs else [],
        "back": back(request, key, domain),
    }

import hashlib
import re
from urllib.parse import urlsplit

PREFIX = "sc-creator-profile:"
# a real ending has no hyphen
TAIL = "-profile"
NAMES = {"tiktok": "TikTok", "instagram": "Instagram", "x": "X", "youtube": "YouTube"}
# the first one opens a page
HOSTS = {
    "tiktok": ("www.tiktok.com", "tiktok.com", "m.tiktok.com", "vm.tiktok.com"),
    "instagram": ("www.instagram.com", "instagram.com", "m.instagram.com"),
    "x": ("x.com", "www.x.com", "mobile.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"),
    "youtube": ("www.youtube.com", "youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"),
}
PLATFORM_OF = {host: name for name, hosts in HOSTS.items() for host in hosts}
LABEL = re.compile(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?")
INK = "#1B1D22"
MAX_KEY, MAX_NAME, MAX_PLATFORM = 150, 120, 20
WEBSITES_ONLY = "This works for websites, not for social profiles."
# what reads or checks a website
NO_API = frozenset("""
    bots.views competitors.views dash.api.ai_answers dash.api.audit dash.api.bots dash.api.competitors
    dash.api.data_keys dash.api.editor dash.api.indexing dash.api.indexnow dash.api.links dash.api.redirects dash.api.speed
    dash.api.uptime tracker.api.indexing tracker.clarity.api tracker.indexing.views
""".split())
NO_PAGES = frozenset("""
    bing analytics clarity bots ai_answers competitors editor research backlinks indexing links audit speed
    settings/indexing settings/redirects
""".split())


NO_TOOLS = re.compile("ai_(?:answer|bot|question)|audit|change_reviewed|clarity|competitor|draft|editor|index|inspect|live_position|"
                      "own_site|position_|redirect|sitemap|speed|uptime")


# keeps Google's exact address
class Profile(str):
    platform = handle = ""

    def __new__(cls, prop, platform="", handle=""):
        self = super().__new__(cls, prop)
        platform = slug(platform)[:MAX_PLATFORM].strip("-")
        self.platform = "x" if platform == "twitter" else platform or _platform_of(prop)
        self.handle = " ".join(str(handle or "").split()).lstrip("@")
        return self

    @property
    def id(self):
        return self[len(PREFIX):].partition("?")[0].strip("/").rpartition("/")[2].lstrip("@")

    @property
    def name(self):
        on = platform_name(self.platform)
        if self.handle:
            return f"@{self.handle}"[:MAX_NAME - len(on) - 4] + f" on {on}"
        return f"{on} profile {self.id}".strip()[:MAX_NAME]

    @property
    def brand(self):
        return re.escape(self.handle)[:300]


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")


def _platform_of(prop):
    host = prop[len(PREFIX):].partition("/")[0].lower()
    if host in PLATFORM_OF:
        return PLATFORM_OF[host]
    parts = host.removeprefix("www.").split(".")
    return slug(parts[-2] if len(parts) > 1 else parts[0])[:MAX_PLATFORM].strip("-") or "social"


def platform_name(platform):
    return NAMES.get(platform) or platform.replace("-", " ").capitalize()


# an entry of sites.list
def read(entry):
    prop = entry["siteUrl"]
    if not prop.startswith(PREFIX):
        return prop
    about = entry.get("platformProperty") or {}
    return Profile(prop, about.get("platform"), about.get("handle"))


def is_key(domain):
    return str(domain).rpartition(".")[2].endswith(TAIL)


def _tail(platform):
    return f".{platform if platform[:1].isalpha() else f'p{platform}'}{TAIL}"


def _marked(profile):
    mark = hashlib.sha256(profile.encode()).hexdigest()[:8]
    words = re.sub(r"[^a-z0-9_]+", "-", (profile.handle or profile.id).lower()).strip("-")[:50].strip("-")
    return f"{words}-{mark}" if words else mark


def _key(profile):
    name = profile.handle.lower() or profile.id
    plain = len(name) <= MAX_KEY and all(LABEL.fullmatch(part) for part in name.split("."))
    return (name if plain and not name.startswith("www.") else _marked(profile)) + _tail(profile.platform)


# each gets its own address
def keyed(found):
    from .models import Site

    found = sorted(set(found))
    mine = Site.all_objects.exclude(platform="")
    out = _known(mine, found)
    new = [p for p in found if p not in out.values()]
    # free, or left by a disconnect
    taken = set(mine.filter(domain__in=[_key(p) for p in new]).exclude(gsc_property="").values_list("domain", flat=True))
    for p in new:
        key = _key(p)
        if key in taken or key in out:
            key = _marked(p) + _tail(p.platform)
        out[key] = p
    return out


def _known(mine, found):
    asked = {str(p): p for p in found}
    rows = mine.filter(gsc_property__in=list(asked)).values_list("domain", "gsc_property")
    return {domain: asked[prop] for domain, prop in rows if prop in asked}


# session and cache keep plain JSON
def pack(props):
    return {d: [str(p), p.platform, p.handle] if isinstance(p, Profile) else p for d, p in props.items()}


def unpack(props):
    return {d: p if isinstance(p, str) else Profile(*p) for d, p in props.items()}


# websites first in a list
def last(domain):
    return is_key(domain), domain


def about(prop):
    return {"name": prop.name, "platform": prop.platform} if isinstance(prop, Profile) else {}


# fields of a new site
def fields(domain, prop):
    if isinstance(prop, Profile):
        return {"name": prop.name, "platform": prop.platform, "brand_regex": prop.brand}
    return {"name": domain, "brand_regex": domain.split(".")[0]}


# the same drawings as the menu
def icon(site):
    from dash.templatetags.dash import icons

    drawn = icons().get(site.platform if site.platform in NAMES else "profile")
    svg = drawn.replace("<svg ", '<svg xmlns="http://www.w3.org/2000/svg" ', 1).replace("currentColor", INK)
    return "image/svg+xml", svg.encode()


# where its pages live
def hosts(site):
    if site.platform in HOSTS:
        return HOSTS[site.platform]
    host = site.gsc_property.removeprefix(PREFIX).partition("/")[0].lower()
    return (host, f"www.{host.removeprefix('www.')}") if "." in host else ()


def page_host(site):
    return site.domain if not site.platform else next(iter(hosts(site)), f"{site.platform}.com")


def owns(site, url):
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    if site.platform:
        return host in (hosts(site) or (page_host(site),))
    bare = site.domain.lower().removeprefix("www.")
    return host == bare or host.endswith(f".{bare}")


# the hosts one page can have
def page_hosts(site):
    bare = site.domain.lower().removeprefix("www.")
    return set(hosts(site)) or {page_host(site)} if site.platform else {bare, f"www.{bare}"}


def file_name(site):
    return re.sub(r"[^\w.-]+", "-", site.label).strip("-.") or "site" if site.platform else site.domain


# read for the brand words
def brand_host(site):
    if not site.platform:
        return site.domain
    said = site.name.rpartition(" on ")[0] or site.domain.rpartition(".")[0]
    return re.sub(r"\W+", "-", said).strip("-").lower()


# for AI apps
def described(site):
    return {"name": site.name, "platform": site.platform, "social_profile": True} if site.platform else {}


def no_page(site, key, section=""):
    return bool(site and site.platform) and (key in NO_PAGES or f"{key}/{section}" in NO_PAGES)


def no_tool(name, args):
    return is_key(args.get("domain") or "") and bool(NO_TOOLS.search(name))


def no_api(view, domain):
    return domain is not None and is_key(domain) and view.__module__ in NO_API and view.__name__ != "site_favicon"

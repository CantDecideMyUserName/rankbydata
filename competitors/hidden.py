import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from .addresses import stable_image, stable_link
from .clocks import is_clock
from .fetch import MAX_URL, normalize_url
from .structured import read_json_ld
from .text import SPACE_BEFORE_PUNCT, clean_text, was_noise_line

DEFAULT_ROBOTS = {"", "index", "follow", "all"}
PLAIN_ROBOTS = {"index", "follow", "all", "none", "noindex", "nofollow", "noarchive", "nosnippet", "noimageindex"}
VALUED_ROBOTS = ("max-snippet", "max-image-preview", "max-video-preview", "unavailable_after")
BOT_NAME = re.compile(r"^([a-z][a-z0-9_-]*)\s*:\s*(.*)$")
MAX_ROBOTS = 300
MOVING_SOCIAL = {"og:updated_time"}
MAX_VALUE = 1000
MAX_ANCHOR = 300
JSON_LD = re.compile(r"^\s*application/ld\+json", re.I)
IMAGE_SOURCES = ("data-src", "data-lazy-src", "data-original", "src", "srcset", "data-srcset", "data-lazy-srcset")
NAV_ROLES = {"navigation", "banner", "contentinfo", "menu", "menubar"}
NAV_TAGS = {"nav", "header", "footer", "aside"}
NAV_NAMES = re.compile(r"^(?:site-?|main-?|top-?|page-?)?(?:nav|navbar|navigation|menu|footer)$")
WEEKDAY = re.compile(r"\b(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?,\s*", re.I)
TRAILING_COUNT = re.compile(r"\s*\(\d[\d,.]*\)$")


def _rows(found):
    return [list(row) for row in sorted(found)]


def address(raw, base):
    raw = (raw or "").strip()
    found = normalize_url(raw, base) if raw and len(raw) <= MAX_URL else None
    return found if found and len(found) <= MAX_URL else ""


def _passed(rule):
    text = rule.partition(":")[2].strip().upper()
    for read in (datetime.fromisoformat, parsedate_to_datetime):
        try:
            when = read(text)
            break
        except (ValueError, TypeError, IndexError, OverflowError):
            continue
    else:
        return False
    return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)) <= datetime.now(timezone.utc)


def _directives(content, bot="", named=False):
    out = set()
    # these dates hold a comma
    for part in WEEKDAY.sub("", clean_text(content).lower()).split(","):
        part = part.strip()
        m = BOT_NAME.match(part)
        if m and m.group(1) in VALUED_ROBOTS:
            part = "%s:%s" % m.groups()
        elif m and named:
            bot, part = m.groups()
        words = part.split()
        for word in words if words and PLAIN_ROBOTS.issuperset(words) else [part]:
            out.update((bot, w) for w in (("noindex", "nofollow") if word == "none" else (word,)))
    return out


# general rules first, defaults dropped
def read_robots(metas=(), header=""):
    found = _directives(header or "", named=True)
    for name, content in metas:
        found |= _directives(content or "", "" if name == "robots" else name)
    found |= {(bot, "noindex") for bot, rule in found if rule.startswith("unavailable_after") and _passed(rule)}
    out, size = [], 0
    for bot, rule in sorted(found, key=lambda f: (f[0] not in ("", "googlebot", "bingbot"), f)):
        if rule in DEFAULT_ROBOTS or bot and ("", rule) in found:
            continue
        text = "%s:%s" % (bot, rule) if bot else rule
        size += len(text) + 2
        if size > MAX_ROBOTS:
            break
        out.append(text)
    return ", ".join(out)


def _rel(tag):
    rel = tag.get("rel") or []
    return {r.lower() for r in (rel if isinstance(rel, list) else rel.split())}


def head(soup, base, robots_header, tick=lambda chars=0: None):
    robots, social = [], set()
    for meta in soup.find_all("meta"):
        name = clean_text(meta.get("property") or meta.get("name")).lower()
        content = clean_text(meta.get("content"))
        if name in ("robots", "googlebot", "bingbot"):
            robots.append((name, content))
        elif name.startswith(("og:", "twitter:")) and content and name not in MOVING_SOCIAL:
            if "image" in name and content.startswith(("http://", "https://", "/")):
                content = stable_image(content, base) or content
            social.add((name[:100], content[:MAX_VALUE]))
    langs = set()
    for link in soup.find_all("link", href=True, hreflang=True):
        target = address(link["href"], base)
        tick(len(target))
        if target and "alternate" in _rel(link):
            langs.add((clean_text(link["hreflang"]).lower()[:40], target))
    return read_robots(robots, robots_header), _rows(social), _rows(langs)


def schema(soup, skip):
    return read_json_ld([tag.string for tag in soup.find_all("script", type=JSON_LD) if _outside(tag, skip)])


def _outside(tag, skip):
    return not skip or not (id(tag) in skip or any(id(p) in skip for p in tag.parents))


def _image_source(img):
    for name in IMAGE_SOURCES:
        value = (img.get(name) or "").strip()
        if value and not value.lower().startswith(("data:", "blob:")):
            return value.split()[0].rstrip(",") if name.endswith("srcset") else value
    return ""


def images(soup, main, base, skip, tick=lambda chars=0: None):
    rows, known = set(), {}
    for img in soup.find_all("img"):
        # tracking pixels
        if {img.get("width"), img.get("height")} & {"0", "1"} or not _outside(img, skip):
            continue
        source = _image_source(img)
        tick()
        found = stable_image(source, base) if source and len(source) <= MAX_URL else ""
        if found and len(found) <= MAX_URL:
            text = _still_text(img.get("alt"))[:MAX_VALUE]
            tick(len(found) + len(text))
            rows.add((found, text, _place(img, main, known)))
    return _rows(rows)


def _still_text(value):
    text = clean_text(value)
    return "" if is_clock(text) else text


def _own_place(tag, main, whole):
    role = (tag.get("role") or "").lower()
    if tag.name == "nav" or role == "navigation":
        return "nav"
    if tag is main:
        return "main"
    if whole:
        names = tag.get("class") or []
        names = list(names if isinstance(names, list) else names.split()) + [tag.get("id") or ""]
        if tag.name in NAV_TAGS or role in NAV_ROLES or any(NAV_NAMES.match(n.lower()) for n in names):
            return "nav"
    return ""


# known: parents already placed
def _place(tag, main, known):
    whole = main.name not in ("main", "article") and (main.get("role") or "") != "main"
    path, place, parent = [], "", tag.parent
    while parent is not None and not place:
        place = known.get(id(parent)) or _own_place(parent, main, whole)
        path.append(id(parent))
        parent = parent.parent
    place = place or ("main" if whole else "nav")
    known.update(dict.fromkeys(path, place))
    return place


def _anchor_text(a):
    text = clean_text(a.get_text(" ")) or clean_text(a.get("aria-label")) or clean_text(a.get("title"))
    if not text:
        text = " ".join(filter(None, (clean_text(img.get("alt")) for img in a.find_all("img"))))
    return SPACE_BEFORE_PUNCT.sub(r"\1", text)[:MAX_ANCHOR]


def links(soup, main, base, skip, tick=lambda chars=0: None):
    anchors, rows, known = {}, set(), {}
    for a in soup.find_all("a", href=True):
        tick()
        href = a["href"].strip()
        target = address(href, base) if not href.startswith("#") else ""
        # Cloudflare hides email addresses here
        if not target or "/cdn-cgi/" in target:
            continue
        text, place = _anchor_text(a), _place(a, main, known)
        tick(len(target) + len(text))
        anchors.setdefault((target, text, place, "nofollow" in _rel(a)))
        if _outside(a, skip):
            text = TRAILING_COUNT.sub("", text)
            rows.add((stable_link(target), "" if text and was_noise_line(text) else text, place))
    names = ("url", "anchor", "place", "nofollow")
    return [dict(zip(names, row)) for row in anchors], _rows(rows)

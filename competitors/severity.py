from collections import Counter
from urllib.parse import urlsplit

from .addresses import plain_address
from .clocks import is_clock, still
from .diff import as_before
from .models import Change
from .structured import parts

LARGE_WORDS = 100
LARGE_SHARE = 0.25
SMALL_WORDS = 30
# a page people find
LINK_CLICKS = 10


def is_noindex(robots):
    return not {"noindex", "googlebot:noindex"}.isdisjoint((robots or "").split(", "))


# bingbot or googlebot, else everyone
def _says(snap, rule, bot):
    said = (getattr(snap, "robots", "") or "").split(", ")
    return rule in said or "%s:%s" % (bot, rule) in said


def _loose(url):
    p = urlsplit(plain_address(url))
    host = (p.hostname or "").removeprefix("www.")
    return host, p.path.rstrip("/"), p.query


def points_elsewhere(snap, url):
    canonical = getattr(snap, "canonical", "")
    return bool(canonical) and _loose(canonical) != _loose(getattr(snap, "redirect_to", "") or url)


def words_changed(before, after):
    a, b = (Counter(text.split()) for text in (getattr(before, "main_text", "") or "", as_before(before, after, "main_text")))
    return max((a - b).total(), (b - a).total()), max(a.total(), b.total())


def _large(before, after):
    changed, whole = words_changed(before, after)
    return changed >= LARGE_WORDS or changed >= SMALL_WORDS and changed >= LARGE_SHARE * whole


def _h1(snap):
    return [still(text) for tag, text in getattr(snap, "headings", None) or [] if tag == "h1" and not is_clock(text)]


# what matters, worst first
def reasons(kind, stats, detail, before, after, url):
    status = (detail.get("status") or [0, 0])[1] or 0
    moved = detail.get("redirect_to") or ["", ""]
    was, now = is_noindex(getattr(before, "robots", "")), is_noindex(getattr(after, "robots", ""))
    removed = parts(getattr(before, "schema", [])) - parts(getattr(after, "schema", []))
    file = "robots" in detail
    began = "robots" in stats

    def added(rule, bot):
        return began and _says(after, rule, bot) and not _says(before, rule, bot)

    found = [
        (Change.CRITICAL, "blocked", bool((detail.get("robots") or {}).get("blocked"))),
        (Change.CRITICAL, "removed", kind == Change.REMOVED),
        (Change.CRITICAL, "server_error", status >= 500),
        (Change.CRITICAL, "loop", bool(detail.get("loop"))),
        (Change.CRITICAL, "noindex", "robots" in stats and now and not was),
        (Change.CRITICAL, "canonical_away",
         "canonical" in stats and points_elsewhere(after, url) and not points_elsewhere(before, url)),
        (Change.CRITICAL, "same_everywhere", "same" in detail and 2 * detail["of"][0] > detail["of"][1]),
        (Change.IMPORTANT, "same", "same" in detail),
        (Change.IMPORTANT, "login", status in (401, 407)),
        (Change.IMPORTANT, "refused", kind != Change.REMOVED and 400 <= status < 500 and status not in (401, 407)),
        (Change.IMPORTANT, "type", "type" in detail),
        (Change.IMPORTANT, "unread", "unread" in detail),
        (Change.IMPORTANT, "starts_hidden", kind == Change.NEW_PAGE and now),
        (Change.IMPORTANT, "bing_noindex", added("noindex", "bingbot") and not now),
        (Change.IMPORTANT, "nofollow", added("nofollow", "googlebot")),
        (Change.IMPORTANT, "redirect", 300 <= status < 400 or bool(moved[1]) and moved[0] != moved[1]),
        (Change.IMPORTANT, "indexable", "robots" in stats and was and not now),
        (Change.IMPORTANT, "title", "title" in stats),
        (Change.IMPORTANT, "h1", "headings" in stats and _h1(before) != _h1(after)),
        (Change.IMPORTANT, "canonical", "canonical" in stats),
        (Change.IMPORTANT, "meta_description", "meta_description" in stats),
        (Change.IMPORTANT, "schema_removed", "schema" in stats and bool(removed)),
        (Change.IMPORTANT, "hreflang", "hreflang" in stats),
        (Change.IMPORTANT, "robots_file", file),
        (Change.IMPORTANT, "large_edit", not file and "main_text" in stats and _large(before, after)),
    ]
    return [(level, name) for level, name, hit in found if hit]


def severity(kind, stats, detail, before, after, url):
    found = reasons(kind, stats, detail, before, after, url)
    return found[0][0] if found else Change.MINOR


# clicks: from Google in 28 days
def of_links(lost, gained, before, after, clicks):
    net = lost - gained
    if net <= 0:
        return Change.MINOR
    share = net / before
    heavy = not after or net >= 3 and share >= 0.5 or clicks >= LINK_CLICKS and share >= 0.2
    return Change.IMPORTANT if heavy else Change.MINOR

import re
import unicodedata
from collections import Counter, defaultdict
from itertools import accumulate
from urllib.parse import urlsplit

from competitors import fetch, links
from competitors.fetch import normalize_url
from competitors.models import LinkTarget

from . import alike, bots
from .facts import DECOR, UPLOADED, folder, host
from .models import MINOR

# Google cuts near 600, 990
TITLE_PX, TITLE_SHORT = 630, 20
DESCRIPTION_PX, DESCRIPTION_SHORT = 1050, 50
MOST_ENDING = 100
ENDING = re.compile(r"\s+[|\u2013\u2014\u00b7:-]\s+")
THIN_WORDS, THIN_CHARS, EMPTY_WORDS = 100, 700, 20
LISTED = 5
PLAIN = re.compile(r"privacy|terms|conditions|disclaimer|cookie|legal|imprint|impressum|datenschutz|agb|contact|kontakt|"
                   r"log-?in|sign-?(in|up)|register|account|cart|checkout|sitemap|accessibility|refund|returns", re.I)
# Arial, thousandths of an em
WIDE = {**dict.fromkeys("ijl'", 210), **dict.fromkeys(" fI.,:;!/\\[]t|", 278), **dict.fromkeys("r()-*", 340),
        **dict.fromkeys("sckvxyzJ", 500), **dict.fromkeys("ABEKPSVXY&", 667), **dict.fromkeys("FTZ", 611),
        **dict.fromkeys("CDHNRUw", 722), **dict.fromkeys("GOQ", 778), **dict.fromkeys("mM", 833), "W": 944,
        "%": 889, "@": 1015}
RULES = []


def rule(*kinds, needs=()):
    def deco(fn):
        RULES.append((kinds, needs, fn))
        return fn
    return deco


def _wide(c):
    return WIDE.get(c) or (1000 if unicodedata.east_asian_width(c) in "WF" else 556)


def pixels(text, size):
    return round(sum(map(_wide, text)) * size / 1000)


def _answer(status):
    if status and status >= 500:
        return f"Server error ({status})"
    return {404: "Not found (404)", 410: "Gone (410)"}.get(status, f"Answered {status}" if status else "Does not work")


def _others(urls):
    return {"others": urls[:LISTED], "more": max(0, len(urls) - LISTED)}


# "Privacy Policy" is all there is to say
def _plain(url):
    return PLAIN.search(urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])


def _shown(f, page):
    if _plain(page.url):
        return False
    return "clicks" in f.why or f.traffic(page.url)[1] > 0


@rule("noindex_clicks", needs=("fields", "clicks"))
def noindex_clicks(f):
    for p in f.read:
        if p.noindex and f.traffic(p.url)[0]:
            yield "noindex_clicks", p.url, {"text": "noindex"}


@rule("noindex_sitemap", needs=("fields", "sitemap"))
def noindex_sitemap(f):
    for p in f.read:
        if p.noindex and p.url in f.sitemap and not f.traffic(p.url)[0]:
            yield "noindex_sitemap", p.url, {"text": "noindex"}


@rule("blocked", needs=("robots", "clicks"))
def blocked(f):
    for url, (_, impressions) in f.clicks.items():
        if impressions and host(url) == host(f.own.home_url) and f.in_scope(url) and f.blocked(url):
            yield "blocked", url, {"text": "Blocked by robots.txt"}


@rule("sitemap_blocked", needs=("robots", "sitemap"))
def sitemap_blocked(f):
    for url in f.sitemap:
        if f.blocked(url) and not f.traffic(url)[1]:
            yield "sitemap_blocked", url, {"text": "Blocked by robots.txt"}


@rule("ai_search", needs=("robots",))
def ai_search(f):
    out = [b for b in bots.BOTS if b.job == bots.SEARCH and bots.shut(f.bots[b.name], len(f.asked))]
    if out:
        yield "ai_search", f.rules_url, {"text": ", ".join(b.name for b in out),
                                         "bots": [[b.company, b.name] for b in out]}


@rule("server_error")
def server_error(f):
    for p in f.pages.values():
        if not p.removed and (p.status or 0) >= 500:
            yield "server_error", p.url, {"text": _answer(p.status)}


def _same_address(a, b):
    def loose(url):
        parts = urlsplit(url)
        return host(url), parts.path.rstrip("/"), parts.query
    return loose(a) == loose(b)


@rule("canonical_broken", "canonical_moved", "canonical_away", "canonical_none")
def canonical(f):
    for p in f.read:
        if p.noindex or f.blocked(p.url):
            continue
        if not p.canonical:
            if p.words >= THIN_WORDS or p.headings:
                yield "canonical_none", p.url, {"text": "No canonical"}
            continue
        if p.canonical == p.url:
            continue
        state, status, to = f.state(p.canonical)
        value = {"address": p.canonical}
        if state == "gone":
            yield "canonical_broken", p.url, {**value, "text": _answer(status)}
        elif state == "moved":
            yield "canonical_moved", p.url, {**value, "text": f"Redirects to {to}" if to else "Redirects"}
        else:
            # a copy on purpose
            loud = p.url in f.sitemap or _same_address(p.canonical, p.url)
            text = "Same page, written differently" if _same_address(p.canonical, p.url) else ""
            yield "canonical_away", p.url, {**value, "text": text}, None if loud else MINOR


@rule("sitemap_gone", "sitemap_moved", needs=("sitemap",))
def sitemap(f):
    for url in f.sitemap:
        page = f.pages.get(url)
        if page is None:
            continue
        state, status, to = f.state(url)
        if state == "gone":
            yield "sitemap_gone", url, {"text": _answer(status)}
        elif state == "moved":
            yield "sitemap_moved", url, {"address": to, "text": f"Redirect ({status})" if status != 200 else "Redirect"}


@rule("sitemap_missing", needs=("sitemap", "clicks", "fields"))
def sitemap_missing(f):
    if not f.sitemap_whole:
        return
    home = {normalize_url(f.own.home_url)}
    for url, (clicks, _) in f.clicks.items():
        if not clicks or url in f.sitemap or urlsplit(url).query or url in home or not f.in_scope(url):
            continue
        page, target = f.pages.get(url), f.target(url)
        if page is not None:
            if f.listed(page):
                yield "sitemap_missing", url, {"text": "Not in the sitemap"}
        elif target is not None and target.state == LinkTarget.OK and target.internal:
            yield "sitemap_missing", url, {"text": "Not in the sitemap"}


@rule("redirect_loop", "redirect_chain", needs=("links",))
def redirects(f):
    linked = set(links.live_links(f.own).values_list("target__url_hash", flat=True))
    for t in f.targets.values():
        if not t.internal or t.url_hash not in linked:
            continue
        if t.reason == fetch.REDIRECT_LOOP:
            yield "redirect_loop", t.url, {"text": "Never arrives"}
        elif t.state == LinkTarget.REDIRECT and t.hops > 1:
            yield "redirect_chain", t.url, {"text": f"{t.hops} steps", "address": t.redirect_to}


@rule("orphan", needs=("links",))
def orphan(f):
    for page in links.lonely(f.own):
        p = f.pages.get(page.url)
        # page 2 may link here
        if p is not None and f.listed(p) and not f.lost_list and folder(p.url) not in f.paged:
            yield "orphan", p.url, {"text": "No link from another page"}


def _apart(f):
    langs = {p.url: {u for _, u in p.hreflang} for p in f.read}
    # language versions may be alike
    return lambda a, b: b in langs.get(a, ()) or a in langs.get(b, ())


def _same(f, pages, name):
    groups = defaultdict(list)
    for p in pages:
        text = " ".join(getattr(p, name).casefold().split())
        if text:
            groups[text].append(p)
    apart = _apart(f)
    for rows in groups.values():
        for p in rows:
            others = [o.url for o in rows if o is not p and not apart(p.url, o.url)]
            if others:
                yield p, sorted(others, key=lambda u: (-f.traffic(u)[1], u))


def _length(text, size, most):
    out = {"letters": len(text), "pixels": pixels(text, size)}
    if out["pixels"] > most:
        out["cut"] = sum(round(w * size / 1000) <= most for w in accumulate(map(_wide, text)))
    return out


# site name after the title
def _endings(titles):
    count = Counter()
    for title in titles:
        for m in ENDING.finditer(title):
            if len(title) - m.start() <= MOST_ENDING:
                count[title[m.start():]] += 1
    least = max(5, len(titles) * 0.1)
    return {end for end, n in count.items() if n >= least}


def _without(title, endings):
    for m in ENDING.finditer(title):
        if title[m.start():] in endings:
            return title[:m.start()]
    return title


@rule("title_none", "title_same", "title_long", "title_short")
def titles(f):
    pages = [p for p in f.read if f.listed(p) and not _is_empty(p)]
    endings = _endings([p.title for p in pages])
    for p in pages:
        if not p.title:
            yield "title_none", p.url, {"text": "No title"}
            continue
        long = _length(p.title, 20, TITLE_PX)
        # only the site name lost
        if long["pixels"] > TITLE_PX and pixels(_without(p.title, endings), 20) > TITLE_PX:
            yield "title_long", p.url, {"text": p.title, **long}
        elif len(p.title) < TITLE_SHORT and long["pixels"] < TITLE_PX / 3 and _shown(f, p):
            yield "title_short", p.url, {"text": p.title, **long}
    for p, others in _same(f, pages, "title"):
        yield "title_same", p.url, {"text": p.title, **_others(others)}


@rule("description_none", "description_same", "description_long", "description_short")
def descriptions(f):
    pages = [p for p in f.read if f.listed(p)]
    for p in pages:
        if not p.description:
            yield "description_none", p.url, {"text": "No description"}
            continue
        long = _length(p.description, 14, DESCRIPTION_PX)
        if long["pixels"] > DESCRIPTION_PX:
            yield "description_long", p.url, {"text": p.description, **long}
        elif len(p.description) < DESCRIPTION_SHORT and long["pixels"] < DESCRIPTION_PX / 3 and _shown(f, p):
            yield "description_short", p.url, {"text": p.description, **long}
    for p, others in _same(f, pages, "description"):
        yield "description_same", p.url, {"text": p.description, **_others(others)}


def _is_empty(p):
    return p.words < EMPTY_WORDS and not p.headings and p.chars < 200


@rule("h1_none", "h1_many", "thin", "empty")
def text(f):
    for p in f.read:
        if not f.listed(p):
            continue
        if _is_empty(p):
            yield "empty", p.url, {"text": f"{p.words} word{'' if p.words == 1 else 's'}"}
            continue
        if not p.h1:
            yield "h1_none", p.url, {"text": f"{p.headings} smaller heading{'' if p.headings == 1 else 's'}, no H1"}
        elif len(p.h1) > 1:
            yield "h1_many", p.url, {"text": " / ".join(p.h1[:LISTED]), "count": len(p.h1)}
        # a script moves the text
        if EMPTY_WORDS <= p.words < THIN_WORDS and p.chars < THIN_CHARS and not _plain(p.url):
            yield "thin", p.url, {"text": f"{p.words} words"}


@rule("alike")
def nearly_same(f):
    pages = sorted((p for p in f.read if f.listed(p)), key=lambda p: (-f.traffic(p.url)[1], p.url))
    for rows in alike.groups([(p.url, p.sketch) for p in pages], apart=_apart(f)):
        for url, value in rows:
            others = [u for u, _ in rows if u != url]
            share = value if url != rows[0][0] else max(v for _, v in rows[1:])
            yield "alike", url, {"text": f"{int(share * 100)}% the same", **_others(others)}


@rule("schema_broken", "schema_fields", needs=("fields",))
def structured(f):
    for p in f.read:
        if not p.full or not f.listed(p):
            continue
        if p.broken_schema:
            yield "schema_broken", p.url, {"text": "A block is not valid JSON"}
        if p.missing:
            yield "schema_fields", p.url, {"fields": p.missing,
                                           "text": ", ".join(f"{kind}: {field}" for kind, field in p.missing)}


@rule("hreflang", needs=("fields",))
def hreflang(f):
    for p in f.read:
        if not p.full or not f.listed(p):
            continue
        bad = []
        for lang, url in p.hreflang:
            if url == p.url or lang == "x-default":
                continue
            other = f.pages.get(url)
            state, status, _ = f.state(url)
            if state == "gone":
                bad.append([lang, url, _answer(status)])
            elif state == "moved":
                bad.append([lang, url, "Redirects"])
            elif other is not None and other.full and p.url not in {u for _, u in other.hreflang}:
                bad.append([lang, url, "No link back"])
        if bad:
            yield "hreflang", p.url, {"text": ", ".join(lang for lang, _, _ in bad[:LISTED]), "links": bad[:20]}


@rule("alt_none", needs=("fields",))
def alt_none(f):
    named = {a for p in f.read for a in p.named}
    used = Counter(a for p in f.read for a in p.no_alt)

    # empty can be on purpose
    def wrong(p, a):
        path = urlsplit(a).path
        return a in p.never or (used[a] == 1 and a not in named and not DECOR.search(path)
                                and bool(UPLOADED.search(path)))

    for p in f.read:
        bad = [a for a in p.no_alt if wrong(p, a)]
        if bad and f.listed(p):
            yield "alt_none", p.url, {"text": f"{len(bad)} of {p.images}", "addresses": bad[:20], "count": len(bad)}


@rule("http_links", needs=("fields",))
def http_links(f):
    mine = host(f.own.home_url)
    for p in f.read:
        if not p.url.startswith("https://") or not p.full:
            continue
        found = []
        for address, said, what in p.http:
            t = f.target(address)
            # some sites have no https
            works = t is not None and t.state == LinkTarget.REDIRECT and t.redirect_to.startswith("https://")
            if what == "picture" or host(address) == mine or works:
                found.append([address, said, what])
        if found:
            pictures = any(r[2] == "picture" for r in found)
            yield "http_links", p.url, {"text": f"{len(found)} address{'' if len(found) == 1 else 'es'}",
                                        "links": found[:20], "count": len(found), "pictures": pictures}


def look(f):
    found, skipped, ran = [], {}, []
    for kinds, needs, fn in RULES:
        missing = next((f.why[n] for n in needs if n in f.why), None)
        if missing:
            skipped.update(dict.fromkeys(kinds, missing))
            continue
        ran += kinds
        found += list(fn(f))
    return found, skipped, ran


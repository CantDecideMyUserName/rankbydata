import math
from collections import Counter
from itertools import chain

from django.core.cache import cache

from competitors.models import Competitor
from tracker import profiles
from tracker.analytics.membership import TTL, _universe

from . import common as C
from . import words as W

MIN_IMPRESSIONS = 20
MAX_WORDS = 16
# word share that means "about the site"
COMMON = 0.01
SUBJECT = 0.5
LABELS = {
    "own": "Your own name",
    "rival": "Another site's name",
    "year": "Past years",
    "chat": "No topic in it",
    "word": "One word only",
    "junk": "Not a real search",
    "small": "Too few impressions or clicks to gain",
    "top": "Already first, people rarely click any result",
    "acted": "Finished or skipped by you",
}
HELP = {
    "own": "Searches for your site or brand. Brand words are set in Settings.",
    "rival": "Searches for a competitor, a web address or a large platform.",
    "year": "The newest year in the search is over.",
    "chat": "Only words like yes, please or how much. No page can answer it.",
    "word": "A single word that is not in the address of the page.",
    "junk": "Search operators, numbers, another alphabet, or over 16 words of pasted text.",
    "small": "Fewer than 20 impressions in 28 days, or a page that would gain too few clicks.",
    "top": "Ranks 1 to 3, but under a tenth of the usual clicks. The results page answers it.",
    "acted": "A task you marked as done in the last 8 weeks, or skipped.",
}


def _stem_of(domain):
    parts = domain.lower().removeprefix("www.").split(".")
    return W.squash(parts[0])


def _names(site):
    names = {_stem_of(profiles.brand_host(site))}
    name = "" if site.platform else W.squash(site.name.split(".")[0])
    if name:
        names.add(name)
    return {n for n in names if len(n) >= 5}


def _rivals(site):
    out = set()
    for name, domain in Competitor.objects.filter(site=site, is_own_site=False).values_list("name", "domain"):
        out |= {_stem_of(domain), W.squash(name.split(".")[0])}
    return {n for n in out if len(n) >= 4}


# how often each word is used
def _vocabulary(ctx, names):
    key = f"rt:opps:words:{ctx.site.pk}:{ctx.through}:{','.join(sorted(names))}"
    out = cache.get(key)
    if out is None:
        queries = _universe(ctx.site, "query", ctx.through, ctx.memo)
        own, stems = set(), {}
        for q in queries:
            name, stems[q] = W.squash(q), W.stems(q)
            if any(n in name for n in names):
                own.add(q)
        # then it is the subject, not a brand
        if len(own) > SUBJECT * len(queries):
            if sum(any(n in w for n in names for w in W.words(q)) for q in own) > SUBJECT * len(queries):
                names = set()
            own = set()
        seen = Counter(chain.from_iterable(ws for q, ws in stems.items() if q not in own))
        # rare words need no row
        out = {w: n for w, n in seen.items() if n > 1}, len(queries) - len(own), W.script(" ".join(sorted(queries)[::97][:300])), names
        cache.set(key, out, TTL)
    return out




def reasons(keys):
    n = Counter(keys)
    return {"total": sum(n.values()), "reasons": [{"key": k, "label": LABELS[k], "help": HELP[k], "count": n[k]}
                                                  for k in LABELS if n[k]]}


class Rules:
    def __init__(self, ctx):
        self.year, self.platform = ctx.through.year, ctx.site.platform
        self.brand = C.brand_test(ctx) or (lambda q: False)
        self.rivals = _rivals(ctx.site)
        self.seen, self.total, self.latin, self.names = _vocabulary(ctx, _names(ctx.site))

    def common(self, word):
        return self.seen.get(W.stem(word), 0) >= max(2, COMMON * self.total)

    def weight(self, stem):
        return math.log((1 + self.total) / (1 + self.seen.get(stem, 0))) + 0.3

    # spaced names can be plain words
    def _spoken(self, q, name, position):
        ws = W.words(q)
        for a in range(len(ws)):
            for b in range(a + 1, len(ws) + 1):
                if "".join(ws[a:b]).rstrip("s") != name.rstrip("s"):
                    continue
                if b - a == 1:
                    return True
                part = [w for w in ws[a:b] if w not in W.STOP] or ws[a:b]
                if sum(self.common(w) for w in part) * 2 <= len(part):
                    return True
                # exact name, already found
                return b - a == len(ws) and position is not None and position <= 3
        return False

    def reason(self, q, position=None, pages=()):
        ws = W.words(q)
        squashed = "".join(ws)
        if any(n in w for n in self.names for w in ws) or self.brand(q):
            return "own"
        if any(n in squashed and self._spoken(q, n, position) for n in self.names):
            return "own"
        # both patterns need one of these
        marks = ":" in q or "." in q or '"' in q
        if not ws or (marks and W.OPERATOR.search(q)) or len(ws) > MAX_WORDS or not any(c.isalpha() for c in q):
            return "junk"
        if self.latin and not W.script(q):
            return "junk"
        if all(w in W.TALK for w in ws) and not all(self._named(w, pages) for w in ws):
            return "chat"
        if (marks and W.SITE_NAME.search(q)) or any(n in squashed and self._spoken(q, n, None) for n in self.rivals):
            return "rival"
        if any(w in W.PLATFORMS and w != self.platform and not self.common(w) for w in ws):
            return "rival"
        ys = W.years(q)
        if ys and max(ys) < self.year:
            return "year"
        if len(ws) == 1 and not self._named(ws[0], pages):
            return "word"
        return None

    def _named(self, word, pages):
        if W.CODE.fullmatch(word):
            return True
        for p in pages:
            path = W.path_words(p)
            if W.stem(word) in {W.stem(w) for w in path} or word in W.acronyms(path):
                return True
        return False


def _noise(ctx, queries, pages, skip):
    r = rules(ctx)
    for q in queries:
        why = r.reason(q, None, pages(q))
        if why and why not in skip:
            yield q, why


# reports leave the same noise out
def clean(ctx, queries, pages=lambda q: (), show=False, skip=()):
    found = {} if show else dict(_noise(ctx, queries, pages, skip))
    return found, reasons(found.values())


def rules(ctx):
    if "opps_rules" not in ctx.memo:
        ctx.memo["opps_rules"] = Rules(ctx)
    return ctx.memo["opps_rules"]

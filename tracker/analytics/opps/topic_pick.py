import math
import re
from collections import defaultdict

from . import words as W

LIMIT = 12
LONGEST, FORMS = 4, 5
# shares of all searches
SMALLEST, LARGEST, SUBJECT, OWN_NAME = 0.004, 0.45, 0.4, 0.12
FULLER, OVERLAP, WHOLE = 0.5, 0.4, 0.9
TOOLS = frozenset(W.stem(w) for w in """
answer best blog buy calculate calculation calculator collection complete estimator explained faq form free guide help
hub list news online overview page pdf practice question shop template test tool""".split())
PLAIN = TOOLS | frozenset(map(W.stem, W.GENERIC))
# too vague on their own
WEAK = PLAIN | frozenset(W.stem(w) for w in """
about article avoid business category check company contact cost country day employee fee find full general get high home
house index large last local long low main make month name national need new next number official old open paid pay people
person post price privacy property resource result review sample search second see short show simple small start state
study tag term time tip type update use way week work year""".split())


def _acronym(w):
    return len(w) <= 5 and not re.search("[aeiouy]", w)


def _title(text):
    ws = [w.upper() if _acronym(w) and w not in W.STOP else w for w in text.split()]
    ws[0] = ws[0][:1].upper() + ws[0][1:]
    return " ".join(ws)


def _phrases(ws, longest=LONGEST):
    for a, first in enumerate(ws):
        if first in W.STOP or first.isdigit():
            continue
        for b in range(a + 1, min(len(ws), a + longest) + 1):
            if ws[b - 1] not in W.STOP and not ws[b - 1].isdigit():
                part = ws[a:b]
                yield tuple(sorted({W.stem(w) for w in part if w not in W.STOP})), " ".join(part)


def _segments(pages):
    for p in pages:
        for seg in re.sub(r"^https?://[^/]+", "", p).split("?")[0].split("#")[0].split("/"):
            yield p, [w for w in W.words(seg.replace("_", " ").replace("%20", " ")) if w not in ("html", "php")]


# searched for, and the site has pages
def pick(domain, queries, pages, limit=LIMIT):
    site_name = W.squash(domain.split(".")[0])
    size = [math.sqrt(max(i, 1)) for _, _, i in queries]
    total = sum(size)
    if not total:
        return []
    named, on, segs = defaultdict(lambda: defaultdict(int)), defaultdict(set), set()
    for p, ws in _segments(pages):
        segs.add(frozenset(W.stem(w) for w in ws if w not in W.STOP and not w[0].isdigit()))
        for key, form in _phrases(ws):
            named[key][form] += 1
            on[key].add(p)
    found, forms = defaultdict(set), defaultdict(lambda: defaultdict(float))
    for n, (q, _, _) in enumerate(queries):
        for key, form in set(_phrases(W.words(q), LONGEST + 1)):
            if key in named:
                found[key].add(n)
                forms[key][form] += size[n]
    own = {k: sum(size[n] for n in ids) for k, ids in found.items()}
    subject = {k[0] for k, v in own.items()
               if len(k) == 1 and v > (OWN_NAME if any(f in site_name for f in forms[k]) else SUBJECT) * total}
    subject |= {k[0] for k in own if len(k) == 1 and any(W.alike(k[0], w) for w in subject)}

    # some page is just about it
    def about(word):
        rests = [seg - subject - TOOLS for seg in segs]
        return any(word in r and all(_acronym(w) for w in r - {word}) for r in rests)

    least = max(3, len(queries) // 2000)
    left = {}
    for k, v in own.items():
        rest = [w for w in k if w not in subject]
        weak = WEAK if len(rest) < 2 else PLAIN
        if len(found[k]) < least or not SMALLEST * total <= v <= LARGEST * total or all(w in weak for w in rest):
            continue
        if len(rest) == 1 and not about(rest[0]) or any(f.replace(" ", "") in site_name for f in forms[k]):
            continue
        # the subject adds nothing
        if len(rest) < len(k) and v < 0.6 * own.get(tuple(rest), 0):
            continue
        left[k] = v
    for k in sorted(left, key=len):
        if any(len(x) > len(k) and set(k) < set(x) and own[x] >= FULLER * own[k] for x in left):
            del left[k]
    covered, out = set(), []
    while left and len(out) < limit:
        best = max(left, key=lambda k: (sum(size[n] for n in found[k] - covered), k))
        gain, whole = sum(size[n] for n in found[best] - covered), left.pop(best)
        if gain < SMALLEST * total:
            break
        if gain < (1 - OVERLAP) * whole:
            continue
        covered |= found[best]
        ranked = sorted(forms[best].items(), key=lambda x: (-x[1], x[0]))
        values = [f for f, v in ranked if v >= 0.05 * ranked[0][1]][:FORMS]
        name = max(named[best], key=lambda f: (named[best][f], forms[best].get(f, 0), f))
        out.append({"name": _title(name)[:120], "values": values, "queries": len(found[best]),
                    "impressions": sum(queries[n][2] for n in found[best])})
    return out


# "land" is not "scotland"
def rule_of(values, queries):
    word = rf"\b({'|'.join(re.escape(v) for v in values)})s?\b"
    values = [v for v in values if not any(o != v and o in v for o in values)]
    part = re.compile("|".join(re.escape(v) for v in values))
    whole = re.compile(word)
    hits = [q for q in queries if part.search(q.lower())]
    if sum(bool(whole.search(q.lower())) for q in hits) < WHOLE * len(hits):
        return [{"field": "query", "op": "regex", "value": word}]
    if len(values) == 1:
        return [{"field": "query", "op": "contains", "value": values[0]}]
    return [{"field": "query", "op": "any", "value": values}]

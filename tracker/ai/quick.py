import math
import re
from collections import defaultdict
from datetime import timedelta
from urllib.parse import unquote

from django.db.models import Sum
from django.utils import timezone

from .. import profiles
from ..analytics.dates import data_bounds
from ..analytics.filters import brand_predicate, compile_rules, url_path
from ..analytics.opps import topic_pick
from ..analytics.sections import PREVIEW_DAYS
from ..api import crud
from ..api.common import BadInput, cached, digest, sync_stamp
from ..models import AiSetupRun, ContentGroup, GscPageDay, GscQueryDay, Site, TopicCluster
from . import setup

MODEL = "quick"
DAYS = 90
MIN_PAGES = 3
MAX_GROUPS = 20
MAX_WORD = 24
UNSEEN = 5
FLOOR = 10000
BRAND_CTR = 0.1
RARE_WORD = 0.03
MIN_ACRONYM = 3
TOKEN = re.compile(r"[^\W_]+")
VOWEL = re.compile(r"[aeiouy]")
NUMBER = re.compile(r"^\d+(?:[a-z]|st|nd|rd|th)?$")
FUNCTION = frozenset("my the of and for your our to in on at by me we us it is".split())
VARIANTS = ("label", "phrase", "acronym")
KIND = {"brand": "brand", "clusters": "cluster", "groups": "group"}


def tokens(text):
    return TOKEN.findall(text.lower())


def _rows(model, field, site, start, end):
    qs = model.objects.filter(site=site, date__gte=start, date__lte=end).values_list(field).annotate(
        i=Sum("impressions"), c=Sum("clicks"))
    return list(qs.order_by())


def _distinct(model, field, site, through):
    start = through - timedelta(days=PREVIEW_DAYS - 1)
    qs = model.objects.filter(site=site, date__gte=start, date__lte=through).values_list(field, flat=True)
    return list(qs.distinct().order_by())


def vocabulary(queries):
    vocab = defaultdict(int)
    for q, imp, _ in queries:
        for t in set(tokens(q)):
            vocab[t] += max(imp, 1)
    return dict(vocab)


def domain_label(domain):
    host = domain.lower().strip().split("/")[0]
    if host.startswith("www."):
        host = host[4:]
    return host.split(".")[0]


def _cost(w, vocab, big):
    if w in vocab:
        return big - math.log(vocab[w])
    if len(w) > 3 and w.endswith("s") and w[:-1] in vocab:
        return big - math.log(vocab[w[:-1]]) + 1
    if NUMBER.match(w) or w in FUNCTION:
        return big
    # longer unseen words cost more
    return big + UNSEEN + 2.3 * len(w)


def segment(label, vocab):
    whole = re.sub(r"[^0-9a-z]", "", label.lower())
    known = {k: v for k, v in vocab.items() if k != whole}
    big = math.log(max(sum(known.values()), FLOOR))
    words = []
    for part in re.split(r"[^0-9a-z]+", label.lower()):
        n = len(part)
        best, back = [0.0] + [math.inf] * n, [0] * (n + 1)
        for i in range(1, n + 1):
            for j in range(max(0, i - MAX_WORD), i):
                c = best[j] + _cost(part[j:i], known, big)
                if c < best[i]:
                    best[i], back[i] = c, j
        out, i = [], n
        while i > 0:
            out.append(part[back[i]:i])
            i = back[i]
        words.extend(reversed(out))
    return words


def brand_candidates(domain, queries):
    label = domain_label(domain)
    compact = re.sub(r"[^0-9a-z]", "", label)
    words = segment(label, vocabulary(queries))
    phrase = " ".join(words) if len(words) > 1 else ""
    acronym = "".join(w[0] for w in words) if len(words) > 1 else ""
    found = {"label": compact, "phrase": phrase, "acronym": acronym if len(acronym) >= MIN_ACRONYM else ""}
    lows = [(q.lower(), imp, clicks) for q, imp, clicks in queries]
    out = []
    for kind in VARIANTS:
        term = found[kind]
        if not term or any(o["term"] == term for o in out):
            continue
        hits = [(q, imp, clicks) for q, imp, clicks in lows if term in q]
        if kind == "acronym":
            whole = [h for h in hits if term in tokens(h[0])]
            # contains match must not overreach
            if not whole or len(hits) > 2 * len(whole):
                continue
        elif kind == "phrase" and not (hits and _brandlike(words, hits, lows, compact)):
            continue
        out.append({"term": term, "kind": kind, "queries": len(hits), "impressions": sum(h[1] for h in hits),
                    "clicks": sum(h[2] for h in hits)})
    return {"words": words, "terms": out}


def _brandlike(words, hits, lows, compact):
    imps = sum(h[1] for h in hits)
    if imps and sum(h[2] for h in hits) >= BRAND_CTR * imps:
        return True
    phrase = " ".join(words)
    rest = [set(tokens(q)) for q, _, _ in lows if phrase not in q and compact not in q.replace(" ", "")]
    if not rest:
        return True
    return all(sum(1 for t in rest if w in t) < RARE_WORD * len(rest) for w in words if w not in FUNCTION)


def folder_of(page):
    path = url_path(page).split("?")[0].split("#")[0]
    if not path.startswith("/"):
        return None
    k = path.find("/", 1)
    return path[1:k] if k > 1 else None


def folder_name(seg):
    words = unquote(seg).replace("-", " ").replace("_", " ").split()
    if len(words) == 1 and (len(words[0]) <= 2 or (len(words[0]) == 3 and not VOWEL.search(words[0]))):
        return words[0].upper()
    return sentence(" ".join(words) or seg)


def pick_folders(pages):
    seen = defaultdict(set)
    imps = defaultdict(int)
    for page, imp, _ in pages:
        seg = folder_of(page)
        if seg:
            seen[seg].add(url_path(page).split("#")[0])
            imps[seg] += imp
    out = [{"folder": seg, "pages": len(ps), "impressions": imps[seg]}
           for seg, ps in seen.items() if len(ps) >= MIN_PAGES]
    out.sort(key=lambda x: (-x["impressions"], -x["pages"], x["folder"]))
    return out[:MAX_GROUPS]


def sentence(text):
    text = " ".join(text.split())
    return text[:1].upper() + text[1:]


def analyse(site):
    _, through = data_bounds(site)
    start = through - timedelta(days=DAYS - 1)
    queries = _rows(GscQueryDay, "query", site, start, through)
    pages = _rows(GscPageDay, "page", site, start, through)
    brand = brand_candidates(profiles.brand_host(site), queries)
    terms = crud.clean_brand_terms(site.brand_terms() + [t["term"] for t in brand["terms"]])
    test = brand_predicate(Site(brand_keywords=",".join(terms), brand_regex=site.brand_regex))
    plain = [r for r in queries if test is None or not test(r[0])]
    return {
        "through": through.isoformat(), "start": start.isoformat(),
        "queries": len(queries), "pages": len(pages), "nonbrand": len(plain),
        "words": brand["words"], "brand": brand["terms"],
        "clusters": [{"name": t["name"], "rules": topic_pick.rule_of(t["values"], [q for q, _, _ in plain])}
                     for t in topic_pick.pick(profiles.brand_host(site), [(q, c, i) for q, i, c in plain], [p for p, _, _ in pages])],
        "groups": pick_folders(pages),
    }


def _cached_analysis(site):
    key = f"rtquick:{site.pk}:{digest([sync_stamp(site), profiles.brand_host(site), site.brand_keywords, site.brand_regex])}"
    return cached(key, lambda: analyse(site))


def _count(keys, pred):
    if pred is None:
        return 0
    return sum(1 for k in keys if pred(k))


def _brand_count(keys, terms):
    return _count(keys, brand_predicate(Site(brand_keywords=",".join(terms))))


def suggest(site):
    setup.precheck(site, "full")
    a = _cached_analysis(site)
    _, through = data_bounds(site)
    qs = _distinct(GscQueryDay, "query", site, through)
    ps = _distinct(GscPageDay, "page", site, through)
    have = site.brand_terms()
    keywords = [t["term"] for t in a["brand"]]
    brand = {"keywords": keywords, "regex": "", "have": [k for k in keywords if k in have],
             "matches": _brand_count(qs, keywords), "counts": [_brand_count(qs, [k]) for k in keywords],
             "keep_regex": bool(site.brand_regex)}
    out = {"brand": brand, "clusters": [], "groups": [], "dropped": [],
           "stats": {k: a[k] for k in ("start", "through", "queries", "pages", "nonbrand", "words")}}
    names, rule_sets = setup.existing_items(TopicCluster, site)
    for c in a["clusters"]:
        rules, name = c["rules"], c["name"]
        out["clusters"].append({"name": name, "priority": False, "rules": rules,
                                "matches": _count(qs, compile_rules(rules)[0]),
                                "exists": name.lower() in names or setup.rules_key(rules) in rule_sets})
    names, rule_sets = setup.existing_items(ContentGroup, site)
    for g in a["groups"]:
        rules = [{"field": "page", "op": "contains", "value": f"/{g['folder']}/"}]
        name = folder_name(g["folder"])[:120]
        out["groups"].append({"name": name, "priority": False, "rules": rules,
                              "matches": _count(ps, compile_rules(rules)[1]),
                              "exists": name.lower() in names or setup.rules_key(rules) in rule_sets})
    return out


def create_run(site, user):
    out = suggest(site)
    stats = out.pop("stats", {})
    owner = user if user is not None and user.is_authenticated else None
    return AiSetupRun.objects.create(site=site, user=owner, kind="full", status="done", model=MODEL,
                                     input_stats=stats, output=out, finished=timezone.now())


def _names(picks, key):
    value = picks.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise BadInput(f"{key} must be a list of text.")
    return [" ".join(v.split()) for v in value]


def apply_named(site, user, picks):
    if not isinstance(picks, dict):
        raise BadInput("Send the picks as a JSON object.")
    wanted = {key: _names(picks, key) for key in ("brand", "clusters", "groups")}
    if not any(wanted.values()):
        raise BadInput("Tick at least one suggestion.")
    run = create_run(site, user)
    out = run.output
    lists = {"brand": out["brand"]["keywords"], "clusters": [c["name"] for c in out["clusters"]],
             "groups": [g["name"] for g in out["groups"]]}
    idx, gone = {}, []
    for key, names in wanted.items():
        have = [n.lower() for n in lists[key]]
        idx[key] = list(dict.fromkeys(have.index(n.lower()) for n in names if n.lower() in have))
        gone += [{"kind": KIND[key], "name": n, "reason": "No longer suggested."} for n in names
                 if n.lower() not in have]
    if not any(idx.values()):
        run.applied, run.applied_items = timezone.now(), {"skipped": gone}
        run.save(update_fields=["applied", "applied_items"])
        return run.applied_items
    applied = setup.apply(run, {**idx, "regex": False}, user)
    if gone:
        applied["skipped"] += gone
        run.applied_items = applied
        run.save(update_fields=["applied_items"])
    return applied

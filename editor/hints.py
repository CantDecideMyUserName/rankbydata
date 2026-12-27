import re
from collections import defaultdict
from datetime import timedelta
from html import unescape

from django.db.models import F, FloatField, Sum
from django.utils import timezone

from audit.checks import DESCRIPTION_PX, TITLE_PX, pixels
from competitors.fetch import normalize_url
from competitors.models import LinkTarget, PageLink, Snapshot
from moved.join import moves_of
from tracker.analytics import rivals
from tracker.analytics.dates import data_bounds
from tracker.analytics.opps import words as W
from tracker.analytics.opps.benchmark import SOURCE, expected_ctr
from tracker.models import GscPageDay, GscQueryDay, GscQueryPageDay

from .clean import HEADINGS, blocks, hrefs, words
from .source import moved

DAYS = 90
QUERIES, QUESTIONS, OTHERS, LINKS = 120, 20, 8, 12
FEW = 5
MAX_WORDS = 14
SHARE, COMMON = 0.1, 0.05
PHRASES, PHRASE_WORDS = 4, 2
ASK = frozenset("how what when where who whom whose why which can could do does did is are was will would should has have "
                "am may must".split())
NAME_BEFORE, NAME_AFTER = re.compile(r"[A-Z]\w*[ -]$"), re.compile(r"[ -][A-Z]")
EDGE = W.STOP | {"uk", "us", "usa"}
ADD = re.compile(r"\[ADD:[^\]]*\]")
LINK, TAG = re.compile(r"<a .*?</a>", re.S), re.compile(r"<[^>]+>")


def span(site):
    first, through = data_bounds(site)
    if first is None:
        return None
    return through - timedelta(days=DAYS - 1), through


def _real(site, query):
    ws = W.words(query)
    if not ws or len(ws) > MAX_WORDS or W.OPERATOR.search(query):
        return False
    years = W.years(query)
    return not years or max(years) >= timezone.localdate().year


def _row(query, clicks, impressions, weighted):
    return {"query": query, "clicks": clicks, "impressions": impressions,
            "position": round(weighted / impressions, 1) if impressions else None}


def _sums(rows, key):
    return rows.order_by().values_list(key).annotate(c=Sum("clicks"), i=Sum("impressions"), w=Sum(
        F("position") * F("impressions"), output_field=FloatField()))


def _pairs(site, dates):
    return GscQueryPageDay.objects.filter(site=site, date__gte=dates[0], date__lte=dates[1])


def _same_page(site, url, dates):
    # jump links: same page
    urls = _pairs(site, dates).filter(page__startswith=url).order_by().values_list("page", flat=True).distinct()
    olds = [old for old, new in moves_of(site).to.items() if normalize_url(new) == url]
    return [u for u in urls if normalize_url(W.page_url(u)) == url] + olds


def page_queries(site, url, dates):
    rows = _sums(_pairs(site, dates).filter(page__in=_same_page(site, url, dates)), "query")
    out = [_row(*r) for r in rows if r[2] and _real(site, r[0])]
    out.sort(key=lambda r: (-r["impressions"], r["query"]))
    many = [r for r in out if r["impressions"] >= FEW]
    return (many if len(many) >= 10 else out)[:QUERIES]


def _names(site):
    return {n for name in (site.name, site.domain, *site.brand_terms())
            for n in (W.squash(name), W.squash(name.lower().removeprefix("www.").split(".")[0])) if n}


def branded(site, query):
    text = W.squash(query)
    return any(t.replace(" ", "") in text for t in site.brand_terms())


# site searches, same subject
def related(site, page, names, dates):
    rows = _sums(GscQueryDay.objects.filter(site=site, date__gte=dates[0], date__lte=dates[1]), "query")
    known = {r[0]: r for r in rows if r[2] and _real(site, r[0])}
    found = rivals.Matcher(page, {q: r[2] for q, r in known.items()}, frozenset({timezone.localdate().year}), names).matches()
    return sorted((_row(*known[q]) for q in found), key=lambda r: (-r["impressions"], r["query"]))


def is_question(query):
    ws = W.words(query)
    return len(ws) > 2 and ws[0] in ASK


def _others(site, queries, url, dates):
    total, name = {r["query"]: r for r in queries}, moves_of(site).name
    seen = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    rows = (_pairs(site, dates).filter(query__in=list(total)[:60]).order_by().values_list("query", "page")
            .annotate(c=Sum("clicks"), i=Sum("impressions")))
    for query, page, clicks, impressions in rows:
        page = normalize_url(W.page_url(name(page))) or page
        sums = seen[query][page]
        sums[0] += clicks
        sums[1] += impressions
    out = {}
    for query, pages in seen.items():
        whole, mine = sum(i for _, i in pages.values()), pages.get(url, [0, 0])
        for page, (clicks, impressions) in pages.items():
            if page == url or impressions < max(10, SHARE * whole):
                continue
            row = out.setdefault(page, {"page": page, "queries": [], "clicks": 0, "impressions": 0, "ahead": 0})
            row["queries"].append((impressions, query))
            row["clicks"] += clicks
            row["impressions"] += impressions
            row["ahead"] += impressions > mine[1]
    out = sorted(out.values(), key=lambda r: (-r["impressions"], r["page"]))[:OTHERS]
    for r in out:
        r["count"], r["queries"] = len(r["queries"]), [q for _, q in sorted(r["queries"], reverse=True)[:3]]
    return out


def rate(site, queries):
    clicks = impressions = usual = 0
    for r in queries:
        want = expected_ctr(r["position"], branded(site, r["query"]))
        if want is None:
            continue
        clicks, impressions, usual = clicks + r["clicks"], impressions + r["impressions"], usual + want * r["impressions"]
    if impressions < 100:
        return None
    return {"clicks": clicks, "impressions": impressions, "ctr": clicks / impressions, "usual": usual / impressions,
            "source": SOURCE["name"], "url": SOURCE["url"], "published": SOURCE["published"]}


def _phrase(query):
    ws = W.words(query)
    if len(ws) < PHRASE_WORDS or len(query) > 60 or is_question(query):
        return None
    # must say something by itself
    return " ".join(ws) if len(W.topic(query)) >= PHRASE_WORDS else None


# {phrase: best ranking page}
def phrases(site, dates):
    best, count, name = {}, defaultdict(int), moves_of(site).name
    rows = (_pairs(site, dates).order_by().values_list("query", "page").annotate(i=Sum("impressions"))
            .filter(i__gte=20).order_by("-i", "query")[:20000])
    for query, page, _ in rows:
        page = normalize_url(W.page_url(name(page))) or page
        if not _real(site, query) or branded(site, query):
            continue
        phrase = _phrase(query)
        if phrase and phrase not in best and count[page] < PHRASES:
            best[phrase] = page
            count[page] += 1
    padded = [f" {p} " for p in best]
    return best, {p: page for p, page in best.items() if not _common(p, padded)}


# words of the whole site
def _common(phrase, padded):
    return len(padded) >= 20 and sum(f" {phrase} " in p for p in padded) > COMMON * len(padded)


# word groups searches share
def _groups(site, queries, known, url):
    weight, total = defaultdict(int), 0
    for r in queries:
        if branded(site, r["query"]):
            continue
        ws = W.words(r["query"])
        total += r["impressions"]
        groups = {tuple(ws[a:b]) for a in range(len(ws)) for b in range(a + PHRASE_WORDS, min(len(ws), a + 6) + 1)
                  if ws[a] not in EDGE and ws[b - 1] not in EDGE}
        for g in groups:
            weight[" ".join(g)] += r["impressions"]
    padded = [f" {p} " for p in known]
    out = [p for p, n in weight.items() if n >= 0.05 * total and len(W.topic(p)) >= PHRASE_WORDS
           and known.get(p, url) == url and not _common(p, padded)
           # part of a longer one
           and not any(m >= 0.8 * n and len(q) > len(p) and f" {p} " in f" {q} " for q, m in weight.items())]
    # this page ranks best
    out += [p for p, page in known.items() if page == url and p not in out and len(p.split()) > PHRASE_WORDS]
    # the longest says most
    return sorted(out, key=lambda p: (-len(p.split()), -weight[p]))[:40]


def _spot(phrase, text):
    m = re.search(r"(?<!\w)" + r"[\W_]{1,3}".join(map(re.escape, phrase.split())) + r"(?!\w)", text, re.I)
    if not m or "\n" in m[0]:
        return None
    a, b = max(0, text.rfind("\n", 0, m.start()) + 1), text.find("\n", m.end())
    line = text[a:b if b >= 0 else None]
    at = m.start() - a
    # part of a longer name
    if m[0][0].isupper() and (NAME_BEFORE.search(line[:at]) or NAME_AFTER.match(line[at + len(m[0]):])):
        return None
    cut = max(0, at - 60)
    return {"anchor": m[0], "before": ("..." if cut else "") + line[cut:at],
            "after": line[at + len(m[0]):at + len(m[0]) + 60] + ("..." if len(line) > at + len(m[0]) + 60 else "")}


def traffic(site, dates):
    out, name = defaultdict(int), moves_of(site).name
    rows = (GscPageDay.objects.filter(site=site, date__gte=dates[0], date__lte=dates[1]).order_by()
            .values_list("page").annotate(c=Sum("clicks")))
    for page, clicks in rows:
        out[normalize_url(W.page_url(name(page))) or page] += clicks
    return out


def _spaced(text):
    return f" {' '.join(W.words(text))} "


# say the words, no link
def links_in(site, own, url, wanted, clicks):
    if own is None or not wanted:
        return []
    target = LinkTarget.objects.filter(competitor=own, url=url).first()
    linked = set(PageLink.objects.filter(target=target, removed_at=None, place="main").values_list("page_id", flat=True)) if target else ()
    out = []
    rows = (Snapshot.objects.filter(page__competitor=own, page__is_file=False, page__last_status=200, page__removed_at=None,
                                    page__last_redirect_to="").exclude(page__url=url)
            .order_by("page_id", "-fetched_at", "-id").values_list("page_id", "page__url", "main_text", "headings"))
    last = None
    for page, address, text, heads in rows.iterator(chunk_size=200):
        if page == last or page in linked:
            continue
        last = page
        spaced = _spaced(text)
        titles = {" ".join(W.words(h[1])) for h in heads}
        for phrase in wanted:
            if f" {phrase} " not in spaced:
                continue
            body = "\n".join(line for line in text.split("\n") if " ".join(W.words(line)) not in titles)
            spot = _spot(phrase, body)
            if spot and len(spot["before"] + spot["after"]) > 20:
                out.append({"page": address, "clicks": clicks.get(address, 0), **spot})
                break
    out.sort(key=lambda r: (-r["clicks"], r["page"]))
    return out[:LINKS]


def links_out(known, html, url):
    # words already linked
    free = "\n".join(unescape(TAG.sub("", LINK.sub(" _ ", inner or t)))
                     for tag, t, inner in blocks(html) if tag not in HEADINGS)
    spaced, have, out, used = _spaced(free), {normalize_url(h) for h in hrefs(html)}, [], set()
    for phrase, page in known.items():
        if page == url or page in have or page in used or f" {phrase} " not in spaced:
            continue
        spot = _spot(phrase, free)
        if spot:
            used.add(page)
            out.append({"page": page, **spot})
    return out[:LINKS]


class Said:
    def __init__(self, text):
        self.stems, self.starts = {W.stem(w) for w in W.words(text)}, defaultdict(list)
        for s in self.stems:
            if len(s) >= 4:
                self.starts[s[:4]].append(s)

    def missing(self, query):
        out = []
        for w in dict.fromkeys(W.words(query)):
            s = W.stem(w)
            if w not in W.STOP and s not in self.stems and not any(W.alike(s, h) for h in self.starts.get(s[:4], ())):
                out.append(w)
        return out


# only what can be shown
def state(data, url, title, description, html):
    queries = {r["query"]: r["impressions"] for r in data["queries"]}
    questions = [r["query"] for r in data["questions"]]
    rows = blocks(html)
    body = "\n".join(t for _, t, _ in rows)
    said = Said(f"{title}\n{body}")
    heads = [Said(t) for tag, t, _ in rows if tag in HEADINGS]
    missing = {q: said.missing(q) for q in dict.fromkeys([*queries, *questions])}
    covered = sum(1 for q in queries if not missing[q])
    seen = sum(queries.values())
    return {
        "missing": {q: m for q, m in missing.items() if m},
        "asked": {q: "heading" if any(not h.missing(q) for h in heads) else "text" if not missing[q] else ""
                  for q in questions},
        "covered": covered, "queries": len(queries),
        "share": sum(i for q, i in queries.items() if not missing[q]) / seen if seen else None,
        "words": words(html), "headings": len(heads), "links": len(hrefs(html)),
        "links_out": links_out(data["phrases"], html, url),
        "facts": len(ADD.findall(f"{title}\n{description}\n{body}")),
        "title": {"letters": len(title), "long": pixels(title, 20) > TITLE_PX},
        "description": {"letters": len(description), "long": pixels(description, 14) > DESCRIPTION_PX},
    }


def build(site, own, url="", query="", title="", h1=""):
    dates = span(site)
    out = {"queries": [], "questions": [], "others": [], "links_in": [], "rate": None, "phrases": {}, "start": None,
           "end": None}
    if dates is None:
        return out
    out["start"], out["end"] = dates
    names, clicks = _names(site), traffic(site, dates)
    if url:
        mine = page_queries(site, url, dates)
        near = related(site, rivals.Page(url, title, h1, names), names, dates)
        out["rate"] = rate(site, mine)
    else:
        near = related(site, rivals.Page("", query), names, dates)
        mine = near[:QUERIES]
    shown = {r["query"] for r in mine}
    out["queries"] = [r for r in mine if not is_question(r["query"])]
    asked = [{**r, "here": True} for r in mine if is_question(r["query"])]
    asked += [{**r, "here": False} for r in near if is_question(r["query"]) and r["query"] not in shown]
    out["questions"] = asked[:QUESTIONS]
    out["others"] = _others(site, mine, url, dates)
    known, out["phrases"] = phrases(site, dates)
    wanted = _groups(site, mine, known, url)
    if query:
        wanted.insert(0, " ".join(W.words(query)))
    out["links_in"] = links_in(site, own, url, wanted, clicks)
    return out


# queries each page misses
def worth(site, own, dates):
    snaps = {}
    rows = (Snapshot.objects.filter(page__competitor=own, page__is_file=False, page__last_status=200, page__removed_at=None,
                                    page__last_redirect_to="")
            .order_by("page_id", "-fetched_at", "-id").values_list("page__url", "title", "main_text", "headings"))
    for url, title, text, headings in rows.iterator(chunk_size=200):
        if url not in snaps:
            snaps[url] = title, None if moved(text, headings) else Said(f"{title}\n{text}")
    seen = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    pairs = _pairs(site, dates).order_by().values_list("page", "query").annotate(c=Sum("clicks"), i=Sum("impressions"))
    urls, real, new = {}, {}, moves_of(site).name
    for page, query, clicks, impressions in pairs.iterator(chunk_size=5000):
        url = urls.get(page) or urls.setdefault(page, normalize_url(W.page_url(new(page))) or page)
        if url in snaps:
            sums = seen[url][query]
            sums[0] += clicks
            sums[1] += impressions
    total, views = traffic(site, dates), defaultdict(int)
    out = []
    for url, (title, said) in snaps.items():
        asked = missed = lost = 0
        for query, (_, impressions) in seen[url].items():
            if query not in real:
                real[query] = _real(site, query) and not branded(site, query)
            if impressions < FEW or not real[query]:
                continue
            asked += 1
            views[url] += impressions
            if said and said.missing(query):
                missed += 1
                lost += impressions
        out.append({"page": url, "title": title, "clicks": total.get(url, 0), "impressions": views[url],
                    "queries": asked, "missing": missed if said else None, "missed": lost})
    out.sort(key=lambda r: (-r["missed"], -r["impressions"], r["page"]))
    return out

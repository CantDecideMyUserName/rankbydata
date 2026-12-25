import re
from html import escape

from competitors.models import Competitor, MonitoredPage, PageLink, Snapshot
from tracker.analytics.opps import words as W

from .clean import HEADINGS, safe_href

SPACE = re.compile(r"\s+")
TOP, CONTENTS, MOST, JUMPS, MOST_LINKS = 14, 3, 400, 60, 300
JUMP = re.compile(r"(jump to|on this page|table of contents|contents|in this (page|article|guide|post)|what is on this page)\b.{0,20}$", re.I)
LINK_CHARS, FEW_WORDS = (3, 120), 20


def own_site(site):
    return Competitor.objects.filter(site=site, is_own_site=True).first()


def find(site, url):
    own = own_site(site)
    page = own and MonitoredPage.objects.filter(competitor=own, url=url, is_file=False).first()
    return page or None


def _key(text):
    return SPACE.sub(" ", text).strip().casefold()


def _links(page, snap):
    rows = [(address, text) for address, text, place in snap.links if place == "main"]
    if not rows and snap.version < 2:
        rows = PageLink.objects.filter(page=page, place="main").exclude(anchor="").values_list("target__url", "anchor")
    out = [(safe_href(a), SPACE.sub(" ", t).strip()) for a, t in rows]
    out = [r for r in out if r[0] and LINK_CHARS[0] <= len(r[1]) <= LINK_CHARS[1]]
    # longest text first
    return sorted(out, key=lambda r: -len(r[1]))[:MOST_LINKS]


# {line number: heading number}
def _align(keys, heads):
    known = {k for _, k in heads}
    spots = [n for n, k in enumerate(keys) if k in known][:MOST]
    heads = heads[:MOST]
    best = [[0] * (len(heads) + 1) for _ in range(len(spots) + 1)]
    for a in range(len(spots) - 1, -1, -1):
        for b in range(len(heads) - 1, -1, -1):
            best[a][b] = max(best[a + 1][b], best[a][b + 1],
                             best[a + 1][b + 1] + 1 if keys[spots[a]] == heads[b][1] else 0)
    out, a, b = {}, 0, 0
    while a < len(spots) and b < len(heads):
        if best[a][b] == best[a + 1][b]:
            a += 1
        elif best[a][b] == best[a][b + 1]:
            b += 1
        else:
            out[spots[a]] = b
            a, b = a + 1, b + 1
    # an exact list of contents
    run, skip = [], set()
    for n in [*spots, -1]:
        if n not in out and run and n == run[-1] + 1:
            run.append(n)
            continue
        if len(run) >= CONTENTS:
            skip.update(run)
        run = [n] if n not in out else []
    return out, skip


def _near(line, heads):
    said = W.stems(line)
    return any(len(said & h) >= 0.6 * len(said) for h in heads)


# "Jump to", and lines close to the headings
def _jumps(lines, spots, heads):
    stems, out = [W.stems(h) for _, h in heads], set()
    for n, line in enumerate(lines[:JUMPS]):
        if n in spots or not JUMP.match(line):
            continue
        end = n + 1
        while end < len(lines) and end not in spots and len(lines[end]) < 100 and _near(lines[end], stems):
            end += 1
        if end - n > CONTENTS:
            out.update(range(n, end))
    return out


def _with_links(line, links):
    spots = []
    for i, (href, text) in enumerate(links):
        if href is None or text not in line:
            continue
        m = re.search(rf"(?<!\w){re.escape(text)}(?!\w)", line)
        if m and not any(m.start() < b and a < m.end() for a, b, _ in spots):
            spots.append((m.start(), m.end(), href))
            links[i] = (None, text)
    out, at = [], 0
    for a, b, href in sorted(spots):
        out += [escape(line[at:a], quote=False), f'<a href="{escape(href)}">{escape(line[a:b], quote=False)}</a>']
        at = b
    return "".join(out) + escape(line[at:], quote=False)


# stored text back to HTML
def build(page, snap):
    lines = [line for line in snap.main_text.split("\n") if line.strip()]
    heads = [(tag, _key(text)) for tag, text in snap.headings if tag in HEADINGS]
    keys, links, out, table = [_key(line) for line in lines], _links(page, snap), [], []
    spots, skip = _align(keys, heads)
    skip |= _jumps(lines, spots, heads)
    first = next((n for n, i in spots.items() if heads[i][0] == "h1" and n < TOP), 0)
    if first:
        # breadcrumbs
        skip.update(range(first))

    def flush():
        if len(table) > 1:
            out.append("<table><tbody>" + "".join(
                "<tr>" + "".join(f"<{'td' if n else 'th'}>{escape(c.strip(), quote=False)}</{'td' if n else 'th'}>"
                                 for c in row.split(" | ")) + "</tr>" for n, row in enumerate(table)) + "</tbody></table>")
        elif table:
            out.append(f"<p>{_with_links(table[0], links)}</p>")
        table.clear()

    for n, line in enumerate(lines):
        if " | " in line:
            table.append(line)
            continue
        flush()
        if n in skip:
            continue
        if n not in spots:
            out.append(f"<p>{_with_links(line, links)}</p>")
        else:
            tag = heads[spots[n]][0]
            out.append(f"<{tag}>{escape(line, quote=False)}</{tag}>")
    flush()
    return "\n".join(out)


# a script moved the text
def moved(text, headings):
    said = len(text.split())
    return said < FEW_WORDS and said < sum(len(t.split()) for _, t in headings)


def live(site, url):
    page = find(site, url)
    snap = page and Snapshot.objects.filter(page=page).order_by("-fetched_at", "-id").first()
    if not snap:
        return None
    return {"url": page.url, "title": snap.title, "description": snap.meta_description, "html": build(page, snap),
            "h1": next((t for tag, t in snap.headings if tag == "h1"), ""), "read": snap.fetched_at,
            "canonical": snap.canonical, "moved": moved(snap.main_text, snap.headings)}

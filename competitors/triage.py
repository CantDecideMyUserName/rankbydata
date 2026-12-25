import json
import logging
from collections import Counter
from datetime import timedelta
from urllib.parse import urlsplit

import requests
from django.conf import settings
from django.utils import timezone

from ask import keys
from ask.scrub import hide_all
from tracker.ai import gate
from tracker.ai.client import AiError
from tracker.api.common import BadInput

from . import conf
from .diff import FIELDS, NEWER, changed_lines
from .models import Change, TriageCache
from .severity import reasons
from .structured import parts

log = logging.getLogger(__name__)

SYSTEM = (
    "You sort website changes found by a page monitor. Each item lists only the lines removed "
    "and added on a page, grouped by field. Label each item:\n"
    "meaningful: someone edited the page on purpose, such as new or rewritten content, a new "
    "section, a changed offer, a changed title or meta description, structured data added or "
    "removed, new or different links or images.\n"
    "automated: the page changed by itself, such as a review widget adding a review, dates, "
    "counters, prices or rates ticking, rotating or random blocks, ads, tokens, related posts "
    "or products taking turns.\n"
    "Write a one line summary of what changed, under 120 characters.\n"
    'Reply with json only: {"results": [{"id": 1, "label": "meaningful", "summary": "..."}]}'
)
LABELS = {Change.MEANINGFUL, Change.AUTOMATED}
KEEP_DAYS = 90


def tidy():
    return TriageCache.objects.filter(created__lt=timezone.now() - timedelta(days=KEEP_DAYS)).delete()[0]


# never left to the AI
CERTAIN = {
    "blocked", "removed", "server_error", "noindex", "canonical_away", "indexable", "loop", "login", "refused", "type",
    "starts_hidden", "bing_noindex", "nofollow", "unread", "same",
}
UNREAD = {
    "timeout": "no answer in time", "connection error": "no connection", "429": "too many requests (429)",
    "too large": "the page is too large", "too complex": "the page is too complex", "unsafe address": "its address is not found",
    "http 204": "an empty answer (204)", "http 300": "a list of choices (300)",
}
FILES = {
    "application/pdf": "a PDF file", "application/json": "a JSON file", "text/plain": "a plain text file",
    "application/msword": "a Word file",
}
COUNTED = {"hreflang": "hreflang tag", "images": "image", "links": "link"}
SPOKEN = {
    "title": "title", "meta_description": "meta description", "canonical": "canonical", "headings": "headings",
    "main_text": "text", "robots": "robots rules", "schema": "structured data", "social": "social tags",
}


def _count(n, word):
    return "%s %s%s" % (n, word, "" if n == 1 else "s")


def _names(values):
    values = sorted(values)
    more = len(values) - 3
    return ", ".join(values[:3]) + (" and %s more" % more if more > 0 else "")


def _counted(word, stat):
    minus, plus = abs(stat[0]), stat[1]
    if plus and minus:
        return "%s added, %s removed" % (_count(plus, word), minus)
    return "%s %s" % (_count(plus or minus, word), "added" if plus else "removed")


def _gone(before, after):
    was, now = parts(before.schema), parts(after.schema)
    return {p.split(".")[0] for p in was} - {p.split(".")[0] for p in now} or was - now


def _file_summary(file):
    said = ["robots.txt changed"]
    if file.get("blocked"):
        said = ["robots.txt now blocks %s for %s" % (_count(file["blocked"], "page"), " and ".join(file["bots"]))]
    if file.get("allowed"):
        said.append("%s no longer blocked" % _count(file["allowed"], "page"))
    return ", ".join(said)


def _file_type(name):
    if name.startswith(("image/", "video/", "audio/")):
        return "an image" if name.startswith("image/") else name.partition("/")[0] + " file"
    return FILES.get(name) or "a file (%s)" % name


def unread_reason(detail):
    return UNREAD.get(detail["unread"]) or "answer %s" % detail["unread"].removeprefix("http ")


def _recovered(detail, code):
    if detail.get("was") == "unread":
        return "page can be read again"
    if detail.get("was") == "file":
        return "page is a web page again"
    if detail.get("was") == "loop":
        return "works again after a redirect loop"
    if code >= 500:
        return "works again after a server error (%s)" % code
    if code in (404, 410):
        return "works again, it was removed (%s)" % code
    return "works again after refusing visitors (%s)" % code if code >= 400 else ""


def plain_summary(hits, stats, detail, before, after):
    if "robots" in detail:
        return _file_summary(detail["robots"])
    status = detail.get("status") or [0, 0]
    said, done = [], set()
    back = _recovered(detail, status[0] or 0) if status[1] == 200 else ""
    if "redirect" in hits:
        said.append(("now redirects to %s" % (detail.get("redirect_to") or ["", ""])[1]).removesuffix(" to "))
        # that is another page
        done = set(stats)
    if "same" in hits:
        n, title = detail.get("more"), detail["same"]
        if n:
            said.append("%s more %s the same content: \"%s\" (%s so far)" % (
                n, "page now shows" if n == 1 else "pages now show", title, detail["ever"]))
        else:
            n, live = detail["of"]
            said.append("%s of %s pages now %s the same content: \"%s\"" % (n, live, "shows" if n == 1 else "show", title))
        done = set(stats)
    if "removed" in hits:
        said.append("page removed (%s)" % status[1])
    if "server_error" in hits:
        said.append("server error (%s)" % status[1])
    if "loop" in hits:
        said.append("redirect loop, the page never opens")
    if "login" in hits:
        said.append("page asks for a login (%s)" % status[1])
    if "refused" in hits:
        said.append("page refuses visitors (%s)" % status[1])
    if "unread" in hits:
        said.append("could not be read for %s nights: %s" % (detail["nights"], unread_reason(detail)))
    if "type" in hits:
        said.append("page is now %s" % _file_type(detail["type"][1]))
    if back:
        said.append(back)
    if "starts_hidden" in hits:
        said.append("new page, hidden from Google (noindex)")
    if "noindex" in hits:
        said.append("now hidden from Google (noindex added)")
    if "indexable" in hits:
        said.append("noindex removed, Google can list this page again")
    if "bing_noindex" in hits:
        said.append("now hidden from Bing (noindex for bingbot)")
    if "nofollow" in hits:
        said.append("nofollow added, search engines may skip the links on this page")
    if hits & {"noindex", "indexable", "bing_noindex", "nofollow"}:
        done.add("robots")
    if "canonical_away" in hits:
        said.append("canonical now points to %s" % after.canonical)
        done.add("canonical")
    if "schema_removed" in hits:
        said.append("structured data removed: %s" % _names(_gone(before, after)))
        done.add("schema")
    for name, _ in FIELDS:
        if name in stats and name not in done:
            said.append(_counted(COUNTED[name], stats[name]) if name in COUNTED else "%s changed" % SPOKEN[name])
    text = ", ".join(said)
    return (text[:1].upper() + text[1:])[:300]


def judge(kind, stats, detail, before, after, url):
    found = reasons(kind, stats, detail, before, after, url)
    hits = {name for _, name in found}
    certain = bool(hits & CERTAIN) or "robots" in detail
    status = detail.get("status") or [0, 0]
    recovered = status[1] == 200 and (status[0] or 0) >= 400 or "was" in detail
    wanted = certain or recovered or "redirect" in hits or not NEWER.isdisjoint(stats)
    return {
        "severity": found[0][0] if found else Change.MINOR,
        "triage_label": Change.MEANINGFUL if certain else Change.UNKNOWN,
        "triage_summary": plain_summary(hits, stats, detail, before, after) if wanted else "",
    }


def api_key():
    return getattr(settings, "DEEPSEEK_API_KEY", "") or ""


def _cut(lines):
    limit, width = conf.get("TRIAGE_LINES_PER_FIELD"), conf.get("TRIAGE_LINE_CHARS")
    out = [line if len(line) <= width else line[:width] + "..." for line in lines[:limit]]
    if len(lines) > limit:
        out.append("(%s more lines)" % (len(lines) - limit))
    return out


def build_item(idx, change, pages):
    lines = changed_lines(change.diff or {})
    fields = {}
    for name, label in FIELDS:
        if name in lines:
            fields[label] = {"removed": _cut(lines[name]["-"]), "added": _cut(lines[name]["+"])}
    return {"id": idx, "pages": pages, "fields": hide_all(fields)}


def call_api(items, key):
    body = {
        "model": conf.get("TRIAGE_MODEL"),
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": json.dumps({"items": items}, ensure_ascii=False)},
        ],
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "max_tokens": 80 * len(items) + 100,
    }
    if urlsplit(conf.get("TRIAGE_URL")).hostname == "api.deepseek.com":
        # thinking would eat the short answer
        body["thinking"] = {"type": "disabled"}
    resp = requests.post(
        conf.get("TRIAGE_URL"),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        json=body,
        timeout=90,
    )
    resp.raise_for_status()
    return _labels(json.loads(resp.json()["choices"][0]["message"]["content"]))


def _labels(content):
    out = {}
    for row in content.get("results", []):
        try:
            idx = int(row["id"])
        except (KeyError, TypeError, ValueError):
            continue
        label = str(row.get("label", "")).lower()
        if label in LABELS:
            out[idx] = (label, " ".join(str(row.get("summary", "")).split())[:300])
    return out


def _open(rows):
    rows = rows.filter(kind=Change.UPDATED, triage_label=Change.UNKNOWN, page__is_file=False)
    return rows.exclude(severity=Change.CRITICAL)


# accounts never share labels
def _apply(diff_hash, label, summary, site=None):
    rows = _open(Change.objects.filter(diff_hash=diff_hash))
    rows = rows.filter(competitor__site=site) if site else rows.exclude(competitor__site__in=keys.owned_sites())
    return rows.update(triage_label=label, **({"triage_summary": summary} if summary else {}))


def _asker(key):
    if key is None:
        return lambda items: call_api(items, api_key())
    chat = gate.chatter(key)
    return lambda items: _labels(chat(SYSTEM, json.dumps({"items": items}, ensure_ascii=False),
                                      80 * len(items) + 100)["content"])


def _size(field_stats):
    return sum(abs(v) for pair in (field_stats or {}).values() for v in pair)


def _batches(pending, samples, counts):
    size, budget = conf.get("TRIAGE_BATCH"), conf.get("TRIAGE_MAX_CHARS")
    batch, items, chars = [], [], 0
    for h in pending:
        item = build_item(0, samples[h], counts[h])
        length = len(json.dumps(item, ensure_ascii=False))
        if items and (len(items) >= size or chars + length > budget):
            yield batch, items
            batch, items, chars = [], [], 0
        item["id"] = len(items) + 1
        batch.append(h)
        items.append(item)
        chars += length
    if items:
        yield batch, items


def triage_run(run):
    changes = _open(run.changes).exclude(diff_hash="")
    counts = Counter()
    sample, sizes = {}, {}
    for pk, h, field_stats, pages in changes.values_list("id", "diff_hash", "field_stats", "pages"):
        counts[h] += pages
        sample.setdefault(h, pk)
        sizes[h] = max(sizes.get(h, 0), _size(field_stats))
    stats = {"distinct": len(sample), "cached": 0, "sent": 0, "requests": 0, "skipped": 0}
    site = run.competitor.site
    mine = site if keys.owners(site) else None
    hashes = [] if mine else list(sample)
    for i in range(0, len(hashes), 500):
        for hit in TriageCache.objects.filter(diff_hash__in=hashes[i:i + 500]):
            _apply(hit.diff_hash, hit.label, hit.summary)
            sample.pop(hit.diff_hash, None)
            stats["cached"] += 1
    if not sample:
        return stats
    try:
        key = gate.pick_for_site(site)
    except BadInput as e:
        log.info("Changes on %s not sorted: %s", site.domain, e)
        return stats
    ask = _asker(key)
    # site-wide groups and big diffs first
    pending = sorted(sample, key=lambda h: (-counts[h], -sizes[h]))
    limit = conf.get("TRIAGE_MAX_ITEMS")
    stats["skipped"] = max(0, len(pending) - limit)
    pending = pending[:limit]
    ids = [sample[h] for h in pending]
    loaded = {}
    for i in range(0, len(ids), 500):
        loaded.update(Change.objects.only("id", "diff").in_bulk(ids[i:i + 500]))
    samples = {h: loaded[sample[h]] for h in pending if sample[h] in loaded}
    pending = [h for h in pending if h in samples]
    for batch, items in _batches(pending, samples, counts):
        if key is None and not gate.spend(None, site, "ai-triage", settings.AI_TRIAGE_DAILY):
            log.info("Changes on %s not sorted: daily limit reached", site.domain)
            break
        stats["requests"] += 1
        try:
            results = ask(items)
        except (requests.RequestException, AiError, AttributeError, KeyError, IndexError, TypeError, ValueError):
            log.exception("triage request failed")
            break
        for n, h in enumerate(batch, 1):
            if n not in results:
                continue
            label, summary = results[n]
            if not mine:
                TriageCache.objects.get_or_create(
                    diff_hash=h, defaults={"label": label, "summary": summary, "model": conf.get("TRIAGE_MODEL")}
                )
            _apply(h, label, summary, mine)
            stats["sent"] += 1
    return stats

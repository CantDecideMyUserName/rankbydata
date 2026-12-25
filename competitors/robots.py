from urllib.parse import urlsplit

from django.utils import timezone

from .diff import compare
from .extract import VERSION, content_hash
from .fetch import Robots, strip_controls
from .models import Change, MonitoredPage, Snapshot, url_hash

BOTS = [("Googlebot", "Google"), ("Bingbot", "Bing")]
MAX_LISTED = 20


def clean(rules):
    if rules.status != 200 or rules.text.lstrip("\ufeff \t\r\n").startswith("<"):
        return ""
    text = strip_controls(rules.text.lstrip("\ufeff")).replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in text.split("\n")).strip("\n")


def meaning(text):
    out = []
    for line in text.split("\n"):
        name, colon, value = line.partition("#")[0].partition(":")
        if colon:
            out.append("%s:%s" % (name.strip().lower(), " ".join(value.split())))
    return "\n".join(out)


# pages whose access flipped
def effect(old, new, urls):
    was, now = Robots.parse(old), Robots.parse(new)
    blocked, allowed, bots = [], [], set()
    for url in urls:
        shut = [name for bot, name in BOTS if was.can_fetch(url, bot) and not now.can_fetch(url, bot)]
        opened = [name for bot, name in BOTS if now.can_fetch(url, bot) and not was.can_fetch(url, bot)]
        if shut:
            blocked.append(url)
            bots.update(shut)
        elif opened:
            allowed.append(url)
    return {
        "blocked": len(blocked), "blocked_pages": blocked[:MAX_LISTED],
        "allowed": len(allowed), "allowed_pages": allowed[:MAX_LISTED],
        "bots": [name for _, name in BOTS if name in bots],
    }


def store(checker, url, rules):
    # our bot was refused
    if rules.status in (401, 403):
        return None
    now = timezone.now()
    text = clean(rules)
    mark = content_hash("", "", "", [], meaning(text))
    page = MonitoredPage.objects.filter(competitor=checker.c, url_hash=url_hash(url)).first()
    page = page or MonitoredPage(competitor=checker.c, url=url, first_seen=now, is_file=True)
    prev = page.latest_snapshot() if page.pk else None
    status = [page.last_status, rules.status]
    page.last_seen = page.last_checked = now
    page.last_status, page.last_hash, page.is_file = rules.status, mark, True
    page.save()
    if prev is not None and prev.content_hash == mark:
        return None
    snapshot = Snapshot.objects.create(
        page=page, fetched_at=now, http_status=rules.status, main_text=text, content_hash=mark, version=VERSION
    )
    if prev is not None and not checker.run.baseline:
        urls = [
            p.url for p in checker.pages.values()
            if p.removed_at is None and p.last_checked and urlsplit(p.url).hostname in rules.hosts
        ]
        detail = {"robots": effect(prev.main_text, text, sorted(urls))}
        if (status[0] == 200) != (status[1] == 200):
            detail["status"] = status
        stats, rows, diff_hash = compare(prev, snapshot)
        checker.change(
            page, Change.UPDATED, detail=detail, field_stats=stats, diff=rows, diff_hash=diff_hash,
            before=prev, after=snapshot,
        )
    return page

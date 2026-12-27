import logging
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from hooks import outbox

from .. import setup_status
from ..analytics import indexing
from .. import access
from ..models import EmailPref, Site
from . import mail
from .render import fmt_day, fmt_int, footer, plural, render

log = logging.getLogger(__name__)

SECTIONS = [
    ("deindexed", "Lost indexing"),
    ("newly_indexed", "Newly indexed"),
    ("at_risk", "At risk of de-indexing"),
    ("recent_not_indexed", "Added to the sitemap, not indexed yet"),
]


def week_of(today):
    return today - timedelta(days=today.weekday())


def period(monday):
    return monday - timedelta(days=7), monday - timedelta(days=1)


def enabled_sites():
    sites = Site.websites.filter(active=True, index_setting__enabled=True).order_by("domain")
    return list(sites.select_related("google_conn__owner", "bing_conn__owner"))


def digests(monday, sites=None):
    start, end = period(monday)
    out = []
    for site in (enabled_sites() if sites is None else sites):
        try:
            d = indexing.weekly_digest(site, start, end)
        except NotImplementedError:
            continue
        except Exception:
            # one bad site skips, others send
            log.exception("weekly digest failed for %s", site.domain)
            continue
        if d and d.get("enabled"):
            out.append(d)
    return out


def _row(kind, item):
    if kind == "deindexed":
        return f"{item.get('before', '')}, now {item.get('after', '')}", fmt_day(item.get("date"))
    if kind == "newly_indexed":
        return "", fmt_day(item.get("date"))
    if kind == "at_risk":
        crawl = fmt_day(item.get("last_crawl"), year=True)
        return "", f"Last crawl {crawl}" if crawl else "Not crawled yet"
    return item.get("coverage_state", ""), f"First seen {fmt_day(item.get('first_seen'))}"


def _site_ctx(d, link):
    path = reverse("rt:indexing", args=[d["domain"]])
    sections = []
    for kind, title in SECTIONS:
        items = d.get(kind) or []
        total = d.get(f"{kind}_total", len(items))
        if not total:
            continue
        rows = []
        for item in items:
            detail, when = _row(kind, item)
            rows.append({"label": item.get("label") or item.get("url", ""), "url": item.get("url", ""),
                         "detail": detail, "when": when})
        sections.append({"kind": kind, "title": title, "total": fmt_int(total), "rows": rows,
                         "more": max(0, total - len(items))})
    change = d.get("indexed_change") or 0
    return {"domain": d["domain"], "name": d.get("name") or d["domain"], "index_pct": d.get("index_pct"),
            "indexed": fmt_int(d.get("indexed")), "total": fmt_int(d.get("total")), "checked": bool(d.get("total")),
            "change": f"{change:+,} this week" if change else "No change this week", "change_n": change,
            "sections": sections, "path": path, "href": link(path)}


def subject_for(ds):
    lost = sum(d.get("deindexed_total") or 0 for d in ds)
    gained = sum(d.get("newly_indexed_total") or 0 for d in ds)
    if lost:
        return f"Weekly indexing report: {plural(lost, 'page')} lost indexing"
    if gained:
        return f"Weekly indexing report: {plural(gained, 'page')} newly indexed"
    return "Weekly indexing report: no changes"


def build(user, monday, base=None, ds=None, preview=False):
    ds = digests(monday) if ds is None else ds
    ok = set(access.sites_for(user).values_list("domain", flat=True))
    ds = [d for d in ds if d["domain"] in ok]
    if not ds:
        return None
    base = setup_status.base_url() if base is None else base
    link = (lambda path: base + path) if base else (lambda path: "")
    start, end = period(monday)
    subject = subject_for(ds)
    ctx = {"subject": subject, "sites": [_site_ctx(d, link) for d in ds], "base": base, "preview": preview,
           "week": f"{fmt_day(start)} to {fmt_day(end, year=True)}", "reason": "the weekly indexing report",
           **footer(base, ds[0]["domain"])}
    return {"subject": subject, **render("weekly_indexing", ctx)}


def run(today=None, user=None, force=False, connection=None):
    monday = week_of(today or timezone.localdate())
    preview = connection is not None
    lines = []
    result = {"monday": monday.isoformat(), "sent": 0, "lines": lines}
    outbox.week(monday, user, preview)
    if not preview and not mail.configured():
        lines.append(mail.NOT_CONFIGURED)
        return result
    ds = digests(monday)
    if not ds:
        lines.append("No site has index checks on. Nothing to send.")
        return result
    users = get_user_model().objects.filter(is_active=True).order_by("username")
    if user is not None:
        users = users.filter(pk=user.pk)
    base = setup_status.base_url()
    for u in users:
        pref = EmailPref.objects.filter(user=u).first() or EmailPref(user=u)
        if not pref.wants("weekly_indexing"):
            lines.append(f"{u.username}: weekly indexing report is off")
            continue
        if not u.email:
            lines.append(f"{u.username}: no email address")
            continue
        if pref.weekly_sent_for == monday and not force:
            lines.append(f"{u.username}: already sent for the week of {fmt_day(monday)}")
            continue
        msg = build(u, monday, base=base, ds=ds)
        if msg is None:
            lines.append(f"{u.username}: no sites to report")
            continue
        sent = mail.send([u.email], msg["subject"], msg["text"], msg["html"], connection=connection)
        if not sent["sent"]:
            lines.append(f"{u.username}: not sent ({sent['note']})")
            continue
        if not preview:
            EmailPref.objects.update_or_create(user=u, defaults={"weekly_sent_for": monday})
        result["sent"] += 1
        lines.append(f"{u.username}: sent \"{msg['subject']}\"{' (preview, not marked as sent)' if preview else ''}")
    return result

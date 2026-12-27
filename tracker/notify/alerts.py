import hashlib
import logging
from collections import defaultdict
from datetime import date, timedelta
from urllib.parse import urlencode

from django.db import IntegrityError, transaction
from django.db.models import F, FloatField, Q, Sum
from django.urls import reverse
from django.utils import timezone

from hooks import outbox
from moved.join import moves_of

from .. import access, setup_status
from ..analytics.dates import last_full_day
from ..analytics.filters import compile_rules, validate_rules
from ..analytics.rx import SlowRegex
from ..models import (
    AlertEvent, AlertSetting, ContentGroup, EmailPref, GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay, Keyword,
    TopicCluster,
)
from . import mail
from .models import MIN_IMPRESSIONS, AlertRule
from .render import fmt_day, fmt_int, footer, plural, render

log = logging.getLogger(__name__)

WEEK = 7
# one drop, one alert
QUIET_DAYS = 14
TOP_POSITION = 20
PENDING_DAYS = 7
# GSC final data lag
FINAL_LAG_DAYS = 3
MAX_LINES = 20
KIND_ORDER = {"site": 0, "group": 1, "cluster": 2, "keyword": 3}
LIMITS = {"drop_pct": (5, 95), "min_clicks": (1, 100000), "position_drop": (1, 50), "min_impressions": (1, 1000000)}
FLAGS = ("enabled", "site_clicks", "priority_groups", "priority_clusters", "tracked_keywords")
NOTES = {
    "not_configured": "Email is not set up",
    "no_address": "No email address",
    "opted_out": "Drop alert emails are off",
}


def windows(through):
    cur_start = through - timedelta(days=WEEK - 1)
    return cur_start - timedelta(days=WEEK), cur_start, through


def latest_date(site):
    last = last_full_day(site)
    if last is None:
        return None
    # skip unfinished fresh days
    return min(last, date.today() - timedelta(days=FINAL_LAG_DAYS))


def key_hash(key):
    return hashlib.sha1(key.encode()).hexdigest()


def _split(qs, cur_start):
    return qs.annotate(prev=Sum("clicks", filter=Q(date__lt=cur_start), default=0),
                       cur=Sum("clicks", filter=Q(date__gte=cur_start), default=0)).order_by()


def _drop(prev, cur, setting):
    if not prev or prev < setting.min_clicks:
        return None
    change = (cur - prev) / prev * 100
    return round(change, 1) if change <= -setting.drop_pct else None


class _Rows:
    TABLES = {"query": (GscQueryDay, ("query",)), "page": (GscPageDay, ("page",)),
              "pair": (GscQueryPageDay, ("query", "page"))}

    def __init__(self, site, start, cur_start, end):
        self.site, self.start, self.cur_start, self.end = site, start, cur_start, end
        self.memo = {}

    def get(self, name):
        if name not in self.memo:
            model, keys = self.TABLES[name]
            qs = model.objects.filter(site=self.site, date__gte=self.start, date__lte=self.end).values_list(*keys)
            rows = _split(qs, self.cur_start)
            if "page" in keys:
                # a redirect is no drop
                rows = moves_of(self.site).fold(rows, keys.index("page"), len(keys))
            self.memo[name] = list(rows)
        return self.memo[name]


def _rule_clicks(rows, rules):
    qp, pp = compile_rules(rules)
    prev = cur = 0
    if pp is None:
        for q, p0, c0 in rows.get("query"):
            if qp(q):
                prev, cur = prev + p0, cur + c0
    elif qp is None:
        for pg, p0, c0 in rows.get("page"):
            if pp(pg):
                prev, cur = prev + p0, cur + c0
    else:
        for q, pg, p0, c0 in rows.get("pair"):
            if qp(q) and pp(pg):
                prev, cur = prev + p0, cur + c0
    return prev, cur


def _rule_items(kind, objs, rows):
    out = []
    for obj in objs:
        if not obj.rules or validate_rules(obj.rules):
            continue
        try:
            prev, cur = _rule_clicks(rows, obj.rules)
        except SlowRegex:
            continue
        out.append({"kind": kind, "key": str(obj.pk), "label": obj.name, "metric": "clicks", "before": prev,
                    "after": cur})
    return out


def _weighted(when):
    return Sum(F("position") * F("impressions"), filter=when, output_field=FloatField(), default=0.0)


def min_impressions(setting):
    rule = getattr(setting, "rule", None)
    return rule.min_impressions if rule else MIN_IMPRESSIONS


def save_setting(user, site, values):
    with transaction.atomic():
        setting = AlertSetting.objects.filter(user=user, site=site).first() or AlertSetting(user=user, site=site)
        for key, value in values.items():
            if key != "min_impressions":
                setattr(setting, key, value)
        setting.save()
        if "min_impressions" in values:
            setting.rule = AlertRule.objects.update_or_create(
                setting=setting, defaults={"min_impressions": values["min_impressions"]})[0]
    return setting


def keyword_falls(setting, through):
    """Falls from the top 20, small True when too few people saw the keyword."""
    site, (start, cur_start, end) = setting.site, windows(through)
    texts = list(Keyword.objects.filter(site=site).values_list("text", flat=True))
    prev, cur = Q(date__lt=cur_start), Q(date__gte=cur_start)
    least, out = min_impressions(setting), []
    for i in range(0, len(texts), 500):
        rows = (GscQueryDay.objects.filter(site=site, query__in=texts[i:i + 500], date__gte=start, date__lte=end)
                .values_list("query")
                .annotate(pi=Sum("impressions", filter=prev, default=0), ci=Sum("impressions", filter=cur, default=0),
                          pc=Sum("clicks", filter=prev, default=0), cc=Sum("clicks", filter=cur, default=0),
                          pw=_weighted(prev), cw=_weighted(cur))
                .order_by())
        for q, pi, ci, pc, cc, pw, cw in rows:
            before = round(pw / pi, 1) if pi else None
            if before is None or before > TOP_POSITION:
                continue
            after = round(cw / ci, 1) if ci else None
            if after is not None and after - before < setting.position_drop:
                continue
            row = {"kind": "keyword", "key": q, "label": q}
            if after is None:
                row.update(metric="impressions", before=pi, after=0, change_pct=-100.0)
            else:
                row.update(metric="position", before=before, after=after, change_pct=None)
            out.append((row, pi < least and pc < setting.min_clicks,
                        {"clicks": {"before": pc, "after": cc}, "impressions": {"before": pi, "after": ci}}))
    return sorted(out, key=lambda r: (r[1], -r[2]["impressions"]["before"], r[0]["label"]))


# the week before and this week, by site
def site_clicks(sites, through):
    start, cur_start, end = windows(through)
    rows = GscSiteDay.objects.filter(site__in=sites, date__gte=start, date__lte=end).values_list("site")
    found = {pk: (prev, cur) for pk, prev, cur in _split(rows, cur_start)}
    return {s.pk: found.get(s.pk, (0, 0)) for s in sites}


def watched(setting, through, clicks=None):
    site = setting.site
    start, cur_start, end = windows(through)
    out = []
    if setting.site_clicks:
        prev, cur = clicks or site_clicks([site], through)[site.pk]
        out.append({"kind": "site", "key": "", "label": site.label, "metric": "clicks", "before": prev, "after": cur})
    rows = _Rows(site, start, cur_start, end)
    if setting.priority_groups:
        out += _rule_items("group", ContentGroup.objects.filter(site=site, priority=True), rows)
    if setting.priority_clusters:
        out += _rule_items("cluster", TopicCluster.objects.filter(site=site, priority=True), rows)
    for row in out:
        row["change_pct"] = _drop(row["before"], row["after"], setting)
    return out


def candidates(setting, through):
    out = [row for row in watched(setting, through) if row["change_pct"] is not None]
    if setting.tracked_keywords:
        out += [row for row, small, _ in keyword_falls(setting, through) if not small]
    return out


def evaluate(setting, through=None):
    through = through or latest_date(setting.site)
    if through is None:
        return []
    cur_start = windows(through)[1]
    return [AlertEvent(user=setting.user, site=setting.site, window_start=cur_start, window_end=through, **c)
            for c in candidates(setting, through)]


def check_site(setting, through=None):
    site, user = setting.site, setting.user
    through = through or latest_date(site)
    if through is None:
        return []
    quiet_from, quiet_to = through - timedelta(days=QUIET_DAYS), through + timedelta(days=QUIET_DAYS)
    quiet = set(AlertEvent.objects.filter(user=user, site=site, window_end__gt=quiet_from, window_end__lt=quiet_to)
                .values_list("kind", "key_hash", "metric"))
    new = []
    for ev in evaluate(setting, through):
        h = key_hash(ev.key)
        if (ev.kind, h, ev.metric) in quiet:
            continue
        defaults = {"key": ev.key, "label": ev.label[:300], "before": ev.before, "after": ev.after,
                    "change_pct": ev.change_pct, "window_start": ev.window_start}
        try:
            with transaction.atomic():
                obj, created = AlertEvent.objects.get_or_create(user=user, site=site, kind=ev.kind, key_hash=h,
                                                                metric=ev.metric, window_end=through, defaults=defaults)
        except IntegrityError:
            continue
        if created:
            new.append(obj)
    return new


def sentence(ev):
    b, a = fmt_int(ev.before), fmt_int(ev.after)
    pct = f"{abs(round(ev.change_pct or 0))}%"
    if ev.metric == "position":
        return f"{ev.label} dropped from position {ev.before:.1f} to {ev.after:.1f}."
    if ev.metric == "impressions":
        return f"{ev.label} got no impressions this week, after {b} the week before."
    if ev.kind == "group":
        return f"Clicks on the {ev.label} section dropped {pct} this week, from {b} to {a}."
    if ev.kind == "cluster":
        return f"Clicks from the {ev.label} topic dropped {pct} this week, from {b} to {a}."
    return f"Clicks on {ev.label} dropped {pct} this week, from {b} to {a}."


def board_path(ev):
    pairs = [("range", "custom"), ("start", ev.window_start.isoformat()), ("end", ev.window_end.isoformat())]
    if ev.kind in ("group", "cluster"):
        pairs.append(("f", f"{ev.kind}:{ev.key}"))
    elif ev.kind == "keyword":
        pairs.append(("f", f"query:equals:{ev.key}"))
    return reverse("rt:board", args=[ev.site.domain]) + "?" + urlencode(pairs)


def keyword_numbers(events):
    """Clicks and impressions of keyword events, both weeks, by event id."""
    by_site, out = defaultdict(list), {}
    for ev in events:
        if ev.kind == "keyword":
            by_site[ev.site_id].append(ev)
    for site_id, evs in by_site.items():
        first = min(e.window_start for e in evs) - timedelta(days=WEEK)
        days = defaultdict(list)
        for q, d, c, i in GscQueryDay.objects.filter(
                site_id=site_id, query__in={e.key for e in evs}, date__gte=first,
                date__lte=max(e.window_end for e in evs)).values_list("query", "date", "clicks", "impressions"):
            days[q].append((d, c, i))
        for ev in evs:
            n = [0, 0, 0, 0]
            for d, c, i in days[ev.key]:
                if ev.window_start - timedelta(days=WEEK) <= d <= ev.window_end:
                    at = 0 if d < ev.window_start else 1
                    n[at] += c
                    n[at + 2] += i
            out[ev.pk] = {"clicks": {"before": n[0], "after": n[1]}, "impressions": {"before": n[2], "after": n[3]}}
    return out


def _local(dt):
    return timezone.localtime(dt).isoformat() if dt else None


def event_json(ev):
    return {"id": ev.pk, "kind": ev.kind, "label": ev.label, "metric": ev.metric, "before": ev.before,
            "after": ev.after, "change_pct": ev.change_pct, "window_start": ev.window_start.isoformat(),
            "window_end": ev.window_end.isoformat(), "fired_at": _local(ev.fired_at),
            "emailed_at": _local(ev.emailed_at), "email_note": ev.email_note,
            "text": sentence(ev), "board": board_path(ev)}


def _size(ev):
    if ev.metric == "position":
        return ev.after - ev.before
    return ev.before - ev.after


# worst first inside each kind
def _sort(events):
    return sorted(events, key=lambda e: (e.site.domain, KIND_ORDER.get(e.kind, 9), e.metric, -_size(e), e.label))


def subject_for(events):
    domains = sorted({e.site.label for e in events})
    if len(domains) > 1:
        return f"Drops on {len(domains)} sites"
    if any(e.kind == "site" for e in events):
        return f"Clicks dropped on {domains[0]}"
    return f"Drops on {domains[0]}"


def build_digest(user, events, base="", preview=False):
    if not events:
        return None
    link = (lambda path: base + path) if base else (lambda path: "")
    sites = []
    for ev in _sort(events):
        path = reverse("rt:board", args=[ev.site.domain])
        if not sites or sites[-1]["path"] != path:
            start, end = ev.window_start, ev.window_end
            prev_end = start - timedelta(days=1)
            sites.append({"domain": ev.site.label, "name": ev.site.name, "lines": [], "more": 0,
                          "window": f"{fmt_day(start)} to {fmt_day(end)}",
                          "prev_window": f"{fmt_day(prev_end - timedelta(days=WEEK - 1))} to {fmt_day(prev_end)}",
                          "href": link(path), "path": path})
        entry = sites[-1]
        if len(entry["lines"]) >= MAX_LINES:
            entry["more"] += 1
            continue
        entry["lines"].append({"text": sentence(ev), "href": link(board_path(ev))})
    subject = subject_for(events)
    ctx = {"subject": subject, "sites": sites, "count": plural(len(events), "drop"), "base": base,
           "preview": preview, "reason": "Drop alerts", **footer(base, events[0].site.domain)}
    return {"subject": subject, **render("drop_alerts", ctx)}


def _pref(user):
    return EmailPref.objects.filter(user=user).first() or EmailPref(user=user)


def skip_reason(user):
    if not _pref(user).wants("drop_alerts"):
        return "opted_out"
    if not user.email:
        return "no_address"
    return ""


def _mark(events, **values):
    AlertEvent.objects.filter(pk__in=[e.pk for e in events]).update(**values)


def run(site=None, through=None, send_email=True, connection=None):
    qs = (AlertSetting.objects.filter(enabled=True, site__active=True, user__is_active=True)
          .select_related("site", "user").order_by("site__domain", "user__username"))
    if site is not None:
        qs = qs.filter(site=site)
    lines, checked, users = [], defaultdict(set), {}
    result = {"checked": 0, "fired": 0, "emails": 0, "lines": lines}
    for setting in [s for s in qs if access.can_access(s.user, s.site)]:
        who = f"{setting.site.domain} ({setting.user.username})"
        try:
            events = check_site(setting, through)
        except Exception as e:
            log.exception("alert check failed for %s", setting.site.domain)
            lines.append(f"{who}: check failed, {type(e).__name__}")
            continue
        result["checked"] += 1
        result["fired"] += len(events)
        checked[setting.user_id].add(setting.site_id)
        users[setting.user_id] = setting.user
        lines.append(f"{who}: {plural(len(events), 'new alert')}")
    if not send_email:
        return result
    preview = connection is not None
    since = timezone.now() - timedelta(days=PENDING_DAYS)
    base = setup_status.base_url()
    configured = preview or mail.configured()
    for uid, site_ids in checked.items():
        user = users[uid]
        pending = list(AlertEvent.objects.filter(user=user, site_id__in=site_ids, emailed_at__isnull=True,
                                                 email_note="", fired_at__gte=since).select_related("site"))
        if not pending:
            continue
        outbox.drops(user, pending, preview)
        note = "not_configured" if not configured else skip_reason(user)
        if note:
            if not preview:
                _mark(pending, email_note=note)
            lines.append(f"{user.username}: {plural(len(pending), 'alert')} not emailed ({NOTES[note].lower()})")
            continue
        msg = build_digest(user, pending, base=base)
        sent = mail.send([user.email], msg["subject"], msg["text"], msg["html"], connection=connection)
        if not preview:
            if sent["sent"]:
                _mark(pending, emailed_at=timezone.now(), email_note="")
            else:
                _mark(pending, email_note=sent["note"][:200])
        if sent["sent"]:
            result["emails"] += 1
            lines.append(f"{user.username}: emailed {plural(len(pending), 'alert')}"
                         f"{' (preview, not marked as sent)' if preview else ''}")
        else:
            lines.append(f"{user.username}: email not sent ({sent['note']})")
    if not configured and result["checked"]:
        lines.append(mail.NOT_CONFIGURED)
    return result


def setting_json(setting):
    s = setting or AlertSetting()
    return {"enabled": s.enabled, "site_clicks": s.site_clicks, "priority_groups": s.priority_groups,
            "priority_clusters": s.priority_clusters, "tracked_keywords": s.tracked_keywords,
            "drop_pct": s.drop_pct, "min_clicks": s.min_clicks, "position_drop": s.position_drop,
            "min_impressions": min_impressions(s)}

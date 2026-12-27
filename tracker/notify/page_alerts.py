import logging
import re
from collections import Counter
from datetime import timedelta
from statistics import median
from urllib.parse import unquote, urlencode, urlsplit

from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q, Sum
from django.urls import reverse
from django.utils import timezone

from competitors import links, triage
from competitors.diff import FIELDS
from competitors.fetch import strip_controls
from competitors.models import Change, Competitor, LinkTarget
from hooks import outbox

from .. import access, setup_status
from ..api.common import BadInput
from ..models import EmailPref, UserSitePref
from . import mail
from .models import PageAlert, PageAlertItem, PageAlertPref, PageAlertSetting
from .render import fmt_day, fmt_int, footer, plural, render

log = logging.getLogger(__name__)

PENDING_DAYS = 7
# so many times the unread pages told
WORSE = 1.5
# a shared page that spreads slowly, some hours early
LONGEST_WAIT = timedelta(days=2, hours=20)
# a text told so often lately: once a week
OFTEN, LATELY, WEEK = 3, timedelta(days=28), timedelta(days=6, hours=20)
MAX_LINES = 20
MAX_LINKS = 10
MAX_NAMED = 3
MAX_TOP = 3
FAILED = "failed"
LEVELS = {"critical": [Change.CRITICAL], "important": [Change.CRITICAL, Change.IMPORTANT],
          "all": [Change.CRITICAL, Change.IMPORTANT, Change.MINOR]}
RANK = {Change.CRITICAL: 0, Change.IMPORTANT: 1, Change.MINOR: 2}
# broken links go before minor
PLACE = {Change.CRITICAL: 0, Change.IMPORTANT: 1, "links": 2, Change.MINOR: 3}
FLAGS = ("dashboard", "enabled", "broken_links", "competitors")
NOTES = {
    "not_configured": "email is not set up",
    "no_address": "no email address",
    "opted_out": "page change emails are off",
}
SUBJECTS = {
    "hidden": ("{n} page of {d} is hidden from Google", "{n} pages of {d} are hidden from Google"),
    "gone": ("{n} page of {d} was removed", "{n} pages of {d} were removed"),
    "error": ("{n} page of {d} shows a server error", "{n} pages of {d} show a server error"),
    "canonical": ("{n} page of {d} sends Google to another page", "{n} pages of {d} send Google to another page"),
    "": ("{n} page of {d} has a problem", "{n} pages of {d} have problems"),
}
LINK_STATUS = {404: "Not found (404)", 410: "Removed (410)"}


# admins choose for others' sites
def start(user, site):
    theirs = access.is_admin(user) and access.owned_site(site)
    return PageAlertSetting(user=user, site=site, dashboard=not theirs)


def setting_json(s):
    s = s or PageAlertSetting()
    return {"level": s.level, **{key: getattr(s, key) for key in FLAGS}}


def clean(data):
    out = {}
    for key in FLAGS:
        if key in data:
            if not isinstance(data[key], bool):
                raise BadInput(f"{key} must be true or false.", extra={"field": key})
            out[key] = data[key]
    if "level" in data:
        if data["level"] not in LEVELS:
            raise BadInput("Pick critical, important or all.", extra={"field": "level"})
        out["level"] = data["level"]
    return out


def save_setting(user, site, values):
    now = timezone.now()
    s = PageAlertSetting.objects.get_or_create(
        user=user, site=site, defaults={"since": now, "dashboard": start(user, site).dashboard})[0]
    shown, mailed = s.dashboard, s.enabled
    for key, value in values.items():
        setattr(s, key, value)
    # older news stays untold
    if (s.dashboard or s.enabled) and not (shown or mailed):
        s.since = now
    s.save(update_fields=[*values, "since"])
    mine = PageAlert.objects.filter(user=user, site=site)
    if shown and not s.dashboard:
        mine.filter(read_at=None).update(read_at=now)
    if mailed and not s.enabled:
        mine.filter(by_email=True, emailed_at=None, claimed_at=None).update(by_email=False, email_note="")
    return s


def wants(user):
    pref = EmailPref.objects.filter(user=user).first() or EmailPref(user=user)
    return pref.mode == "all" or pref.mode != "none" and wanted(user)


def wanted(user):
    row = PageAlertPref.objects.filter(user=user).first()
    return row is None or row.page_changes


def save_wanted(user, value):
    PageAlertPref.objects.update_or_create(user=user, defaults={"page_changes": value})


def skip_reason(user):
    if not wants(user):
        return "opted_out"
    return "" if user.email.strip() else "no_address"


# everyone starts with the defaults
def _welcome(run):
    site = run.competitor.site
    new = access.people(site).exclude(page_alert_settings__site=site)
    if access.owned_site(site):
        new = new.exclude(Q(is_staff=True) | Q(is_superuser=True))
    PageAlertSetting.objects.bulk_create([PageAlertSetting(user=u, site=site, since=run.started) for u in new],
                                         ignore_conflicts=True)


def watching(site=None):
    qs = (PageAlertSetting.objects.filter(Q(dashboard=True) | Q(enabled=True), site__active=True, site__platform="", user__is_active=True)
          .select_related("site", "user").order_by("site__domain", "user__username"))
    if site is not None:
        qs = qs.filter(site=site)
    return [s for s in qs if access.can_access(s.user, s.site)]


def _own(site):
    return Competitor.objects.filter(site=site, is_own_site=True).first()


# check.py imports this file
def _reasons():
    from competitors import check
    return {check.STOPPED: "The check stopped after repeated errors", check.SITE_DOWN: "The site was down",
            check.NO_ROBOTS: "robots.txt could not be read",
            check.BLOCKED: "robots.txt does not allow reading this site",
            check.REFUSED: "The site refuses the checks", check.MISSING: "Most pages were not found",
            check.MOSTLY_UNREAD: "Most pages could not be read", check.MOVED: "robots.txt redirects to another domain",
            check.NO_LOCK: "The check could not start on the server"}


# unread pages, of how many
def _lost(run):
    lost = run.discovery.get("lost") if run and run.pages_checked else None
    return lost and tuple(lost[:2])


def _why(run):
    from competitors import check
    why, lost = _reasons().get(run.note, ""), _lost(run)
    if run.note == check.MOVED:
        return f"robots.txt now redirects to {run.discovery['to'][:40]}, the site may have moved there"
    if not why or not lost:
        return why
    n, of = fmt_int(lost[0]), fmt_int(lost[1])
    if run.note == check.MOSTLY_UNREAD:
        return f"{n} of {of} pages could not be read: {triage.unread_reason({'unread': run.discovery['lost'][2]})}"
    # others may be silent
    kind = {check.REFUSED: "refused", check.MISSING: "gone"}.get(run.note)
    n = fmt_int((run.discovery.get("kinds") or {}).get(kind, lost[0]))
    return {check.REFUSED: f"{why} on {n} of {of} pages", check.MISSING: f"{n} of {of} pages were not found",
            }.get(run.note, f"{why}, {n} of {of} pages could not be read")


def _finished(own):
    from competitors import check
    return own.runs.filter(finished__isnull=False).exclude(note=check.INTERRUPTED).order_by("-started")


def _good(own):
    return (_finished(own).filter(pages_checked__gt=0).exclude(note__in=list(_reasons()))
            .exclude(note__startswith="Error:").first())


def _changes(setting, own):
    return Change.objects.filter(
        competitor__site=setting.site, competitor__is_own_site=own, check_run__baseline=False,
        check_run__finished__isnull=False).exclude(triage_label=Change.AUTOMATED)


def _level(setting, own=True):
    cond = Q(severity__in=LEVELS[setting.level])
    return cond | Q(broken_links__gt=0) if own and setting.broken_links else cond


def _load(qs):
    return list(qs.select_related("page", "competitor", "check_run").defer("diff", "check_run__failures",
                                                                         "check_run__discovery")
                .annotate(robots_now=F("after__robots")).order_by("check_run__finished", "id"))


# page, change to blame, when
def _dead(own):
    out = {}
    rows = (links.dead_links(own).filter(target__state_since__isnull=False).order_by("page__url")
            .values_list("target_id", "page__url", "added_by", "first_seen", "target__broken_by",
                         "target__state_since"))
    for pk, url, added, seen, broke, since in rows:
        by = links.blame(added, seen, broke, since)
        out.setdefault(pk, []).append((url, by, seen if by and by == added else since))
    return out


def _floor(setting, own, at):
    first = _finished(own).filter(baseline=False).order_by("started").values_list("started", flat=True).first()
    since = setting.since if setting.since and setting.since < at else None
    return max(t for t in (since, first, at - timedelta(days=PENDING_DAYS)) if t) if first else None


# a dead address is told once
def _news(setting, own, dead, floor):
    items = PageAlertItem.objects.filter(user_id=setting.user_id, target__competitor=own)
    live = links.live_links(own).filter(target=OuterRef("target"))
    gone = Q(target__state__in=(LinkTarget.OK, LinkTarget.REDIRECT)) | ~Exists(live)
    items.filter(gone, mended=False).update(mended=True)
    told = {t: (mended, at) for t, mended, at in
            items.order_by("broke_at").values_list("target", "mended", "broke_at")}
    # the page itself was told
    known = PageAlertItem.objects.filter(user_id=setting.user_id, change=OuterRef("broken_by"))
    known = set(LinkTarget.objects.filter(Exists(known), competitor=own).values_list("pk", flat=True))
    out = {}
    for pk, rows in dead.items():
        if pk in known:
            continue
        at = max(r[2] for r in rows)
        was = told.get(pk)
        if at >= floor and (was is None or was[0] and at > was[1]):
            out[pk] = at
    return out


# than what was told last
def _worse(run, told):
    now, then = run.discovery or {}, told.discovery or {}
    if not now.get("kinds") or not then.get("kinds"):
        return run.note != told.note
    if now["lost"][0] >= WORSE * then["lost"][0] or now["home"] and not then["home"]:
        return True
    # mixed errors are no change
    main = max(now["kinds"], key=now["kinds"].get)
    return 10 * then["kinds"].get(main, 0) < sum(then["kinds"].values())


def _unread(setting, own, run, since):
    from competitors import check
    why = _why(run)
    if not why or run.finished < since:
        return ""
    good = _good(own)
    told = PageAlert.objects.filter(user=setting.user, site=setting.site).exclude(unread="")
    if good:
        told = told.filter(created__gt=good.finished)
    if run.note == check.NO_LOCK:
        return "" if told.exists() else why
    # our server is not their site
    last = told.exclude(run__note=check.NO_LOCK).select_related("run").order_by("-created", "-id").first()
    return "" if last and (last.run is None or not _worse(run, last.run)) else why


# a few links more or less
def is_small(c):
    return c.kind == Change.LINKS and c.severity == Change.MINOR


# shown on Alerts, no message of its own
def quiet(alert):
    every = Change.objects.filter(pk__in=alert.items.filter(change__isnull=False).values("change")).only("kind", "severity")
    return not alert.unread and not alert.items.filter(target__isnull=False).exists() and all(map(is_small, every))


def _make(setting, run, own, changes=(), targets=None, why="", by_email=False):
    now = timezone.now()
    by_email = by_email and bool(why or targets or not all(map(is_small, changes)))
    alert = PageAlert.objects.create(user=setting.user, site=setting.site, run=run, own=own, unread=why, created=now,
                                     by_email=by_email, read_at=None if setting.dashboard else now)
    PageAlertItem.objects.bulk_create(
        [PageAlertItem(alert=alert, user=setting.user, change=c) for c in changes]
        + [PageAlertItem(alert=alert, user=setting.user, target_id=pk, broke_at=at)
           for pk, at in (targets or {}).items()], batch_size=500)
    said = compose(setting, alert)
    if said is None:
        alert.delete()
        return []
    for key, value in said.items():
        setattr(alert, key, value)
    alert.save(update_fields=list(said))
    return [alert]


def _untold(setting, qs, since):
    told = PageAlertItem.objects.filter(user_id=setting.user_id, change=OuterRef("pk"))
    return qs.filter(~Exists(told), check_run__finished__gte=since)


def _group(c):
    return (c.detail or {}).get("group")


# a shared page names home first
def _with_home(c):
    return c.page.url == c.competitor.home_url


# texts that many pages show, and who was told lately
class Texts:
    def __init__(self, setting, own, now, rows):
        items = PageAlertItem.objects.filter(
            Q(change__detail__has_key="group") | Q(change__detail__has_key="texts"), user_id=setting.user_id, alert__created__gt=now - LATELY, change__competitor__site=setting.site,
            change__competitor__is_own_site=own)
        told = list(items.select_related("alert", "change").defer("change__diff", "change__page_ids", "change__field_stats"))
        self.names, self.shared, showed = {}, set(), {}
        for c in [*(i.change for i in told), *rows]:
            if _group(c):
                self.names[c.competitor_id, c.detail["key"]] = _group(c)
        for i in told:
            showed.setdefault(self.label(i.change, 1), set()).add(i.change.page_id)
        self.shared = {name for name, pages in showed.items() if isinstance(name, str) or len(pages) >= OFTEN}
        alerts, self.last, self.nights = {}, {}, {}
        for i in told:
            if name := self.name(i.change):
                alerts.setdefault(name, set()).add(i.alert_id)
                self.last[name] = max(self.last.get(name, (now - LATELY, 0)), (i.alert.created, i.change_id))
                self.count(self.nights.setdefault(name, Counter()), i.change)
        self.often = {name for name, ids in alerts.items() if len(ids) >= OFTEN}

    # side: 0 before, 1 now
    def label(self, c, side):
        key = c.competitor_id, (c.detail.get("texts") or ["", ""])[side]
        return _group(c) or self.names.get(key, key)

    # sold out, or back in stock
    def name(self, c):
        return next((x for x in (self.label(c, 1), self.label(c, 0)) if x in self.shared), None) if _has_text(c) else None

    def count(self, nights, c):
        nights[tuple(c.detail.get("flags") or ()), c.severity == Change.CRITICAL, c.check_run_id] += c.pages

    # far more than on other nights
    def unusual(self, name, rows):
        if any(_with_home(c) or _group(c) and 2 * c.detail["of"][0] > c.detail["of"][1] for c in rows):
            return True
        usual, tonight = {}, Counter()
        for (*kind, _), pages in self.nights[name].items():
            usual.setdefault(tuple(kind), []).append(pages)
        for c in rows:
            self.count(tonight, c)
        for (*kind, _), pages in tonight.items():
            before = usual.get(tuple(kind))
            if before is None and kind[1] or pages >= max(2 * median(before or [0]), 5 + median(before or [0])):
                return True
        return False


def _has_text(c):
    return bool(c.detail) and ("group" in c.detail or "texts" in c.detail)


# rows about shared pages since the last alert of their text
def _groups(setting, own, fresh, now):
    since = max(setting.since or now, now - timedelta(days=2 * PENDING_DAYS))
    noted = Q(detail__has_key="group") | Q(detail__has_key="texts", detected_at__gte=since)
    rows = _changes(setting, own).filter(noted, severity__in=LEVELS[setting.level])
    rows, new = _load(_untold(setting, rows, setting.since or now)), {c.pk for c in fresh}
    texts, every, often = Texts(setting, own, now, rows), {}, {}
    for c in rows:
        name = texts.name(c)
        if name in texts.often:
            often.setdefault(name, []).append(c)
        elif _group(c):
            every.setdefault(_group(c), []).append(c)
    ready, waiting, late, weekly = [], [], False, []
    for name, group in often.items():
        at, pk = texts.last[name]
        group = [c for c in group if c.pk > pk and c.check_run.finished >= since]
        go = group and (now - at >= WEEK or texts.unusual(name, group))
        (ready if go else weekly).extend(group)
    due = {c.pk for c in ready}
    for name, group in every.items():
        items = PageAlertItem.objects.filter(user_id=setting.user_id, change__detail__group=name)
        last = items.order_by("-alert__created", "-change_id").values_list("alert__created", "change_id", "change__detail").first()
        group = [c for c in group if (c.pk > last[1] if last else c.pk in new)]
        if not group or max(c.check_run.finished for c in group) < since:
            continue
        ever, before = (max(c.detail.get("ever", 0) for c in group), last[2].get("ever", 0)) if last else (0, 0)
        grew = ever >= 2 * before or ever - before >= max(10, group[-1].detail["of"][1] / 10)
        if grew or any(c.severity == Change.CRITICAL or c.detail.get("outbreak") or _with_home(c) for c in group):
            ready += group
        else:
            waiting += group
            late = late or now - last[0] >= LONGEST_WAIT
    held = due.union(c.pk for c in weekly)
    return [c for c in fresh if not _group(c) and c.pk not in held] + ready, waiting, late, weekly, due


def _gather_own(setting, own, run, since, now, by_email):
    last = run or _finished(own).filter(baseline=False).first()
    every = _untold(setting, _changes(setting, True), since)
    fresh = every.filter(severity__in=LEVELS[setting.level])
    if setting.looked_at:
        fresh = fresh.filter(Q(check_run__finished__gt=setting.looked_at) | Q(check_run=run))
    changes = _load(fresh)
    changes, waiting, late, weekly, due = _groups(setting, True, changes, now)
    news, dead, floor = {}, {}, _floor(setting, own, now)
    if setting.broken_links and floor:
        dead = _dead(own)
        news = _news(setting, own, dead, floor)
        blamed = {by for pk in news for _, by, at in dead[pk] if by and at >= floor}
        have = [c.pk for c in changes + waiting + weekly]
        changes += _load(every.filter(check_run=last, pk__in=blamed).exclude(pk__in=have))
    why = _unread(setting, own, last, since) if last else ""
    if late or why or news or any(c.check_run == last for c in changes):
        # what waited goes along
        changes += waiting
    for c in changes:
        if _group(c) or c.pk in due:
            c.check_run = last
    by_run = {}
    for c in sorted(changes, key=lambda c: (c.check_run.finished, c.pk)):
        by_run.setdefault(c.check_run, []).append(c)
    owner = {c.pk: c.check_run for c in changes}
    alone = {pk for pk in news if any(at >= floor and by not in owner for _, by, at in dead[pk])}
    if why:
        by_run.setdefault(last, [])
    if alone and not by_run:
        by_run[run] = []
    targets, end = {}, next(reversed(by_run), None)
    for pk, at in news.items():
        home = end if pk in alone else next(owner[by] for _, by, _ in dead[pk] if by in owner)
        targets.setdefault(home, {})[pk] = at
    made = []
    for check, rows in by_run.items():
        made += _make(setting, check, True, rows, targets.get(check), why if check == last else "", by_email)
    return made


def gather(setting, run=None):
    own = _own(setting.site)
    # the running check sends
    busy = own and run is None and links.progress(own) is not None
    made = []
    with transaction.atomic():
        # other processes wait here
        PageAlertSetting.objects.filter(pk=setting.pk).update(enabled=F("enabled"))
        setting.refresh_from_db(fields=["dashboard", "enabled", "level", "broken_links", "competitors", "since",
                                        "looked_at"])
        now, by_email = timezone.now(), setting.enabled and wants(setting.user)
        if not (setting.dashboard or by_email):
            PageAlertSetting.objects.filter(pk=setting.pk).update(since=now, looked_at=now)
            return made
        since = max(setting.since or now, now - timedelta(days=PENDING_DAYS))
        if own and not busy:
            made += _gather_own(setting, own, run, since, now, by_email)
            PageAlertSetting.objects.filter(pk=setting.pk).update(looked_at=now)
        if run is None and setting.competitors:
            rivals = _load(_untold(setting, _changes(setting, False), since)
                           .filter(severity__in=LEVELS[setting.level]))
            rivals, waiting, late, *_ = _groups(setting, False, rivals, now)
            if rivals or late:
                rivals += waiting
            if rivals:
                made += _make(setting, None, False, rivals, by_email=by_email)
    return made


# a page in two rows counts once, for the worst
def _once(changes, count):
    seen, whole = {}, set()
    for c in sorted(changes, key=lambda c: (RANK[c.severity], -c.pages, c.pk)):
        on, ids = seen.setdefault(c.competitor_id, set()), {c.page_id} if c.pages == 1 else set(c.page_ids)
        # no list means the whole site
        new = 0 if c.competitor_id in whole else len(ids - on) if ids else max(0, c.pages - len(on))
        if not ids:
            whole.add(c.competitor_id)
        on |= ids
        count[c.pk][c.severity] += new


# one site-wide edit, one entry
def entries(changes):
    out = {}
    for c in changes:
        key = (c.check_run_id, c.sitewide_group) if c.sitewide_group and not _group(c) else c.pk
        e = out.setdefault(key, {"change": c, "by": Counter(), "once": Counter(), "broken": 0, "pages": c.pages, "ids": set()})
        e["ids"].add(c.pk)
        e["by"][c.severity] += c.pages
        e["broken"] += c.broken_links
        if RANK[c.severity] < RANK[e["change"].severity]:
            e["change"] = c
    _once(changes, {pk: e["once"] for e in out.values() for pk in e["ids"]})
    groups = [key for key in out if isinstance(key, tuple)]
    if groups:
        runs, names = zip(*groups)
        rows = (Change.objects.filter(check_run__in=set(runs), sitewide_group__in=set(names)).order_by()
                .values_list("check_run", "sitewide_group").annotate(n=Sum("pages")))
        for check, name, n in rows:
            if (check, name) in out:
                out[check, name]["pages"] = n
    found = sorted(out.values(), key=lambda e: (RANK[e["change"].severity], not e["change"].page.is_file,
                                                -e["broken"], -e["pages"], e["change"].page.url))
    diffs = dict(Change.objects.filter(pk__in=[e["change"].pk for e in found]).values_list("pk", "diff"))
    for e in found:
        e["change"].diff = diffs.get(e["change"].pk)
    return found


def _lines(c, name, sign):
    return [r[3] for r in (c.diff or {}).get(name) or [] if r[0] == sign]


def _hides(texts):
    words = re.split(r"[\s,;]+", re.sub(r"\s*:\s*", ":", " ".join(texts).lower()))
    return any(w.removeprefix("googlebot:") in ("noindex", "none") for w in words)


def _status(c):
    old, new = ((c.detail or {}).get("status") or [None, None])[:2]
    return old or 0, new or 0


def problem(c):
    if c.kind == Change.REMOVED:
        return "gone"
    if _status(c)[1] >= 500:
        return "error"
    if c.severity != Change.CRITICAL:
        return ""
    if c.page.is_file:
        return "blocked"
    if "same" in (c.detail or {}):
        hidden, away = c.detail.get("flags") or (False, False)
        return "hidden" if hidden else "canonical" if away else ""
    if _hides(_lines(c, "robots", "+")) and not _hides(_lines(c, "robots", "-")):
        return "hidden"
    if _lines(c, "canonical", "+"):
        return "canonical"
    return "hidden" if _hides([c.robots_now or ""]) else ""


def _short(text, most=160):
    text = strip_controls(" ".join(str(text).split()))
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


def _path(url, host=False):
    parts = urlsplit(url)
    path = unquote(parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    return _short((parts.hostname or "") + path if host else path)


def _name(c):
    return "robots.txt" if c.page.is_file else _path(c.page.url)


def sentence(c):
    old, new = _status(c)
    kind = problem(c)
    if kind == "gone":
        return f"Page is gone ({new})" if new else "Page is gone"
    if kind == "error":
        return f"Server error ({new})"
    if kind == "hidden":
        return "Hidden from Google (noindex)"
    if kind == "blocked" and not c.triage_summary:
        return "Now blocks pages of this site"
    if kind == "canonical":
        return f"Sends Google to another page: {_short(_lines(c, 'canonical', '+')[0])}"
    if c.kind == Change.NEW_PAGE:
        return "New page"
    if c.kind == Change.STATUS_CHANGE and old != new:
        if 300 <= new < 400:
            to = ((c.detail or {}).get("redirect_to") or ["", ""])[1]
            away = urlsplit(to).hostname != urlsplit(c.page.url).hostname
            return f"Now redirects to {_path(to, away)}" if to else "Now redirects"
        if new == 200:
            return "Works again" if old >= 400 else "No longer redirects"
    if c.triage_summary:
        # the row already says robots.txt
        text = _short(c.triage_summary)
        file = c.page.is_file and text.removeprefix("robots.txt ")
        return "Rules changed" if file == "changed" else f"{file[0].upper()}{file[1:]}" if file else text
    title = _lines(c, "title", "+")
    if title:
        return f"New title: {_short(title[0])}"
    if c.page.is_file:
        return "Rules changed"
    names = [label for name, label in FIELDS if name in (c.field_stats or {})]
    if not names:
        return "Page changed"
    names = names[:1] + [n[:1].lower() + n[1:] for n in names[1:]]
    return f"{', '.join(names[:-1])} and {names[-1]} changed" if len(names) > 1 else f"{names[0]} changed"


def _counts(found, alone, with_links):
    pages, counts = Counter(), {}
    for e in found:
        if e["change"].page.is_file:
            # not a page
            counts["file"] = e["change"].severity
        else:
            pages.update(e["once"])
    counts.update({k: pages[k] for k in RANK})
    counts["links"] = sum(e["broken"] for e in found) + sum(len(on) for _, on in alone) if with_links else 0
    return counts


def _unreadable(site, lost):
    pages = f"{fmt_int(lost[0])} of {fmt_int(lost[1])} pages of " if lost else ""
    return f"{pages}{site.domain} could not be read"


def _links_title(site, found):
    fewer = [e for e in found if e["change"].severity == Change.IMPORTANT]
    n = sum(e["pages"] for e in fewer or found)
    if fewer:
        return f"{plural(n, 'page')} of {site.domain} lost internal links"
    return f"Internal links to {plural(n, 'page')} of {site.domain} changed"


def _title(site, found, counts, own, why, lost):
    d, pages = site.domain, sum(counts[k] for k in RANK)
    if found and not why and all(e["change"].kind == Change.LINKS for e in found):
        return _links_title(site, found)
    if why:
        return f"Critical: {_unreadable(site, lost)}"
    if not own:
        rivals = {e["change"].competitor.domain for e in found}
        where = rivals.pop() if len(rivals) == 1 else plural(len(rivals), "competitor")
        return f"{plural(pages, 'page') if pages else 'robots.txt'} changed on {where}"
    bad, file = Counter(), None
    for e in found:
        c = e["change"]
        if c.page.is_file:
            file = problem(c)
        elif c.severity == Change.CRITICAL:
            bad[problem(c)] += e["once"][Change.CRITICAL]
    n = sum(bad.values())
    if n and file:
        return f"Critical: robots.txt and {plural(n, 'page')} of {d} have problems"
    if n:
        text = SUBJECTS[next(iter(bad)) if len(bad) == 1 else ""][n > 1]
        return f"Critical: {text.format(n=fmt_int(n), d=d)}"
    if file:
        return f"Critical: robots.txt of {d} {'shows a server error' if file == 'error' else 'now blocks pages'}"
    # these pages did not change themselves
    pages -= sum(e["once"].total() for e in found if e["change"].kind == Change.LINKS)
    if pages:
        return f"{plural(pages, 'page')} changed on {d}"
    return f"robots.txt of {d} changed" if found else f"{plural(counts['links'], 'broken link')} found on {d}"


def _about(found, counts, alone, why):
    if why:
        return why
    if not found:
        more = len(alone) - 1
        return _address(alone[0][0]) + (f" and {fmt_int(more)} more" if more else "")
    pages, first = sum(counts[k] for k in RANK), found[0]["change"]
    if first.page.is_file:
        return "robots.txt" + (f" and {plural(pages, 'page')}" if pages else "")
    more = f" and {fmt_int(pages - 1)} more" if pages > 1 else ""
    return _name(first) + (("," if more else " and") + " robots.txt" if counts.get("file") else "") + more


def together(c, n):
    return f"{fmt_int(n)} linked pages" if c.kind == Change.LINKS else f"Same edit on {fmt_int(n)} pages"


def _entry(e, page, own, with_links, hits=()):
    c, text = e["change"], sentence(e["change"])
    if e["pages"] > e["by"][c.severity]:
        text = f"{text.rstrip('.')}. {c.get_severity_display()} on {fmt_int(e['by'][c.severity])} of them"
    out = {"label": together(c, e["pages"]) if e["pages"] > 1 else _name(c), "text": text,
           "links": [{"text": "See the change", "href": page("competitors", change=c.pk)}]}
    if hits:
        more = len(hits) - MAX_NAMED
        out["notes"] = ([_named(e, x) for x in hits[:MAX_NAMED]]
                        + ([f"And {fmt_int(more)} more"] if more > 0 else []))
    if own and with_links and e["broken"]:
        out["links"].append({"text": plural(e["broken"], "broken link"), "href": page("links", change=c.pk)})
    if own:
        out["links"].append({"text": "Month by month", "href": page("notes", impact=f"change:{c.pk}")})
    return out


def _headline(e, own):
    c, n, kind = e["change"], e["by"][e["change"].severity], problem(e["change"])
    if c.page.is_file:
        known = c.triage_summary.startswith("robots.txt")
        text = _short(c.triage_summary) if known else "robots.txt changed" if kind in ("", "blocked") else ""
        return (text or f"robots.txt: {sentence(c)}") + ("" if own else f" on {c.competitor.domain}")
    many, where = n > 1, f"{fmt_int(n)} pages" if n > 1 else _path(c.page.url, not own)
    said = {"hidden": f"noindex added on {where}", "gone": f"{where} {'were' if many else 'was'} removed",
            "error": f"Server error on {where}",
            "canonical": f"{where} now {'send' if many else 'sends'} Google to another page"}.get(kind)
    return said or f"{where}: {sentence(c)}"


# robots.txt always keeps a place
def _best(rows, most, is_file):
    out, file = rows[:most], next(filter(is_file, rows), None)
    return out if file is None or file in out else [*out[:-1], file]


# the lines on Today
def _top(site, found, alone, own, why, lost, last, hits, page):
    every = [{"tag": e["change"].severity, "file": e["change"].page.is_file, "entry": e} for e in found]
    every += [{"tag": "links", "file": False, "entry": x} for x in alone]
    every.sort(key=lambda x: PLACE[x["tag"]])
    out = [{"tag": Change.CRITICAL, "file": False, "text": _unreadable(site, lost),
            "note": f"{why}. {last}", "href": page("competitors")}] if why else []
    for x in _best(every, MAX_TOP - len(out), lambda x: x["file"]):
        e = x.pop("entry")
        if x["tag"] == "links":
            target, on = e
            x |= {"text": f"Broken link to {_address(target)}", "note": f"{_dies(target)}, on {_places(on)}",
                  "href": page("links")}
        else:
            dead = hits(e)
            more = f" and {fmt_int(len(dead) - 1)} more" if len(dead) > 1 else ""
            x |= {"text": _headline(e, own), "note": _named(e, dead[0]) + more if dead else "",
                  "href": page("competitors", change=e["change"].pk)}
        out.append(x)
    return out, len(every) + bool(why)


def top(alert, most=MAX_TOP):
    lead = alert.content.get("lead")
    every = alert.content.get("top") or ([lead] if lead else [])
    rows = _best(every, most, lambda x: x.get("file"))
    return {"top": rows, "more": 1 + lead.get("more", 0) - len(rows) if lead else 0}


def _address(target):
    return _path(target.url) if target.internal else _short(target.url)


def _dies(target):
    code = target.status or 0
    return LINK_STATUS.get(code) or (f"Server error ({code})" if code >= 500 else "Does not open")


def _places(on):
    return _path(on[0]) + (f" and {plural(len(on) - 1, 'more page')}" if len(on) > 1 else "")


def _link_row(target, on):
    return {"label": _address(target), "text": f"{_dies(target)}, on {_places(on)}"}


def _named(e, hit):
    target, on = hit
    if target.broken_by_id in e["ids"]:
        return f"Still linked from {_places(on)}"
    why = _dies(target)
    return f"Broken link: {_address(target)}, {why[0].lower()}{why[1:]}"


# dead addresses, most links first
def _hits(dead, targets, ids):
    on = {pk: [url for url, by, _ in rows if by in ids] for pk, rows in dead.items() if pk in targets}
    return sorted(((targets[pk], urls) for pk, urls in on.items() if urls), key=lambda x: (-len(x[1]), x[0].url))


# alone: links without a change
def build(site, changes, alone=(), own=True, with_links=True, when=None, why="", good=None, dead=None,
          lost=None):
    found, alone = entries(changes), sorted(alone, key=lambda x: (-len(x[1]), x[0].url))
    dead, blamed = dead or {}, {c.pk for c in changes}
    addresses = _addresses(dead, alone, blamed)
    targets = LinkTarget.objects.in_bulk([pk for pk, rows in dead.items() if any(by in blamed for _, by, _ in rows)])
    counts = _counts(found, alone, with_links)
    title = _title(site, found, counts, own, why, lost)

    def page(name, **q):
        return reverse(f"dash:{name}", args=[site.domain]) + (f"?{urlencode(q, safe=':')}" if q else "")

    def hits(e):
        return _hits(dead, targets, e["ids"])

    by_key, last = {}, f"Last good check {fmt_day(good, year=True)}" if good else "No good check yet"
    if why:
        counts["unread"] = True
        by_key["critical"] = {"key": "critical", "title": "Critical", "rows": [
            {"label": site.domain, "text": f"{why}. {last}",
             "links": [{"text": "See the checks", "href": page("competitors")}]}]}
    shown = found[:MAX_LINES]
    late = next((e for e in found[MAX_LINES:] if own and e["change"].page.is_file), None)
    # robots.txt always keeps a line
    for e in [*shown[:-1], late] if late else shown:
        c = e["change"]
        key, name = (c.severity, c.get_severity_display()) if own else (c.competitor.domain,) * 2
        by_key.setdefault(key, {"key": key, "title": name, "rows": []})["rows"].append(
            _entry(e, page, own, with_links, hits(e)))
    sections = list(by_key.values())
    if alone:
        sections.append({"key": "links", "title": "Broken links", "rows": [_link_row(*x) for x in alone[:MAX_LINKS]],
                         "more": max(0, len(alone) - MAX_LINKS), "href": page("links")})
    lines, total = _top(site, found, alone, own, why, lost, last, hits, page)
    said = [f"{fmt_int(counts[k])} {k}" for k in RANK if own and counts[k]]
    if own and "file" in counts:
        said.append("robots.txt")
    if counts["links"]:
        to = f" to {plural(addresses, 'address', 'addresses')}" if 0 < addresses < counts["links"] else ""
        said.append(plural(counts["links"], "broken link") + to)
    return {"title": title[:300], "about": _about(found, counts, alone, why)[:300], "counts": counts,
            "rank": PLACE[lines[0]["tag"]], "content": {
        "lead": {**lines[0], "more": total - 1}, "top": lines, "own": own, "tried": bool(why),
        "when": _days(changes if own else (), when), "said": ", ".join(said), "sections": sections,
        "more": max(0, len(found) - MAX_LINES), "more_href": page("competitors")}}


def show(site, said, base="", preview=False, mailed=True):
    content = said["content"]
    sections = [{**s, "href": base and s.get("href") and base + s["href"], "rows": [
        {**r, "links": [{**x, "href": base + x["href"]} for x in r.get("links", ())]} for r in s["rows"]]}
        for s in content["sections"]]
    ctx = {**content, "subject": said["title"], "domain": site.domain, "sections": sections, "base": base,
           "more_href": base and base + content["more_href"], "preview": preview, "mailed": mailed,
           **footer(base, site.domain)}
    return {"subject": said["title"], **render("page_changes", ctx)}


# some rows waited for this alert
def _days(changes, when):
    first = min((timezone.localtime(c.check_run.finished) for c in changes), default=when)
    many = when and first.date() < when.date()
    return (f"{fmt_day(first)} to " if many else "") + fmt_day(when, year=True)


def _addresses(dead, alone, blamed):
    n = {pk: sum(1 for _, by, _ in rows if by in blamed) for pk, rows in dead.items()}
    for target, on in alone:
        n[target.pk] = n.get(target.pk, 0) + len(on)
    return sum(1 for v in n.values() if v)


# what is still true: changes, links alone, dead links, unread, last good check
def still(setting, alert):
    own = _own(alert.site) if alert.own else None
    items = alert.items.all()
    changes = _load(Change.objects.filter(_level(setting, alert.own),
                                          pk__in=items.filter(change__isnull=False).values("change")))
    blamed, alone, dead = {c.pk for c in changes}, [], {}
    if own and setting.broken_links:
        dead, floor = _dead(own), _floor(setting, own, alert.created)
        for target in LinkTarget.objects.filter(pk__in=items.filter(target__isnull=False).values("target")):
            on = [url for url, by, at in dead.get(target.pk, ()) if by not in blamed and floor and at >= floor]
            if on:
                alone.append((target, on))
    good = _good(own) if own and alert.unread else None
    why = alert.unread if own and not (good and good.finished > alert.created) else ""
    return changes, alone, dead, why, good


# None when nothing is left
def compose(setting, alert):
    changes, alone, dead, why, good = still(setting, alert)
    if not (changes or alone or why):
        return None
    when = timezone.localtime(alert.run.finished if alert.run and alert.run.finished else alert.created)
    return build(alert.site, changes, alone, alert.own, setting.broken_links, when, why,
                 good and timezone.localtime(good.finished), dead, _lost(alert.run) if why else None)


def kept(alert, base=""):
    return show(alert.site, {"title": alert.title, "content": alert.content}, base,
                preview=alert.by_email and not (alert.emailed_at or alert.claimed_at),
                mailed=alert.by_email) if alert.content else None


def example(setting, base=""):
    own, qs = _own(setting.site), _changes(setting, True).filter(_level(setting))
    last = qs.order_by("-check_run__finished", "-check_run_id").select_related("check_run").first()
    if own is None or last is None:
        return None
    changes, dead = _load(qs.filter(check_run=last.check_run)), _dead(own) if setting.broken_links else {}
    blamed = {c.pk for c in changes}
    on = {pk: [url for url, by, at in rows if by not in blamed and at >= last.check_run.started]
          for pk, rows in dead.items()}
    alone = [(t, on[t.pk]) for t in LinkTarget.objects.filter(pk__in=[pk for pk in on if on[pk]])]
    said = build(setting.site, changes, alone, with_links=setting.broken_links,
                 when=timezone.localtime(last.check_run.finished), dead=dead)
    return show(setting.site, said, base, preview=True)


def _pending(setting):
    return (PageAlert.objects.filter(user=setting.user, site=setting.site, by_email=True, emailed_at=None,
                                     claimed_at=None, created__gte=timezone.now() - timedelta(days=PENDING_DAYS))
            .filter(Q(email_note="") | Q(email_note__startswith=FAILED))
            .select_related("site", "run").order_by("created", "id"))


def _claim(alert):
    return PageAlert.objects.filter(pk=alert.pk, emailed_at=None, claimed_at=None).update(claimed_at=timezone.now())


def _mark(alert, **values):
    PageAlert.objects.filter(pk=alert.pk).update(**values)


def _send(setting, alert, base, connection):
    preview = connection is not None
    if not preview and not _claim(alert):
        return None
    try:
        said = compose(setting, alert)
        if said is None:
            if setting.dashboard and not preview:
                _mark(alert, by_email=False, claimed_at=None, email_note="")
            elif not preview:
                alert.delete()
            return None
        msg = show(alert.site, said, base)
        sent = mail.send([setting.user.email], msg["subject"], msg["text"], msg["html"], connection=connection)
        alert.title = said["title"]
    except Exception as e:
        log.exception("page alert %s could not be written", alert.pk)
        sent = {"sent": False, "note": f"{FAILED}: {type(e).__name__}"}
    if not preview:
        if sent["sent"]:
            _mark(alert, emailed_at=timezone.now(), email_note="", **said)
            # left out, so not told
            left = LinkTarget.objects.exclude(state=LinkTarget.BROKEN, ignored=False)
            alert.items.filter(target__in=left).delete()
        else:
            _mark(alert, claimed_at=None, email_note=sent["note"][:200])
    return sent


def deliver(setting, connection=None):
    preview = connection is not None
    who = f"{setting.site.domain} ({setting.user.username})"
    pending, lines, emails = list(_pending(setting)), [], 0
    if not pending:
        return lines, emails
    note = "not_configured" if not (preview or mail.configured()) else skip_reason(setting.user)
    if note:
        if not preview:
            for alert in pending:
                _mark(alert, email_note=note)
        lines.append(f"{who}: {plural(len(pending), 'page alert')} not emailed ({NOTES[note]})")
        return lines, emails
    base = setup_status.base_url()
    for alert in pending:
        sent = _send(setting, alert, base, connection)
        if sent is None:
            continue
        if sent["sent"]:
            emails += 1
            lines.append(f"{who}: emailed \"{alert.title}\"{' (preview, not marked as sent)' if preview else ''}")
        else:
            lines.append(f"{who}: page alert not sent ({sent['note']})")
    return lines, emails


def _each(settings, run=None, send_email=True, connection=None):
    result = {"checked": 0, "mailing": 0, "fired": 0, "emails": 0, "lines": []}
    for setting in settings:
        who = f"{setting.site.domain} ({setting.user.username})"
        try:
            made = gather(setting, run)
            result["checked"] += 1
            result["fired"] += len(made)
            result["lines"].append(f"{who}: {plural(len(made), 'new page alert')}")
            outbox.pages(setting, preview=connection is not None or not send_email)
            result["mailing"] += setting.enabled
            if send_email and setting.enabled:
                lines, emails = deliver(setting, connection)
                result["lines"] += lines
                result["emails"] += emails
        except Exception as e:
            log.exception("page alerts failed for %s", setting.site.domain)
            result["lines"].append(f"{who}: page alerts failed, {type(e).__name__}")
    return result


def run(site=None, send_email=True, connection=None):
    return _each(watching(site), send_email=send_email, connection=connection)


# competitors wait for the daily command
def after_run(run):
    try:
        if run.competitor.is_own_site and not run.baseline:
            _welcome(run)
            _each(watching(run.competitor.site), run)
    except Exception:
        log.exception("page alerts failed after check %s", run.pk)


# the same sites as visible_sites
def unseen(user, site=None):
    qs = PageAlert.objects.filter(user=user, read_at=None)
    if site is not None:
        return qs.filter(site=site)
    hidden = UserSitePref.objects.filter(user=user, hidden=True, site=OuterRef("site"))
    return qs.filter(~Exists(hidden), site__in=access.sites_for(user).filter(active=True))


def email_state(alert, on=True):
    if alert.emailed_at:
        return "sent"
    if not alert.by_email:
        return ""
    if alert.claimed_at:
        return "unsure" if timezone.now() - alert.claimed_at > timedelta(minutes=10) else "sending"
    if alert.email_note in NOTES:
        return alert.email_note
    late = timezone.now() - alert.created > timedelta(days=PENDING_DAYS)
    if alert.email_note:
        return "failed" if late or not on else "retry"
    return "expired" if late or not on else "waiting"


def alert_json(alert, on=True):
    return {"id": alert.pk, "domain": alert.site.domain, "title": alert.title, "about": alert.about,
            "own": alert.own, "counts": alert.counts, "new": alert.read_at is None,
            "lead": alert.content.get("lead"), "state": email_state(alert, on),
            "at": timezone.localtime(alert.created).isoformat(),
            "emailed_at": timezone.localtime(alert.emailed_at).isoformat() if alert.emailed_at else None}


def tracking(site):
    own = Competitor.objects.filter(site=site, is_own_site=True, active=True).first()
    last, good = (_finished(own).first(), _good(own)) if own else (None, None)
    failed = None
    if last and (good is None or last.started > good.started):
        why = "The check did not finish" if last.pages_checked else "No page could be read"
        why = _why(last) or why
        failed = {"at": timezone.localtime(last.finished).isoformat(), "why": why}
    return {"own": own is not None, "last_check": timezone.localtime(good.finished).isoformat() if good else None,
            "failed": failed, "rivals": Competitor.objects.filter(site=site, is_own_site=False, active=True).count()}

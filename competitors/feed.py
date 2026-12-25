from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlencode

from django.db.models import Count, Max, Min, Q, Sum
from django.utils import timezone

from .diff import FIELDS
from .models import Change
from .running import running_runs  # noqa: F401

PAGE_SIZE = 50

STATUS_CHOICES = [("unreviewed", "Unreviewed"), ("reviewed", "Reviewed"), ("all", "All changes")]
DATE_CHOICES = [("any", "Any date"), ("7", "Last 7 days"), ("30", "Last 30 days"), ("90", "Last 90 days")]
TYPE_CHOICES = [("all", "All types")] + Change.KIND_CHOICES
TRIAGE_CHOICES = [("meaningful", "Meaningful only"), ("all", "Show automated")]
SEVERITY_CHOICES = [("any", "Any severity")] + Change.SEVERITY_CHOICES
RANK = {key: n for n, (key, _) in enumerate(Change.SEVERITY_CHOICES)}


def _pick(params, name, choices):
    value = params.get(name, "")
    keys = [k for k, _ in choices]
    return value if value in keys else keys[0]


class Filters:
    def __init__(self, params, competitor_id=None):
        self.status = _pick(params, "status", STATUS_CHOICES)
        self.date = _pick(params, "date", DATE_CHOICES)
        self.type = _pick(params, "type", TYPE_CHOICES)
        self.triage = _pick(params, "triage", TRIAGE_CHOICES)
        self.severity = _pick(params, "severity", SEVERITY_CHOICES)
        self.q = " ".join((params.get("q") or "").split())[:200]
        self.competitor_id = competitor_id
        if competitor_id is None:
            try:
                self.competitor_id = int(params.get("c") or 0) or None
            except ValueError:
                self.competitor_id = None

    def params(self, with_competitor=True):
        out = {}
        for name, choices in (
            ("status", STATUS_CHOICES), ("date", DATE_CHOICES), ("type", TYPE_CHOICES), ("triage", TRIAGE_CHOICES),
            ("severity", SEVERITY_CHOICES),
        ):
            value = getattr(self, name)
            if value != choices[0][0]:
                out[name] = value
        if self.q:
            out["q"] = self.q
        if with_competitor and self.competitor_id:
            out["c"] = self.competitor_id
        return out

    def querystring(self, with_competitor=True, **extra):
        params = self.params(with_competitor)
        params.update({k: v for k, v in extra.items() if v not in (None, "")})
        return urlencode(params)

    def choices(self):
        return {
            "status": STATUS_CHOICES, "date": DATE_CHOICES, "type": TYPE_CHOICES, "triage": TRIAGE_CHOICES,
            "severity": SEVERITY_CHOICES,
        }

    def apply(self, qs):
        if self.competitor_id:
            qs = qs.filter(competitor_id=self.competitor_id)
        if self.status == "unreviewed":
            qs = qs.filter(reviewed_at__isnull=True)
        elif self.status == "reviewed":
            qs = qs.filter(reviewed_at__isnull=False)
        if self.date != "any":
            qs = qs.filter(detected_at__gte=timezone.now() - timedelta(days=int(self.date)))
        if self.type != "all":
            qs = qs.filter(kind=self.type)
        if self.triage == "meaningful":
            qs = qs.exclude(triage_label=Change.AUTOMATED)
        if self.severity != "any":
            qs = qs.filter(severity=self.severity)
        if self.q:
            qs = qs.filter(
                Q(page__url__icontains=self.q)
                | Q(triage_summary__icontains=self.q)
                | Q(competitor__name__icontains=self.q)
                | Q(competitor__domain__icontains=self.q)
            )
        return qs


@dataclass
class Item:
    key: tuple
    change_id: int
    pages: int = 1
    group: tuple = None
    change: Change = None
    severity: str = ""
    # broken links, and where
    broken: int = 0
    broken_id: int = None
    filters: Filters = None


def _grouped():
    return Q(sitewide_group__isnull=False) & ~Q(sitewide_group="")


def items(site, filters, own=True):
    qs = filters.apply(Change.objects.filter(competitor__site=site))
    if not own:
        qs = qs.filter(competitor__is_own_site=False)
    out = [Item((at, pk), pk) for pk, at in qs.exclude(_grouped()).values_list("id", "detected_at")]
    groups = (
        qs.filter(_grouped())
        .order_by()
        .values("check_run_id", "sitewide_group")
        .annotate(n=Sum("pages"), first=Min("id"), last=Max("detected_at"))
    )
    for g in groups:
        out.append(Item((g["last"], g["first"]), g["first"], g["n"], (g["check_run_id"], g["sitewide_group"]),
                        filters=filters))
    out.sort(key=lambda it: it.key, reverse=True)
    return out


def load(page_items):
    ids = [it.change_id for it in page_items]
    by_id = Change.objects.select_related("competitor", "page").in_bulk(ids)
    out = []
    for it in page_items:
        it.change = by_id.get(it.change_id)
        if it.change is not None:
            it.severity, it.broken, it.broken_id = it.change.severity, it.change.broken_links, it.change_id
            out.append(it)
    _fill_groups([it for it in out if it.group])
    return out


def _fill_groups(grouped):
    if not grouped:
        return
    members = {}
    rows = Change.objects.filter(check_run__in={it.group[0] for it in grouped},
                                 sitewide_group__in={it.group[1] for it in grouped}).order_by("id")
    # only pages the list shows
    if grouped[0].filters:
        rows = grouped[0].filters.apply(rows)
    for run, group, pk, severity, broken in rows.values_list("check_run_id", "sitewide_group", "id", "severity",
                                                             "broken_links"):
        members.setdefault((run, group), []).append((pk, severity, broken))
    for it in grouped:
        rows = members.get(it.group) or [(it.change_id, it.severity, it.broken)]
        it.severity = min((r[1] for r in rows), key=lambda s: RANK.get(s, len(RANK)))
        it.broken = sum(r[2] for r in rows)
        it.broken_id = max(rows, key=lambda r: r[2])[0]


def describe(kind, summary="", stats=None, detail=None):
    if summary:
        return summary
    if kind == Change.UPDATED:
        text = ", ".join(label for name, label in FIELDS if name in (stats or {})).lower()
        return text[:1].upper() + text[1:] or "Updated"
    status = (detail or {}).get("status") or []
    if kind == Change.STATUS_CHANGE and len(status) > 1 and status[1]:
        return "Status %s, was %s" % (status[1], status[0]) if status[0] else "Status %s" % status[1]
    return dict(Change.KIND_CHOICES).get(kind, kind)


def paginate(all_items, page):
    pages = max(1, -(-len(all_items) // PAGE_SIZE))
    page = min(max(1, page), pages)
    start = (page - 1) * PAGE_SIZE
    return {
        "items": load(all_items[start:start + PAGE_SIZE]),
        "page": page,
        "pages": pages,
        "total": len(all_items),
        "prev_page": page - 1 if page > 1 else None,
        "next_page": page + 1 if page < pages else None,
    }


def locate(all_items, change):
    group = (change.check_run_id, change.sitewide_group) if change.sitewide_group else None
    for idx, it in enumerate(all_items):
        if it.change_id == change.id or (group and it.group == group):
            return idx, True
    key = (change.detected_at, change.id)
    for idx, it in enumerate(all_items):
        if it.key < key:
            return idx, False
    return len(all_items), False


def neighbours(all_items, change):
    idx, found = locate(all_items, change)
    prev = all_items[idx - 1] if idx > 0 else None
    nxt_idx = idx + 1 if found else idx
    nxt = all_items[nxt_idx] if nxt_idx < len(all_items) else None
    return {"position": idx + 1 if found else None, "total": len(all_items), "prev": prev, "next": nxt}


def badge_counts(site):
    qs = Change.objects.filter(competitor__site=site, reviewed_at__isnull=True).exclude(
        triage_label=Change.AUTOMATED
    )
    singles = qs.exclude(_grouped()).order_by().values("competitor_id").annotate(n=Count("id"))
    counts = dict(singles.values_list("competitor_id", "n"))
    groups = qs.filter(_grouped()).order_by().values("competitor_id", "check_run_id", "sitewide_group")
    for g in groups.distinct():
        counts[g["competitor_id"]] = counts.get(g["competitor_id"], 0) + 1
    return counts

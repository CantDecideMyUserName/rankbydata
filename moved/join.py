from django.db.models import Count, Max
from django.utils import timezone

from tracker.analytics.dates import once

from .models import Redirect


# old page to last page
def ends(pairs):
    out = {}
    for old in pairs:
        trail, at = {}, old
        while at in pairs and at not in out and at not in trail:
            trail[at] = True
            at = pairs[at]
        # a loop leads nowhere
        end = None if at in trail else out.get(at, at)
        for page in trail:
            out[page] = end
    return {old: end for old, end in out.items() if end is not None and end != old}


class Moves:
    def __init__(self, rows, version=""):
        rows = list(rows)
        self.to = ends({old: new for old, new, _ in rows})
        self.added = {old: timezone.localtime(at).date() for old, _, at in rows}
        self.olds = {}
        for old, new in self.to.items():
            self.olds.setdefault(new, []).append(old)
        self.version = version

    def __bool__(self):
        return bool(self.to)

    def name(self, page):
        return self.to.get(page, page)

    # pages plus their old ones
    def reach(self, pages):
        out = dict.fromkeys(pages)
        for page in list(out):
            out.update(dict.fromkeys(self.olds.get(page, ())))
        return list(out)

    # one row per page
    def fold(self, rows, at, first, name=None):
        if not self.to:
            yield from rows
            return
        name, touched, held = name or self.name, self.olds, {}
        for r in rows:
            page = name(r[at])
            if page == r[at] and page not in touched:
                yield r
                continue
            key = (*r[:at], page, *r[at + 1:first])
            had = held.get(key)
            nums = r[first:]
            held[key] = nums if had is None else [(a or 0) + (b or 0) for a, b in zip(had, nums)]
        for key, nums in held.items():
            yield (*key, *nums)


# rows are never edited
def versions(site_ids):
    rows = Redirect.objects.filter(site__in=site_ids).order_by().values_list("site").annotate(Count("id"), Max("id"))
    return {pk: f"{n}-{last}" for pk, n, last in rows}


def _load(site):
    rows = list(Redirect.objects.filter(site=site).order_by("pk").values_list("old", "new", "added", "pk"))
    return Moves([r[:3] for r in rows], f"{len(rows)}-{rows[-1][3]}" if rows else "")


def moves_of(site):
    return once(("moves", site.pk), lambda: _load(site))

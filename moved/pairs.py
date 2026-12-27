import re
from datetime import timedelta
from urllib.parse import quote, urlsplit

from django.db import transaction
from django.db.models import Q, Sum

from tracker.analytics.dates import data_bounds
from tracker.analytics.opps.action import own_page
from tracker.models import GscPageDay, Site

from .join import Moves
from .models import Redirect

LIMIT = 1000
LONGEST = 600
RECENT = timedelta(days=27)
# commas inside an address stay
COMMA = re.compile(r',(?=\s*"?(?:/|https?://))', re.I)
FEW = "Write one old and one new address on each line."


class BadPair(ValueError):
    pass


def split(line):
    if "\t" in line:
        parts = line.split("\t")
    else:
        parts = line.split()
        if len(parts) == 1:
            parts = COMMA.split(line)
    return [p for p in (p.strip(' ,;"') for p in parts) if p]


# completes a path with the site
class Addresses:
    def __init__(self, site):
        self.site, self._seen = site, None

    def _load(self):
        if self._seen is None:
            through = data_bounds(self.site)[1]
            rows = GscPageDay.objects.filter(site=self.site).order_by().values_list("page").annotate(
                a=Sum("impressions"), b=Sum("impressions", filter=Q(date__gte=through - RECENT)))
            self._seen, late, ever = {}, {}, {}
            for page, shown, lately in rows:
                self._seen[page], home = shown, origin(page)
                late[home], ever[home] = late.get(home, 0) + (lately or 0), ever.get(home, 0) + shown
            self._homes = sorted(ever, key=lambda h: (-late[h], -ever[h], h))
        return self._homes

    @property
    def home(self):
        prop = self.site.gsc_property
        if prop.startswith("http"):
            return origin(prop)
        homes = self._load()
        return homes[0] if homes else f"https://{self.site.domain}"

    def full(self, path):
        first = self.home + path
        self._load()
        # the form Google saw
        tries = [home + path for home in self._homes if home + path in self._seen]
        return first if first in self._seen or not tries else tries[0]

    def clean(self, text):
        if text.startswith("/") and not text.startswith("//"):
            text = self.full(_tidy(text))
        elif "://" not in text and "." in text.split("/")[0]:
            text = f"https://{text}"
        try:
            parts = urlsplit(text)
            host, port = (parts.hostname or "").lower(), parts.port
        except ValueError:
            host = ""
        if not host or parts.scheme.lower() not in ("http", "https") or parts.username:
            raise BadPair(f"{_short(text)} is not an address. Start with / or https://.")
        url = f"{parts.scheme.lower()}://{host}{f':{port}' if port else ''}" + _tidy(
            (parts.path or "/") + (f"?{parts.query}" if parts.query else ""))
        if not own_page(self.site, url):
            raise BadPair(f"{_short(text)} is not on {self.site.domain}.")
        if len(url) > LONGEST:
            raise BadPair(f"An address can have {LONGEST} characters at most.")
        return url

    def show(self, url):
        return url[len(self.home):] if url.startswith(f"{self.home}/") else url


def origin(url):
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def _tidy(path):
    # as Google writes them
    return quote(path.split("#")[0], safe="/%:?@!$&'()*+,;=~[]")


def _short(text):
    return text if len(text) <= 80 else f"{text[:77]}..."


def _circle(pairs, old, new):
    trail = [old, new]
    while trail[-1] in pairs and trail[-1] != old and len(trail) <= LIMIT + 1:
        trail.append(pairs[trail[-1]])
    return trail if trail[-1] == old else None


def _check(pairs, asked, old, new, show):
    if old == new:
        raise BadPair(f"{show(old)} points to itself.")
    if old in asked:
        raise BadPair(f"{show(old)} is in your list twice.")
    if pairs.get(old, new) != new:
        raise BadPair(f"{show(old)} already points to {show(pairs[old])}. Remove that one first.")
    trail = _circle(pairs, old, new) if old not in pairs else None
    if trail:
        names = [show(p) for p in trail]
        raise BadPair(f"This goes in a circle: {' to '.join(names if len(names) < 6 else [*names[:3], '...', names[-1]])}.")


# lines: [(number, text)]
def add(site, lines):
    names, rows, had, problems, asked = Addresses(site), [], 0, [], set()
    with transaction.atomic():
        Site.all_objects.select_for_update().filter(pk=site.pk).first()
        pairs = dict(Redirect.objects.filter(site=site).values_list("old", "new"))
        for n, text in lines:
            try:
                parts = split(text)
                if len(parts) != 2:
                    raise BadPair(FEW)
                old, new = map(names.clean, parts)
                _check(pairs, asked, old, new, names.show)
                asked.add(old)
                if old in pairs:
                    had += 1
                    continue
                if len(pairs) >= LIMIT:
                    raise BadPair(f"You can have {LIMIT:,} redirects for each site.")
            except BadPair as e:
                problems.append({"line": n, "text": text[:2 * LONGEST], "message": str(e)})
                continue
            pairs[old] = new
            rows.append(Redirect(site=site, old=old, new=new))
        Redirect.objects.bulk_create(rows)
    return {"added": len(rows), "had": had, "problems": problems}


def remove(site, ids):
    return Redirect.objects.filter(site=site, pk__in=ids).delete()[0]


def listed(site):
    rows = list(Redirect.objects.filter(site=site).values("id", "old", "new", "added"))
    to = Moves((r["old"], r["new"], r["added"]) for r in rows).to
    # chains count at the end
    return [{**r, "counts_under": to.get(r["old"], r["new"])} for r in rows]

import math
from datetime import datetime, time, timedelta
from urllib.parse import urlsplit

from django.db.models import F, FloatField, Min, Q, Sum
from django.utils import timezone

from competitors.models import Change, url_hash
from moved.join import moves_of
from tracker import registry
from tracker.models import (
    BingPageWeek, Ga4PageDay, GoogleUpdate, GscPageDay, GscQueryDay, GscQueryPageDay, IndexInspection, Note,
)

from . import chance
from . import tracking as tr
from .dates import DAY, DateRange

PERIOD = 28
MONTHS = 3
YEAR = timedelta(days=364)
BEFORE = timedelta(days=PERIOD)
REACH = timedelta(days=chance.REACH)
QUIET = 14
MAX_QUERY_PAGES = 500
# above this, the note's date
MAX_READS = 50
TOP = 10
SAME_EDIT = 3
# smaller losses do not count
SLIGHT = .2
NORMAL = .7
MAX_SORT = 500
SORTS = ("date", "page", "change", "before", "m1", "m2", "m3", "verdict", "links")
KINDS = ("all", "changes", "links", "notes")
LABELS = {"before": "Before", "m1": "Month 1", "m2": "Month 2", "m3": "Month 3"}
RANK = {"better": 0, "worse": 1, "not_sure": 2, "no_clear_change": 3, "too_little_data": 4, "too_early": 5}
MAIN = {"google": "clicks", "bing": "clicks", "ga4": "sessions"}
MODELS = {"google": (GscPageDay, "date", "clicks"), "bing": (BingPageWeek, "week", "clicks"),
          "ga4": (Ga4PageDay, "date", "sessions")}
STEPS = ("high", "medium", "low")
SOURCES = {**registry.LABELS, "ga4": "Analytics"}


def day_text(d, year=False):
    return f"{d.day} {d:%b}" + (f" {d.year}" if year else "")


def _days(days):
    out = list(dict.fromkeys(day_text(d) for d in days))
    return f"{', '.join(out[:3])} and {len(out) - 3} more" if len(out) > 3 else _and(out)


def _and(words):
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def _plural(n, one, many=None):
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def _size(pct):
    # rounds as the page does
    return math.floor(abs(pct) + .5)


def _went(pct):
    return "The same" if abs(pct) < 1 else f"{'Up' if pct > 0 else 'Down'} {_size(pct):,}%"


def _pct(move):
    return (math.exp(move) - 1) * 100


def _moved(pct):
    if pct is None:
        return "started from nothing"
    if abs(pct) < 1:
        return "stayed the same"
    if pct >= 900:
        return f"went up {round(pct / 100 + 1):,} times"
    return f"went {'up' if pct > 0 else 'down'} {_size(pct)}%"


def _half(now, n):
    # moved by half or more
    return abs(now - n) >= n / 2 and now != n


def _beyond(got):
    # what the usual move leaves
    return got["move"] - (got["usual"] or 0) - got.get("rest", 0)


def _start_of(day):
    return timezone.make_aware(datetime.combine(day, time.min), timezone.get_current_timezone())


def _local(dt):
    return timezone.localtime(dt).date()


def remember_crawl(page, crawl, latest, notes):
    # last_crawl is overwritten, the first one matters
    notes.read(page, crawl, latest)
    if not crawl or (latest and latest.last_crawl and latest.last_crawl >= crawl):
        return
    rows = Change.objects.exclude(kind=Change.LINKS).filter(competitor__site_id=page.site_id, competitor__is_own_site=True,
                                 page__url_hash__in=[url_hash(u) for u in {page.url, *tr.page_forms(page.url)}],
                                 detected_at__lte=crawl, detected_at__gte=crawl - timedelta(days=200))
    for pk, seen in rows.values_list("pk", "detected_at"):
        before = latest and (latest.last_crawl is None or latest.last_crawl < seen)
        _keep_read(pk, {"at": crawl.isoformat(), "not_by": latest.checked_at.isoformat() if before else None})


def _keep_read(pk, read):
    # saved only over the text it read
    for _ in range(5):
        detail = Change.objects.filter(pk=pk).values_list("detail", flat=True).first()
        if detail is None or "read" in detail:
            return
        if Change.objects.filter(pk=pk, detail=detail).update(detail={**detail, "read": read}):
            return


def _after_note(date, end_date):
    # a note has no hour
    return _start_of((end_date or date) + DAY)


def note_keys(site, pages):
    urls = [u.strip() for u in pages.splitlines() if u.strip()]
    return {tr.page_key(u if "://" in u else f"https://{site.page_host}{u}") for u in urls}


def save_note(note, new):
    # reads of covered pages stay
    asks = ("date", "end_date", "scope", "pages", "content_group")
    if not any(k in new and new[k] != getattr(note, k) for k in asks):
        for k, v in new.items():
            setattr(note, k, v)
        return note.save(update_fields=[*new, "updated"])
    moved = any(k in new and new[k] != getattr(note, k) for k in ("date", "end_date"))
    keys = set() if moved else note_keys(note.site, new.get("pages", note.pages))
    mine = Note.objects.filter(pk=note.pk)
    for _ in range(20):
        was = mine.values_list("read", flat=True).first()
        # a crawl may save now
        if was is None or mine.filter(read=was).update(
                **new, read={k: v for k, v in was.items() if k in keys}, updated=timezone.now()):
            return


class OpenNotes:
    # one query per run
    FIELDS = ("date", "end_date", "scope", "pages", "read")

    def __init__(self, site, now):
        since = _local(now) - MONTHS * BEFORE
        rows = Note.objects.filter(site=site, scope="pages").filter(Q(date__gte=since) | Q(end_date__gte=since))
        self.site, self.rows = site, {}
        for pk, *row in rows.values_list("pk", *self.FIELDS):
            self._add(pk, dict(zip(self.FIELDS, row)))

    def _add(self, pk, row):
        keys = note_keys(self.site, row["pages"])
        self.rows.pop(pk, None)
        if row["scope"] == "pages" and len(row["pages"].split()) <= MAX_READS and keys - set(row["read"]):
            self.rows[pk] = (row, keys)

    def read(self, page, crawl, latest):
        key = tr.page_key(page.url)
        for pk in [pk for pk, (_, keys) in self.rows.items() if key in keys]:
            for _ in range(5):
                row, keys = self.rows.get(pk, (None, ()))
                got = row and key in keys and key not in row["read"] and self._first(row, crawl, latest)
                if not got:
                    break
                new = {**row["read"], key: got}
                if Note.objects.filter(pk=pk, **row).update(read=new):
                    self._add(pk, {**row, "read": new})
                    break
                # edited meanwhile
                fresh = Note.objects.filter(pk=pk).values(*self.FIELDS).first()
                if fresh is None:
                    del self.rows[pk]
                    break
                self._add(pk, fresh)

    @staticmethod
    def _first(row, crawl, latest):
        seen = _after_note(row["date"], row["end_date"])
        was = latest and latest.last_crawl
        if was and was >= seen:
            return {"at": was.isoformat(), "not_by": None}
        if crawl and crawl >= seen:
            return {"at": crawl.isoformat(), "not_by": latest.checked_at.isoformat() if latest else None}
        return None


def _first_read(seen, rows, note=None):
    # rows: (last_crawl, checked_at), a crawl and the last look
    crawls = [c for c, _ in rows if c and c >= seen]
    quiet = [k for c, k in rows if k and (c is None or c < seen)]
    if note:
        crawls.append(datetime.fromisoformat(note["at"]))
        if note.get("not_by"):
            quiet.append(datetime.fromisoformat(note["not_by"]))
    if not crawls:
        return None
    first = min(crawls)
    return _local(max([seen, *(k for k in quiet if k <= first)])), _local(first)


class Study:
    def __init__(self, site, source, items, user=None, today=None):
        self.site, self.source, self.items = site, source, items
        self.metric = MAIN[source]
        self.today = tr._today(today)
        self.word = tr.METRIC_LABELS[self.metric]
        self.whole = tr.WindowData(site, source, user)
        self.earliest, self.through = self.whole.earliest, self.whole.through
        self.names, self.old, self.moves = {}, {}, None
        self.read, self.moved, self._groups, self._tides, self._lost = {}, {}, {}, {}, None
        if not self.whole.has_data or not items:
            return
        self.whole.need(self.earliest, self.through)
        self._pages()
        self._reads()
        self._name_pages()
        self._crawls()
        for it in items:
            it["_plan"] = self._plan(it)
        self._load()

    def _pages(self):
        # every page once, the same for any request
        model, col, main = MODELS[self.source]
        rows = model.objects.filter(site=self.site).order_by().values_list("page").annotate(Sum(main), Min(col))
        self.sizes, self.first, name = {}, {}, self.whole.redirects.name
        for p, n, d in rows:
            p = name(p)
            self.sizes[p], self.first[p] = self.sizes.get(p, 0) + n, min(d, self.first.get(p, d))
        self.index = tr.PageIndex(self.source, self.sizes, self.whole.redirects)

    # pages of an item as this source names them
    def _match(self, scope):
        if scope.kind == "site":
            return ()
        if scope.kind == "group":
            if scope.group.id not in self._groups:
                pred = tr.group_page_pred(self.site, self.source, scope.group)
                self._groups[scope.group.id] = tuple(p for p in self.sizes if pred(p)) if pred else ()
            return self._groups[scope.group.id]
        out = [p for u in scope.pages for p in self.index.find([u]) or [self._plain(u)]]
        return tuple(dict.fromkeys(out))

    def _plain(self, url):
        if self.source == "ga4":
            return tr.url_rest(url) or "/"
        return tr.page_forms(url if "://" in url else f"https://{self.site.page_host}{url}")[0]

    def _reads(self):
        ids = [i for it in self.items for i in it.get("_ids") or ()]
        for n in range(0, len(ids), 500):
            for url, run, detail in Change.objects.filter(pk__in=ids[n:n + 500]).values_list(
                    "page__url", "check_run_id", "detail"):
                if (detail or {}).get("read"):
                    self.read[(tr.page_key(url), run)] = detail["read"]

    def _ours(self, url):
        host = (urlsplit(url).hostname or "").removeprefix("www.")
        return host == self.site.domain.lower().removeprefix("www.")

    def _covers(self, it):
        # own pages, then with redirects
        pages, to = self._match(it["_scope"]), tuple(u for u in it.get("_to") or () if self._ours(u))
        return pages, to and tuple(dict.fromkeys(pages + self._match(tr.Scope("pages", to)))), to

    def _name_pages(self):
        # visits follow a redirect
        for it in self.items:
            pages, both, to = self._covers(it)
            if to and both != pages:
                self.old[it["id"]], self.moved[it["id"]] = pages, to
            self.names[it["id"]] = both or pages

    def _crawls(self):
        urls = {u for it in self.items if it["_scope"].kind != "site" for u in self._urls(it)}
        urls = sorted({f for u in urls for f in (u, *tr.page_forms(u))})
        self.crawls = {}
        for n in range(0, len(urls), 5000):
            rows = IndexInspection.objects.filter(page__site=self.site, page__url__in=urls[n:n + 5000])
            for url, crawl, looked in rows.values_list("page__url", "last_crawl", "checked_at"):
                self.crawls.setdefault(tr.page_key(url), []).append((crawl, looked))

    def _urls(self, it):
        # what Google read then
        typed = it["type"] == "change" or self.whole.redirects and it["_scope"].kind == "pages"
        pages = it["_scope"].pages if typed else self.names[it["id"]]
        return [u if "://" in u else f"https://{self.site.page_host}{u}" for u in pages]

    def recrawl(self, it):
        # the day most pages were read, or between which days
        note = it["type"] == "note"
        # other pages changed, not this one
        if it.get("kind") == Change.LINKS:
            return None
        if it["_scope"].kind == "site" or note and (it["_scope"].kind != "pages" or len(it["_scope"].pages) > MAX_READS):
            return None
        keys = {tr.page_key(u) for u in self._urls(it)}
        kept = it.get("_read") or {}
        seen = it.get("_seen") or _after_note(tr._date(it["date"]), tr._date(it["end_date"]))
        got = [_first_read(seen, self.crawls.get(k, ()), kept.get(k) if note else self.read.get((k, it.get("_run"))))
               for k in keys]
        got = [g for g in got if g]
        # pages added later have none
        sure, half = sorted(b for a, b in got if (b - a).days <= 1), (len(keys) + 1) // 2
        if note and len(sure) >= half:
            return sure[half - 1], sure[half - 1]
        most = len(keys) // 2 + 1
        if len(got) < most:
            return None
        return tuple(sorted(days)[most - 1] for days in zip(*got))

    def _plan(self, it):
        seen = tr._date(it["date"])
        done = tr._date(it["end_date"]) or seen
        read = self.recrawl(it)
        # we looked the day before
        proven = bool(read) and (read[1] - read[0]).days <= 1
        start = max(read[1], done) if proven else done
        before = DateRange(seen - BEFORE, seen - DAY)
        months = [DateRange(start + n * BEFORE, start + (n + 1) * BEFORE - DAY) for n in range(MONTHS)]
        done = sum(m.end <= self.through for m in months)
        weekly = self.whole.weekly(it["_scope"])
        gaps = [self.whole.missing(r, weekly) for r in (before, *months)]
        # judge up to a hole
        full = next((n for n in range(done) if gaps[n + 1] > tr.MAX_GAP), done)
        firsts = [self.first[p] for p in self.old.get(it["id"], self.names[it["id"]]) if p in self.first]
        first = min(firsts) if firsts else None
        return {"seen": seen, "read": read[1] if proven else None, "between": None if proven else read, "start": start,
                "before": before, "months": months, "done": done, "full": full, "gaps": gaps,
                "enough": before.start >= self.earliest, "first": first, "new": bool(first) and first > before.start,
                "old": before.start - YEAR >= self.earliest,
                "after": DateRange(start, months[full - 1].end) if full else None}

    def _load(self):
        plans = [it["_plan"] for it in self.items]
        lo = max(self.earliest, min(p["seen"] - (YEAR + BEFORE if p["old"] else REACH) for p in plans))
        only = {p for names in (*self.names.values(), *self.old.values())
                for p in (names if len(names) <= tr.FEW_PAGES else tr.biggest(names, self.sizes))}
        self.data = tr.WindowData(self.site, self.source, self.whole.user, only=only)
        self.data.need(min(lo, self.through), self.through)
        self.updates = [u for u in GoogleUpdate.objects.filter(start__lte=self.through).filter(
            Q(end__isnull=True) | Q(end__gte=lo)) if "discover" not in u.name.lower()]
        # the same weeks for one row or many
        lo = max(self.earliest, min(p["seen"] for p in plans) - REACH)
        self._others(min(lo, min(p["before"].start for p in plans)))
        if any(p["full"] and p["enough"] for p in plans):
            self.moves = chance.Moves(self._controls(lo), lo, self.through, self.edited, self.earliest)

    def _controls(self, lo):
        model, col, main = MODELS[self.source]
        moves = self.whole.redirects
        names = sorted(moves.reach(tr.spread_out(self.sizes)))
        days = [lo + n * DAY for n in range((self.through - lo).days + 1)]
        rows = model.objects.filter(site=self.site, page__in=names, **{f"{col}__in": days, f"{main}__gt": 0})
        rows = moves.fold(rows.values_list("page", col, main).iterator(chunk_size=20000), 0, 2)
        return ((p, d, (n,)) for p, d, n in rows)

    def _others(self, lo):
        # own changes and notes in these weeks
        since, _ = tr._local_bounds(lo, lo)
        own = Change.objects.filter(competitor__site=self.site, competitor__is_own_site=True, detected_at__gte=since)
        self.changes = tr.change_items(self.site, tr.that_count(own))
        notes = Note.objects.filter(site=self.site).filter(Q(date__gte=lo) | Q(end_date__gte=lo))
        self.notes = [tr.note_item(n) for n in notes.select_related("content_group")]
        found = {}
        for x in self.changes + self.notes:
            pages, both, _ = self._covers(x)
            found[x["id"]] = both or pages
        self.touched = {k: frozenset(v) | frozenset(self.names.get(k, ())) for k, v in found.items()}
        self.edited = tr.changed_pages(self.data, self.changes, self.notes, lambda x: found[x["id"]])

    def source_of(self, it):
        return self.whole if it["_scope"].kind == "site" else self.data

    def scope_of(self, it):
        return it["_scope"] if it["_scope"].kind == "site" else tr.Scope("pages", self.names[it["id"]])

    def agg(self, it, rng, scope=None):
        return self.source_of(it).agg(scope or self.scope_of(it), rng)

    def _known_to(self, it):
        # Bing weeks carry their first day
        return self.through + (6 * DAY if self.whole.weekly(it["_scope"]) else 0 * DAY)

    def _period(self, it, key, rng, scope):
        end = self._known_to(it) if key == "before" else self.through
        have = DateRange(max(rng.start, self.earliest), min(rng.end, end))
        gone = self.whole.missing(have, self.whole.weekly(it["_scope"])) if have.days > 0 else 0
        days = max(0, have.days - gone)
        out = {"key": key, "label": LABELS[key], "start": rng.start.isoformat(), "end": rng.end.isoformat(),
               "days": days, "missing": gone, "complete": days == rng.days}
        empty = dict.fromkeys(tr.METRICS[self.source])
        return {**out, **(tr.metrics_of(self.source, self.agg(it, have, scope)) if days else empty)}

    def periods(self, it, back=None, scope=None):
        p, by = it["_plan"], back or timedelta(0)
        spans = [("before", p["before"]), *zip(("m1", "m2", "m3"), p["months"])]
        return [self._period(it, k, DateRange(r.start - by, r.end - by), scope) for k, r in spans]

    def overlaps(self, it):
        p = it["_plan"]
        end = min(self.through, (p["after"] or p["months"][0]).end)
        lo = p["before"].start
        updates = [u for u in self.updates if u.start <= end and (u.end is None or u.end >= lo)]
        mine = frozenset(self.names[it["id"]])
        site = it["_scope"].kind == "site"
        changes = []
        for x in self.changes + self.notes:
            d = tr._date(x["date"])
            if x["id"] == it["id"] or not lo <= d <= end:
                continue
            here = x["_wide"] or bool(mine & self.touched[x["id"]])
            if here and (not site or x["_wide"]):
                changes.append(x)
        updates.sort(key=lambda u: u.start, reverse=True)
        return updates, sorted(changes, key=lambda x: x["date"])

    def _compare(self, it, before, after):
        got = self.source_of(it).compare(self.scope_of(it), self.metric, before, after, self.moves, big=self.sizes)
        got["rest"] = 0.0
        if got["how"] == "guess" and it["_scope"].kind != "site":
            b, a = (max(0, self.whole.agg(tr.Scope("site"), r)[0] - self.agg(it, r)[0]) for r in (before, after))
            rest = math.log((a * before.days / after.days + .5) / (b + .5)) if b >= chance.MIN_BEFORE else 0.0
            if rest * got["move"] > 0 and abs(rest) >= .05:
                # the site moved along
                got["rest"], got["site"] = min(rest, got["move"], key=abs), rest
                got.update(got["ask"](_beyond(got)))
        return got

    def _quiet_since(self, it, n):
        # no clicks since that day
        p, data, scope = it["_plan"], self.source_of(it), self.scope_of(it)
        if n < chance.MIN_BEFORE:
            return None
        week = 6 if data.weekly(scope) else 0
        days = [d for d, v in data.scope_days(scope).items() if v[0] and p["before"].start <= d <= self.through]
        last = max(days, default=p["before"].end) + week * DAY
        quiet = (self.through - max(last, p["start"] - DAY)).days
        quiet -= self.whole.missing(DateRange(last + DAY, self.through), data.weekly(scope))
        if last >= p["after"].end or quiet < QUIET + week or n / PERIOD * quiet < chance.MIN_BEFORE / 2:
            return None
        return last + DAY

    def _growth(self, it):
        # its own steady growth before the change
        p = it["_plan"]
        span = (p["seen"] - max(self.earliest, p["first"] or self.earliest)).days
        step = PERIOD if span >= 4 * PERIOD or self.source == "bing" else 14
        ends = [p["seen"] - n * step * DAY for n in range(min(5, span // step))]
        return chance.steady_growth([self.agg(it, DateRange(e - step * DAY, e - DAY))[0] for e in ends], step)

    def _last_year(self, it, after):
        # its log move and noise a year ago
        p = it["_plan"]
        if not p["old"]:
            return None
        spans = [DateRange(r.start - YEAR, r.end - YEAR) for r in (p["before"], after)]
        if any(self.whole.missing(r, self.whole.weekly(it["_scope"])) > tr.MAX_GAP for r in spans):
            return None
        b, a = (self.agg(it, r) for r in spans)
        if b[0] < chance.MIN_BEFORE:
            return None
        move, noise, _ = chance.parts(self.metric, b, a, p["before"].days, after.days)
        return move, noise, (a[0] * p["before"].days / after.days - b[0]) / b[0] * 100

    def _weigh(self, it, got):
        # growth and season explain a part
        d, s, why = _beyond(got), got["s"], []
        left, rate, year = d, self._growth(it), self._last_year(it, it["_plan"]["after"])

        def rest(rest, more=0.0):
            nonlocal s, left
            rest = rest if rest * d > 0 else 0.0
            s, left = max(s, got["ask"](rest, more)["s"] if rest else 1.0), min(left, rest, key=abs)

        if rate and rate * d > 0 and self._step(it, got):
            rest(got["move"] - chance.grown(rate, it["_plan"]["full"]))
            did, done = ("grew", "grown") if rate > 0 else ("fell", "fallen")
            why.append(f"{self.word} already {did} about {abs(_pct(rate)):.0f}% a month before this"
                       + (", but less than now." if self._step(it, got, s, left) else
                          f" and have not clearly {done} faster since."))
        if year:
            again = year[0] * d > 0
            if again:
                rest(got["move"] - year[0], year[1])
            why.append(f"{_went(year[2])} in the same weeks last year"
                       + (" too." if again and not self._step(it, got, s, left) else "."))
        return s, left, why

    def many(self, it):
        return len({tr.path_key(p) for p in self.names[it["id"]]}) > 1

    def _count(self, n):
        low = self.word.lower()
        return _plural(round(n), low[:-1], low)

    def _share(self, got, n=0, quiet=0):
        # quiet: days without clicks
        up = got["move"] > (got["usual"] or 0)
        way = "better" if up else "worse"
        if not got["of"]:
            return "No unchanged page is like this one, so there is nothing to compare with."
        if got["of"] < chance.MIN_PEERS:
            return f"Only {_plural(got['peers'], 'unchanged page')} like this one to compare with."
        small, many = got["kind"] == chance.SMALL, not got["peers"]
        start = f"pages that started near {self._count(n)}"
        did, do = ("grew this much", "grow this much") if small else (f"did this much {way}", f"do this much {way}")
        if quiet:
            did, do = (f"{go} {quiet} days without {self.word.lower()}" for go in ("went", "go"))
        sure = chance.level(got["s"])
        if sure and not got["far"]:
            who = "the groups of similar unchanged pages" if many else \
                f"{got['peers']:,} unchanged {start}" if small else f"{got['peers']} similar unchanged pages"
            return f"None of {who} {did} by itself."
        who = "groups of pages like these" if many else start if small else "pages like this one"
        return self._estimate(got, who, do)

    @staticmethod
    def _estimate(got, who, do):
        share = f"{100 * got['s']:.0f}"
        return (f"An estimated {share} in 100" if share != "0" else "Fewer than 1 in 100") + f" {who} {do} by themselves" + (
            "." if chance.level(got["s"]) else ", so it can be chance.")

    def _spans(self, got, days):
        # its own earlier weeks, counted
        way, spans = "up" if got["move"] > 0 else "down", _plural(got["of"], "earlier span")
        if got["far"]:
            return f"In {got['far']} of {spans} of {days} days the site went {way} this much by itself."
        few = "." if chance.level(got["s"]) else ", but they are too few to be sure."
        return f"In none of {spans} of {days} days did the site go {way} this much" + few

    def _why(self, it, got, n=0, days=None, whole=True, quiet=0):
        if it["_scope"].kind != "site":
            guess = got["how"] == "guess"
            why = ["There are too few unchanged pages with traffic to compare with." if guess else
                   self._share(got, n, quiet)]
            if whole and (guess or got["of"] < chance.MIN_PEERS):
                up, do = _beyond(got) > 0, f"go {quiet} days without {self.word.lower()}"
                if got["rest"] and not quiet:
                    same = got["rest"] == got["move"]
                    why.append(f"The rest of the site {_moved(_pct(got['site']))} in the same weeks"
                               + (", as much or more." if same else "."))
                    if same:
                        return why
                    do = f"{'rise' if up else 'fall'} this much more than their site"
                elif not quiet:
                    do = f"{'gain' if up else 'lose'} this much" if guess else f"do this much {'better' if up else 'worse'}"
                why.append(self._estimate(got, "groups of pages" if self.many(it) else "pages", do))
            return why
        else:
            why = ["This covers the whole site, " + (
                "and there are too few earlier weeks to know how much the site usually moves." if got["how"] == "guess"
                else "so it is compared with how much the site usually moves.")]
            if got["how"] == "site" and abs(got["move"]) >= .01:
                why.append(self._spans(got, days or it["_plan"]["after"].days))
        if whole and self._rare(it, got, got["move"]):
            why.append("Whole sites rarely lose 70% or more by themselves.")
        return why

    def _step(self, it, got, s=None, d=None):
        # one cut on the share
        s, d = got["s"] if s is None else s, _beyond(got) if d is None else d
        step, guess = chance.level(s), got["how"] == "guess"
        if guess and it["_scope"].kind == "site" and d > 0:
            return None
        if not step:
            return "low" if self._rare(it, got, d) else None
        return "low" if guess or got["how"] == "pages" and got["of"] < chance.MIN_PEERS else step

    @staticmethod
    def _rare(it, got, d):
        return it["_scope"].kind == "site" and not got["far"] and d <= -chance.RARE

    def _known(self, it):
        # known days before
        p = it["_plan"]
        have = DateRange(p["before"].start, min(p["before"].end, self._known_to(it)))
        return max(0, have.days) - p["gaps"][0]

    def _wait(self, it, n):
        # nothing to judge yet, or ever
        p, low = it["_plan"], self.word.lower()
        if p["new"] or (it["kind"] == Change.NEW_PAGE and n < chance.MIN_BEFORE):
            one = len(self.names[it["id"]]) == 1
            told = f"{SOURCES[self.source]} first showed this page on {day_text(p['first'], True)}" if p["new"] and one \
                else "This page is new" if one or it["change"] and it["change"]["pages"] == 1 else "These pages are new"
            return "too_little_data", [f"{told}, so there is no full month before to compare with."]
        if p["before"].end > self._known_to(it):
            known = self._known(it)
            some = f"only {known} of the 28 days before {'is' if known == 1 else 'are'}" if known else \
                "none of the 28 days before are"
            return "too_early", [f"{SOURCES[self.source]} data ends on {day_text(self.through, True)}, so {some} known."]
        if not p["done"] and n < chance.MIN_BEFORE and it["_scope"].kind != "site":
            return "too_little_data", [
                f"Only {_plural(round(n), low[:-1], low)} in the 28 days before, too few to see a fall. It is judged once "
                f"there are {chance.MIN_COUNT} {low} before and after together."]
        return "too_early", []

    def _hole(self, it):
        # days the source never sent
        p, name = it["_plan"], SOURCES[self.source]
        told = "{} has no data for {} of the 28 days {}, so {}."
        if p["gaps"][0] > tr.MAX_GAP:
            return told.format(name, p["gaps"][0], "before", "this cannot be judged"), True
        if p["full"] == p["done"]:
            return None, False
        gap, last = p["gaps"][p["full"] + 1], p["full"]
        so = "this cannot be judged" if not last else f"only month{'s 1 and 2 are' if last > 1 else ' 1 is'} judged"
        return told.format(name, gap, f"of Month {last + 1}", so), not last

    def _uncounted(self, it):
        # Analytics lost the page names
        if self.source != "ga4" or it["_scope"].kind == "site":
            return None
        if self._lost is None:
            self._lost = self._lost_weeks()
        p = it["_plan"]
        for r in (p["before"], *p["months"][:max(1, p["full"])]):
            r = DateRange(max(r.start, self.earliest), min(r.end, self.through))
            for a, b in self._lost:
                bad = (min(b, r.end) - max(a, r.start)).days + 1
                if r.days >= 7 and bad * 2 > r.days:
                    return a, b
        return None

    def _lost_weeks(self):
        # most sessions without a page
        names = [n for n in self.sizes if not n.startswith("/")]
        rows = Ga4PageDay.objects.filter(site=self.site, page__in=names, date__gte=self.earliest, date__lte=self.through)
        none = dict(rows.order_by().values_list("date").annotate(Sum("sessions"))) if names else {}
        every = {d: v[0] for d, v in self.whole.site_days().items()}
        out, d = [], self.earliest
        while none and d <= self.through:
            week = [d + n * DAY for n in range(7)]
            if none.get(d, 0) * 2 > every.get(d, 0) and \
                    sum(none.get(x, 0) for x in week) * 2 > sum(every.get(x, 0) for x in week):
                if out and (d - out[-1][1]).days <= 7:
                    out[-1][1] = d
                else:
                    out.append([d, d])
            d += DAY
        return out

    def verdict(self, it, updates, others):
        p, low = it["_plan"], self.word.lower()
        out = {"label": "too_early", "confidence": None, "change_pct": None, "expected_pct": None, "reasons": []}
        if not p["enough"]:
            missing = (self.earliest - p["before"].start).days
            out["label"] = "too_little_data"
            out["reasons"] = [f"{SOURCES[self.source]} data starts on {day_text(self.earliest, True)}, so " + (
                "the 28 days before are missing." if missing >= PERIOD else
                f"{missing} of the 28 days before {'is' if missing == 1 else 'are'} missing.")]
            return out, None
        if it["_lost"]:
            a, b = it["_lost"]
            when = f"has counted most {low} without a page since {day_text(a, True)}" if (self.through - b).days < 7 else \
                f"counted most {low} without a page from {day_text(a, True)} to {day_text(b, True)}"
            these = "this page" if len(self.names[it["id"]]) == 1 else "these pages"
            out["label"] = "too_little_data"
            out["reasons"] = [f"{SOURCES[self.source]} {when}, so {these} cannot be judged."]
            return out, None
        hole, stop = self._hole(it)
        if stop:
            out.update(label="too_little_data", reasons=[hole])
            return out, None
        n = self.agg(it, p["before"])[0]
        label, reasons = self._wait(it, n)
        if not p["done"]:
            out.update(label=label, reasons=[*reasons, f"Month 1 needs {_plural(self.wait_days(it), 'more day')} of data."])
            return out, None
        since = self._quiet_since(it, n)
        if label == "too_little_data" and since is None:
            out.update(label=label, reasons=reasons)
            return out, None
        got = self._compare(it, p["before"], p["after"])
        rate = got["after"][0] * PERIOD / p["after"].days
        pct = (rate - n) / n * 100 if n else None
        usual = None if got["usual"] is None else _pct(got["usual"])
        out.update(change_pct=None if pct is None else round(pct, 1),
                   expected_pct=None if usual is None else round(usual, 1))
        groups = usual is not None and self.many(it)
        controls = None if usual is None else {"pages": got["pages"], "change_pct": round(usual, 2), "groups": groups}
        if n < chance.MIN_BEFORE and n + rate < chance.MIN_COUNT:
            out["label"] = "too_little_data"
            out["reasons"] = [f"{_plural(round(n), low[:-1], low)} in the 28 days before, about {round(rate):,} in 28 "
                              f"days after. Under {chance.MIN_COUNT} together is too few to judge."]
            return out, controls
        months = "Month 1" if p["full"] == 1 else f"Months 1 to {p['full']} together"
        say = out["reasons"]
        say.append(f"{months}: {low} {_moved(pct)}" + (
            "." if usual is None else
            f", {'similar groups of unchanged pages' if groups else 'a typical unchanged page'} {_moved(usual)}."))
        if hole:
            say.append(hole)
        if it["id"] in self.old:
            say += self._both(it)
        last = self.agg(it, p["months"][p["full"] - 1])[0]
        if since is not None:
            say.insert(0, f"No {low} since {day_text(since)}, against {round(n):,} in the 28 days before.")
        if since is not None and self._normal(it, n, since):
            step, down = self._gone(out, it, got, n, since), True
        else:
            s, d, why = self._weigh(it, got)
            step, down = self._step(it, got, s, d), got["move"] < (got["usual"] or 0)
            why = self._why(it, got, n) + why
            if it["_scope"].kind != "site":
                if n < chance.MIN_BEFORE and self.many(it):
                    step, why = None, [f"It started from {self._count(n)}, too few to compare with other groups."]
                elif down is False and n < chance.MIN_START:
                    step, why = None, [f"It started from {self._count(n)}, too few to tell a rise from chance."]
            alone, lost, held = self._late(it, n, last)
            if lost and (held or not (step and down)):
                why = why + alone if step and down else alone
                step, down = "low", True
            elif not step and not _half(rate, n) and alone:
                why = alone
            say += why
        if not step:
            moved = since is not None or _half(rate, n) or _half(last, n)
            out["label"] = "not_sure" if moved else "no_clear_change"
            self._context(out, it, updates, others)
            return out, controls
        out["label"] = "worse" if down else "better"
        step = STEPS.index(step)
        step = 2 if got["how"] == "guess" else max(step, 1) if got["how"] == "site" else step
        out["confidence"] = STEPS[min(2, step + self._context(out, it, updates, others))]
        return out, controls

    def wait_days(self, it):
        p = it["_plan"]
        return None if p["done"] or not p["enough"] else (p["months"][0].end - self.through).days

    def _normal(self, it, n, day):
        # steady until that day
        lo = it["_plan"]["start"]
        spans = [DateRange(max(lo, day - k * DAY), day - DAY) for k in (PERIOD, 3 * PERIOD)]
        return (day - lo).days < QUIET or all(
            self.agg(it, r)[0] * PERIOD / r.days >= NORMAL * n for r in spans)

    def _gone(self, out, it, got, n, since):
        p, together, quiet = it["_plan"], got, 0
        late = (since - p["start"]).days
        if late >= QUIET:
            got, quiet = self._compare(it, p["before"], DateRange(since, self.through)), (self.through - since).days + 1
        if late >= QUIET and together["move"] - (together["usual"] or 0) > -SLIGHT:
            who = "the whole site" if it["_scope"].kind == "site" else "it" if len(self.names[it["id"]]) == 1 else "they"
            than = "similar pages" if together["usual"] is not None else "in the 28 days before"
            until = self._compare(it, p["before"], DateRange(p["start"], since - DAY))
            better = until["move"] - (until["usual"] or 0) > .1
            out["reasons"].append(f"Until then {who} did {'better than' if better else 'about as well as'} {than}.")
            return None
        step = self._step(it, got)
        if late >= PERIOD and got["how"] == "guess":
            out["reasons"].append("A stop this late often has another cause.")
            return None
        # share next to its days
        at = 1 if quiet else len(out["reasons"])
        out["reasons"][at:at] = self._why(it, got, n, quiet or None, quiet=quiet)
        if not step:
            return None
        if self._stopped_before(it, since):
            out["reasons"].append(f"{self.word} stopped before this.")
            return "low"
        year = self._last_year(it, p["after"])
        if year and year[0] < math.log(.5):
            out["reasons"].append(f"{_went(year[2])} in the same weeks last year too.")
            return "low"
        return STEPS[min(2, STEPS.index(step) + max(0, late) // PERIOD)]

    def _stopped_before(self, it, since):
        # too many zero days
        p, data, scope = it["_plan"], self.source_of(it), self.scope_of(it)
        zero, had = (p["seen"] - since).days, DateRange(p["before"].start, since - DAY)
        if zero <= 0 or had.days <= 0:
            return False
        days = data.scope_days(scope)
        swing = 2 if data.weekly(scope) else chance.spread([days.get(had.start + n * DAY, (0,))[0] for n in range(had.days)])
        return math.exp(-self.agg(it, had)[0] / had.days * zero / swing) <= .01

    def _trend(self, it, day):
        # clicks if the trend goes on
        first = max(self.earliest, it["_plan"]["first"] or self.earliest)
        spans = [DateRange(day - (n + 1) * BEFORE, day - n * BEFORE - DAY) for n in range(6)]
        logs = [math.log(self.agg(it, r)[0] + .5) for r in spans if r.start >= first]
        if len(logs) < 4:
            return None
        mid, mean = (len(logs) - 1) / 2, sum(logs) / len(logs)
        slope = sum((mid - n) * y for n, y in enumerate(logs)) / sum((mid - n) ** 2 for n in range(len(logs)))
        return math.exp(mean + slope * (mid + 1))

    def _late(self, it, n, now):
        # words, lost, late
        p, full, down = it["_plan"], it["_plan"]["full"], now < n
        if full == 1 or n < chance.MIN_BEFORE or not _half(now, n):
            return [], False, False
        month = p["months"][full - 1]
        got = self._compare(it, p["before"], month)
        say, step = [f"Month {full} alone {_moved((now - n) / n * 100)}."], self._step(it, got)
        if (got["move"] < (got["usual"] or 0)) != down:
            who = "Similar groups of pages" if self.many(it) else "Similar pages"
            return [*say, f"{who} {_moved(_pct(got['usual']))} in that month."], False, False
        if got["how"] == "guess" or not step:
            return say + self._why(it, got, n, PERIOD, False), False, False
        if step == "low" or now > .3 * n:
            return [*say, "One month alone does not prove it."], False, False
        year = self._last_year(it, month)
        if year and year[0] < math.log(.6):
            return [*say, f"{_went(year[2])} in the same weeks last year too."], False, False
        # the old fall goes on
        due = self._trend(it, month.start)
        if due is not None and due < n:
            rest = got["move"] - math.log((due + .5) / (n + .5))
            if rest >= 0 or not self._step(it, got, got["ask"](rest)["s"], rest):
                return [*say, f"{self.word} fell like this before too."], False, False
        held = self._normal(it, n, month.start)
        return say + self._why(it, got, n, PERIOD) + ["A fall this late often has another cause."] * held, True, held

    def _both(self, it):
        # two addresses, one of them may hide the other
        p = it["_plan"]
        old = tr.Scope("pages", self.old[it["id"]])
        was, now = self.agg(it, p["before"], old)[0], self.agg(it, p["after"], old)[0] * PERIOD / p["after"].days
        one = len(it["_scope"].pages) == 1
        many = len({tr.page_key(u) for u in (*it["_scope"].pages, *self.moved[it["id"]])})
        out = [f"{many} pages are counted together, {'this address' if one else 'the old addresses'} and where "
               f"{'it leads' if one else 'they lead'}. {'This address' if one else 'The old addresses'} alone went from "
               f"{was:,} to {round(now):,} {self.word.lower()} in 28 days."]
        if self.agg(it, p["before"])[0] > 2 * was and was:
            out.append("The other page is the bigger one, so a loss here hardly shows in the total.")
        return out

    def _tide(self, u):
        # did the whole site move with this update
        if u.pk not in self._tides:
            before = DateRange(u.start - BEFORE, u.start - DAY)
            after = DateRange(u.start, min(self.through, u.start + BEFORE - DAY))
            got = None
            if before.start >= self.earliest and after.days >= 7:
                got = self.whole.compare(tr.Scope("site"), self.metric, before, after)
            self._tides[u.pk] = _pct(got["move"]) if got and got["p"] <= .1 else None
        return self._tides[u.pk]

    def _context(self, out, it, updates, others):
        doubts = 0
        for u in updates:
            moved = self._tide(u)
            if moved is not None:
                doubts = 1
                out["reasons"].append(f"Google released the {u.name} in these weeks and the whole site {_moved(moved)} "
                                      "with it.")
        seen = tr._date(it["date"])
        # a note about the same edit
        again = [x for x in others if not (x["_wide"] and it["_scope"].kind != "site") and not (
            x["type"] != it["type"] and abs((tr._date(x["date"]) - seen).days) <= SAME_EDIT)]
        edits, notes = ([tr._date(x["date"]) for x in again if (x["type"] == "note") == n] for n in (False, True))
        one = it["_scope"].kind == "pages" and len(it["_scope"].pages) == 1
        if edits:
            what = "The site" if it["_scope"].kind == "site" else "This page" if one else "Some of these pages"
            out["reasons"].append(f"{what} also changed on {_days(edits)}.")
        if notes:
            out["reasons"].append(f"A note of {_days(notes)} covers {'this page' if one else 'these pages'} too.")
        return doubts + bool(again)

    def answer(self, it):
        out = {"item": tr._clean(it), "state": "no_data", "message": None, "detected": it["date"], "recrawl": None,
               "start": None, "start_from": "detected", "read_from": None, "read_by": None, "periods": [],
               "last_year": None, "moved": None, "new_page": False, "wait_days": None, "uncounted_from": None,
               "verdict": {"label": "too_little_data", "confidence": None, "change_pct": None, "expected_pct": None,
                           "reasons": []}, "controls": None, "overlaps": {"updates": [], "changes": []}}
        label = SOURCES[self.source]
        if not self.whole.connected:
            out["message"] = f"{label} is not connected for this site."
        elif not self.whole.has_data:
            out["message"] = f"No {label} data for this site yet."
        elif it["_scope"].kind == "group" and not self.names[it["id"]]:
            out["message"] = "No page is in this section."
        if out["message"]:
            out["verdict"]["reasons"] = [out["message"]]
            return out
        p = it["_plan"]
        updates, others = self.overlaps(it)
        it["_lost"] = self._uncounted(it) if p["enough"] else None
        out["wait_days"], out["uncounted_from"] = self.wait_days(it), tr._iso(it["_lost"] and it["_lost"][0])
        out["new_page"] = bool(p["new"]) or it["kind"] == Change.NEW_PAGE
        verdict, controls = self.verdict(it, updates, others)
        out.update(recrawl=tr._iso(p["read"]), start=tr._iso(p["start"]),
                   start_from="recrawl" if p["read"] else "detected", periods=self.periods(it),
                   last_year=self.periods(it, YEAR) if p["old"] else None, verdict=verdict, controls=controls,
                   overlaps={"updates": [tr.update_json(u) for u in updates],
                             "changes": [{"id": x["id"], "type": x["type"], "date": x["date"], "title": x["title"],
                                          "kind": x["kind"], "site_wide": x["_wide"],
                                          "severity": (x["change"] or {}).get("severity"),
                                          "summary": x["description"][:300]} for x in others]})
        if p["between"]:
            out["read_from"], out["read_by"] = (tr._iso(d) for d in p["between"])
        if it["id"] in self.old:
            out["moved"] = {"to": [tr._path_label(u) for u in self.moved[it["id"]]],
                            "periods": self.periods(it, scope=tr.Scope("pages", self.old[it["id"]]))}
        out["state"] = "ready" if p["enough"] and p["done"] else "waiting" if p["enough"] else "no_data"
        if out["state"] != "ready":
            out["message"] = verdict["reasons"][0]
        return out


def _change_rows(site):
    return Change.objects.filter(competitor__site=site, competitor__is_own_site=True)


def _with_ids(site, items):
    # when and in which check
    groups = {}
    ids = [it["change"]["id"] for it in items]
    first = {r[0]: r[1:] for n in range(0, len(ids), 500) for r in Change.objects.filter(
        pk__in=ids[n:n + 500]).values_list("id", "check_run_id", "sitewide_group", "detected_at")}
    wide = {(run, group) for run, group, _ in first.values() if group}
    if wide:
        rows = _change_rows(site).filter(sitewide_group__in={g for _, g in wide})
        for pk, run, group in rows.values_list("id", "check_run_id", "sitewide_group"):
            groups.setdefault((run, group), []).append(pk)
    for it in items:
        run, group, seen = first[it["change"]["id"]]
        it["_run"], it["_seen"] = run, seen
        it["_ids"] = groups.get((run, group), [it["change"]["id"]]) if group else [it["change"]["id"]]
    return items


def change_item(site, pk):
    row = _change_rows(site).filter(pk=pk).values("sitewide_group", "check_run_id").first()
    if row is None:
        return None
    qs = _change_rows(site).filter(pk=pk)
    if row["sitewide_group"]:
        qs = _change_rows(site).filter(**row)
    items = tr.change_items(site, qs)
    tr.fill_snapshots(items)
    return _with_ids(site, items)[0]


def note_item(site, pk):
    note = Note.objects.filter(site=site, pk=pk).select_related("content_group").first()
    return tr.note_item(note) if note else None


def _top(rows):
    out = {}
    for q, side, c, i, pw in rows:
        out.setdefault(q, {})[side] = (c or 0, i or 0, pw or 0)
    return out


def _queries(site, it, names, before, after):
    whole = it["_scope"].kind == "site"
    if whole:
        qs = GscQueryDay.objects.filter(site=site)
    elif names:
        qs = GscQueryPageDay.objects.filter(site=site, page__in=moves_of(site).reach(names)[:MAX_QUERY_PAGES])
    else:
        return {"gained": [], "lost": []}
    rows = []
    for side, r in (("before", before), ("after", after)):
        got = qs.filter(date__gte=r.start, date__lte=r.end).order_by().values("query").annotate(
            c=Sum("clicks"), i=Sum("impressions"),
            pw=Sum(F("position") * F("impressions"), output_field=FloatField()))
        rows += [(x["query"], side, x["c"], x["i"], x["pw"]) for x in got.iterator()]

    def show(v):
        return {"clicks": v[0], "impressions": v[1], "position": round(v[2] / v[1], 1) if v[1] else None} \
            if v else None

    moved = []
    for q, sides in _top(rows).items():
        b, a = sides.get("before", (0, 0, 0)), sides.get("after", (0, 0, 0))
        moved.append(((a[0] - b[0], a[1] - b[1]), q, sides))

    def pick(rows):
        return [{"query": q, "before": show(s.get("before")), "after": show(s.get("after"))} for _, q, s in rows[:TOP]]

    return {"gained": pick(sorted((m for m in moved if m[0][0] > 0), key=lambda m: (-m[0][0], -m[0][1], m[1]))),
            "lost": pick(sorted((m for m in moved if m[0][0] < 0), key=lambda m: (m[0][0], m[0][1], m[1])))}


def impact(site, item, source="google", user=None, today=None):
    study = Study(site, source, [item], user, today)
    out = study.answer(item)
    out["source"], out["metric"], out["through"] = source, MAIN[source], tr._iso(study.through)
    out["queries"] = {"gained": [], "lost": []}
    p = item.get("_plan")
    if source == "google" and out["state"] == "ready" and p["full"]:
        last = p["months"][p["full"] - 1]
        out["queries"] = _queries(site, item, study.names[item["id"]], p["before"], last)
        out["queries_period"] = f"m{p['full']}"
    return out


def answers(site, ids, source="google", user=None, today=None):
    # the panel's answers
    pks = {k: [int(i.split(":")[1]) for i in ids if i.startswith(f"{k}:")] for k in ("change", "note")}
    every = _change_rows(site)
    wide = every.filter(pk__in=pks["change"]).exclude(sitewide_group="")
    both = Q(pk__in=pks["change"]) | Q(sitewide_group__in=wide.values("sitewide_group"),
                                       check_run__in=wide.values("check_run"))
    want = set(pks["change"])
    items = [it for it in _with_ids(site, tr.change_items(site, every.filter(both))) if want & set(it["_ids"])]
    notes = Note.objects.filter(site=site, pk__in=pks["note"]).select_related("content_group")
    study = Study(site, source, items + [tr.note_item(n) for n in notes], user, today)
    out = {}
    for it in study.items:
        got = study.answer(it)
        out.update({f"{it['type']}:{pk}": got for pk in it.get("_ids") or [it["note_id"]]})
    return out


def _sort_key(sort, metric):
    def of(row):
        v = row["verdict"]
        if sort == "page":
            return row["item"]["title"].lower()
        if sort == "links":
            return (row["item"]["change"] or {}).get("broken_links") or None
        if sort == "verdict":
            step = STEPS.index(v["confidence"]) if v["confidence"] else 0
            return RANK[v["label"]] * 10 + step
        by = {q["key"]: q for q in row["periods"]}
        before = by.get("before", {}).get(metric)
        if sort == "before":
            return before
        if sort == "change":
            return v["change_pct"]
        q = by.get(sort) or {}
        if q.get(metric) is None:
            return None
        return q[metric]

    return of


def results(site, source="google", user=None, page=1, per=50, q="", kind="all", sort="date", desc=True, metric=None,
            today=None):
    metric = metric if metric in tr.METRICS[source] else MAIN[source]
    items = []
    if kind != "notes":
        rows = _change_rows(site).exclude(triage_label=Change.AUTOMATED)
        rows = {"links": rows.filter, "changes": rows.exclude}[kind](kind=Change.LINKS) if kind in ("links", "changes") else rows
        items += tr.change_items(site, rows)
    if kind in ("all", "notes"):
        items += [tr.note_item(n) for n in Note.objects.filter(site=site).select_related("content_group")]
    for it in items:
        it["_num"] = it["note_id"] or it["change"]["id"]
    if q:
        items = [it for it in items if q.lower() in f"{it['title']} {it['_text']} {it['scope']['label']}".lower()]
    items.sort(key=lambda it: (it["date"], it["type"] == "note", it["_num"]), reverse=True)
    total = len(items)
    by_date = sort == "date"
    # newest first, the rest is left out
    capped = not by_date and total > MAX_SORT
    if capped:
        total = MAX_SORT
    pages = max(1, -(-total // per))
    page = max(1, min(page, pages))
    cut = slice((page - 1) * per, page * per)
    if by_date and not desc:
        items.reverse()
    chosen = items[cut] if by_date else items[:MAX_SORT]
    _with_ids(site, [it for it in chosen if it["type"] == "change"])
    study = Study(site, source, chosen, user, today)
    rows = [study.answer(it) for it in chosen]
    if not by_date:
        of = _sort_key(sort, metric)
        known = [r for r in rows if of(r) is not None]
        known.sort(key=of, reverse=desc)
        rows = (known + [r for r in rows if of(r) is None])[cut]
    return {"source": source, "metric": metric, "judged": MAIN[source], "metrics": list(tr.METRICS[source]), "through": tr._iso(study.through),
            "earliest": tr._iso(study.earliest), "page": page, "pages": pages, "total": total, "capped": capped,
            "sort": sort, "desc": desc, "rows": rows}

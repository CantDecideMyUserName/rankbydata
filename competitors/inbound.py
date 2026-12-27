import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta
from urllib.parse import unquote, urlsplit

from django.db.models import Count, OuterRef, Q, Subquery, Sum
from django.utils import timezone

from . import fetch, severity
from .addresses import plain_address, stable_link
from .db import write
from .diff import NO_TEXT
from .models import Change, Competitor, LinkTarget, MonitoredPage, PageLink, Snapshot, matches_scope
from .running import running_runs

log = logging.getLogger(__name__)

# rows of their own per check
MOST = 10
# pages with the same news share one
ALIKE = 3
SWAPS = 4
MAX_ROWS = 200
NAMED = 3
# links read in one go
ROWS = 20_000
BATCH = 500
# pages whose links change all the time
NIGHTS, WINDOW = 3, timedelta(days=28)
# waiting for the page it leads to
WAIT = timedelta(days=7)
CLICK_DAYS = 28
MANY = 10
REMOVED, REDIRECTED = "removed", "redirected"
TAGS = {"gclid", "gbraid", "wbraid", "fbclid", "msclkid", "dclid", "yclid", "mc_cid", "mc_eid", "_ga", "_gl", "srsltid"}


def _untagged(query):
    names = ((part, part.partition("=")[0].lower()) for part in query.split("&"))
    return "&".join(part for part, name in names if name not in TAGS and not name.startswith("utm_"))


# one page, however it is written
def spot(url):
    parts = urlsplit(stable_link(plain_address(url)))
    return (parts.hostname or "").removeprefix("www."), parts.path.rstrip("/"), _untagged(parts.query)


@dataclass(slots=True)
class Page:
    pk: int
    url: str
    to: str
    live: bool
    read: bool
    was_gone: bool
    first_seen: object
    gone: str = ""


@dataclass(slots=True)
class News:
    page: int
    lost: int
    gained: int
    after: int
    removed: int = 0
    redirected: int = 0
    menu_lost: int = 0
    menu_gained: int = 0
    raw: tuple = ()
    whole: tuple = ()
    clicks: int = 0
    level: str = Change.MINOR

    @property
    def before(self):
        return self.after - self.gained + self.lost

    @property
    def net(self):
        return self.lost - self.gained


@dataclass(slots=True)
class Sides:
    was: set = field(default_factory=set)
    now: set = field(default_factory=set)
    menu: set = field(default_factory=set)
    # not worth a word
    quiet: set = field(default_factory=set)


@dataclass
class Row:
    news: list
    kind: str = "one"

    @property
    def order(self):
        n = self.news[0]
        return (n.level != Change.IMPORTANT, n.net <= 0, -n.clicks if n.net > 0 else 0, -abs(n.net), -n.lost - n.gained, n.page)


class Compare:
    def __init__(self, run):
        self.run, self.own = run, run.competitor
        self.now, self.held = timezone.now(), set()
        self.since = Competitor.objects.values_list("links_compared", flat=True).get(pk=self.own.pk)
        self.links = PageLink.objects.filter(page__competitor=self.own)

    def run_all(self):
        self._pages()
        if not any(p.read for p in self.pages.values()):
            return []
        if self.since is None:
            # nothing to compare with
            write(self._save, [])
            return []
        self._hold()
        moved = [p.pk for p in self.pages.values() if bool(p.gone) != p.was_gone and p.pk not in self.held]
        changed = set(self.links.exclude(pending=0).exclude(page__in=self.held).order_by().values_list("target", flat=True).distinct())
        for n in range(0, len(moved), BATCH):
            changed.update(PageLink.objects.filter(page__in=moved[n:n + BATCH]).order_by().values_list("target", flat=True).distinct())
        rows = []
        if changed:
            self._targets(changed)
            self._context()
            rows = self._rows(self._news())
        return write(self._save, [self._change(n, row) for n, row in enumerate(rows, 1)])

    def _pages(self):
        found = self.own.pages.filter(is_file=False).values_list(
            "pk", "url", "last_redirect_to", "last_status", "removed_at", "links_read", "links_gone", "first_seen", "trouble")
        self.pages, reasons = {}, {}
        for pk, url, to, status, removed, read, gone, first_seen, trouble in found.iterator(chunk_size=2000):
            self.pages[pk] = Page(pk, url, to, status is not None and removed is None, read, gone, first_seen)
            if removed:
                reasons[pk] = REMOVED
            elif status in fetch.REDIRECT_CODES and trouble != "loop":
                reasons[pk] = REDIRECTED
        self.by_url = {p.url: p for p in self.pages.values()}
        for p in self.pages.values():
            end = self.by_url.get(p.to) if p.to else None
            p.gone = reasons.get(p.pk) or (REDIRECTED if end and end is not p and p.live else "")
        # one of several spellings stands for all
        self.spots = {}
        for p in sorted(self.pages.values(), key=lambda p: (bool(p.gone), not p.live, len(p.url), p.pk)):
            self.spots.setdefault(spot(p.url), p.pk)
        self.main = {p.pk: self.spots[spot(p.url)] for p in self.pages.values()}

    # nothing is lost while these last
    def _hold(self):
        for p in self.pages.values():
            end = self.by_url.get(p.to) if p.to and p.gone == REDIRECTED else None
            if end and not end.read and not end.live and not end.gone and end.first_seen > self.now - WAIT:
                self.held.add(p.pk)
        self.held |= self._shared()

    # maintenance pages and the like
    def _shared(self):
        last = Snapshot.objects.filter(page=OuterRef("page")).order_by("-fetched_at", "-id").values("pk")[:1]
        rows = Snapshot.objects.filter(page__competitor=self.own, page__removed_at=None, pk=Subquery(last))
        return {pk for pk, rest in rows.values_list("page", "rest").iterator(chunk_size=2000) if (rest or {}).get("same")}

    def _end(self, pk):
        seen = set()
        while pk not in seen:
            seen.add(pk)
            p = self.pages[pk]
            if p.gone != REDIRECTED or not p.to:
                break
            to = self.by_url.get(p.to)
            pk = to.pk if to else self.spots.get(spot(p.to), pk)
        return self.main[pk]

    def _targets(self, changed):
        rules, ends = self.own.scope_rules(), {}
        for pk, page, url, to, n in LinkTarget.objects.filter(competitor=self.own, internal=True).values_list(
                "pk", "page", "url", "redirect_to", "pages").iterator(chunk_size=5000):
            at = page if page in self.pages else self.spots.get(spot(url))
            if at is None and to:
                at = self.spots.get(spot(to))
            if at is not None:
                ends[pk] = (at, n)
        known = {}
        self.targets = {}
        wanted = set()
        for pk, (at, _) in ends.items():
            known[at] = known[at] if at in known else self._end(at)
            if pk in changed:
                wanted.add(known[at])
        self.sizes = Counter()
        for pk, (at, n) in ends.items():
            end = known[at]
            if end in wanted and self._watched(end, rules):
                self.targets.setdefault(end, []).append(pk)
                self.sizes[end] += n

    # new pages are told as new
    def _watched(self, pk, rules):
        p = self.pages[pk]
        return p.live and not p.gone and p.first_seen <= self.since and matches_scope(p.url, rules)

    def _context(self):
        new = Change.objects.filter(competitor=self.own, kind=Change.NEW_PAGE, detected_at__gt=self.since)
        for pk in new.values_list("page", flat=True):
            self.targets.pop(pk, None)
        # first read since, and not announced
        fresh = self.links.filter(pending=0, removed_at=None, first_seen__gt=self.since)
        self.fresh = {self.main[pk] for pk in fresh.order_by().values_list("page", flat=True).distinct()}
        edits = Change.objects.filter(competitor=self.own, kind=Change.UPDATED, field_stats__has_key="links").order_by()
        self.old = self.now - WINDOW
        often = (edits.filter(Q(sitewide_group=None) | Q(sitewide_group=""), detected_at__gt=self.old, check_run__lt=self.run.pk)
                 .values_list("page").annotate(n=Count("check_run", distinct=True)).filter(n__gte=NIGHTS))
        self.restless = {pk for pk, _ in often}
        by_itself = edits.filter(triage_label=Change.AUTOMATED, detected_at__gt=self.since)
        for page, ids in by_itself.values_list("page", "page_ids"):
            self.restless |= {page, *ids}
        from .check import sitewide_threshold
        self.least = sitewide_threshold(self.run.pages_checked)

    def _sides(self, ends):
        of = {target: end for end in ends for target in self.targets[end]}
        rows = (PageLink.objects.filter(target__in=list(of)).exclude(removed_at__isnull=False, pending=0).order_by()
                .values_list("target", "page", "removed_at", "pending", "place", "first_seen"))
        out = {end: Sides() for end in ends}
        for target, page, removed, pending, place, first_seen in rows.iterator(chunk_size=5000):
            end, p = of[target], self.pages.get(page)
            if p is None or self.main[page] == end:
                continue
            side, pk = out[end], self.main[page]
            held = page in self.held
            was = (removed is None and pending <= 0 or pending < 0) and not p.was_gone
            now = was if held else removed is None and not p.gone
            if was:
                side.was.add(pk)
            if now:
                side.now.add(pk)
            if was != now:
                if place == PageLink.NAV:
                    side.menu.add(pk)
                elif page in self.restless and not p.gone and not p.was_gone and (now or first_seen > self.old):
                    side.quiet.add(pk)
        return out

    def _differ(self, end, side):
        lost, gained = side.was - side.now, side.now - side.was
        lost -= side.quiet
        gained -= side.quiet
        used = set()
        for pk in list(lost):
            p = self.pages[pk]
            if p.gone != REDIRECTED:
                continue
            to = self._end(pk)
            # the page moved, its links with it
            if to == end or to not in used and to in side.now and (to in gained or to in self.fresh):
                used.add(to)
                lost.discard(pk)
                gained.discard(to)
        return lost, gained

    def _news(self):
        out, batch, room = [], [], ROWS
        for end in sorted(self.targets):
            batch.append(end)
            room -= self.sizes[end] + 1
            if room <= 0 or len(batch) >= BATCH:
                out += self._read(batch)
                batch, room = [], ROWS
        return self._weigh(out + (self._read(batch) if batch else []))

    def _read(self, ends):
        out = []
        for end, side in self._sides(ends).items():
            lost, gained = self._differ(end, side)
            if not lost and not gained:
                continue
            why = Counter(self.pages[pk].gone for pk in lost)
            whole = tuple(hash(frozenset(s | {end})) if s else 0 for s in (lost, gained))
            out.append(News(
                end, len(lost), len(gained), len(side.now), why[REMOVED], why[REDIRECTED], len(lost & side.menu),
                len(gained & side.menu), (hash(frozenset(lost)), hash(frozenset(gained))), whole))
        return out

    def _weigh(self, news):
        clicks = self._clicks([n.page for n in news if n.net > 0])
        for n in news:
            n.clicks = clicks.get(n.page, 0)
            n.level = severity.of_links(n.lost, n.gained, n.before, n.after, n.clicks)
        return news

    # Google clicks, last 28 known days
    def _clicks(self, pages):
        from moved.join import moves_of
        from tracker.analytics.dates import data_bounds
        from tracker.analytics.tracking import page_forms
        from tracker.models import GscPageDay

        through = data_bounds(self.own.site)[1] if pages and self.own.site.gsc_property else None
        out = Counter()
        if through is None:
            return out
        reach = moves_of(self.own.site).reach
        for n in range(0, len(pages), BATCH):
            names = {form: pk for pk in pages[n:n + BATCH] for form in reach(page_forms(self.pages[pk].url))}
            rows = GscPageDay.objects.filter(site=self.own.site, page__in=list(names), date__lte=through,
                                             date__gt=through - timedelta(days=CLICK_DAYS))
            for name, clicks in rows.order_by().values_list("page").annotate(Sum("clicks")):
                out[names[name]] += clicks
        return out

    def _rows(self, news):
        left, rows = {n.page: n for n in news}, []
        for name in ("raw", "whole"):
            alike = {}
            for n in left.values():
                alike.setdefault(getattr(n, name), []).append(n)
            for group in alike.values():
                if len(group) >= ALIKE:
                    rows.append(Row(group, "alike"))
                    for n in group:
                        del left[n.page]
        swaps = [n for n in left.values() if not n.net and n.lost < self.least]
        if len(swaps) >= SWAPS:
            rows.append(Row(swaps, "swap"))
            for n in swaps:
                del left[n.page]
        rows += [Row([n]) for n in left.values()]
        for row in rows:
            row.news.sort(key=lambda n: Row([n]).order)
        rows.sort(key=lambda row: row.order)
        if len(rows) > MOST + 1:
            rest = [n for row in rows[MOST:] for n in row.news]
            rows = [*rows[:MOST], Row(sorted(rest, key=lambda n: Row([n]).order), "rest")]
        return rows

    def _name(self, pk):
        parts = urlsplit(self.pages[pk].url)
        text = unquote(parts.path or "/") + ("?" + parts.query if parts.query else "")
        text = fetch.strip_controls(text)
        return text if len(text) <= 60 else text[:59].rstrip() + "\u2026"

    def _names(self, pks):
        named = [self._name(pk) for pk in pks[:NAMED]]
        more = len(pks) - len(named)
        if more:
            return "%s and %s more" % (", ".join(named), more)
        return " and ".join(filter(None, [", ".join(named[:-1]), named[-1]]))

    # home first, then short ones
    def _in_order(self, pks, menu=()):
        home = self.spots.get(spot(self.own.home_url))
        return sorted(pks, key=lambda pk: (pk != home, pk in menu, len(self.pages[pk].url), self.pages[pk].url))

    def _side(self, word, pks, menu, n):
        nav = menu >= self.least and 5 * menu >= 4 * n
        if nav or n >= MANY:
            return "%s %s%s pages, such as %s" % (
                word, "the menu or footer of " if nav else "", n, " and ".join(filter(None, [
                    ", ".join(self._name(pk) for pk in pks[:NAMED - 1]), self._name(pks[NAMED - 1])])))
        return ""

    @staticmethod
    def _why(n):
        said = []
        for count, one, many in ((n.removed, "was removed", "were removed"), (n.redirected, "redirects now", "redirect now")):
            if count:
                said.append("the page with the link %s" % one if n.lost == 1 else
                            "all of these pages %s" % many if count == n.lost else
                            "%s of these pages %s" % (count, one if count == 1 else many))
        return ", ".join(said)

    def _said(self, row, lost, gained):
        n, why = row.news[0], self._why(row.news[0])
        many = len(row.news) > 1
        if row.kind == "rest":
            up = sum(1 for x in row.news if x.net < 0)
            down = sum(1 for x in row.news if x.net > 0)
            text = "More pages with a change in internal links: %s have fewer, %s have more" % (down, up)
            return text + (", %s as many as before" % (len(row.news) - up - down) if up + down < len(row.news) else "")
        if row.kind == "swap":
            return "Other pages link to these now, as many as before"
        links = "Links" if many else "Link"
        text = ""
        if lost and not gained:
            text = self._side("%s removed from" % links, lost, n.menu_lost, n.lost)
        elif gained and not lost:
            text = self._side("%s added to" % links, gained, n.menu_gained, n.gained)
        if many and not text:
            sides = [("Lost the links on", lost), ("gained links on" if lost else "Gained links on", gained)]
            text = ", ".join("%s %s" % (word, self._names(pks)) for word, pks in sides if pks)
        elif not text:
            count = "%s internal link%s"
            text = "Lost " + count % (n.lost, "" if n.lost == 1 else "s") if lost else ""
            if gained:
                text = "%s, gained %s" % (text, n.gained) if lost else "Gained " + count % (n.gained, "" if n.gained == 1 else "s")
        text += "" if many else " (%s to %s)" % (n.before, n.after)
        text += ", %s" % why if why else ""
        return text + (". No other page links to it now" if not many and lost and not n.after else "")

    def _listed(self, end, lost, gained):
        rows, room = [], MAX_ROWS
        for sign, pks, other in (("-", lost, gained), ("+", gained, lost)):
            pks = pks[:max(MAX_ROWS // 2, MAX_ROWS - len(other))][:room]
            room -= len(pks)
            texts = {}
            found = PageLink.objects.filter(target__in=self.targets[end], page__in=pks).order_by("target")
            for pk, anchor, pending in found.values_list("page", "anchor", "pending"):
                texts[pk] = anchor if pending or not texts.get(pk) else texts[pk]
            for i, pk in enumerate(pks, 1):
                p = self.pages[pk]
                tail = {REMOVED: ", page removed", REDIRECTED: ", redirects now"}.get(p.gone if sign == "-" else "", "")
                text = "%s%s -> %s" % (texts.get(pk) or NO_TEXT["links"], tail, p.url)
                rows.append([sign, i if sign == "-" else None, i if sign == "+" else None, text])
        return rows

    def _counted(self, news):
        return [["-" if n.net > 0 else "+", i if n.net > 0 else None, None if n.net > 0 else i,
                 "%s -> %s" % ("%s to %s links" % (n.before, n.after) if n.net else "%s links, %s of them new" % (
                     n.after, n.gained), self.pages[n.page].url)]
                for i, n in enumerate(news[:MAX_ROWS], 1)]

    def _change(self, number, row):
        n, many = row.news[0], len(row.news) > 1
        lost, gained, diff = (), (), {}
        if row.kind in ("one", "alike"):
            side = self._sides([n.page])[n.page]
            lost, gained = (self._in_order(s, side.menu) for s in self._differ(n.page, side))
            diff["inbound"] = self._listed(n.page, lost, gained)
        if many:
            diff["linked"] = self._counted(row.news)
        level = Change.IMPORTANT if any(x.level == Change.IMPORTANT for x in row.news) else Change.MINOR
        stats = {"inbound": [-n.lost, n.gained]} if row.kind in ("one", "alike") else {}
        if many:
            stats["linked"] = [-sum(1 for x in row.news if x.net > 0), sum(1 for x in row.news if x.net <= 0)]
        return Change(
            competitor=self.own, page_id=n.page, check_run=self.run, kind=Change.LINKS, detected_at=self.run.finished or self.now,
            field_stats=stats, diff=diff, severity=level, triage_label=Change.MEANINGFUL,
            triage_summary=self._said(row, lost, gained)[:300],
            detail={"links": {"lost": n.lost, "gained": n.gained, "before": n.before, "after": n.after}} if not many else {},
            pages=len(row.news), page_ids=sorted(x.page for x in row.news) if many else [],
            sitewide_group="links-%s-%s" % (self.run.pk, number) if many else None)

    def _save(self, changes):
        mine = Competitor.objects.filter(pk=self.own.pk, links_compared=self.since)
        # another check was faster
        if not mine.update(links_compared=self.now):
            return []
        # read again meanwhile: next time
        done = MonitoredPage.objects.filter(competitor=self.own).exclude(last_checked__gt=self.now)
        for gone in (True, False):
            pks = [p.pk for p in self.pages.values() if bool(p.gone) is gone and p.was_gone is not gone and p.pk not in self.held]
            for n in range(0, len(pks), BATCH):
                MonitoredPage.objects.filter(pk__in=pks[n:n + BATCH]).update(links_gone=gone)
        PageLink.objects.filter(page__in=done.exclude(pk__in=self.held)).exclude(pending=0).update(pending=0)
        for change in changes:
            change.save(force_insert=True)
        return changes


def after_run(run):
    if not run.competitor.is_own_site or running_runs(competitor=run.competitor).exists():
        return []
    return Compare(run).run_all()

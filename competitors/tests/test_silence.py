import hashlib
import math
import os
import random
import re
from collections import Counter, namedtuple
from datetime import timedelta
from unittest import mock

import requests
from django.contrib.auth.models import User
from django.db import transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from competitors.check import Checker
from competitors.models import Change, Competitor
from tracker.models import Site
from tracker.notify import page_alerts
from tracker.notify.models import PageAlert, PageAlertItem
from tracker.tests.test_page_alerts import APP, own_lock

from .helpers import HTML, FakeSite, html, public_dns

D = "example.com"
SITES, NIGHTS, REST = (8, 25, 25, 40, 40, 150), 30, 21
SAID = {"A": ("Account suspended", "This account has been suspended"), "B": ("Log in", "Please log in to go on")}
WORDS = "apple river stone cloud amber maple violet copper silver meadow harbor lantern".split()
# words: "A", "B" or a number of its own text, status 0 is no answer
State = namedtuple("State", "words hidden away status")


# what the site really shows
class World:
    def __init__(self, dice, size=None):
        self.dice, self.night, size = dice, 0, size or dice.choice(SITES)
        self.paths = ["/"] + ["/p%03d" % i for i in range(1, size)]
        self.sizes = [max(1, n) for n in (1, 1, 2, 3, size // 8, size // 4, size // 3, size // 2, 3 * size // 4, size)]
        self.own = {p: [0, False, False] for p in self.paths}
        self.wall, self.over, self.next_up = {}, {}, None
        # weeks without news between the events
        self.calm = dice.random() < 0.4
        self.nights = 3 * REST if self.calm else NIGHTS
        self.etag = dice.random() < 0.5
        # a login page hides itself, a shell keeps the head
        self.keeps, self.hides = dice.random() < 0.5, {"A": dice.random() < 0.3, "B": False}
        self.tempo = dice.choice(((0, 0, 0, 1), (0, 1), (0, 1, 2), (1, 2, 4)))
        self.share = dice.choice((0, 0, 0, 0.1, 0.3, 0.6))
        self.events = dice.sample((self.fall, self.heal, self.head, self.bad, self.outage, self.edit), dice.randint(2, 6))

    def some(self):
        return ["/"] if self.dice.random() < 0.12 else self.dice.sample(self.paths, self.dice.choice(self.sizes))

    def fall(self):
        text = self.dice.choice("AAAB")
        self.wall.update(dict.fromkeys(self.some(), text))

    def heal(self):
        for p in self.dice.choice((self.paths, self.some())):
            self.wall.pop(p, None)

    def head(self):
        place, value = self.dice.choice((1, 1, 2)), self.dice.random() < 0.6
        for p in self.some():
            self.own[p][place] = value

    def bad(self):
        kind, until = self.dice.choice((404, 500, 0)), self.night + self.dice.choice((1, 1, 2, 3, 4, 6, 12))
        self.over.update({p: (kind, until) for p in self.some()})

    def outage(self):
        kind, nights = self.dice.choice(("A", "A", "B", 404, 500, 0, 0, 0)), self.dice.randint(1, 3)
        hit = self.paths if self.dice.random() < 0.6 else self.dice.sample(self.paths, 3 * len(self.paths) // 5)
        self.over.update({p: (kind, self.night + nights) for p in hit})
        # it often goes on, with home or in another way
        if self.dice.random() < 0.6:
            more = self.dice.choice((hit, ["/", *hit], self.paths))
            self.next_up = (self.night + nights, self.dice.choice((404, 500, 0, 0, 0)), more)

    def edit(self):
        for p in self.some():
            self.own[p][0] += 1

    def next(self):
        self.night += 1
        self.over = {p: x for p, x in self.over.items() if x[1] > self.night}
        if self.next_up and self.next_up[0] == self.night:
            _, kind, hit = self.next_up
            self.next_up = None
            self.over.update({p: (kind, self.night + self.dice.randint(1, 5)) for p in hit})
        if self.share and not self.calm:
            self.wall = {p: "A" for p in self.paths if self.dice.random() < self.share}
        day = self.night % REST
        if self.calm and day == 3 and self.dice.random() < 0.8:
            self.wall.clear()
        for _ in range(self.dice.choice(self.tempo) if not self.calm else day == 1 and self.dice.randint(1, 2)):
            self.dice.choice(self.events)()

    def state(self, p):
        kind = self.over.get(p, (self.wall.get(p),))[0]
        if isinstance(kind, int):
            return State(None, False, False, kind)
        words, hidden, away = self.own[p]
        if kind and not self.keeps:
            hidden, away = False, False
        return State(kind or words, hidden or bool(kind) and self.hides[kind], away, 200)

    def answer(self, p):
        s = self.state(p)
        if s.status != 200:
            return [requests.Timeout()] if s.status == 0 else (s.status, HTML, "")
        i = self.paths.index(p)
        title, text = SAID.get(s.words) or ("Page %d" % i, "Page %d is about the %s" % (i, WORDS[s.words % len(WORDS)]))
        head = '<meta name="robots" content="noindex">' * s.hidden
        head += '<link rel="canonical" href="https://%s/elsewhere">' % D if s.away else ""
        body = html(title=title, head=head, body="<main><h1>%s</h1><p>%s</p></main>" % (title, text))
        if not self.etag:
            return body
        mark = '"%s"' % hashlib.md5(body.encode()).hexdigest()
        return lambda request: ((304, {}, "") if request.headers.get("If-None-Match") == mark
                                else (200, dict(HTML, ETag=mark), body))


# {night: (first page, last page, what they show)}
class Planned(World):
    def __init__(self, dice, plan):
        super().__init__(dice, 12)
        self.plan, self.nights, self.etag, self.keeps, self.hides = plan, max(plan) + 2, False, True, {"A": False, "B": False}

    def next(self):
        self.night += 1
        if self.night in self.plan:
            first, last, kind = self.plan[self.night]
            self.over = {p: (kind, 99) for p in self.paths[first:last]} if kind is not None else {}


# knows the truth, reads only rows and alerts
class Oracle:
    def __init__(self, world):
        self.world, self.wrong, self.paths = world, [], world.paths
        self.seen = {p: world.state(p) for p in self.paths}
        self.own = dict(self.seen)
        # the night its own text came back
        self.since = dict.fromkeys(self.paths, 0)
        # pages by row, and the bad site as told last
        self.on_row, self.site = {}, None
        # shown before the shared text
        self.before, self.shown = dict(self.seen), dict(self.seen)
        self.been = {"A": set(), "B": set()}
        # told as a group, and the last text that was not
        self.group, self.mine = {"A": set(), "B": set()}, dict(self.seen)
        self.dark, self.told_dark, self.late = Counter(), set(), {}
        # texts of a row, and nights told per text
        self.about, self.heard, self.patient = {}, {"A": {}, "B": {}}, set()

    def say(self, *what):
        self.wrong.append((self.world.night, *what))

    def on(self, states, text):
        return sum(1 for s in states.values() if s.words == text)

    def covered(self, row, now):
        if row.pages == 1:
            return {self.path[row.page_id]}
        if row.page_ids:
            return {self.path[pk] for pk in row.page_ids}
        return {p for p in self.paths if SAID.get(now[p].words, ("",))[0] == row.detail.get("same")}

    def judge(self, run, path, checked, alerts, today):
        self.path = path
        now = {p: self.world.state(p) for p in self.paths}
        rows = list(run.changes.all())
        told = {}
        for row in rows:
            pages = self.on_row[row.pk] = self.covered(row, now)
            if len(pages) != row.pages:
                self.say("wrong count", row.triage_summary, row.pages, len(pages))
            for p in pages:
                if p in told:
                    self.say("told twice", p, row.triage_summary, told[p].triage_summary)
                told[p] = row
                if "same" in row.detail and now[p].words in self.group:
                    self.group[now[p].words].add(p)
                if not self.happened(row, p, now[p]):
                    self.say("did not happen", p, row.kind, row.triage_summary, self.seen[p], now[p])
            self.about[row.pk] = {s.words for p in pages for s in (now[p], self.shown[p]) if s.words in self.been}
            if self.may_wait(row, pages):
                self.patient.add(row.pk)
        after = {p: now[p] if p in checked or p in told and now[p].status in (404, 500) else self.seen[p] for p in self.paths}
        at_once = {}
        for p in self.paths:
            # nights without an answer that counts
            self.dark[p] = 0 if p in checked or p in told and now[p].status else self.dark[p] + 1
            why = self.lost(p, now[p], after, run.pages_checked)
            if why and p not in told and not (run.note and p not in checked):
                self.say("silent", why, p, self.seen[p], now[p], run.note)
            if why and p in told and (p == "/" or "hidden" in why or "sent" in why):
                at_once[p] = told[p]
            if now[p].status == 200 and p not in checked and not run.note:
                self.say("not read", p)
            if p in told and now[p].status == 0:
                self.told_dark.add(p)
            if p in checked or p in told and now[p].status:
                self.told_dark.discard(p)
        self.alerts(rows, alerts, today)
        for p, row in at_once.items():
            if row.pk not in self.patient and not PageAlertItem.objects.filter(change=row, alert__run=run).exists():
                self.say("not told at once", p, row.triage_summary)
        # did it answer, as far as nobody was told
        bad = {p: now[p].status for p in self.paths
               if now[p].status != 200 == self.seen[p].status and p not in told and p not in self.told_dark}
        if bad and run.note and not self.noted and not any(a.unread for a in alerts):
            self.say("no alert for the note", run.note)
        self.noted = run.note
        self.whole(run, bad, checked, alerts)
        for p in checked:
            if self.shown[p].words in self.been and now[p].words not in self.been:
                self.since[p] = self.world.night
            if now[p].words != self.shown[p].words:
                self.before[p] = self.shown[p]
            s = self.seen[p] = self.shown[p] = now[p]
            if p not in self.group.get(s.words, ()):
                self.mine[p] = s
            if s.words in self.been:
                self.been[s.words].add(p)
            elif s.status == 200:
                self.own[p] = s
        for p, row in told.items():
            if now[p].status in (404, 500):
                self.seen[p] = now[p]

    # a text told in three alerts lately
    def may_wait(self, row, pages):
        if "/" in pages or 2 * len(pages) > len(self.paths) or row.kind != Change.UPDATED:
            return False
        for text in self.about[row.pk]:
            lately = {pk: n for pk, (night, n) in self.heard[text].items() if self.world.night - night < 28}
            most = max(lately.values(), default=0)
            if len(lately) >= 3 and len(pages) < max(2 * most, most + 5):
                return True
        return False

    def lost(self, p, s, after, read):
        was = self.seen[p]
        if s.status == 0:
            return "no answer" if was.status == 200 and self.dark[p] >= 3 and p not in self.told_dark else ""
        if s.status != 200:
            return "broken" if was.status == 200 or s.status == 404 != was.status else ""
        if s.words not in self.been:
            # back to what it was is no news
            old = self.own[p]
            return "hidden" if s.hidden and not old.hidden else "sent away" if s.away and not old.away else ""
        shown = self.shown[p]
        # back to its last own copy
        if p in self.group.get(shown.words, ()) and self.mine[p] == s:
            return ""
        if s.hidden and not shown.hidden:
            return "hidden"
        if s.away and not shown.away:
            return "sent away"
        if shown.words == s.words:
            return ""
        if p not in self.been[s.words]:
            return "lost its text"
        if shown.words not in self.been:
            if p == "/":
                return "home lost its text"
            if self.world.night - self.since[p] >= 3:
                return "good for three days and lost"
        elif self.before[p] == s:
            return ""
        before, tonight = self.on(self.seen, s.words), self.on(after, s.words)
        least = max(3, min(10, math.ceil(0.2 * read)))
        return "" if tonight < 1.5 * before or tonight - before < least else "outbreak"

    def happened(self, row, p, s):
        was, shown = self.seen[p], self.shown[p]
        # off a shared page it is compared with its own words
        off = shown.words != s.words and p in self.group.get(shown.words, ()) and p not in self.group.get(s.words, ())
        base = self.mine[p] if off else shown
        if "noindex added" in row.triage_summary and (base.hidden or not s.hidden):
            return False
        if row.kind == Change.REMOVED:
            return s.status == 404 != was.status
        if row.kind == Change.STATUS_CHANGE:
            return self.dark[p] >= 2 and not self.seen[p] == s if s.status == 0 else s.status != was.status or p in self.told_dark
        if row.kind != Change.UPDATED or s.status != 200:
            return False
        if "same" in row.detail:
            return s != was and SAID.get(s.words, ("",))[0] == row.detail["same"]
        return s != base

    # half of it does not answer
    def whole(self, run, bad, checked, alerts):
        n, home, kinds = len(bad), "/" not in checked, set(bad.values())
        if n > 1 and 2 * n >= len(self.paths) and not alerts:
            if not self.site:
                self.say("bad site, no alert", n, run.note)
            elif n >= 1.5 * self.site["n"]:
                self.say("many more, no alert", n, self.site, run.note)
            elif "/" in bad and not self.site["home"]:
                self.say("home joined, no alert", n, self.site, run.note)
            elif not kinds & self.site["kinds"]:
                self.say("another kind, no alert", kinds, self.site, run.note)
        for a in alerts:
            if a.unread:
                if self.site and self.site["bad"] == bad and self.site["steady"]:
                    self.say("told again", a.title, run.note)
                said = re.search(r"(\d+) of \d+ pages", a.title)
                self.site = {"n": int(said[1]) if said else len(self.paths), "home": home, "kinds": kinds, "bad": bad, "steady": True}
        if self.site and not run.note:
            self.site["steady"] = False
        if 4 * n < len(self.paths):
            self.site = None

    def alerts(self, rows, alerts, today):
        if len(alerts) > 1:
            self.say("%d alerts" % len(alerts), [a.title for a in alerts])
        for a in alerts:
            pages = set().union(*(self.on_row[pk] for pk in a.items.values_list("change", flat=True)))
            if sum(a.counts[k] for k in ("critical", "important", "minor")) != len(pages):
                self.say("counted wrong", a.title, a.counts, len(pages))
            for pk in a.items.values_list("change", flat=True):
                for text in self.about.get(pk, ()):
                    _, n = self.heard[text].get(a.pk, (0, 0))
                    self.heard[text][a.pk] = self.world.night, max(n, len(self.on_row[pk]))
        self.late.update({r.pk: (today, r) for r in rows if r.severity != Change.MINOR})
        told = set(PageAlertItem.objects.filter(change__in=list(self.late)).values_list("change", flat=True))
        for pk, (day, row) in list(self.late.items()):
            if pk in told:
                del self.late[pk]
            elif today - day >= timedelta(days=7) or pk not in self.patient and (
                    row.severity == Change.CRITICAL or today - day >= timedelta(days=3)):
                self.say("no alert", row.severity, row.triage_summary, row.detail)
                del self.late[pk]

    noted = ""


def hunt(seed, make=World):
    dice = random.Random(seed)
    world, now = make(dice), timezone.now()
    site = Site.objects.create(name="Mine", domain=D)
    comp = Competitor.objects.create(site=site, name="Mine", domain=D, is_own_site=True)
    fake, oracle = FakeSite(D), Oracle(world)
    for night in range(world.nights + 1):
        if night:
            world.next()
        now += timedelta(days=1)
        fake.pages = {p: world.answer(p) for p in world.paths}
        fetcher, _, _ = fake.fetcher(delay=0)
        with mock.patch("django.utils.timezone.now", return_value=now):
            run = Checker(comp, fetcher=fetcher).execute()
        with mock.patch("django.utils.timezone.now", return_value=now + timedelta(hours=6)):
            page_alerts.run(site)
        if not night:
            continue
        pages = {p.pk: p for p in comp.pages.filter(is_file=False)}
        path = {pk: p.url.removeprefix("https://" + D) for pk, p in pages.items()}
        checked = {path[pk] for pk, p in pages.items() if p.last_checked == now and p.last_status == 200}
        oracle.judge(run, path, checked, list(PageAlert.objects.filter(run=run)), now)
    return oracle.wrong


@override_settings(DEEPSEEK_API_KEY="", **APP)
class SilenceTests(TestCase):
    def setUp(self):
        User.objects.create_user("tester", email="t@example.com", password="pw-test-123", is_staff=True)
        for patch in (public_dns(), own_lock(), mock.patch("competitors.links.Asker.run", return_value=0)):
            patch.start()
            self.addCleanup(patch.stop)

    def sees(self, plan, fault):
        def make(dice):
            return Planned(dice, plan)
        self.assertEqual(hunt(0, make), [])
        Site.objects.all().delete()
        with fault:
            return {w[1:3] for w in hunt(0, make)}

    def test_it_sees_a_page_that_breaks_again(self):
        plan = {1: (0, 12, "A"), 2: (0, 12, None), 9: (4, 6, "A")}
        self.assertEqual(self.sees(plan, mock.patch("competitors.check.OWN_FOR", timedelta(days=99))),
                         {("silent", "good for three days and lost")})

    def test_it_sees_a_site_that_gets_worse(self):
        plan = {1: (1, 7, 0), 3: (0, 12, 404), 6: (0, 12, 500)}
        seen = self.sees(plan, mock.patch("tracker.notify.page_alerts._worse", return_value=False))
        self.assertEqual({what for what, _ in seen}, {"many more, no alert"})

    def test_nothing_is_missed(self):
        first, last = map(int, os.environ.get("SILENCE_SEEDS", "0-6").split("-"))
        found, kinds = [], Counter()
        for seed in range(first, last):
            with transaction.atomic():
                wrong = hunt(seed)
                transaction.set_rollback(True)
            kinds.update(" ".join(map(str, w[1:3])) if w[1] == "silent" else w[1] for w in wrong)
            found += [(seed, *w) for w in wrong[:1]]
        self.assertEqual(found, [], "\n%s\n%s" % ("\n".join(map(str, found[:20])), kinds))

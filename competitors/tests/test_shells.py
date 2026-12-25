import hashlib
import random
from datetime import timedelta
from unittest import mock

from django.core import mail
from django.db.models import Sum
from django.test import TestCase, override_settings
from django.utils import timezone

from competitors.models import Change, MonitoredPage, PageLink
from tracker.notify import page_alerts
from tracker.notify.models import PageAlert, PageAlertItem
from tracker.notify.render import plural
from tracker.tests.test_page_alert_chain import APP, Chain, D
from tracker.tests.test_page_alert_chain import page as linked

from .helpers import HTML, html
from .test_capture import page
from .test_trouble import Days

NOINDEX = '<meta name="robots" content="noindex">'
ALL = range(80)


# a JavaScript site: the words are the same everywhere
def shell(i, head="", canonical=None, about=None, text="Loading"):
    canonical = '<link rel="canonical" href="%s">' % (canonical or "https://example.com/p%03d" % i)
    body = "<main><div id=\"app\"></div><p>%s</p></main>" % text
    return html(title="Acme", description=about or "About %d" % i, body=body, head=canonical + head)


class ShellTests(Days):
    def setUp(self):
        super().setUp()
        self.site_of(80)
        self.put(page("Home", "Home text"), "/")
        self.day()

    def path(self, i):
        return "/p%03d" % i

    def relaunch(self, pages=ALL, **kw):
        for i in pages:
            self.put(shell(i, **kw), self.path(i))

    # pages told, and their rows
    def day_told(self):
        run = self.day()
        self.assertEqual(run.note, "")
        return run.changes.aggregate(n=Sum("pages"))["n"] or 0, list(run.changes.all())

    def test_the_first_row_says_only_what_is_true(self):
        self.relaunch()
        n, (change,) = self.day_told()
        self.assertEqual((n, change.severity), (80, Change.CRITICAL))
        self.assertEqual(change.triage_summary, '80 of 81 pages now show the same content: "Acme"')
        self.assertEqual([self.day_told()[0] for _ in range(3)], [0, 0, 0])

    def test_a_relaunch_that_hides_some_pages(self):
        self.relaunch(range(50))
        self.relaunch(range(50, 80), head=NOINDEX)
        n, rows = self.day_told()
        self.assertEqual((n, len(rows)), (80, 2))
        (hidden,) = [c for c in rows if "noindex" in c.triage_summary]
        ids = MonitoredPage.objects.filter(url__in=[self.url(self.path(i)) for i in range(50, 80)]).values_list("pk", flat=True)
        self.assertEqual((hidden.pages, sorted(hidden.page_ids), hidden.severity), (30, sorted(ids), Change.CRITICAL))
        self.assertEqual(self.day_told()[0], 0)

    def test_later_edits_are_told(self):
        self.relaunch()
        self.day()
        self.day()
        for n in (1, 30, 80):
            self.relaunch(range(n), head=NOINDEX)
            told, rows = self.day_told()
            self.assertEqual((told, {c.severity for c in rows}), (n, {Change.CRITICAL}), n)
            self.assertTrue(all("noindex added" in c.triage_summary for c in rows))
            self.assertEqual(self.day_told()[0], 0)
            self.relaunch()
            self.assertEqual(self.day_told()[0], n)
        for kw, level in (({"canonical": "https://example.com/"}, Change.CRITICAL), ({"about": "New words"}, Change.IMPORTANT),
                          ({"head": '<link rel="alternate" hreflang="de" href="https://example.com/de">'}, Change.IMPORTANT),
                          ({"head": '<script type="application/ld+json">{"@type": "FAQPage", "name": "Q"}</script>'}, Change.MINOR)):
            self.relaunch(**kw)
            told, rows = self.day_told()
            self.assertEqual((told, {c.severity for c in rows}), (80, {level}), kw)
            self.relaunch()
            self.day()
        self.assertEqual(self.day_told()[0], 0)

    def test_edits_on_the_very_next_night(self):
        self.relaunch()
        self.day()
        self.relaunch(range(30), head=NOINDEX)
        self.assertEqual(self.day_told()[0], 30)

    def test_status_and_redirect(self):
        self.relaunch()
        self.day()
        self.put((404, HTML, ""), "/p001")
        self.put((500, HTML, ""), "/p002")
        self.put((301, {"Location": "/p009"}, ""), "/p003")
        self.told(self.day(), "/p001", "/p002", "/p003")

    # new words and a new rule in one night
    def test_words_and_rules_together(self):
        self.relaunch()
        self.day()
        self.relaunch(range(30), text="Please wait", head=NOINDEX)
        self.relaunch(range(30, 80), text="Please wait")
        n, rows = self.day_told()
        self.assertEqual((n, {c.severity for c in rows}), (30, {Change.CRITICAL}))
        self.relaunch(text="One moment", head=NOINDEX)
        self.assertEqual(self.day_told()[0], 50)
        self.relaunch(text="Loading", head=NOINDEX, about="New words")
        n, rows = self.day_told()
        self.assertEqual((n, {c.severity for c in rows}), (80, {Change.IMPORTANT}))
        self.assertEqual({tuple(c.field_stats) for c in rows}, {("meta_description",)})

    def test_one_page_gets_its_own_words(self):
        self.relaunch()
        self.day()
        self.put(page("P5", "Own words"), "/p005")
        self.told(self.day(), "/p005")
        self.assertEqual(self.day_told()[0], 0)

    # each night the text names the day
    def test_maintenance_that_names_the_day(self):
        good, rows = dict(self.fake.pages), []
        for name in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"):
            for path in good:
                self.fake.pages[path] = page("Maintenance", "We are back on %s." % name)
            rows += self.day_told()[1]
        self.assertEqual([c.pages for c in rows], [81])
        self.fake.pages = good
        self.assertEqual(self.day_told()[0], 0)

    # each night tells only the new ones
    def test_a_login_wall_on_some_pages(self):
        good, dice, seen, back = dict(self.fake.pages), random.Random(4), set(), {}
        for first, share in ((0, 0.3), (9, 0.6)):
            with self.subTest(share):
                last = set()
                for night in range(first, first + 8):
                    wall = {p for p in good if dice.random() < share}
                    self.fake.pages = {p: page("Log in", "Log in to go on") if p in wall else body for p, body in good.items()}
                    n, rows = self.day_told()
                    # chance alone may let it grow by half
                    grew = len(wall) >= 1.5 * len(last) and len(wall) - len(last) >= 10
                    # good for three nights and lost
                    new = {p for p in wall - last if grew or p not in seen or night - back[p] >= 3}
                    self.assertEqual((n, len(rows)), (len(new), int(bool(new))), night)
                    back.update(dict.fromkeys(last - wall, night))
                    seen, last = seen | wall, wall
                back.update(dict.fromkeys(last, night + 1))
                self.fake.pages = good
                self.assertEqual(self.day_told()[0], 0)

    def test_from_some_pages_to_all(self):
        some = dict(self.fake.pages)
        self.fake.pages = {p: page("Log in", "Log in") if i < 20 else body for i, (p, body) in enumerate(some.items())}
        levels = [c.severity for c in self.day_told()[1]]
        self.fake.pages = dict.fromkeys(some, page("Log in", "Log in"))
        for _ in range(3):
            levels += [c.severity for c in self.day_told()[1]]
        self.assertEqual(levels, [Change.IMPORTANT, Change.CRITICAL])

    # one night leaves them, a new site replaces them
    def test_links_of_such_pages(self):
        for i in ALL:
            self.put(page("P%d" % i, "Text %d" % i, extra='<a href="/p001">One</a>'), self.path(i))
        self.day()
        live = PageLink.objects.filter(removed_at__isnull=True)
        n, good = live.count(), dict(self.fake.pages)
        self.relaunch()
        self.day()
        self.assertEqual(live.count(), n)
        self.fake.pages = dict(good)
        self.assertEqual((self.day_told()[0], live.count()), (0, n))
        self.relaunch()
        self.now += timedelta(days=9)
        self.day()
        self.day()
        self.assertEqual(live.count(), 0)
        self.fake.pages = dict(good)
        self.assertEqual((self.day_told()[0], live.count()), (0, n))


# a shared page that others already show
class JoinTests(Days):
    WALL = page("Shop", "Out of stock", extra='<a href="/p000">Back</a>')

    def answer(self, body):
        mark = '"%s"' % hashlib.md5(body.encode()).hexdigest()

        def send(request):
            if request.headers.get("If-None-Match") == mark:
                return 304, {}, ""
            return 200, dict(HTML, ETag=mark), body
        return send if self.etag else body

    def begin(self, n, first, etag=False):
        MonitoredPage.objects.all().delete()
        Change.objects.all().delete()
        self.etag = etag
        self.own = {"/p%03d" % i: self.answer(page("P%d" % i, "Text %d" % i)) for i in range(n)}
        self.fake.pages = dict(self.own)
        self.day()
        self.wall(range(first))
        (change,) = self.day().changes.all()
        self.assertEqual((change.pages, change.triage_summary),
                         (first, '%d of %d pages now show the same content: "Shop"' % (first, n)))
        self.assertEqual([self.day().changes.count() for _ in range(2)], [0, 0])
        self.now += timedelta(days=6)
        self.assertEqual(self.day().changes.count(), 0)

    def wall(self, numbers):
        for i in numbers:
            self.fake.pages["/p%03d" % i] = self.answer(self.WALL)

    def back(self, numbers):
        for i in numbers:
            self.fake.pages["/p%03d" % i] = self.own["/p%03d" % i]

    def joined(self, numbers, so_far, level=Change.IMPORTANT, also=""):
        (change,) = self.day().changes.all()
        ids = MonitoredPage.objects.filter(url__in=[self.url("/p%03d" % i) for i in numbers]).values_list("pk", flat=True)
        n = len(numbers)
        said = '%d more page%s the same content: "Shop" (%d so far)' % (n, " now shows" if n == 1 else "s now show", so_far) + also
        self.assertEqual((change.pages, sorted(change.page_ids), change.severity, change.triage_summary),
                         (n, sorted(ids), level, said))
        self.assertEqual(self.day().changes.count(), 0)
        return change

    def test_many_join_after_ten_nights(self):
        for etag in (False, True):
            with self.subTest(etag=etag):
                self.begin(500, 20, etag)
                first = Change.objects.get(detail__has_key="same")
                self.wall(range(20, 220))
                self.joined(range(20, 220), 220)
                first.refresh_from_db()
                self.assertEqual((first.pages, len(first.page_ids)), (20, 20))

    def test_a_few_join(self):
        for etag in (False, True):
            with self.subTest(etag=etag):
                self.begin(100, 20, etag)
                self.wall(range(20, 48))
                self.joined(range(20, 48), 48)
                self.wall([60])
                self.joined([60], 49)
                self.wall([*range(48, 60), *range(61, 100)])
                self.joined([*range(48, 60), *range(61, 100)], 100, Change.CRITICAL)

    def test_joining_and_hidden(self):
        self.begin(100, 20)
        self.wall([30, 31])
        self.fake.pages["/p032"] = self.WALL.replace("</head>", NOINDEX + "</head>")
        rows = {c.pages: c for c in self.day().changes.all()}
        self.assertEqual({n: c.severity for n, c in rows.items()}, {2: Change.IMPORTANT, 1: Change.CRITICAL})
        self.assertIn("noindex added", rows[1].triage_summary)
        self.assertEqual(self.day().changes.count(), 0)

    # the group keeps its size, five go for some days
    def test_in_and_out(self):
        for etag in (False, True):
            with self.subTest(etag=etag):
                self.begin(100, 20, etag)
                for days in (0, 1, 2, 11, 40):
                    self.back(range(5))
                    self.assertEqual(self.day().changes.count(), 0)
                    self.now += timedelta(days=days)
                    self.wall(range(5))
                    if days < 2:
                        self.assertEqual(self.day().changes.count(), 0, days)
                    else:
                        self.joined(range(5), 20)

    # time counts, not checks or edits
    def test_many_checks_in_one_day(self):
        self.begin(100, 20)
        self.back(range(5))
        for i in range(7):
            self.now -= timedelta(hours=20)
            self.fake.pages["/p004"] = page("P4", "Edit %d" % i)
            self.told(self.day(), "/p004")
        self.wall(range(5))
        self.assertEqual(self.day().changes.count(), 0)

    def test_many_are_lost_again(self):
        for days, head in ((2, ""), (19, NOINDEX)):
            with self.subTest(days):
                self.begin(200, 119)
                self.back(range(40))
                self.assertEqual(self.day().changes.count(), 0)
                self.now += timedelta(days=days)
                for i in range(40):
                    self.fake.pages["/p%03d" % i] = self.WALL.replace("</head>", head + "</head>")
                self.joined(range(40), 119, *((Change.CRITICAL, ", now hidden from Google (noindex added)") if head else ()))

    # over, and it happens again
    def test_a_second_outage(self):
        for n, first, etag in ((100, 100, False), (100, 100, True), (100, 60, False)):
            self.begin(n, first, etag)
            level = Change.CRITICAL
            for days in (0, 1, 7, 12, 30):
                with self.subTest(first=first, etag=etag, days=days):
                    self.back(range(first))
                    self.assertEqual(self.day().changes.count(), 0)
                    self.now += timedelta(days=days)
                    self.wall(range(first))
                    (change,) = self.day().changes.all()
                    self.assertEqual((change.pages, change.severity, change.triage_summary),
                                     (first, level, '%d of %d pages now show the same content: "Shop"' % (first, n)))
                    self.assertEqual(self.day().changes.count(), 0)

    def test_a_group_that_grows_again(self):
        self.begin(300, 20)
        self.wall(range(20, 220))
        self.joined(range(20, 220), 220, Change.CRITICAL)
        self.back(range(20, 220))
        self.assertEqual(self.day().changes.count(), 0)
        self.wall(range(20, 220))
        self.joined(range(20, 220), 220, Change.CRITICAL)

    # a page added after the whole site was on it
    def test_a_page_that_never_was_there(self):
        self.begin(30, 30)
        self.back(range(30))
        self.day()
        self.fake.pages["/p030"] = page("P30", "Text 30")
        self.assertEqual(self.day().changes.get().kind, Change.NEW_PAGE)
        self.fake.pages["/p030"] = self.WALL
        (change,) = self.day().changes.all()
        self.assertEqual((change.pages, change.triage_summary), (1, '1 of 31 pages now shows the same content: "Shop"'))

    # left by way of an error
    def test_after_an_error_it_is_on_its_own(self):
        self.begin(60, 20)
        for answer in ((404, HTML, ""), (500, HTML, "")):
            with self.subTest(answer[0]):
                self.put(answer, "/p003")
                self.told(self.day(), "/p003")
                self.put(page("P3", "Words %s" % answer[0], head=NOINDEX), "/p003")
                self.told(self.day(), "/p003")
                self.put(page("P3", "Other words %s" % answer[0], head=NOINDEX), "/p003")
                (change,) = self.day().changes.all()
                self.assertNotIn("noindex", change.triage_summary)

    def test_after_a_redirect_it_is_on_its_own(self):
        self.begin(60, 20)
        self.put((301, {"Location": "/moved"}, ""), "/p003")
        for n, words in enumerate(("First words", "Other words")):
            self.fake.pages["/moved"] = page("Moved", words, head=NOINDEX)
            change = self.day().changes.get(page__url=self.url("/p003"))
            self.assertEqual("noindex" in change.triage_summary, n == 0, change.triage_summary)
        self.assertEqual(self.day().changes.count(), 0)

    def test_an_error_and_then_the_shared_page(self):
        self.begin(60, 60)
        self.back(range(60))
        self.day()
        self.put((500, HTML, ""), *["/p%03d" % i for i in range(20, 60)])
        self.assertEqual(self.day().changes.count(), 40)
        self.wall(range(60))
        (change,) = self.day().changes.all()
        self.assertEqual((change.pages, change.severity), (60, Change.CRITICAL))
        # one of them alone still works again
        self.put((404, HTML, ""), "/p007")
        self.told(self.day(), "/p007")
        self.back([7])
        self.told(self.day(), "/p007")
        self.put((404, HTML, ""), "/p007")
        self.told(self.day(), "/p007")
        self.wall([7])
        self.assertIn("Works again", self.day().changes.get().triage_summary)

    # it comes back with a new rule
    def test_in_again_and_hidden(self):
        self.begin(100, 20)
        hidden = self.WALL.replace("</head>", NOINDEX + "</head>")
        for _ in range(2):
            self.back([3])
            self.assertEqual(self.day().changes.count(), 0)
            self.fake.pages["/p003"] = hidden
            self.assertEqual(self.day().changes.get().severity, Change.CRITICAL)
            self.assertEqual(self.day().changes.count(), 0)

    def test_an_edit_while_it_was_away(self):
        self.begin(100, 20, True)
        self.fake.pages["/p003"] = self.answer(page("P3", "New words"))
        self.told(self.day(), "/p003")
        self.fake.pages["/p003"] = self.answer(page("P3", "Newer words"))
        self.told(self.day(), "/p003")
        self.wall([3])
        self.assertEqual(self.day().changes.count(), 0)

    def test_the_first_night_leaves_the_links(self):
        for i in range(60):
            self.put(page("P%d" % i, "Text %d" % i, extra='<a href="/p001">One</a>'), "/p%03d" % i)
        for etag in (False, True):
            with self.subTest(etag=etag):
                self.etag = etag
                self.day()
                self.wall(range(20))
                self.day()
                live = PageLink.objects.filter(removed_at__isnull=True, page__url__endswith="/p005")
                self.assertTrue(live.get().target.url.endswith("/p001"))
                self.day()
                self.assertTrue(live.get().target.url.endswith("/p000"))
                for i in range(20):
                    self.put(page("P%d" % i, "Text %d" % i, extra='<a href="/p001">One</a>'), "/p%03d" % i)
                self.day()


@override_settings(DEEPSEEK_API_KEY="", **APP)
class ShellAlertTests(Chain, TestCase):
    def nights(self, n):
        out = []
        for _ in range(n):
            self.check()
            out += [s for s, _ in self.mails() + self.daily()]
        return out

    def test_alerts(self):
        self.fake.pages.update({"/p%03d" % i: linked("P%d" % i, "/") for i in ALL})
        self.check()
        self.mails()
        self.fake.pages.update({"/p%03d" % i: shell(i) for i in ALL})
        self.assertEqual(self.nights(3), ["Critical: 80 pages of %s have problems" % D])
        self.fake.pages.update({"/p%03d" % i: shell(i, head=NOINDEX) for i in range(30)})
        self.assertEqual(self.nights(3), ["Critical: 30 pages of %s are hidden from Google" % D])
        self.fake.pages.update({"/p%03d" % i: shell(i, canonical="https://%s/" % D) for i in ALL})
        self.assertEqual(self.nights(2), ["Critical: 80 pages of %s send Google to another page" % D])
        self.assertEqual((PageAlert.objects.count(), mail.outbox), (3, []))

    def build(self, n):
        self.good = {"/p%03d" % i: linked("P%d" % i, "/") for i in range(n)}
        self.fake.pages.update(self.good)
        self.check()
        self.mails()

    def wall(self, paths):
        self.fake.pages.update({**self.good, **dict.fromkeys(paths, linked("Log in", "/", text="Log in to go on"))})

    def test_more_pages_join(self):
        self.build(194)
        paths, sent = list(self.good), []
        for n in (20, 20, 28, 39, 40, 41, 59, 60, 194):
            self.wall(paths[:n])
            sent.append(self.nights(1))
        # doubled at 40, a tenth more at 60
        some = [["%d pages changed on %s" % (n, D)] if n else [] for n in (20, 0, 0, 0, 20, 0, 0, 20, 134)]
        self.assertEqual(sent, [*some[:-1], ["Critical: 134 pages of %s have problems" % D]])
        self.assertEqual(Change.objects.filter(detail__has_key="same").count(), 8)

    def test_a_random_wall(self):
        self.build(194)
        dice = random.Random(7)
        for share, most in ((0.3, 5), (0.6, 3)):
            with self.subTest(share):
                Change.objects.all().delete()
                sent = [len(self.nights(1)) for _ in range(8) if self.wall([p for p in self.good if dice.random() < share]) is None]
                self.assertEqual(sent[0], 1)
                self.assertLessEqual(sum(sent), most, sent)
                self.assertEqual(max(sent), 1)
                self.wall([])
                self.nights(1)
                MonitoredPage.objects.filter(is_file=False).delete()
                self.check()
                self.mails()

    def test_a_text_that_names_the_day(self):
        self.build(34)
        good, sent = dict(self.fake.pages), []
        for name in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"):
            self.fake.pages = dict.fromkeys(good, linked("Maintenance", text="We are back on %s." % name))
            sent += self.nights(1)
        self.assertEqual(sent, ["Critical: 40 pages of %s have problems" % D])


# nights of real time
@override_settings(DEEPSEEK_API_KEY="", **APP)
class ShellNightTests(Chain, TestCase):
    def setUp(self):
        super().setUp()
        self.now = timezone.now()
        self.good = {"/p%03d" % i: linked("P%d" % i) for i in range(194)}
        self.fake.pages.update(self.good)
        self.night()

    def night(self):
        self.now += timedelta(days=1)
        with mock.patch("django.utils.timezone.now", return_value=self.now):
            run = self.check()
            sent = self.mails()
        with mock.patch("django.utils.timezone.now", return_value=self.now + timedelta(hours=5)):
            sent += self.daily()
        self.assertLessEqual(len(sent), 1)
        self.assertLessEqual(PageAlert.objects.filter(run=run).count(), 1)
        return [subject for subject, _ in sent]

    def wall(self, first, last, **kw):
        for i in range(first, last):
            self.fake.pages["/p%03d" % i] = linked("Shop", text="Out of stock", **kw)

    def named(self):
        return {pk for ids in PageAlertItem.objects.filter(change__detail__has_key="group").values_list("change__page_ids", flat=True)
                for pk in ids}

    def test_hidden_pages_that_join(self):
        self.wall(0, 100)
        self.assertEqual(self.night(), ["100 pages changed on %s" % D])
        self.wall(100, 119, head=NOINDEX)
        self.assertEqual(self.night(), ["Critical: 19 pages of %s are hidden from Google" % D])
        self.wall(119, 121, head=NOINDEX)
        self.assertEqual(self.night(), ["Critical: 2 pages of %s are hidden from Google" % D])

    def test_small_growth_waits_three_days_at_most(self):
        self.wall(0, 100)
        self.night()
        self.wall(100, 119)
        self.assertEqual([self.night() for _ in range(3)], [[], [], ["19 pages changed on %s" % D]])
        self.wall(119, 121)
        self.assertEqual(self.night(), [])
        # with the next alert
        self.fake.pages["/p190"] = linked("New title")
        self.assertEqual(self.night(), ["3 pages changed on %s" % D])
        self.assertEqual([self.night() for _ in range(4)], [[]] * 4)

    def test_one_page_a_night(self):
        self.wall(0, 20)
        self.assertEqual(self.night(), ["20 pages changed on %s" % D])
        sent = []
        for i in range(26):
            self.wall(20 + i, 21 + i)
            sent += self.night()
        sent += [x for _ in range(3) for x in self.night()]
        self.assertEqual(sum(int(x.split()[0]) for x in sent), 26, sent)
        # three alerts, then once a week
        self.assertEqual(len(sent), 5)
        self.assertEqual(len(self.named()), 46)

    def test_a_second_outage(self):
        for _ in range(3):
            self.wall(0, 194)
            self.assertEqual(self.night(), ["Critical: 194 pages of %s have problems" % D])
            self.fake.pages.update(self.good)
            self.assertEqual(self.night(), [])

    # the whole site one night, then some for good
    def test_home_is_lost_again(self):
        for n, head in ((0, ""), (0, NOINDEX), (8, ""), (8, NOINDEX)):
            with self.subTest(n=n, head=head):
                good = dict(self.fake.pages)
                self.fake.pages = {p: linked("Shop", text="Out of stock") for p in good}
                self.assertEqual(len(self.night()), 1)
                self.fake.pages = dict(good)
                self.assertEqual(self.night(), [])
                self.now += timedelta(days=29)
                for p in ["/", *list(self.good)[:n]]:
                    self.fake.pages[p] = linked("Shop", text="Out of stock", head=head)
                pages = plural(n + 1, "page")
                said = f"Critical: {pages} of {D} {'are' if n else 'is'} hidden from Google" if head else f"{pages} changed on {D}"
                self.assertEqual([self.night() for _ in range(3)], [[said], [], []])
                self.fake.pages = good
                self.night()
                self.now += timedelta(days=5)

    # home never waits for the others
    def test_home_in_a_random_wall(self):
        self.wall(0, 100)
        self.night()
        for _ in range(3):
            self.fake.pages["/p150"] = linked("Shop", text="Out of stock")
            home, self.fake.pages["/"] = self.fake.pages["/"], linked("Shop", text="Out of stock")
            self.assertEqual(len(self.night()), 1)
            self.fake.pages |= {"/": home, "/p150": self.good["/p150"]}
            self.assertEqual(self.night(), [])

    def test_a_page_in_two_rows_counts_once(self):
        self.wall(0, 100)
        self.night()
        self.wall(100, 102)
        self.assertEqual(self.night(), [])
        # as if told two nights
        again = Change.objects.latest("pk")
        self.assertEqual(again.pages, 2)
        again.pk = None
        again.save()
        self.fake.pages["/p100"] = linked("Own words again")
        self.fake.pages["/p190"] = linked("New title")
        self.assertEqual(self.night(), ["3 pages changed on %s" % D])
        self.assertEqual(PageAlertItem.objects.filter(alert=PageAlert.objects.latest("pk")).count(), 4)

    # twice on it since the last alert
    def test_a_page_counts_once(self):
        self.wall(0, 60)
        self.night()
        self.fake.pages.update(self.good)
        self.wall(0, 20)
        self.wall(60, 65)
        self.assertEqual(self.night(), [])
        self.fake.pages.update(self.good)
        self.wall(0, 20)
        self.assertEqual(self.night(), [])
        self.wall(0, 65)
        self.assertEqual(self.night(), ["45 pages changed on %s" % D])

    # told while alerts were off is old news
    def test_rows_from_before(self):
        self.wall(0, 100)
        self.night()
        setting = page_alerts.save_setting(self.user, self.site, {"dashboard": False, "enabled": False})
        self.wall(100, 110)
        self.night()
        self.now += timedelta(days=5)
        with mock.patch("django.utils.timezone.now", return_value=self.now):
            page_alerts.save_setting(self.user, self.site, {"enabled": True, "dashboard": True})
        self.assertTrue(setting)
        self.assertEqual(self.night(), [])

import csv
import gzip
import io
import json
import os
import re
import tempfile
import time
import zipfile
from datetime import date, datetime, timedelta, timezone
from json import dumps
from pathlib import Path
from unittest import mock

import requests
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings

from accounts import exports
from accounts.models import DataExport
from accounts.tests.fake import LoginMixin
from bots import cloudflare, engine, logs, ranges, report
from bots.catalogue import BOTS, BY_ID, COMPANIES, HINTS, PURPOSES, find
from bots.models import FAKE, REAL, SAYS, BotCloudflare, BotDay, BotLog, BotPage, BotRange
from competitors.tests.helpers import FakeAdapter, public_dns
from tracker.crypto import decrypt
from tracker.models import BingConnection, Site

D = "mine.com"
NOW = datetime(2026, 12, 25, 9, 0, tzinfo=timezone.utc)
YESTERDAY = date(2026, 12, 24)
OPENAI, GOOGLE, ELSEWHERE, PROXY = "20.1.2.3", "66.249.64.9", "45.9.9.9", "104.16.0.7"
TOKEN = "cf-token-that-is-long-enough"
ZONE = "a" * 32
AGENT = "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; {}/1.3; +https://example.com/bot)"
LISTS = {
    "openai-gptbot": ["20.1.2.0/24", "2a01:1::/32"], "google-common": ["66.249.64.0/19"], "cloudflare": ["104.16.0.0/13"],
    "anthropic": ["160.79.104.0/23"],
}


def line(ip=OPENAI, at="24/Dec/2026:10:00:00 +0000", path="/a", status=200, bot="GPTBot", host="", method="GET"):
    return f'{host}{ip} - - [{at}] "{method} {path} HTTP/1.1" {status} 512 "-" "{AGENT.format(bot)}"'


def reader(text, size=None):
    f = io.BytesIO(text if isinstance(text, bytes) else text.encode())
    return lambda n: f.read(min(n, size) if size else n)


class Base(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="Mine", domain=D)
        for key, nets in LISTS.items():
            BotRange.objects.create(key=key, nets=nets, fetched=NOW)
        self.asked, self.answers = [], {}
        for patch in (mock.patch("django.utils.timezone.now", return_value=NOW), mock.patch("bots.cloudflare.sleep"),
                      mock.patch("bots.engine.service.spawn"), mock.patch("bots.ranges.refresh", return_value=0),
                      mock.patch("bots.cloudflare.requests.Session.request", self.answer)):
            self.addCleanup(patch.stop)
            started = patch.start()
            if patch.attribute == "spawn":
                self.spawn = started
            if patch.attribute == "refresh":
                self.refreshed = started

    # Cloudflare stand-in
    def answer(self, method, url, params=None, json=None, headers=None, **kw):
        self.asked.append((url, params, json, headers, kw))
        kind = "zones" if url.endswith("/zones") else "settings" if "notOlderThan" in json["query"] else "all" if "all:" in json["query"] else "day"
        status, data = self.reply(kind, params, json)
        r = requests.Response()
        r.status_code, r.raw = status, io.BytesIO(data if isinstance(data, bytes) else dumps(data).encode())
        return r

    def reply(self, kind, params, body):
        found = self.answers.get(kind)
        if callable(found):
            found = found(params, body)
        if found:
            return found
        if kind == "zones":
            return 200, {"result": [{"id": ZONE, "name": D, "plan": {"name": "Free Website"}}] if params["name"] == D else []}
        if kind == "settings":
            return self.zone({"settings": {"httpRequestsAdaptiveGroups": {"enabled": True, "notOlderThan": 2678400}}})
        return self.zone({"all": [{"count": 9}]} if kind == "all" else {"totals": [], "pages": []})

    def zone(self, data):
        return 200, {"data": {"viewer": {"zones": [data]}}, "errors": None}

    def settings(self, **more):
        return self.zone({"settings": {"httpRequestsAdaptiveGroups": {"enabled": True, "notOlderThan": 2678400, **more}}})

    def no(self, message, status=200, **extensions):
        return status, {"data": None, "errors": [{"message": message, "path": None, "extensions": extensions}]}

    def refused(self, status, code, message):
        return status, {"success": False, "errors": [{"code": code, "message": message}], "result": None}

    def questions(self, mark="totals:"):
        return [a[2] for a in self.asked if a[2] and mark in a[2]["query"]]

    def row(self, bot, status, count, ip=OPENAI, path=None, verified="", **more):
        d = {"userAgent": AGENT.format(bot), "edgeResponseStatus": status, "clientIP": ip, "verifiedBotCategory": verified, **more}
        return {"count": count, "dimensions": d if path is None else {**d, "clientRequestPath": path}}

    def log(self, *lines, site=None):
        return engine.count_log(site or self.site, reader("\n".join(lines) + "\n"))

    def days(self, *fields, source="log"):
        return sorted(BotDay.objects.filter(source=source).values_list(*(fields or ("date", "bot", "proof", "status", "visits"))))


class CatalogueTests(TestCase):
    def test_every_bot_is_whole(self):
        self.assertEqual(len(BY_ID), len(BOTS))
        for b in BOTS:
            self.assertIn(b.purpose, PURPOSES)
            self.assertIn(b.company, COMPANIES)
            self.assertIs(find(AGENT.format(b.word)), b, b.name)
            self.assertTrue(any(h in b.word.lower() for h in HINTS), b.name)
            self.assertTrue(b.book == "" or b.book in ranges.LISTS, b.name)
            self.assertLessEqual(len(b.id), 30)

    def test_people_are_not_bots(self):
        self.assertIsNone(find("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/140.0 Safari/537.36"))


class RangeTests(TestCase):
    def test_reads_each_shape_and_keeps_the_old_list(self):
        sail = '[[prefix_sets]]\nname = "a"\nipv4_prefixes = ["34.1.1.1"]\n[[prefix_sets]]\nname = "b"\nipv4_prefixes = ["35.1.1.1"]\n' \
               '[[services]]\nname = "Claude-Agent"\nprefix_sets = ["a"]\n'
        good = json.dumps({"prefixes": [{"ipv4Prefix": "20.1.2.0/24"}, {"ipv6Prefix": "2a01:1::/32"}]})
        routes = {u: (200, {}, good) for u in ranges.LISTS.values()}
        routes[ranges.LISTS["cloudflare"]] = (200, {}, json.dumps({"result": {"ipv4_cidrs": ["104.16.0.0/13"], "ipv6_cidrs": ["2400:cb00::/32"]}}))
        routes[ranges.LISTS["anthropic-agent"]] = (200, {}, sail)
        routes[ranges.LISTS["apple"]] = (200, {}, json.dumps({"prefixes": [{"ipv4Prefix": "0.0.0.0/0"}]}))
        routes[ranges.LISTS["microsoft"]] = (500, {}, "")
        BotRange.objects.create(key="microsoft", nets=["40.77.0.0/16"], fetched=NOW - timedelta(days=30))

        def session():
            s = requests.Session()
            s.mount("https://", FakeAdapter(routes))
            return s

        with mock.patch("competitors.fetch.make_session", session), public_dns(), mock.patch("competitors.fetch.time.sleep"), \
                self.assertLogs("bots.ranges", "WARNING"):
            ranges.refresh()
        nets = dict(BotRange.objects.values_list("key", "nets"))
        self.assertEqual(nets["openai-gptbot"], ["20.1.2.0/24", "2a01:1::/32"])
        self.assertEqual(nets["anthropic-agent"], ["34.1.1.1/32"])
        self.assertEqual(nets["cloudflare"], ["104.16.0.0/13", "2400:cb00::/32"])
        self.assertEqual(nets["microsoft"], ["40.77.0.0/16"], "a bad day keeps the old list")
        self.assertNotIn("apple", nets, "the whole internet is no list")

    def test_who_is_real(self):
        book = ranges.Book(LISTS.items())
        gpt, claude, meta = BY_ID["gptbot"], BY_ID["claudebot"], BY_ID["meta-agent"]
        for bot, ip, proof in ((gpt, OPENAI, REAL), (gpt, "2a01:1::5", REAL), (gpt, f"::ffff:{OPENAI}", REAL), (gpt, ELSEWHERE, FAKE),
                               (gpt, PROXY, SAYS), (gpt, "10.0.0.5", SAYS), (gpt, "nonsense", SAYS), (claude, "160.79.104.9", REAL),
                               (claude, ELSEWHERE, SAYS), (meta, ELSEWHERE, SAYS), (BY_ID["applebot"], ELSEWHERE, SAYS)):
            self.assertEqual(book.proof(bot, ip), proof, (bot.id, ip))


class LogTests(Base):
    def test_counts_bots_answers_and_pages(self):
        row = self.log(line(), line(path="/a?secret=1"), line(path="/b", status=404), line(ip=ELSEWHERE), line(path="/x.css"),
                       line(ip=GOOGLE, bot="Googlebot", at="24/Dec/2026:23:30:00 -0100"), line(bot="Chrome"), "")
        self.assertEqual((row.lines, row.visits, row.skipped, row.hidden), (7, 6, 0, False))
        self.assertEqual(self.days(), [(YESTERDAY, "gptbot", FAKE, 200, 1), (YESTERDAY, "gptbot", REAL, 200, 3),
                                       (YESTERDAY, "gptbot", REAL, 404, 1), (date(2026, 12, 25), "googlebot", REAL, 200, 1)])
        self.assertEqual(sorted(BotPage.objects.filter(proof=REAL, bot="gptbot").values_list("path", "status", "visits")),
                         [("/a", 200, 2), ("/b", 404, 1)])

    def test_no_address_and_no_question_is_kept(self):
        self.log(line(path="/a?email=a@b.com"), line(ip=ELSEWHERE, path="/b#x"))
        for model in (BotDay, BotLog, BotPage):
            for r in model.objects.values():
                self.assertNotRegex(str(r), rf"{re.escape(OPENAI)}|{re.escape(ELSEWHERE)}|email|#x")

    def test_formats(self):
        for text in (line(host="www.mine.com:443 "), line(host="mine.com "), line(ip="2a01:1::5"),
                     line().replace('"-" "Moz', '"https://x.com/\\"q\\"" "Moz'), line() + ' "1.2.3.4" rt=0.1', line() + "\r"):
            BotLog.objects.all().delete()
            BotDay.objects.all().delete()
            self.log(text)
            self.assertEqual(self.days("bot", "proof", "visits"), [("gptbot", REAL, 1)], text)

    def test_gzip_in_pieces(self):
        text = "\n".join(line(path=f"/{i}") for i in range(500)).encode()
        whole = gzip.compress(text[:20000]) + gzip.compress(text[20000:])
        self.assertEqual(engine.count_log(self.site, reader(whole, 700)).visits, 500)

    def test_refused_files(self):
        packed = gzip.compress((line() + "\n").encode() * 50)
        plain = '1.2.3.4 - - [24/Dec/2026:10:00:00 +0000] "GET / HTTP/1.1" 200 5'
        other = "\n".join(line(host="else.com ") for _ in range(3))
        for text, words in (("", "empty"), (b"PK\x03\x04", "zip"), (packed[:-20], "not complete"), (b"\x1f\x8b" + b"x" * 90, "damaged"),
                            ("hello\nworld", "not an access log"), (plain, "combined"), (other, "else.com, not for mine.com")):
            with self.assertRaisesMessage(logs.LogError, words):
                engine.count_log(self.site, reader(text))
        self.assertEqual((BotLog.objects.count(), BotDay.objects.count()), (0, 0))

    def test_limits(self):
        bomb = gzip.compress(b"a" * 3_000_000)
        with mock.patch.object(logs, "MOST_READ", 1_000_000), self.assertRaisesMessage(logs.LogError, "over 1 GB"):
            engine.count_log(self.site, reader(bomb))
        times = iter([0, logs.SECONDS + 1])
        with self.assertRaisesMessage(logs.LogError, "too long"):
            list(logs.lines(reader(line()), clock=lambda: next(times)))
        self.assertEqual(self.log(line(), "x" * (logs.LONGEST_LINE * 5), line()).visits, 2)

    def test_lines_made_to_be_slow(self):
        gap = " " * 65000
        slow = [f"{OPENAI} - {gap}", f"a.com{gap}x", f"{OPENAI} - - [24/Dec/2026:10:00:00 +0000]{gap}", ":1" * 32000]
        begun = time.perf_counter()
        # also as the last lines
        self.assertEqual(self.log(*[line()] * 300, *slow * 60).visits, 300)
        self.assertLess(time.perf_counter() - begun, 5)

    def test_only_the_last_two_years(self):
        row = self.log(line(at="24/Dec/0001:10:00:00 +0000"), line(at="24/Nov/2024:10:00:00 +0000"), line(), line(at="28/Dec/2026:10:00:00 +0000"),
                       line(status=999), line(status="000"))
        self.assertEqual((row.visits, row.old, row.first_at.date(), row.last_at.date()), (1, 3, YESTERDAY, YESTERDAY))
        self.assertEqual(self.days("date", "visits"), [(YESTERDAY, 1)])
        with self.assertRaisesMessage(logs.LogError, "last two years"):
            self.log(*[line(at="24/Dec/2020:10:00:00 +0000")] * 3)
        with mock.patch.object(logs, "MOST_COUNTS", 2), self.assertRaisesMessage(logs.LogError, "Split it by month"):
            self.log(*(line(status=s, at="23/Dec/2026:10:00:00 +0000") for s in (201, 202, 203)))
        self.assertEqual(BotLog.objects.count(), 1)

    def test_two_places_for_all_sites(self):
        others = [Site.objects.create(name=n, domain=f"{n}.com") for n in "ab"]
        held = [engine._place(), engine._place()]
        with self.assertRaisesMessage(logs.LogError, "Other logs are being counted"):
            self.log(line(), site=others[0])
        os.close(held.pop())
        self.assertEqual([self.log(line(), site=s).visits for s in others], [1, 1])
        os.close(held.pop())

    def test_same_log_twice_counts_once(self):
        first = [line(at="24/Dec/2026:10:00:00 +0000"), line(at="24/Dec/2026:11:00:00 +0000")]
        self.log(*first)
        row = self.log(*first, line(at="24/Dec/2026:12:00:00 +0000"))
        self.assertEqual((row.visits, row.skipped, self.days("visits")), (1, 2, [(3,)]))

    def test_a_proxy_hides_everyone(self):
        row = self.log(line(ip=ELSEWHERE), line(ip=ELSEWHERE, bot="Googlebot"))
        self.assertTrue(row.hidden)
        self.assertEqual(set(self.days("proof")), {(SAYS,)})

    def test_only_the_busiest_pages(self):
        with mock.patch.object(engine, "PAGES_A_DAY", 2):
            self.log(line(path="/a"), line(path="/a"), line(path="/b"), line(path="/b"), line(path="/c"))
        self.assertEqual(sorted(BotPage.objects.values_list("path", flat=True)), ["/a", "/b"])
        self.assertEqual(self.days("visits"), [(5,)])

    def test_one_at_a_time(self):
        fd = engine.service.lock(engine.service.site_lock("bot-log", self.site.pk))
        try:
            with self.assertRaisesMessage(logs.LogError, "being counted"):
                self.log(line())
        finally:
            os.close(fd)


class CloudflareTests(Base):
    def connect(self, **kw):
        row = engine.connect(self.site, TOKEN)
        BotCloudflare.objects.update(**kw)
        row.refresh_from_db()
        return row

    def one_day(self, **kw):
        return self.connect(read_to=YESTERDAY - timedelta(days=1), **kw)

    def run_all(self, *args):
        out, err = io.StringIO(), io.StringIO()
        call_command("read_bots", *args, stdout=out, stderr=err)
        return out.getvalue() + err.getvalue()

    def test_connect(self):
        row = self.connect()
        self.assertEqual((row.zone, row.zone_name, row.plan, decrypt(row.secret)), (ZONE, D, "Free Website", TOKEN))
        self.assertNotIn(TOKEN, row.secret)
        self.spawn.assert_called_once_with(["read_bots", "--site", D])
        for url, _, body, headers, kw in self.asked:
            self.assertTrue(url.startswith("https://api.cloudflare.com/client/v4/"))
            self.assertNotIn("mutation", str(body))
            self.assertEqual((headers["Authorization"], kw["allow_redirects"]), (f"Bearer {TOKEN}", False))

    def test_a_blog_finds_the_zone_above(self):
        blog = Site.objects.create(name="Blog", domain="blog.mine.com")
        self.assertEqual(engine.connect(blog, TOKEN).zone_name, D)
        self.assertEqual([a[1]["name"] for a in self.asked if a[1]], ["blog.mine.com", D])

    def test_each_failure_has_its_own_words(self):
        off = self.zone({"settings": {"httpRequestsAdaptiveGroups": {"enabled": False}}})
        path = "zone 'x' does not have access to the path"
        for kind, reply, code in (
                ("zones", self.refused(403, 9109, "Invalid access token"), "token"), ("zones", self.refused(400, 6003, "Invalid request headers"), "token"),
                ("zones", self.refused(401, 1000, "Invalid API Token"), "token"), ("zones", self.refused(403, 10000, "Authentication error"), "rights"),
                ("zones", self.refused(403, 9109, "Cannot use the access token from location: 1.2.3.4"), "place"),
                ("zones", (200, {"result": []}), "zone"), ("zones", (502, b"<html>"), "down"), ("zones", (429, {}), "slow"), ("zones", (200, b"<html>"), "odd"),
                ("settings", (200, {"data": {"viewer": {"zones": []}}, "errors": None}), "rights"), ("settings", off, "plan"),
                ("settings", self.settings(availableFields=["count", "dimensions_userAgent"]), "plan"),
                ("all", self.no("zones [x] are not authorized", 403, code="authz"), "rights"), ("all", self.no(path, 403, code="authz"), "plan"),
                ("all", self.no(path, code="authz"), "plan"), ("all", self.no("rate limiter budget depleted, try again after 5 minutes", 429, code="budget"), "slow"),
                ("all", self.no("unable to execute query, please try again later", 503), "down"), ("all", self.zone({"all": "x"}), "odd")):
            self.answers = {kind: reply}
            with self.subTest(kind=kind, code=code), self.assertRaises(cloudflare.CloudflareError) as e:
                engine.connect(self.site, TOKEN)
            self.assertEqual(e.exception.code, code)
        self.assertFalse(BotCloudflare.objects.exists())

    def test_words(self):
        for code in cloudflare.TEXTS:
            for saved in (False, True):
                text = cloudflare.say(code, D, saved=saved)
                self.assertNotRegex(text, r"[{}\u2013\u2014]|\b([Ww]e|[Uu]s|[Oo]ur)\b", code)
                self.assertTrue(text.endswith("."))
        self.assertIn("mine.com", cloudflare.say("zone", "blog.mine.com", D))
        self.assertEqual(cloudflare.say("an old sentence", D), cloudflare.say("odd", D))

    def test_what_people_paste(self):
        new = "cfut_" + "aB3_" * 12
        for text in (new, f"  {new}\n", f'curl -H "Authorization: Bearer {new}"'):
            self.assertEqual(cloudflare.clean(text), new)
        self.assertEqual(cloudflare.clean(TOKEN), TOKEN)
        for text, code in ((None, "shape"), ("", "shape"), ("cfut_abc", "shape"), ("with spaces in the middle of it", "shape"), (5, "shape"),
                           ("f" * 32, "id"), ("c" * 37, "key"), ("cfk_" + "a" * 40, "key")):
            with self.assertRaises(cloudflare.CloudflareError) as e:
                cloudflare.clean(text)
            self.assertEqual(e.exception.code, code, text)
        self.assertEqual(self.asked, [])

    def test_a_zone_that_counts_nothing(self):
        def z(**more):
            return {"id": ZONE, "name": D, "status": "active", "paused": False, **more}

        for zones, code in (([z(status="pending")], "pending"), ([z(status="moved")], "pending"), ([z(paused=True)], "paused")):
            self.answers["zones"] = (200, {"result": zones})
            with self.assertRaises(cloudflare.CloudflareError) as e:
                cloudflare.zone(TOKEN, f"www.{D}")
            self.assertEqual((e.exception.code, e.exception.zone), (code, D))
        # one name in two accounts
        self.answers["zones"] = (200, {"result": [z(id="b" * 32, status="pending"), z(id="c" * 32, paused=True), z()]})
        self.assertEqual(cloudflare.zone(TOKEN, D)[0], ZONE)

    def test_limits_of_the_plan(self):
        both = ["count", "dimensions_userAgent", "dimensions_edgeResponseStatus", "dimensions_clientRequestPath"]
        self.answers["settings"] = self.settings(notOlderThan=8 * 86400, maxDuration=6 * 3600, maxPageSize=500, availableFields=[*both, "dimensions_clientIP"])
        # 17 Dec is only kept from nine
        self.assertEqual(cloudflare.limits(TOKEN, ZONE, NOW), (date(2026, 12, 18), timedelta(hours=6), 500, ["clientIP"]))
        self.answers["settings"] = self.settings(notOlderThan=90 * 86400, maxDuration=30 * 86400, maxPageSize=99999)
        self.assertEqual(cloudflare.limits(TOKEN, ZONE, NOW), (date(2026, 11, 25), timedelta(days=1), 10000, ["clientIP", "verifiedBotCategory"]))

    def test_a_busy_day_is_asked_in_pieces(self):
        self.one_day()

        def day(params, body):
            where = body["variables"]["where"]
            start, end = (datetime.fromisoformat(where[k]) for k in ("datetime_geq", "datetime_lt"))
            if end - start == timedelta(days=1):
                return self.no("query consumed excessive resources", 400)
            rows = [self.row("GPTBot", 200, 1)] * (2 if end - start == timedelta(hours=12) and start.hour == 0 else 1)
            return self.zone({"totals": rows, "pages": []})

        self.answers.update(day=day, settings=self.settings(maxPageSize=2))
        with self.assertLogs("bots.cloudflare", "WARNING"):
            self.run_all()
        # a day, two halves, two quarters
        self.assertEqual((len(self.questions()), self.days("visits", source="cloudflare")), (5, [(3,)]))

    def test_a_day_that_stays_too_much(self):
        self.one_day()
        self.answers["day"] = self.no("query time range is too large", 400)
        with self.assertLogs("bots.cloudflare", "WARNING"):
            self.run_all()
        self.assertEqual(BotCloudflare.objects.get().last_error, "slow")
        self.assertLess(len(self.questions()), 12)

    def test_a_site_that_does_not_run_through_cloudflare(self):
        self.one_day()
        self.answers["all"] = self.zone({"all": []})
        self.run_all()
        self.assertEqual(BotCloudflare.objects.get().last_error, "empty")
        # visitors, but no bots
        del self.answers["all"]
        BotCloudflare.objects.update(read_to=YESTERDAY - timedelta(days=1))
        self.run_all()
        self.assertEqual(BotCloudflare.objects.get().last_error, "")

    def test_the_token_is_never_in_the_log(self):
        with self.assertLogs("bots.cloudflare", "WARNING") as said:
            for reply in (self.refused(403, 9109, f"Invalid access token {TOKEN}"), self.no(TOKEN, 403, code="authz")):
                self.answers["zones"] = reply
                with self.assertRaises(cloudflare.CloudflareError) as e:
                    engine.connect(self.site, TOKEN)
                self.assertNotIn(TOKEN, repr(e.exception))
        self.assertNotIn(TOKEN, "".join(said.output))

    def test_reads_thirty_days_then_one(self):
        self.connect()
        self.assertIn("30 days read", self.run_all())
        spans = [q["variables"]["where"]["datetime_geq"] for q in self.questions()]
        self.assertEqual((spans[0], spans[-1], len(spans)), ("2026-11-25T00:00:00Z", "2026-12-24T00:00:00Z", 30))
        self.assertEqual(BotCloudflare.objects.get().read_to, YESTERDAY)
        self.assertIn("0 days read", self.run_all())
        BotCloudflare.objects.update(read_to=YESTERDAY - timedelta(days=1))
        self.assertIn("1 days read", self.run_all("--site", D))
        self.assertIn("0 days read", self.run_all("--site", D))

    def test_counts_a_day(self):
        self.one_day()
        self.answers["day"] = self.zone({
            "totals": [self.row("GPTBot", 200, 40), self.row("GPTBot", 403, 5), self.row("GPTBot", 200, 9, ELSEWHERE), self.row("Bytespider", 200, 3),
                       self.row("Bingbot", 200, 2, ELSEWHERE, verified="Search Engine Crawler"), self.row("Chrome", 200, 99)],
            "pages": [self.row("GPTBot", 200, 30, path="/a?x=1"), self.row("GPTBot", 200, 4, path="/a"), self.row("GPTBot", 200, 6, path="/s.css"),
                      self.row("GPTBot", 200, 6, path="/_next/image")]})
        self.run_all()
        self.assertEqual(self.days("bot", "proof", "status", "visits", source="cloudflare"),
                         [("bingbot", REAL, 200, 2), ("bytespider", SAYS, 200, 3), ("gptbot", FAKE, 200, 9), ("gptbot", REAL, 200, 40), ("gptbot", REAL, 403, 5)])
        self.assertEqual(list(BotPage.objects.values_list("path", "visits")), [("/a", 34)])
        where = self.questions()[-1]["variables"]["where"]
        self.assertEqual((where["requestSource"], where["clientRequestHTTPHost_in"]), ("eyeball", [D, f"www.{D}"]))

    def test_a_plan_without_the_address(self):
        self.one_day()

        def day(params, body):
            if "clientIP" in body["query"]:
                return 200, {"data": None, "errors": [{"message": "zone does not have access to the field clientIP", "extensions": {"code": "authz"}}]}
            row = self.row("GPTBot", 200, 7)
            del row["dimensions"]["clientIP"], row["dimensions"]["verifiedBotCategory"]
            return self.zone({"totals": [row], "pages": []})

        self.answers["day"] = day
        with self.assertLogs("bots.cloudflare", "WARNING") as said:
            self.run_all()
        self.assertEqual(self.days("bot", "proof", "visits", source="cloudflare"), [("gptbot", SAYS, 7)])
        self.assertNotIn(TOKEN, "".join(said.output))

    def test_a_bad_night_is_made_up_later(self):
        self.one_day()
        for reply, code in (((503, b""), "down"), (self.no("rate limiter budget depleted", code="budget"), "slow"),
                            (self.refused(403, 9109, "Invalid access token"), "token"), (self.zone({"totals": [{"count": 1}]}), "odd")):
            self.answers["day"] = reply
            self.run_all()
            row = BotCloudflare.objects.get()
            self.assertEqual((row.last_error, row.read_to), (code, YESTERDAY - timedelta(days=1)))
        self.answers = {}
        self.run_all()
        row = BotCloudflare.objects.get()
        self.assertEqual((row.last_error, row.read_to), ("", YESTERDAY))

    def test_disconnected_while_reading(self):
        row = self.one_day()

        def day(params, body):
            engine.forget_cloudflare(self.site)
            return self.zone({"totals": [self.row("GPTBot", 200, 1)], "pages": []})

        self.answers["day"] = day
        self.assertEqual(engine.read(row), 0)
        self.assertEqual(self.days(source="cloudflare"), [])

    def test_old_pages_go_and_days_stay(self):
        for back in (1, 119, 121):
            engine.store(self.site, "log", NOW.date() - timedelta(days=back), {("gptbot", REAL, 200): 1}, {("gptbot", REAL, 200, "/a"): 1})
        self.assertEqual((BotDay.objects.count(), BotPage.objects.count()), (3, 2))
        with mock.patch("django.utils.timezone.now", return_value=NOW + timedelta(days=2)):
            self.run_all()
        self.assertEqual((BotDay.objects.count(), BotPage.objects.count()), (3, 1))
        self.assertTrue(self.refreshed.called)


class ApiTests(LoginMixin, Base):
    def setUp(self):
        super().setUp()
        self.log_in_as("me@example.com")
        self.me = User.objects.get(username="me@example.com")
        self.site.bing_conn = BingConnection.objects.create(owner=self.me, secret="x")
        self.site.save()

    def get(self, **params):
        r = self.client.get(f"/api/s/{D}/bots/", params)
        return r.status_code, r.json()

    def send(self, text, kind="application/octet-stream", **more):
        r = self.client.generic("POST", f"/api/bot-logs/{D}/", text.encode() if isinstance(text, str) else text, content_type=kind, **more)
        return r.status_code, r.json()

    def token(self, value=TOKEN, method="post"):
        r = getattr(self.client, method)(f"/api/s/{D}/bots/cloudflare/", json.dumps({"token": value}), content_type="application/json")
        return r.status_code, r.json()

    def test_nothing_yet(self):
        code, r = self.get()
        self.assertEqual((code, r["total"], r["cloudflare"], r["logs"], r["sources"], r["owner"]), (200, None, None, [], [], True))
        self.assertIn("analytics", r["make"])

    def test_send_a_log_and_look(self):
        text = "\n".join([line(), line(bot="ChatGPT-User"), line(ip=GOOGLE, bot="Googlebot", path="/b", status=404), line(ip=ELSEWHERE), line(path="/robots.txt"),
                          line(status=301), line(status=503, path="/c"), line(at="20/Dec/2026:10:00:00 +0000")])
        code, r = self.send(gzip.compress(text.encode()))
        self.assertEqual((code, r["counted"]["visits"], r["counted"]["lines"]), (201, 8, 8))
        code, r = self.get()
        self.assertEqual(r["total"], {"visits": 7, "fakes": 1, "bots": 3, "ok": 4, "moved": 1, "gone": 1, "refused": 0, "failed": 1})
        self.assertEqual((r["range"], r["source"], r["before"]), ({"start": "2026-12-20", "end": "2026-12-24"}, "log", None))
        gpt = next(b for b in r["bots"] if b["id"] == "gptbot")
        self.assertEqual((gpt["visits"], gpt["real"], gpt["series"], gpt["codes"], gpt["last"], gpt["pages"], gpt["purpose"]),
                         (5, 5, [1, 0, 0, 0, 4], {"200": 3, "301": 1, "503": 1}, "2026-12-24", 1, "training"))
        self.assertEqual([(p["path"], p["visits"]) for p in r["pages"]["rows"]], [("/a", 4)])
        self.assertEqual([(p["path"], p["status"], p["kind"]) for p in r["wrong"]["rows"]], [("/b", 404, "gone"), ("/c", 503, "failed")])
        self.assertEqual(r["fakes"], [{"id": "gptbot", "name": "GPTBot", "company": "openai", "visits": 1}])
        r = self.get(bot="googlebot")[1]
        self.assertEqual((r["pages"]["rows"], r["wrong"]["total"]), ([], 1))
        r = self.get(start="2026-12-20", end="2026-12-21")[1]
        self.assertEqual((r["total"]["visits"], len(r["buckets"])), (1, 2))

    def test_compares_only_with_days_that_were_counted(self):
        for back in (0, 7, 20):
            engine.store(self.site, "log", YESTERDAY - timedelta(days=back), {("gptbot", REAL, 200): back + 1}, {})
        r = self.get(range="7d")[1]
        self.assertEqual((r["total"]["visits"], r["before"]["visits"], r["bots"][0]["before"]), (1, 8, 8))
        self.assertIsNone(self.get(range="28d")[1]["before"])

    def test_two_sources_are_never_mixed(self):
        engine.store(self.site, "log", YESTERDAY, {("gptbot", REAL, 200): 3}, {})
        engine.store(self.site, "cloudflare", YESTERDAY, {("gptbot", REAL, 200): 5}, {})
        self.assertEqual([(self.get(**q)[1]["source"], self.get(**q)[1]["total"]["visits"]) for q in ({}, {"source": "log"}, {"source": "x"})],
                         [("cloudflare", 5), ("log", 3), ("cloudflare", 5)])

    def test_long_ranges_by_week(self):
        for back in (0, 200):
            engine.store(self.site, "log", YESTERDAY - timedelta(days=back), {("gptbot", REAL, 200): 1}, {})
        r = self.get(range="12m")[1]
        self.assertEqual((r["step"], len(r["buckets"]), sum(r["bots"][0]["series"])), (7, 29, 2))

    def test_bad_questions(self):
        engine.store(self.site, "log", YESTERDAY, {("gptbot", REAL, 200): 3}, {})
        for q in ({"range": "9y"}, {"start": "x", "end": "2026-12-01"}, {"bot": "nobody"}):
            self.assertEqual(self.get(**q)[0], 400, q)
        self.assertEqual(self.get(start="2020-01-01", end="2020-02-01")[1]["total"]["visits"], 0)
        self.assertEqual(self.get(start="2030-01-01", end="2030-02-01")[0], 200)

    def test_logs_that_are_refused(self):
        self.assertEqual(self.send("hello")[1]["error"]["code"], "log")
        self.assertEqual(self.send(line(), "text/plain")[0], 400)
        self.assertEqual(self.send(line(), "multipart/form-data; boundary=x")[0], 400)
        with mock.patch.object(logs, "MOST_SENT", 10):
            self.assertEqual(self.send(line())[0], 413)
        with mock.patch("dash.api.bots.too_many", return_value=True):
            self.assertEqual((self.send(line())[0], self.token()[0]), (429, 429))
        self.assertFalse(BotDay.objects.exists())

    def test_token(self):
        code, r = self.token()
        self.assertEqual((code, r["cloudflare"]["plan"], r["cloudflare"]["up_to_date"]), (201, "Free Website", False))
        self.assertNotIn(TOKEN, json.dumps(r))
        self.assertNotIn(BotCloudflare.objects.get().secret, json.dumps(r))
        engine.store(self.site, "cloudflare", YESTERDAY, {("gptbot", REAL, 200): 3}, {})
        code, r = self.token(method="delete")
        self.assertEqual((code, r["cloudflare"], r["total"]["visits"]), (200, None, 3))
        self.answers["zones"] = (400, {})
        code, r = self.token()
        self.assertEqual((code, r["error"]["code"]), (400, "cloudflare"))
        self.assertIn("does not accept this token", r["error"]["message"])

    def test_problem_and_again(self):
        engine.connect(self.site, TOKEN)
        for code, fix in (("token", "token"), ("rights", "token"), ("down", "again"), ("slow", "again"), ("empty", None), ("plan", None)):
            BotCloudflare.objects.update(last_error=code)
            problem = self.get()[1]["cloudflare"]["problem"]
            self.assertEqual((problem["code"], problem["fix"], problem["text"]), (code, fix, cloudflare.say(code, D, saved=True)))
        self.spawn.reset_mock()
        r = self.client.post(f"/api/s/{D}/bots/cloudflare/", json.dumps({"again": True}), content_type="application/json")
        self.assertEqual((r.status_code, r.json()["cloudflare"]["problem"]), (200, None))
        self.spawn.assert_called_once_with(["read_bots", "--site", D])

    def test_another_person(self):
        engine.connect(self.site, TOKEN)
        self.client.logout()
        self.log_in_as("other@example.com")
        self.assertEqual(self.client.session["_auth_user_id"], str(User.objects.get(username="other@example.com").pk))
        self.spawn.reset_mock()
        url = f"/api/s/{D}/bots/cloudflare/"
        self.assertEqual(self.get()[0], 404)
        self.assertEqual([self.client.post(url, json.dumps(b), content_type="application/json").status_code for b in ({"again": True}, {"token": TOKEN})], [404, 404])
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertFalse(self.spawn.called)
        self.assertTrue(BotCloudflare.objects.exists())

    def test_remove_log_numbers(self):
        self.send(line())
        engine.store(self.site, "cloudflare", YESTERDAY, {("gptbot", REAL, 200): 5}, {})
        r = self.client.delete(f"/api/bot-logs/{D}/").json()
        self.assertEqual((r["logs"], r["source"], BotPage.objects.count()), ([], "cloudflare", 0))

    def test_others(self):
        with mock.patch("tracker.access.owns_site", return_value=False):
            self.assertEqual((self.token()[0], self.get()[1]["owner"]), (403, False))
        with mock.patch("tracker.access.can_edit", return_value=False):
            self.assertEqual((self.send(line())[0], self.client.delete(f"/api/bot-logs/{D}/").status_code), (403, 403))
            self.assertEqual(self.get()[1]["can_edit"], False)
        self.assertFalse(BotDay.objects.exists())

    def test_in_the_download_and_gone_with_the_site(self):
        self.send(line())
        engine.connect(self.site, TOKEN)
        with tempfile.TemporaryDirectory() as folder, override_settings(EXPORT_DIR=Path(folder)):
            name, _ = exports.build(DataExport(user=self.me))
            with zipfile.ZipFile(Path(folder) / name) as zf:
                read = {n: zf.read(f"sites/{D}/{n}.csv").decode() for n in ("bot_day", "bot_page", "bot_log", "bot_cloudflare")}
        self.assertEqual([(r["bot"], r["visits"]) for r in csv.DictReader(io.StringIO(read["bot_day"]))], [("gptbot", "1")])
        self.assertIn("/a", read["bot_page"])
        self.assertNotIn(BotCloudflare.objects.get().secret, "".join(read.values()))
        self.site.delete()
        self.assertEqual([m.objects.count() for m in (BotDay, BotPage, BotLog, BotCloudflare)], [0, 0, 0, 0])


class ReportTests(TestCase):
    def test_what_an_answer_means(self):
        for status, kind in ((200, "ok"), (206, "ok"), (304, "ok"), (301, "moved"), (404, "gone"), (410, "gone"), (403, "refused"), (429, "refused"),
                             (499, "failed"), (503, "failed"), (0, "failed")):
            self.assertEqual(report.answer(status), kind)

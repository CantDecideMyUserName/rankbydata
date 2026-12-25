from unittest import mock

from django.test import override_settings
from django.utils import timezone

from datakeys import keys, providers
from datakeys.fake import Fake
from datakeys.providers import base
from datakeys.providers.base import JOBS, Ask, Reply, ToolError

DASHES = ("\u2013", "\u2014")


class Canned:
    # path: answer, or answers in turn
    def __init__(self, answers):
        self.answers, self.sent = answers, []

    def __call__(self, method, url, *, headers=None, params=None, data=None, auth=None, timeout=60):
        self.sent.append({"method": method, "url": url, "headers": headers, "params": params, "data": data, "auth": auth})
        path = next((p for p in sorted(self.answers, key=len, reverse=True) if url.endswith(p)), None)
        if path is None:
            raise AssertionError(f"No canned answer for {url}")
        found = self.answers[path]
        if isinstance(found, list) and found and isinstance(found[0], Reply):
            found = found.pop(0) if len(found) > 1 else found[0]
        if isinstance(found, Exception):
            raise found
        return found if isinstance(found, Reply) else Reply(200, {}, found)


# put before SimpleTestCase
class ToolChecks:
    tool = None
    values = {}

    def ask(self, job, answers, **asked):
        canned = Canned(answers)
        tool = self.tool(self.values)
        tool.wait = lambda seconds: None
        with mock.patch.object(base, "send", canned):
            answer = tool.run(job, Ask(**asked))
        self.sent = canned.sent
        for call in canned.sent:
            self.assertTrue(call["url"].startswith(self.tool.base + "/"), call["url"])
        return answer

    def refused(self, job, answers, **asked):
        with self.assertRaises(ToolError) as caught:
            self.ask(job, answers, **asked)
        for value in self.values.values():
            self.assertNotIn(value, str(caught.exception))
        return caught.exception.code

    def test_contract(self):
        t = self.tool
        self.assertIn(t.slug, providers.found())
        for address in (t.base, t.website, t.help_url, t.terms.source):
            self.assertTrue(address.startswith("https://"), address)
        for words in (t.name, t.brings, t.plan, t.terms.note, *t.notes.values()):
            self.assertTrue(words)
            self.assertFalse(any(d in words for d in DASHES), words)
        self.assertRegex(t.terms.read, r"\A20\d\d-\d\d-\d\d\Z")
        self.assertTrue(t.fields and len({f.name for f in t.fields}) == len(t.fields))
        self.assertEqual(set(self.values), {f.name for f in t.fields})
        self.assertEqual(set(t.values_ok(self.values)), set(self.values))
        self.assertTrue(set(t.jobs()) - {"balance"})
        self.assertTrue(set(t.last_choice) | set(t.notes) | set(t.batch) | set(t.most) <= set(JOBS))
        self.assertGreater(t.limit, 0)
        for job in t.jobs():
            for part in t.parts if job == "backlinks" else ("",):
                price = t.cost(job, Ask(keywords=("a", "b"), keyword="a", part=part, limit=100, depth=10))
                self.assertGreaterEqual(price, 0, f"{job} {part}")
                self.assertTrue(price or job in ("balance", *t.free), f"say what {job} {part} costs")


# the made-up tool is on
class WithFake:
    def setUp(self):
        super().setUp()
        self.enterContext(override_settings(DEBUG=True, DATAKEYS_FAKE=True))

    def add_key(self, user, word="good", limit=5, tool=Fake.slug):
        keys.save(user, tool, {"key": f"test-key-{word}"}, limit)
        return keys.of(user)[tool]


def later(**delta):
    now = timezone.now() + timezone.timedelta(**delta)
    return mock.patch("django.utils.timezone.now", return_value=now)

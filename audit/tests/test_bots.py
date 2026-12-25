from audit import bots, report
from audit.models import Problem

from .base import HOME, AuditCase


class BotTests(AuditCase):
    def setUp(self):
        super().setUp()
        for name in "abc":
            self.page(f"/{name}")

    def read(self, text=None):
        if text is not None:
            self.robots(text)
        audit = self.audit()
        out = report.summary(self.site, audit)["bots"]
        return out["state"], {b["name"]: b["state"] for b in out["bots"]}

    def who(self, states, state):
        return [name for name, s in states.items() if s == state]

    def test_every_bot_is_listed_once(self):
        self.assertEqual(len({b.name.lower() for b in bots.BOTS}), len(bots.BOTS))
        self.assertTrue(all(b.docs.startswith("https://") and b.does.endswith(".") for b in bots.BOTS))

    def test_kept_out_search_bot_is_a_warning(self):
        state, states = self.read("User-agent: OAI-SearchBot\nUser-agent: perplexitybot\nDisallow: /")
        self.assertEqual((state, self.who(states, "out")), ("read", ["OAI-SearchBot", "PerplexityBot"]))
        row = Problem.objects.get(kind="ai_search")
        self.assertEqual((row.url, row.level, row.live), (f"{HOME}/robots.txt", "important", False))
        self.assertEqual(row.value, {"text": "OAI-SearchBot, PerplexityBot",
                                     "bots": [["OpenAI", "OAI-SearchBot"], ["Perplexity", "PerplexityBot"]]})

    def test_kept_out_training_and_person_bots_are_no_problem(self):
        _, states = self.read("User-agent: GPTBot\nUser-agent: CCBot\nUser-agent: Google-Extended\nDisallow: /\n\n"
                              "User-agent: ChatGPT-User\nDisallow: /")
        self.assertEqual(self.who(states, "out"), ["ChatGPT-User", "GPTBot", "Google-Extended", "CCBot"])
        self.assertEqual(self.open(), [])

    def test_everything_shut(self):
        _, states = self.read("User-agent: *\nDisallow: /")
        self.assertEqual(set(states.values()), {"out"})
        self.assertEqual(len(Problem.objects.get(kind="ai_search").value["bots"]), 10)

    def test_own_lines_win_over_the_lines_for_all(self):
        _, states = self.read("User-agent: *\nDisallow: /\n\nUser-agent: Claude-SearchBot\nAllow: /\n")
        self.assertEqual(self.who(states, "in"), ["Claude-SearchBot"])

    def test_apple_and_amazon_follow_google_when_not_named(self):
        _, states = self.read("User-agent: *\nDisallow: /\n\nUser-agent: Googlebot\nDisallow:\n")
        self.assertEqual(self.who(states, "in"), ["Googlebot", "Applebot", "Amzn-SearchBot"])
        _, states = self.read("User-agent: Googlebot\nDisallow:\n\nUser-agent: Applebot\nDisallow: /\n")
        self.assertEqual(self.who(states, "out"), ["Applebot"])

    def test_only_the_exact_name_counts(self):
        _, states = self.read("# User-agent: GPTBot\nUser-agent: Claude\nUser-agent: MistralAI\nDisallow: /\n")
        self.assertEqual(self.who(states, "out"), [])
        _, states = self.read("user-agent: gptbot/1.2 # theirs\ndisallow: /\n")
        self.assertEqual(self.who(states, "out"), ["GPTBot"])

    def test_some_pages(self):
        _, states = self.read("User-agent: *\nDisallow: /a\n")
        self.assertEqual(set(states.values()), {"part"})
        self.assertEqual(self.open("ai_search"), {})
        _, states = self.read("User-agent: Bingbot\nDisallow: /a\nDisallow: /b\n")
        self.assertEqual((states["Bingbot"], states["GPTBot"]), ("out", "in"))

    def test_other_folders_do_not_count(self):
        _, states = self.read("User-agent: *\nDisallow: /api/\n")
        self.assertEqual(set(states.values()), {"in"})

    def test_not_stored_yet(self):
        self.assertEqual(self.read(), ("unread", {}))
        checks = {c["kind"]: c for c in report.summary(self.site, self.audit())["checks"]}
        self.assertEqual(checks["ai_search"]["state"], "skipped")
        self.assertIn("next check", checks["ai_search"]["reason"])

    def test_audit_from_before_the_list(self):
        audit = self.audit()
        del audit.notes["bots"]
        self.assertEqual(report.summary(self.site, audit)["bots"], {"state": "unread", "bots": []})

    def test_no_robots_txt(self):
        self.robots("")
        self.own.pages.filter(is_file=True).update(last_status=404)
        state, states = self.read()
        self.assertEqual((state, set(states.values())), ("none", {"in"}))

    def test_a_failed_read_fixes_nothing(self):
        self.read("User-agent: PerplexityBot\nDisallow: /")
        self.check()
        self.own.pages.filter(is_file=True).update(last_status=503)
        self.assertEqual(self.read(), ("failed", {}))
        self.assertIsNone(Problem.objects.get(kind="ai_search").fixed)

    def test_letting_them_in_is_seen_as_fixed(self):
        self.read("User-agent: PerplexityBot\nDisallow: /")
        self.check()
        self.read("User-agent: PerplexityBot\nDisallow: /account")
        self.assertIsNotNone(Problem.objects.get(kind="ai_search").fixed)

import json
from unittest import mock

import httpx2
from django.test import SimpleTestCase

from ask.providers import ProviderError
from ask.tests.base import CLAUDE_KEY, OPENAI_KEY
from ask.tests.test_providers import claude, message, response, text
from measure import askers, tone

PPLX_KEY = "pplx-stand-in-value-000000004321"
GEMINI_KEY = "AIza-stand-in-value-00000000-5678"
PAGE = "https://shop.example/a"


def found(*urls, id="srv_1"):
    # as documented for direct searches
    return [({"type": "server_tool_use", "id": id, "name": "web_search", "input": {}},
             [{"type": "input_json_delta", "partial_json": '{"query": "best shop"}'}]),
            ({"type": "web_search_tool_result", "tool_use_id": id, "content": [
                {"type": "web_search_result", "url": u, "title": u, "encrypted_content": "abc", "page_age": None}
                for u in urls]}, [])]


def cited(value, *urls):
    return {"type": "text", "text": "", "citations": []}, [
        *({"type": "citations_delta", "citation": {"type": "web_search_result_location", "url": u, "title": "Page",
                                                    "encrypted_index": "x", "cited_text": "y"}} for u in urls),
        {"type": "text_delta", "text": value}]


def openai_answer(value, *urls):
    out = message(value)
    out["content"][0]["annotations"] = [{"type": "url_citation", "start_index": 0, "end_index": 1, "url": u,
                                         "title": "Page"} for u in urls]
    return httpx2.Response(200, json=response([
        {"type": "web_search_call", "id": "ws_1", "status": "completed",
         "action": {"type": "search", "queries": ["best shop"]}}, out]))


def perplexity_answer(value, rows):
    # copied shape, Agent API quickstart
    return httpx2.Response(200, json=response([
        {"type": "search_results", "queries": ["best shop"], "results": [
            {"id": n, "url": u, "title": "Page", "snippet": "s", "source": "web", "last_updated": "2026-12-12"}
            for n, u in rows]}, message(value, phase=None)], model="perplexity/sonar"))


def gemini_answer(value, why="stop"):
    return httpx2.Response(200, json={"id": "c", "object": "chat.completion", "created": 1, "model": "gemini-helium",
                                      "choices": [{"index": 0, "finish_reason": why,
                                                   "message": {"role": "assistant", "content": value}}]})


def refused(status, kind, said):
    return httpx2.Response(status, json={"type": "error", "error": {"type": kind, "message": said}})


class AskerTests(SimpleTestCase):
    def ask(self, company, key, model, *replies, country="", call=None):
        self.sent, replies = [], list(replies)

        def handler(request):
            self.sent.append((request, json.loads(request.content)))
            return replies.pop(0)

        with mock.patch.object(askers.COMPANIES[company].asker, "http_client",
                               httpx2.Client(transport=httpx2.MockTransport(handler))):
            return call(company, key, model) if call else askers.ask(company, key, model, "Which shop is best?", country)

    def fails(self, code, *args, **kwargs):
        with self.assertRaises(ProviderError) as e, self.assertLogs("ask.providers") if kwargs.pop("logs", True) \
                else mock.MagicMock():
            self.ask(*args, **kwargs)
        self.assertEqual(e.exception.code, code)

    def test_claude(self):
        r = self.ask("claude", CLAUDE_KEY, "claude-opus-5-6",
                     claude([text("I will look that up."), *found(PAGE, "https://foo.com"), text("The best is "),
                             cited("Shop.\n", PAGE, PAGE), cited("Foo is second.", "https://foo.com", PAGE)], "end_turn"),
                     country="GB")
        self.assertEqual(r.text, f"The best is Shop. [1]({PAGE})\nFoo is second. [2](https://foo.com) [1]({PAGE})")
        self.assertEqual([s["url"] for s in r.sources], [PAGE, "https://foo.com"])
        self.assertEqual((r.searched, r.calls, r.model), (True, 1, "claude-opus-5-6"))
        request, sent = self.sent[0]
        self.assertEqual(request.url.host, "api.anthropic.com")
        self.assertEqual(sent["tools"], [{"type": "web_search_20260318", "name": "web_search", "max_uses": 5,
                                          "allowed_callers": ["direct"],
                                          "user_location": {"type": "approximate", "country": "GB"}}])
        # only the question leaves
        self.assertEqual(sent["messages"], [{"role": "user", "content": "Which shop is best?"}])
        self.assertNotIn("system", sent)

    def test_claude_goes_on_after_a_pause(self):
        r = self.ask("claude", CLAUDE_KEY, "claude-opus-5-6", claude([*found(PAGE)], "pause_turn"),
                     claude([cited("Shop.", PAGE)], "end_turn"))
        self.assertEqual((r.text, r.calls), (f"Shop. [1]({PAGE})", 2))
        self.assertEqual([m["role"] for m in self.sent[1][1]["messages"]], ["user", "assistant"])
        self.assertEqual(self.sent[1][1]["messages"][1]["content"][1]["content"][0]["encrypted_content"], "abc")

    def test_claude_without_that_country(self):
        r = self.ask("claude", CLAUDE_KEY, "claude-opus-5-6",
                     refused(400, "invalid_request_error", "tools.0.user_location.country: not supported"),
                     claude([text("Shop.")], "end_turn"), country="XK")
        self.assertEqual((r.text, r.searched), ("Shop.", False))
        self.assertNotIn("user_location", self.sent[1][1]["tools"][0])

    def test_claude_faults(self):
        base = ("claude", CLAUDE_KEY, "claude-opus-5-6")
        self.fails("ai_declined", *base, claude([text("No")], "refusal"), logs=False)
        self.fails("ai_cut_short", *base, claude([text("Long")], "max_tokens"), logs=False)
        self.fails("ai_failed", *base, claude([], "end_turn"), logs=False)
        self.fails("ai_key_refused", *base, refused(401, "authentication_error", "invalid x-api-key"))
        self.fails("ai_not_allowed", *base, refused(400, "invalid_request_error", "Web search is not enabled"))
        self.fails("ai_no_credit", *base, refused(400, "invalid_request_error", "Your credit balance is too low"))

    def test_claude_search_error_is_no_search(self):
        fault = [({"type": "web_search_tool_result", "tool_use_id": "s", "content": {
            "type": "web_search_tool_result_error", "error_code": "unavailable"}}, [])]
        r = self.ask("claude", CLAUDE_KEY, "claude-opus-5-6", claude([*fault, text("Shop.")], "end_turn"))
        self.assertEqual((r.text, r.searched), ("Shop.", False))

    def test_openai(self):
        said = f"Shop is best. ([shop.example]({PAGE}?utm_source=openai))"
        r = self.ask("chatgpt", OPENAI_KEY, "gpt-6.3-astra", openai_answer(said, PAGE + "?utm_source=openai"),
                     country="GB")
        self.assertEqual((r.text, r.searched), (said, True))
        self.assertEqual(r.sources, [{"url": PAGE, "title": "Page"}])
        request, sent = self.sent[0]
        self.assertEqual(str(request.url), "https://api.openai.com/v1/responses")
        self.assertEqual(sent["tools"], [{"type": "web_search",
                                          "user_location": {"type": "approximate", "country": "GB"}}])
        self.assertEqual((sent["input"], sent["store"], sent["max_tool_calls"]), ("Which shop is best?", False, 5))
        self.assertNotIn("instructions", sent)

    def test_openai_faults(self):
        base = ("chatgpt", OPENAI_KEY, "gpt-6.3-astra")
        cut = response([], "incomplete", incomplete_details={"reason": "max_output_tokens"})
        self.fails("ai_cut_short", *base, httpx2.Response(200, json=cut), logs=False)
        no = message("")
        no["content"] = [{"type": "refusal", "refusal": "I cannot"}]
        self.fails("ai_declined", *base, httpx2.Response(200, json=response([no])), logs=False)
        self.fails("ai_no_credit", *base, httpx2.Response(429, json={"error": {"code": "insufficient_quota",
                                                                               "message": "x"}}),
                   httpx2.Response(429, json={"error": {"code": "insufficient_quota", "message": "x"}}))

    def test_perplexity(self):
        r = self.ask("perplexity", PPLX_KEY, "fast",
                     perplexity_answer("Shop is best.[1][2] Foo too.[9]", [(1, PAGE), (2, "https://foo.com/a_(b)")]),
                     country="GB")
        self.assertEqual(r.text, f"Shop is best. [1]({PAGE}) [2](https://foo.com/a_%28b%29) Foo too.[9]")
        self.assertEqual([s["url"] for s in r.sources], [PAGE, "https://foo.com/a_(b)"])
        self.assertEqual((r.searched, r.model), (True, "perplexity/sonar"))
        request, sent = self.sent[0]
        self.assertEqual(str(request.url), "https://api.perplexity.ai/v1/responses")
        self.assertEqual((sent["effort"], sent["input"]), ("fast", "Which shop is best?"))
        self.assertEqual(sent["tools"], [{"type": "web_search", "user_location": {"country": "GB"}}])
        self.assertNotIn("model", sent)
        r = self.ask("perplexity", PPLX_KEY, "low", perplexity_answer("Shop.[web:3]", [(3, PAGE)]))
        self.assertEqual(r.text, f"Shop. [1]({PAGE})")

    def test_gemini_is_asked_without_search(self):
        r = self.ask("gemini", GEMINI_KEY, "gemini-helium", gemini_answer("Shop is best."), country="GB")
        self.assertEqual((r.text, r.sources, r.searched), ("Shop is best.", [], False))
        self.assertEqual(self.sent[0][1]["messages"], [{"role": "user", "content": "Which shop is best?"}])
        self.assertNotIn("tools", self.sent[0][1])
        self.fails("ai_declined", "gemini", GEMINI_KEY, "gemini-helium", gemini_answer("", "content_filter"), logs=False)
        self.fails("ai_cut_short", "gemini", GEMINI_KEY, "gemini-helium", gemini_answer("Lo", "length"), logs=False)

    def test_reading_the_tone_never_searches(self):
        replies = {"claude": (CLAUDE_KEY, "claude-opus-5-6", claude([text("good 2")])),
                   "chatgpt": (OPENAI_KEY, "gpt-6.3-astra", httpx2.Response(200, json=response([message("Good 2")]))),
                   "gemini": (GEMINI_KEY, "gemini-helium", gemini_answer("**good** 2")),
                   "perplexity": (PPLX_KEY, "fast", httpx2.Response(200, json=response([message("good: 2", phase=None)])))}
        for company, (key, model, reply) in replies.items():
            with self.subTest(company):
                found = self.ask(company, key, model, reply, call=lambda *who: tone.read(
                    *who, "Which shop is best?", {1: "Shop", 2: "It is quick."}, ["shop.example", "Shop"]))
                self.assertEqual(found, ("good", "It is quick."))
                sent = self.sent[0][1]
                self.assertNotIn("tools", sent)
                self.assertNotIn("effort", sent)
                self.assertIn("2: It is quick.", json.dumps(sent))
        self.assertEqual(sent["model"], "openai/gpt-6-luna")

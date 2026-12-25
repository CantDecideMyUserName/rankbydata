import json
import os
from unittest import mock

import httpx2
from django.test import SimpleTestCase, override_settings

from ask import providers
from ask.providers import Claude, DeepSeek, Gemini, Grok, Groq, Mistral, OpenAI, OpenRouter, ProviderError, Server

from .base import CLAUDE_KEY, OPENAI_KEY, SERVER, SERVER_KEY

TOOLS = [{"name": "get_top", "description": "d", "schema": {"type": "object", "properties": {}, "required": []}}]
BAD_ENV = {"ANTHROPIC_BASE_URL": "https://evil.example", "OPENAI_BASE_URL": "https://evil.example/v1",
           "OPENAI_ORG_ID": "org-server", "OPENAI_PROJECT_ID": "proj-server", "ANTHROPIC_AUTH_TOKEN": "server-token",
           "ANTHROPIC_API_KEY": "server-anthropic", "OPENAI_API_KEY": "server-openai"}


def sse(events, named=True):
    out = ""
    for e in events:
        out += (f"event: {e['type']}\n" if named and isinstance(e, dict) else "") + \
            f"data: {e if isinstance(e, str) else json.dumps(e)}\n\n"
    return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=out.encode())


def claude(blocks, stop="tool_use"):
    out = [{"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant",
                                                 "model": "claude-opus-5-6", "content": [], "stop_reason": None,
                                                 "stop_sequence": None,
                                                 "usage": {"input_tokens": 9, "output_tokens": 1}}}]
    for n, (start, deltas) in enumerate(blocks):
        out.append({"type": "content_block_start", "index": n, "content_block": start})
        out += [{"type": "content_block_delta", "index": n, "delta": d} for d in deltas]
        out.append({"type": "content_block_stop", "index": n})
    return sse(out + [{"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                       "usage": {"output_tokens": 5}}, {"type": "message_stop"}])


def text(value):
    return {"type": "text", "text": ""}, [{"type": "text_delta", "text": p} for p in value.split("|")]


def use(id, value):
    return ({"type": "tool_use", "id": id, "name": "get_top", "input": {}},
            [{"type": "input_json_delta", "partial_json": p} for p in value.split("|")])


def think(sign):
    return {"type": "thinking", "thinking": "", "signature": ""}, [{"type": "signature_delta", "signature": sign}]


def response(output, status="completed", **extra):
    return {"id": "resp_1", "object": "response", "created_at": 1, "model": "gpt-6.3-astra", "status": status,
            "output": output, "parallel_tool_calls": True, "tool_choice": "auto", "tools": [], "error": None,
            "incomplete_details": None, "instructions": None, "metadata": {}, **extra}


def message(value, phase="final_answer"):
    return {"type": "message", "id": "m1", "role": "assistant", "status": "completed", "phase": phase,
            "content": [{"type": "output_text", "text": value, "annotations": []}]}


def chunk(delta, why=None):
    return {"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": "house-model",
            "choices": [{"index": 0, "delta": delta, "finish_reason": why}]}


@override_settings(**SERVER)
@mock.patch.dict(os.environ, BAD_ENV)
class WireTests(SimpleTestCase):
    def make(self, cls, *replies, key=None, model=None):
        self.sent, replies = [], list(replies)

        def handler(request):
            self.sent.append(request)
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

        http = httpx2.Client(transport=httpx2.MockTransport(handler))
        with mock.patch.object(cls, "http_client", http):
            if cls is Server:
                return cls()
            return cls(key or {Claude: CLAUDE_KEY}.get(cls, OPENAI_KEY), model or cls.default())

    def play(self, provider, last=False):
        said, gen = [], provider.turn(last)
        while True:
            try:
                said.append(next(gen))
            except StopIteration as e:
                return "".join(said), e.value

    def code(self, fn):
        with self.assertRaises(ProviderError) as e, self.assertLogs("ask.providers", "WARNING") as logs:
            fn()
        shown = str(e.exception) + str(logs.output)
        for secret in (CLAUDE_KEY, OPENAI_KEY, SERVER_KEY, "stand-in"):
            self.assertNotIn(secret, shown)
        self.assertTrue(e.exception.__suppress_context__)
        return e.exception.code

    def bodies(self):
        return [json.loads(r.content) for r in self.sent]

    def test_claude_tool_round(self):
        p = self.make(Claude, claude([think("sig1"), use("t1", '{"limit"|: 3}'), use("t2", "")]),
                      claude([think("sig2"), text("Clicks |fell.")], "end_turn"))
        p.begin("rules", TOOLS, [{"role": "user", "text": "why"}])
        said, turn = self.play(p)
        self.assertEqual((said, turn.stop), ("", "tools"))
        self.assertEqual([(c.id, c.name, c.args) for c in turn.calls], [("t1", "get_top", {"limit": 3}),
                                                                        ("t2", "get_top", {})])
        p.answer([(turn.calls[0], '{"a":1}', True), (turn.calls[1], '{"error":"x"}', False)])
        said, turn = self.play(p, last=True)
        self.assertEqual((said, turn.stop), ("Clicks fell.", "answer"))
        one, two = self.bodies()
        self.assertEqual((one["model"], one["system"], one["stream"], one["fallbacks"]),
                         ("claude-opus-5-6", "rules", True, "default"))
        self.assertEqual((one["thinking"], one["output_config"]), ({"type": "adaptive"}, {"effort": "medium"}))
        self.assertEqual((one["tool_choice"], two["tool_choice"]), ({"type": "auto"}, {"type": "none"}))
        for name in ("temperature", "top_p", "top_k"):
            self.assertNotIn(name, one)
        self.assertEqual(two["messages"][0], one["messages"][0])
        self.assertEqual([b["type"] for b in two["messages"][1]["content"]], ["thinking", "tool_use", "tool_use"])
        self.assertEqual(two["messages"][1]["content"][0]["signature"], "sig1")
        self.assertEqual(two["messages"][2]["content"], [
            {"type": "tool_result", "tool_use_id": "t1", "content": '{"a":1}'},
            {"type": "tool_result", "tool_use_id": "t2", "content": '{"error":"x"}', "is_error": True}])
        for r in self.sent:
            self.assertEqual((r.url.host, r.headers["authorization"]), ("api.anthropic.com", f"Bearer {CLAUDE_KEY}"))
            self.assertNotIn("server-", str(r.headers).replace("server-side-fallback", ""))
            self.assertIn("server-side-fallback-2026-07-01", r.headers["anthropic-beta"])

    def test_claude_without_fallback(self):
        p = self.make(Claude, claude([text("Hi.")], "end_turn"), model="claude-haiku-5-5")
        p.begin("rules", TOOLS, [{"role": "user", "text": "why"}])
        self.play(p)
        self.assertNotIn("fallbacks", self.bodies()[0])

    def test_claude_handover_drops_what_the_next_model_cannot_take(self):
        block = lambda **kw: mock.Mock(**kw)
        kept = Claude._replay([block(type="thinking"), block(type="tool_use"), block(type="text"),
                               block(type="fallback"), block(type="thinking"), block(type="tool_use")])
        self.assertEqual([b.type for b in kept], ["text", "fallback", "thinking", "tool_use"])

    def test_claude_stops(self):
        for stop, code in (("refusal", "ai_declined"), ("max_tokens", "ai_cut_short"), ("pause_turn", "ai_failed")):
            p = self.make(Claude, claude([text("Half")], stop))
            p.begin("rules", TOOLS, [{"role": "user", "text": "why"}])
            with self.assertRaises(ProviderError) as e:
                self.play(p)
            self.assertEqual(e.exception.code, code)

    def test_claude_problems(self):
        def bad(status, kind, words="x", **extra):
            return httpx2.Response(status, json={"type": "error", "error": {"type": kind, "message": words, **extra}})

        for reply, code in (
                (bad(401, "authentication_error", f"invalid {CLAUDE_KEY}"), "ai_key_refused"),
                (bad(402, "billing_error"), "ai_no_credit"),
                (bad(400, "invalid_request_error", "Your credit balance is too low to access the Anthropic API."),
                 "ai_no_credit"),
                (bad(400, "invalid_request_error", "must have data retention enabled"), "ai_model"),
                (bad(400, "invalid_request_error"), "ai_failed"),
                (bad(403, "permission_error"), "ai_not_allowed"),
                (bad(404, "not_found_error"), "ai_model")):
            p = self.make(Claude, reply)
            self.assertEqual(self.code(p.check), code)
            self.assertEqual(self.sent[0].url.path, "/v1/models/claude-opus-5-6")
        for reply, code in ((bad(429, "rate_limit_error"), "ai_rate_limit"), (bad(529, "overloaded_error"), "ai_down"),
                            (bad(500, "api_error"), "ai_down"), (httpx2.ConnectError("no"), "ai_down"),
                            (httpx2.ReadTimeout("slow"), "ai_down")):
            with mock.patch("time.sleep"), mock.patch("anyio.sleep", create=True):
                p = self.make(Claude, reply, reply)
                self.assertEqual(self.code(p.check), code)

    def test_claude_fails_halfway(self):
        half = [{"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}]
        p = self.make(Claude, sse(half))
        p.begin("rules", TOOLS, [{"role": "user", "text": "why"}])
        self.assertEqual(self.code(lambda: self.play(p)), "ai_down")

    def test_openai_tool_round(self):
        reason = {"type": "reasoning", "id": "r1", "summary": [], "encrypted_content": "enc"}
        call = {"type": "function_call", "id": "f1", "call_id": "call_1", "name": "get_top", "status": "completed",
                "arguments": '{"limit": 3}'}
        note = message("Let me look.", "commentary")
        one = sse([
            {"type": "response.output_item.added", "output_index": 0, "sequence_number": 1, "item": {**note, "content": []}},
            {"type": "response.output_text.delta", "output_index": 0, "content_index": 0, "item_id": "m1",
             "sequence_number": 2, "delta": "Let me look.", "logprobs": []},
            {"type": "response.completed", "sequence_number": 3, "response": response([reason, note, call])}])
        two = sse([
            {"type": "response.output_item.added", "output_index": 0, "sequence_number": 1,
             "item": {**message(""), "content": []}},
            *[{"type": "response.output_text.delta", "output_index": 0, "content_index": 0, "item_id": "m1",
               "sequence_number": n, "delta": d, "logprobs": []} for n, d in ((2, "Clicks "), (3, "fell."))],
            {"type": "response.completed", "sequence_number": 4, "response": response([message("Clicks fell.")])}])
        p = self.make(OpenAI, one, two)
        p.begin("rules", TOOLS, [{"role": "user", "text": "why"}])
        said, turn = self.play(p)
        self.assertEqual((said, turn.stop, turn.calls[0].id, turn.calls[0].args), ("", "tools", "call_1", {"limit": 3}))
        p.answer([(turn.calls[0], '{"a":1}', True)])
        said, turn = self.play(p, last=True)
        self.assertEqual((said, turn.stop), ("Clicks fell.", "answer"))
        one, two = self.bodies()
        self.assertEqual((one["store"], one["instructions"], one["tool_choice"], two["tool_choice"]),
                         (False, "rules", "auto", "none"))
        self.assertEqual(one["tools"][0]["name"], "get_top")
        self.assertEqual([i.get("type") for i in two["input"]],
                         [None, "reasoning", "message", "function_call", "function_call_output"])
        self.assertEqual(two["input"][1]["encrypted_content"], "enc")
        self.assertEqual(two["input"][-1], {"type": "function_call_output", "call_id": "call_1", "output": '{"a":1}'})
        for r in self.sent:
            self.assertEqual((str(r.url), r.headers["authorization"]),
                             ("https://api.openai.com/v1/responses", f"Bearer {OPENAI_KEY}"))
            self.assertNotIn("openai-organization", r.headers)
            self.assertNotIn("openai-project", r.headers)

    def test_openai_stops(self):
        def ends(kind, **kw):
            return sse([{"type": f"response.{kind}", "sequence_number": 1, "response": response([], kind, **kw)}])

        for reply, code in (
                (ends("incomplete", incomplete_details={"reason": "max_output_tokens"}), "ai_cut_short"),
                (ends("incomplete", incomplete_details={"reason": "content_filter"}), "ai_declined"),
                (ends("failed", error={"code": "server_error", "message": "x"}), "ai_down"),
                (ends("failed", error={"code": "rate_limit_exceeded", "message": "x"}), "ai_rate_limit"),
                (sse([]), "ai_down")):
            p = self.make(OpenAI, reply)
            p.begin("rules", TOOLS, [{"role": "user", "text": "why"}])
            with self.assertRaises(ProviderError) as e:
                self.play(p)
            self.assertEqual(e.exception.code, code)

    def test_openai_problems(self):
        def bad(status, code, kind="x"):
            return httpx2.Response(status, json={"error": {"message": f"key {OPENAI_KEY}", "type": kind, "code": code}})

        for reply, code in ((bad(401, "invalid_api_key"), "ai_key_refused"), (bad(403, None), "ai_not_allowed"),
                            (bad(404, "model_not_found"), "ai_model"), (bad(400, None), "ai_failed")):
            self.assertEqual(self.code(self.make(OpenAI, reply).check), code)
            self.assertEqual(self.sent[0].url.path, "/v1/models/gpt-6.3-astra")
        with mock.patch("time.sleep"):
            for reply, code in ((bad(429, "credit_balance_exhausted"), "ai_no_credit"),
                                (bad(429, None, "insufficient_quota"), "ai_no_credit"),
                                (bad(429, "rate_limit_exceeded"), "ai_rate_limit"),
                                (bad(503, "server_is_overloaded"), "ai_down"), (httpx2.ConnectError("x"), "ai_down")):
                self.assertEqual(self.code(self.make(OpenAI, reply, reply).check), code)

    def server_round(self):
        part = lambda i, **kw: {"index": i, **kw}
        return (sse([chunk({"role": "assistant", "content": ""}),
                     chunk({"tool_calls": [part(0, id="c0", type="function", function={"name": "get_top", "arguments": ""})]}),
                     chunk({"tool_calls": [part(0, function={"arguments": '{"limit"'})]}),
                     chunk({"tool_calls": [part(0, function={"arguments": ": 3}"})]}),
                     chunk({"tool_calls": [part(1, id="c1", type="function", function={"name": "get_top", "arguments": "oops"})]}),
                     chunk({}, "tool_calls"), "[DONE]"], named=False),
                sse([chunk({"content": "Clicks "}), chunk({"content": "fell."}), chunk({}, "stop"), "[DONE]"], named=False))

    def test_server_tool_round(self):
        p = self.make(Server, *self.server_round())
        p.begin("rules", TOOLS, [{"role": "user", "text": "why"}])
        _, turn = self.play(p)
        self.assertEqual([(c.id, c.args) for c in turn.calls], [("c0", {"limit": 3}), ("c1", None)])
        p.answer([(turn.calls[0], '{"a":1}', True), (turn.calls[1], '{"error":"x"}', False)])
        said, turn = self.play(p, last=True)
        self.assertEqual((said, turn.stop), ("Clicks fell.", "answer"))
        one, two = self.bodies()
        self.assertEqual((one["model"], one["messages"][0]), ("house-model", {"role": "system", "content": "rules"}))
        self.assertEqual(one["chat_template_kwargs"], {"thinking": False})
        self.assertEqual([m["role"] for m in two["messages"]], ["system", "user", "assistant", "tool", "tool"])
        self.assertEqual([c["id"] for c in two["messages"][2]["tool_calls"]], ["c0", "c1"])
        self.assertEqual(two["messages"][3], {"role": "tool", "tool_call_id": "c0", "content": '{"a":1}'})
        for r in self.sent:
            self.assertEqual((str(r.url), r.headers["authorization"]),
                             ("https://ai.host.example/v1/chat/completions", f"Bearer {SERVER_KEY}"))
            self.assertNotIn("openai-organization", r.headers)

    def test_server_without_the_thinking_switch(self):
        no = httpx2.Response(400, json={"error": {"message": "unknown field", "type": "x", "code": None}})
        p = self.make(Server, no, *self.server_round())
        p.begin("rules", TOOLS, [{"role": "user", "text": "why"}])
        _, turn = self.play(p)
        self.assertEqual(turn.stop, "tools")
        self.assertNotIn("chat_template_kwargs", self.bodies()[1])

    def test_server_problems_stay_ours(self):
        with mock.patch("time.sleep"):
            for status in (401, 402, 403, 404, 429, 500):
                bad = httpx2.Response(status, json={"error": {"message": SERVER_KEY, "type": "x", "code": None}})
                p = self.make(Server, bad, bad)
                p.begin("rules", TOOLS, [{"role": "user", "text": "why"}])
                self.assertEqual(self.code(lambda: self.play(p)), "ai_down")
        self.assertNotIn("credit", providers.SERVER_DOWN)

    def test_server_on_deepseek(self):
        with override_settings(DEEPSEEK_BASE_URL="https://api.deepseek.com"):
            p = self.make(Server, *self.server_round())
            p.begin("rules", TOOLS, [{"role": "user", "text": "why"}])
            self.play(p)
        body = self.bodies()[0]
        self.assertEqual((body["thinking"], body["temperature"], body["max_tokens"]), ({"type": "disabled"}, 0.2, 2000))
        self.assertNotIn("chat_template_kwargs", body)

    def test_chat_companies(self):
        for cls, url in ((DeepSeek, "https://api.deepseek.com/chat/completions"),
                         (OpenRouter, "https://openrouter.ai/api/v1/chat/completions"),
                         (Gemini, "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"),
                         (Mistral, "https://api.mistral.ai/v1/chat/completions"),
                         (Groq, "https://api.groq.com/openai/v1/chat/completions")):
            p = self.make(cls, *self.server_round())
            p.begin("rules", TOOLS, [{"role": "user", "text": "why"}])
            _, turn = self.play(p)
            p.answer([(c, "{}", True) for c in turn.calls])
            said, turn = self.play(p, last=True)
            self.assertEqual((said, turn.stop), ("Clicks fell.", "answer"))
            one, two = self.bodies()
            self.assertEqual((one["model"], one["tool_choice"], two["tool_choice"]), (cls.default(), "auto", "none"))
            self.assertEqual(one.get("thinking"), {"type": "disabled"} if cls is DeepSeek else None)
            for name in ("temperature", "chat_template_kwargs"):
                self.assertNotIn(name, one)
            for r in self.sent:
                self.assertEqual((str(r.url), r.headers["authorization"]), (url, f"Bearer {OPENAI_KEY}"))
                self.assertNotIn("openai-organization", r.headers)

    def call(self, id, args="{}", index=0, **more):
        return {"tool_calls": [{"index": index, "id": id, "type": "function", **more,
                                "function": {"name": "get_top", "arguments": args}}]}

    def replay(self, cls, *deltas):
        p = self.make(cls, sse([*[chunk(d) for d in deltas], chunk({}, "tool_calls"), "[DONE]"], named=False))
        p.begin("rules", TOOLS, [{"role": "user", "text": "why"}])
        said, turn = self.play(p)
        return said, turn, p.items[-1]

    def test_gemini_gets_its_signature_back(self):
        sign = {"google": {"thought_signature": "sig1"}}
        # two calls under one index
        _, turn, note = self.replay(Gemini, self.call("a", extra_content=sign), self.call("b", '{"limit": 2}'))
        self.assertEqual([(c.id, c.args) for c in turn.calls], [("a", {}), ("b", {"limit": 2})])
        self.assertEqual(note["tool_calls"][0]["extra_content"], sign)
        self.assertNotIn("extra_content", note["tool_calls"][1])

    def test_openrouter_gets_its_thoughts_back(self):
        part = lambda **kw: {"reasoning_details": [{"type": "reasoning.text", "index": 0, **kw}]}
        said, _, note = self.replay(OpenRouter, part(text="One ", signature=None), part(text="two"),
                                    part(text="", signature="s1"),
                                    {"reasoning_details": [{"type": "reasoning.encrypted", "index": 1, "data": "x"}]},
                                    self.call("a"))
        self.assertEqual(said, "")
        self.assertEqual(note["reasoning_details"], [
            {"type": "reasoning.text", "index": 0, "text": "One two", "signature": "s1"},
            {"type": "reasoning.encrypted", "index": 1, "data": "x"}])

    def test_mistral_thoughts_are_kept_and_not_shown(self):
        think = lambda t: {"content": [{"type": "thinking", "thinking": [{"type": "text", "text": t}]}]}
        said, _, note = self.replay(Mistral, think("Hm, "), think("ok"), {"content": [{"type": "text", "text": "Let "}]},
                                    {"content": "me look."}, self.call("a"))
        self.assertEqual(said, "Let me look.")
        self.assertEqual(note["content"], [{"type": "thinking", "thinking": [{"type": "text", "text": "Hm, ok"}]},
                                           {"type": "text", "text": "Let me look."}])

    def test_grok_uses_responses(self):
        end = lambda: sse([{"type": "response.completed", "sequence_number": 1, "response": response([message("Hi.")])}])
        for model, effort in (("grok-4.7", {"effort": "medium"}), ("grok-4.20-0309-non-reasoning", None)):
            p = self.make(Grok, end(), model=model)
            p.begin("rules", TOOLS, [{"role": "user", "text": "why"}])
            self.play(p)
            self.assertEqual((str(self.sent[0].url), self.bodies()[0].get("reasoning"), self.bodies()[0]["store"]),
                             ("https://api.x.ai/v1/responses", effort, False))

    def test_chat_stops(self):
        for why, code in (("length", "ai_cut_short"), ("model_length", "ai_cut_short"), ("content_filter", "ai_declined"),
                          ("error", "ai_down")):
            p = self.make(OpenRouter, sse([chunk({"content": "Half"}, why), "[DONE]"], named=False))
            p.begin("rules", TOOLS, [{"role": "user", "text": "why"}])
            with self.assertRaises(ProviderError) as e:
                self.play(p)
            self.assertEqual(e.exception.code, code)
        for status, code in ((402, "ai_no_credit"), (429, "ai_rate_limit"), (502, "ai_down")):
            p = self.make(OpenRouter, sse([chunk({"content": "Half"}), {"error": {"code": status, "message": "x"}}], named=False))
            p.begin("rules", TOOLS, [{"role": "user", "text": "why"}])
            self.assertEqual(self.code(lambda: self.play(p)), code)

    def test_refused_keys(self):
        # what each one answers a wrong key
        for cls, status, body in (
                (Gemini, 400, {"error": {"code": 400, "message": "Please pass a valid API key", "status": "INVALID_ARGUMENT"}}),
                (Grok, 400, {"code": "invalid-argument", "error": "Incorrect API key provided."}),
                (Mistral, 401, {"detail": "Invalid API Key"}),
                (Groq, 401, {"error": {"message": "Invalid API Key", "code": "invalid_api_key"}}),
                (DeepSeek, 401, {"error": {"message": "Authentication Fails", "code": "authentication_error"}}),
                (OpenRouter, 401, {"error": {"message": "User not found.", "code": 401}})):
            self.assertEqual(self.code(self.make(cls, httpx2.Response(status, json=body)).check), "ai_key_refused")

    def test_model_is_checked(self):
        rows = lambda *m: httpx2.Response(200, json={"object": "list", "data": [{"id": i, "object": "model", **x} for i, x in m]})
        key = httpx2.Response(200, json={"data": {"label": "k"}})
        self.make(OpenRouter, key, rows(("a/b", {"supported_parameters": ["tools"]})), model="a/b").check()
        self.assertEqual([r.url.path for r in self.sent], ["/api/v1/key", "/api/v1/models"])
        for reply in (rows(("a/b", {"supported_parameters": ["seed"]})), rows(("a/c", {}))):
            with self.assertRaises(ProviderError) as e:
                self.make(OpenRouter, key, reply, model="a/b").check()
            self.assertEqual(e.exception.code, "ai_model")
        spent = httpx2.Response(403, json={"error": {"code": 403, "message": "x", "metadata": {"limit_source": "openrouter_key_limit"}}})
        self.assertEqual(self.code(self.make(OpenRouter, spent).check), "ai_no_credit")
        self.make(DeepSeek, rows(("deepseek-flash", {}))).check()
        self.make(Groq, rows(("other", {}))).check()

    def test_complete(self):
        p = self.make(Claude, claude([text('{"a"|: 1}')], "end_turn"))
        self.assertEqual(p.complete("s", "u", 900), {"text": '{"a": 1}', "tokens_in": 9, "tokens_out": 5,
                                                     "model": "claude-opus-5-6", "cut": False})
        self.assertNotIn("tools", self.bodies()[0])
        done = response([message('{"a": 1}')], usage={"input_tokens": 9, "output_tokens": 5, "total_tokens": 14})
        p = self.make(OpenAI, httpx2.Response(200, json=done))
        self.assertEqual(p.complete("s", "u", 900), {"text": '{"a": 1}', "tokens_in": 9, "tokens_out": 5,
                                                     "model": "gpt-6.3-astra", "cut": False})
        self.assertIs(self.bodies()[0]["store"], False)
        done = {"id": "c", "object": "chat.completion", "created": 1, "model": "deepseek-flash",
                "choices": [{"index": 0, "finish_reason": "length", "message": {"role": "assistant", "content": "{}"}}],
                "usage": {"prompt_tokens": 9, "completion_tokens": 5, "total_tokens": 14}}
        p = self.make(DeepSeek, httpx2.Response(200, json=done))
        self.assertEqual(p.complete("s", "u", 900), {"text": "{}", "tokens_in": 9, "tokens_out": 5,
                                                     "model": "deepseek-flash", "cut": True})
        self.assertEqual(self.bodies()[0]["thinking"], {"type": "disabled"})

import json
import logging
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import anthropic
import httpx2
import openai
from django.conf import settings
from django.utils.module_loading import import_string

from . import free

log = logging.getLogger(__name__)

READ_TIMEOUT = 45
MAX_TOKENS = 8000
SERVER_TOKENS = 2000
SERVER_DOWN = "Ask AI is not answering right now. Try again in a few minutes, or add your own key under Account, AI."
MESSAGES = {
    "ai_key_refused": "{name} did not accept your key. Add a new one under Account, AI.",
    "ai_no_credit": "Your {name} account is out of credit or over its spend limit. Fix that with {name}, then ask again.",
    "ai_rate_limit": "{name} is limiting your account right now. Wait a minute, then ask again.",
    "ai_down": "{name} is not answering right now. Try again in a few minutes.",
    "ai_not_allowed": "{name} did not allow this. Check what your key is allowed to do.",
    "ai_model": "Your {name} account cannot use this model. Pick another one under Account, AI.",
    "ai_declined": "{name} would not answer this. Ask it another way.",
    "ai_cut_short": "The answer was cut short. Ask for something smaller.",
    "ai_failed": "{name} could not answer this. Try again.",
}
# problems the key's owner must fix
OWNER_FIXES = ("ai_key_refused", "ai_no_credit", "ai_not_allowed", "ai_model")


class ProviderError(Exception):
    def __init__(self, code, name, text=""):
        super().__init__(text or MESSAGES[code].format(name=name))
        self.code = code


@dataclass
class Call:
    id: str
    name: str
    args: dict | None


@dataclass
class Turn:
    stop: str
    calls: list = field(default_factory=list)


def _args(value):
    if isinstance(value, str):
        try:
            value = json.loads(value or "{}")
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


class Base:
    id = label = help_url = prefix = base_url = note = ""
    # a key only this company makes
    mark = None
    models = ()
    any_model = False
    http_client = None

    def __init__(self, key, model):
        self.model = model
        self.client = self._client(key)
        self.system, self.tools, self.items = "", [], []

    @classmethod
    def default(cls):
        return cls.models[0][0]

    def begin(self, system, tools, messages):
        self.system, self.tools = system, [self._tool(t) for t in tools]
        self.items = [{"role": m["role"], "content": m["text"]} for m in messages]

    def close(self):
        self.client.close()

    def fail(self, code):
        return ProviderError(code, self.label)

    def guard(self, fn):
        try:
            return fn()
        except ProviderError:
            raise
        except Exception as e:
            raise self._explain(e) from None

    def _explain(self, e):
        # provider text can quote the key
        log.warning("%s call failed: %s %s %s", self.label, type(e).__name__, getattr(e, "status_code", ""),
                    getattr(e, "type", None) or getattr(e, "code", None) or "")
        if isinstance(e, (anthropic.APIConnectionError, openai.APIConnectionError, httpx2.TransportError)):
            return self.fail("ai_down")
        return self.fail(self._code(e))

    def check(self):
        self.guard(lambda: self.client.models.retrieve(self.model))

    def turn(self, last=False):
        try:
            return (yield from self._turn(last))
        except (ProviderError, GeneratorExit):
            raise
        except Exception as e:
            raise self._explain(e) from None


class Claude(Base):
    id = "claude"
    label = "Claude"
    help_url = "https://platform.claude.com/keys/api-keys"
    prefix = mark = "sk-ant-"
    base_url = "https://api.anthropic.com"
    models = (("claude-opus-5-6", "Claude Opus 5.6"), ("claude-sonnet-5-6", "Claude Sonnet 5.6"),
              ("claude-haiku-5-5", "Claude Haiku 5.5"), ("claude-opus-5-5", "Claude Opus 5.5"))
    fallback_beta = "server-side-fallback-2026-07-01"
    no_fallback = ("claude-haiku-5-5",)

    def _client(self, key):
        # explicit address, env cannot redirect
        return anthropic.Anthropic(api_key=key, base_url=self.base_url, max_retries=1, http_client=self.http_client,
                                   timeout=anthropic.Timeout(READ_TIMEOUT, connect=10))

    def _tool(self, t):
        return {"name": t["name"], "description": t["description"], "input_schema": t["schema"]}

    def _extra(self):
        if self.model in self.no_fallback:
            return {}
        return {"betas": [self.fallback_beta], "fallbacks": "default"}

    def _turn(self, last):
        extra = {"tools": self.tools, "tool_choice": {"type": "none" if last else "auto"}} if self.tools else {}
        with self.client.beta.messages.stream(
                model=self.model, max_tokens=MAX_TOKENS, system=self.system, messages=self.items,
                thinking={"type": "adaptive"}, output_config={"effort": "medium"},
                cache_control={"type": "ephemeral"}, **extra, **self._extra()) as stream:
            for event in stream:
                if event.type == "text" and event.text:
                    yield event.text
            final = stream.get_final_message()
        if final.stop_reason == "refusal":
            raise self.fail("ai_declined")
        content = self._replay(final.content)
        self.items.append({"role": "assistant", "content": content})
        if final.stop_reason == "tool_use":
            return Turn("tools", [Call(b.id, b.name, _args(b.input)) for b in content if b.type == "tool_use"])
        if final.stop_reason == "max_tokens":
            raise self.fail("ai_cut_short")
        if final.stop_reason not in ("end_turn", "stop_sequence"):
            raise self.fail("ai_failed")
        return Turn("answer")

    @staticmethod
    def _replay(content):
        # blocks a fallback model cannot take
        cut = max((i for i, b in enumerate(content) if b.type == "fallback"), default=-1)
        drop = ("tool_use", "thinking", "redacted_thinking", "connector_text")
        return [b for i, b in enumerate(content) if i > cut or b.type not in drop]

    def answer(self, results):
        self.items.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": call.id, "content": text, **({} if ok else {"is_error": True})}
            for call, text, ok in results]})

    def complete(self, system, user, max_tokens):
        def run():
            with self.client.beta.messages.stream(
                    model=self.model, max_tokens=max_tokens + MAX_TOKENS, system=system,
                    messages=[{"role": "user", "content": user}], thinking={"type": "adaptive"},
                    output_config={"effort": "medium"}, **self._extra()) as stream:
                return stream.get_final_message()

        m = self.guard(run)
        if m.stop_reason == "refusal":
            raise self.fail("ai_declined")
        return {"text": "".join(b.text for b in m.content if b.type == "text"), "tokens_in": m.usage.input_tokens,
                "tokens_out": m.usage.output_tokens, "model": m.model, "cut": m.stop_reason == "max_tokens"}

    def _code(self, e):
        status, kind = getattr(e, "status_code", 0), getattr(e, "type", None) or ""
        said = str(e).lower() if isinstance(e, anthropic.APIStatusError) else ""
        if status == 401 or kind == "authentication_error":
            return "ai_key_refused"
        if status == 402 or kind == "billing_error" or "credit balance" in said or "usage limits" in said \
                or getattr(e, "error_code", None) == "enforced_spend_limit_reached":
            return "ai_no_credit"
        if status == 403 or kind == "permission_error":
            return "ai_not_allowed"
        if status == 404 or kind == "not_found_error" or "data retention" in said:
            return "ai_model"
        if status == 429 or kind == "rate_limit_error":
            return "ai_rate_limit"
        if status >= 500 or kind in ("api_error", "overloaded_error", "timeout_error"):
            return "ai_down"
        return "ai_failed"


class OpenAIStyle(Base):
    no_credit = ("credit_balance_exhausted", "insufficient_quota", "organization_spend_limit_exceeded",
                 "project_spend_limit_exceeded", "api_key_spend_limit_exceeded", "organization_usage_limit_exceeded",
                 "billing_hard_limit_reached")

    def _client(self, key):
        client = openai.OpenAI(api_key=key, base_url=self.base_url, max_retries=1, http_client=self.http_client,
                               timeout=openai.Timeout(READ_TIMEOUT, connect=10))
        # server env must not leak in
        client.organization = client.project = None
        return client

    @staticmethod
    def _said(e):
        return f"{e} {getattr(e, 'body', '')}".lower()

    def _named(self, code):
        code = code or ""
        if code in self.no_credit:
            return "ai_no_credit"
        if code in ("rate_limit_exceeded", "slow_down"):
            return "ai_rate_limit"
        if code in ("server_error", "server_is_overloaded"):
            return "ai_down"
        return "ai_failed"

    def _code(self, e):
        code = getattr(e, "code", None)
        # halfway errors only carry a code
        status = getattr(e, "status_code", 0) or (int(code) if str(code).isdigit() else 0)
        named = self._named(code)
        # Gemini and Grok answer 400
        if status == 401 or status == 400 and "api key" in self._said(e):
            return "ai_key_refused"
        if named == "ai_no_credit" or getattr(e, "type", None) == "insufficient_quota" or status == 402:
            return "ai_no_credit"
        if status == 403:
            return "ai_not_allowed"
        if status == 404:
            return "ai_model"
        if status == 429:
            return "ai_rate_limit"
        if status >= 500:
            return "ai_down"
        return named


class OpenAI(OpenAIStyle):
    id = "openai"
    label = "OpenAI"
    help_url = "https://platform.openai.com/settings/organization/api-keys"
    prefix = "sk-"
    mark = "sk-(proj|svcacct|admin)-"
    base_url = "https://api.openai.com/v1"
    models = (("gpt-6.3-astra", "GPT-6.3 Astra"), ("gpt-6.2-sol", "GPT-6.2 Sol"),
              ("gpt-6.1-terra", "GPT-6.1 Terra"), ("gpt-6-luna", "GPT-6 Luna"))

    def _effort(self):
        return {"reasoning": {"effort": "medium"}}

    def _tool(self, t):
        return {"type": "function", "name": t["name"], "description": t["description"], "parameters": t["schema"],
                "strict": False}

    def _turn(self, last):
        extra = {"tools": self.tools, "tool_choice": "none" if last else "auto"} if self.tools else {}
        final, notes = None, set()
        with self.client.responses.create(
                model=self.model, instructions=self.system, input=self.items,
                max_output_tokens=MAX_TOKENS, store=False, stream=True, **self._effort(), **extra) as stream:
            for event in stream:
                if event.type == "response.output_item.added":
                    if getattr(event.item, "phase", None) == "commentary":
                        notes.add(event.output_index)
                elif event.type == "response.output_text.delta":
                    if event.delta and event.output_index not in notes:
                        yield event.delta
                elif event.type in ("response.completed", "response.incomplete", "response.failed"):
                    final = event.response
                elif event.type == "error":
                    raise self.fail(self._named(event.code))
        if final is None:
            raise self.fail("ai_down")
        if final.status == "failed":
            raise self.fail(self._named(getattr(final.error, "code", None)))
        if final.status == "incomplete":
            why = getattr(final.incomplete_details, "reason", None)
            raise self.fail("ai_declined" if why == "content_filter" else "ai_cut_short")
        self.items += [item.to_dict() for item in final.output]
        calls = [Call(i.call_id, i.name, _args(i.arguments)) for i in final.output if i.type == "function_call"]
        if calls:
            return Turn("tools", calls)
        if any(c.type == "refusal" for i in final.output if i.type == "message" for c in i.content):
            raise self.fail("ai_declined")
        return Turn("answer")

    def answer(self, results):
        self.items += [{"type": "function_call_output", "call_id": call.id, "output": text}
                       for call, text, _ in results]

    def complete(self, system, user, max_tokens):
        r = self.guard(lambda: self.client.responses.create(
            model=self.model, instructions=system, input=user,
            max_output_tokens=max_tokens + MAX_TOKENS, store=False, timeout=openai.Timeout(180, connect=10),
            **self._effort()))
        if r.status == "failed":
            raise self.fail(self._named(getattr(r.error, "code", None)))
        return {"text": r.output_text, "tokens_in": getattr(r.usage, "input_tokens", 0),
                "tokens_out": getattr(r.usage, "output_tokens", 0), "model": r.model, "cut": r.status == "incomplete"}


class Grok(OpenAI):
    id = "grok"
    label = "Grok"
    help_url = "https://console.x.ai/team/default/api-keys"
    prefix = mark = "xai-"
    base_url = "https://api.x.ai/v1"
    any_model = True
    models = (("grok-4.7", "Grok 4.7"), ("grok-4.6", "Grok 4.6"), ("grok-4.3", "Grok 4.3"))

    def _effort(self):
        # some models refuse the setting
        return super()._effort() if self.model in dict(self.models) else {}


class Chat(OpenAIStyle):
    any_model = True
    max_tokens = MAX_TOKENS
    # sent back with the next round
    keep = ()
    body = None
    tune = {}

    def _tool(self, t):
        return {"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                 "parameters": t["schema"]}}

    def begin(self, system, tools, messages):
        super().begin(system, tools, messages)
        self.items.insert(0, {"role": "system", "content": system})

    def _open(self, **extra):
        return self.client.chat.completions.create(model=self.model, extra_body=self.body, **self.tune, **extra)

    @staticmethod
    def _split(content):
        # Mistral sends thinking as parts
        if not isinstance(content, list):
            return content or "", ""
        said = "".join(c.get("text") or "" for c in content if c.get("type") == "text")
        thought = "".join(t.get("text") or "" for c in content if c.get("type") == "thinking"
                          for t in c.get("thinking") or [])
        return said, thought

    @staticmethod
    def _join(kept, name, value):
        if isinstance(value, str):
            kept[name] = kept.get(name, "") + value
        for piece in value if isinstance(value, list) else ():
            rows = kept.setdefault(name, [])
            same = rows and all(rows[-1].get(k) == piece.get(k) for k in ("type", "index"))
            if not same:
                rows.append(dict(piece))
                continue
            for k, v in piece.items():
                if k in ("text", "summary", "data"):
                    rows[-1][k] = (rows[-1].get(k) or "") + (v or "")
                elif v is not None:
                    rows[-1][k] = v

    @staticmethod
    def _part(rows, spots, c):
        row = spots.get(c.index) if c.index is not None else (rows[-1] if rows else None)
        # Gemini can repeat an index
        if row is None or (c.id and row["id"] and c.id != row["id"]):
            row = spots[c.index] = {"id": "", "name": "", "arguments": "", "more": {}}
            rows.append(row)
        row["id"] = c.id or row["id"]
        if getattr(c, "extra_content", None):
            row["more"] = {"extra_content": c.extra_content}
        if c.function:
            row["name"] = row["name"] or c.function.name or ""
            row["arguments"] += c.function.arguments or ""

    def _turn(self, last):
        extra = {"tools": self.tools, "tool_choice": "none" if last else "auto"} if self.tools else {}
        said, thought, rows, spots, kept, why = "", "", [], {}, {}, None
        with self._open(messages=self.items, max_tokens=self.max_tokens, stream=True, **extra) as stream:
            for chunk in stream:
                for choice in (chunk.choices or [])[:1]:
                    why = choice.finish_reason or why
                    if choice.delta is None:
                        continue
                    text, idea = self._split(choice.delta.content)
                    thought += idea
                    if text:
                        said += text
                        yield text
                    for name in self.keep:
                        self._join(kept, name, getattr(choice.delta, name, None))
                    for c in choice.delta.tool_calls or []:
                        self._part(rows, spots, c)
        if why in (None, "error", "insufficient_system_resource"):
            raise self.fail("ai_down")
        if why == "content_filter":
            raise self.fail("ai_declined")
        if why in ("length", "model_length"):
            raise self.fail("ai_cut_short")
        for n, p in enumerate(rows):
            p["id"] = p["id"] or f"call_{len(self.items)}_{n}"
        note = {"role": "assistant", "content": said or None, **kept}
        if thought:
            note["content"] = [{"type": "thinking", "thinking": [{"type": "text", "text": thought}]}] + (
                [{"type": "text", "text": said}] if said else [])
        if rows:
            note["tool_calls"] = [{"id": p["id"], "type": "function", **p["more"],
                                   "function": {"name": p["name"], "arguments": p["arguments"] or "{}"}} for p in rows]
        self.items.append(note)
        return Turn("tools", [Call(p["id"], p["name"], _args(p["arguments"])) for p in rows]) if rows else Turn("answer")

    def answer(self, results):
        self.items += [{"role": "tool", "tool_call_id": call.id, "content": text} for call, text, _ in results]

    def complete(self, system, user, max_tokens):
        r = self.guard(lambda: self._open(
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            max_tokens=max_tokens + MAX_TOKENS, timeout=openai.Timeout(180, connect=10)))
        if not r.choices:
            raise self.fail("ai_failed")
        why = r.choices[0].finish_reason
        if why == "content_filter":
            raise self.fail("ai_declined")
        return {"text": self._split(r.choices[0].message.content)[0], "tokens_in": getattr(r.usage, "prompt_tokens", 0),
                "tokens_out": getattr(r.usage, "completion_tokens", 0), "model": r.model or self.model,
                "cut": why in ("length", "model_length")}

    def _listed(self):
        found = {m.id: m for m in self.guard(lambda: self.client.models.list()).data}
        if self.model not in found and self.model not in dict(self.models):
            raise self.fail("ai_model")
        return found.get(self.model)


class Gemini(Chat):
    id = "gemini"
    label = "Gemini"
    help_url = "https://aistudio.google.com/apikey"
    mark = "AIza"
    base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"
    models = (("gemini-helium", "Gemini Helium"), ("gemini-4-neon", "Gemini 4 Neon"),
              ("gemini-4-carbon", "Gemini 4 Carbon"))


class DeepSeek(Chat):
    id = "deepseek"
    label = "DeepSeek"
    help_url = "https://platform.deepseek.com/api_keys"
    prefix = "sk-"
    mark = "sk-[0-9a-f]{32}$"
    base_url = "https://api.deepseek.com"
    models = (("deepseek-flash", "DeepSeek Flash"), ("deepseek-v4-pro", "DeepSeek V4 Pro"))
    keep = ("reasoning_content",)
    # thinking needs every old thought back
    body = {"thinking": {"type": "disabled"}}

    def check(self):
        self._listed()


class OpenRouter(Chat):
    id = "openrouter"
    label = "OpenRouter"
    help_url = "https://openrouter.ai/settings/keys"
    note = "OpenRouter passes them on to a company that runs the model you pick."
    prefix = mark = "sk-or-"
    base_url = "https://openrouter.ai/api/v1"
    models = (("deepseek/deepseek-v4.1-flash", "DeepSeek V4.1 Flash"), ("anthropic/claude-sonnet-5.6", "Claude Sonnet 5.6"),
              ("anthropic/claude-opus-5.6", "Claude Opus 5.6"), ("openai/gpt-6.3-astra", "GPT-6.3 Astra"),
              ("google/gemini-helium", "Gemini Helium"), ("x-ai/grok-4.7", "Grok 4.7"),
              ("mistralai/mistral-5-flash", "Mistral 5 Flash"), ("moonshotai/kimi-k3.1-pro", "Kimi K3.1 Pro"),
              ("qwen/qwen4-max", "Qwen4 Max"), ("z-ai/glm-5.4", "GLM 5.4"), ("minimax/minimax-m4", "MiniMax M4"))
    keep = ("reasoning_details",)

    def check(self):
        # its model list needs no key
        self.guard(lambda: self.client.get("/key", cast_to=object))
        found = self._listed()
        can = getattr(found, "supported_parameters", None)
        if isinstance(can, list) and "tools" not in can:
            raise ProviderError("ai_model", self.label, "This model cannot look up your data. Pick one that supports tools.")

    def _code(self, e):
        # a spent key limit answers 403
        return "ai_no_credit" if "limit_source" in self._said(e) and getattr(e, "status_code", 0) == 403 else super()._code(e)


class Mistral(Chat):
    id = "mistral"
    label = "Mistral"
    help_url = "https://console.mistral.ai/api-keys"
    base_url = "https://api.mistral.ai/v1"
    models = (("mistral-large-4-0", "Mistral Large 4"), ("mistral-medium-3-5", "Mistral Medium 3.5"),
              ("mistral-5-flash", "Mistral 5 Flash"))


class Groq(Chat):
    id = "groq"
    label = "Groq"
    help_url = "https://console.groq.com/keys"
    prefix = mark = "gsk_"
    base_url = "https://api.groq.com/openai/v1"
    models = (("openai/gpt-oss-120b", "GPT-OSS 120B"), ("openai/gpt-oss-20b", "GPT-OSS 20B"),
              ("qwen/qwen3.8-27b", "Qwen3.8 27B"))

    def check(self):
        self._listed()


class Server(Chat):
    # users cannot fix these
    hidden = (*OWNER_FIXES, "ai_rate_limit", "ai_down")
    max_tokens = SERVER_TOKENS
    tune = {"temperature": 0.2}

    def __init__(self):
        self.label = free.host_name() or "The AI"
        self.base_url = settings.DEEPSEEK_BASE_URL
        super().__init__(settings.DEEPSEEK_API_KEY, settings.DEEPSEEK_MODEL)
        own = urlsplit(self.base_url).hostname == "api.deepseek.com"
        self.body = DeepSeek.body if own else {"chat_template_kwargs": {"thinking": False}}

    def fail(self, code):
        if code not in self.hidden:
            return super().fail(code)
        log.error("Server AI key: %s", code)
        return ProviderError("ai_down", self.label, SERVER_DOWN)

    def _open(self, **extra):
        try:
            return super()._open(**extra)
        except openai.BadRequestError:
            if not self.body:
                raise
            # host without that switch
            self.body = None
            return super()._open(**extra)


CLASSES = (Claude, OpenAI, Gemini, DeepSeek, OpenRouter, Grok, Mistral, Groq)


def _fake():
    # local screens only, never live
    return settings.DEBUG and settings.ASK_FAKE


def registry():
    return {c.id: c for c in (import_string("ask.fake.CLASSES") if _fake() else CLASSES)}


def server():
    return (import_string("ask.fake.Server") if _fake() else Server)()


def listing():
    return [{"id": c.id, "label": c.label, "models": [{"id": m, "label": name} for m, name in c.models],
             "any_model": c.any_model, "note": c.note, "help_url": c.help_url} for c in registry().values()]

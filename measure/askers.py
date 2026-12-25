import re
from dataclasses import dataclass, field

import anthropic
import openai

from ask import providers

from .mentions import tidy

WAIT = 180
MAX_TEXT = 40000
# searches one question may use
SEARCHES = 5
# a long search is continued
ROUNDS = 3


@dataclass
class Reply:
    text: str
    model: str = ""
    sources: list = field(default_factory=list)
    searched: bool = False
    calls: int = 1


def _place(country, **more):
    return {"user_location": {**more, "country": country}} if country else {}


# numbered links to the pages
class Notes:
    def __init__(self):
        self.pages = {}

    def link(self, url, title=""):
        url = tidy(url or "")
        if not url:
            return ""
        self.pages.setdefault(url, title or "")
        return f" [{list(self.pages).index(url) + 1}]({_safe(url)})"

    def rows(self):
        return [{"url": u, "title": t} for u, t in self.pages.items()]


def _safe(url):
    return url.replace("(", "%28").replace(")", "%29")


class AskClaude(providers.Claude):
    def ask(self, prompt, country=""):
        # Anthropic refuses countries it lacks
        try:
            return self.guard(lambda: self._ask(prompt, country))
        except _NoPlace:
            return self.guard(lambda: self._ask(prompt, ""))

    def _ask(self, prompt, country):
        tool = {"type": "web_search_20260318", "name": "web_search", "max_uses": SEARCHES,
                "allowed_callers": ["direct"], **_place(country, type="approximate")}
        items, blocks, calls = [{"role": "user", "content": prompt}], [], 0
        while True:
            calls += 1
            try:
                with self.client.beta.messages.stream(
                        model=self.model, max_tokens=providers.MAX_TOKENS, messages=items, tools=[tool],
                        thinking={"type": "adaptive"}, output_config={"effort": "medium"}, **self._extra()) as stream:
                    m = stream.get_final_message()
            except anthropic.BadRequestError as e:
                if country and calls == 1 and re.search("user_location|country", str(e)):
                    raise _NoPlace(self.label) from None
                raise
            blocks += m.content
            if m.stop_reason != "pause_turn" or calls == ROUNDS:
                break
            items.append({"role": "assistant", "content": self._replay(m.content)})
        if m.stop_reason == "refusal":
            raise self.fail("ai_declined")
        if m.stop_reason in ("max_tokens", "pause_turn"):
            raise self.fail("ai_cut_short")
        return self._read(blocks, m.model, calls)

    def _read(self, blocks, model, calls):
        last = max((n for n, b in enumerate(blocks) if b.type == "web_search_tool_result"), default=-1)
        notes, text = Notes(), ""
        for n, b in enumerate(blocks):
            cited = getattr(b, "citations", None) or []
            # "I will look that up"
            if b.type != "text" or n < last and not cited:
                continue
            marks = "".join(dict.fromkeys(notes.link(getattr(c, "url", ""), getattr(c, "title", "")) for c in cited))
            body = b.text.rstrip()
            text += body + marks + b.text[len(body):]
        # a failed search is no list
        found = any(b.type == "web_search_tool_result" and isinstance(b.content, list) for b in blocks)
        return Reply(text, model, notes.rows(), found, calls)

    def _code(self, e):
        # search is switched off there
        if getattr(e, "status_code", 0) == 400 and re.search("web.?search", str(e), re.I):
            return "ai_not_allowed"
        return super()._code(e)


class _NoPlace(providers.ProviderError):
    def __init__(self, name):
        super().__init__("ai_failed", name)


class _Responses:
    def _open(self, prompt, **body):
        r = self.guard(lambda: self.client.responses.create(
            input=prompt, max_output_tokens=providers.MAX_TOKENS, store=False,
            timeout=openai.Timeout(WAIT, connect=10), **body))
        if r.status == "failed":
            raise self.fail(self._named(getattr(r.error, "code", None)))
        if r.status == "incomplete":
            why = getattr(r.incomplete_details, "reason", None)
            raise self.fail("ai_declined" if why == "content_filter" else "ai_cut_short")
        said = [c for i in r.output if i.type == "message" and getattr(i, "phase", None) != "commentary"
                for c in i.content or []]
        if any(c.type == "refusal" for c in said):
            raise self.fail("ai_declined")
        return r, [c for c in said if c.type == "output_text"]


class AskOpenAI(_Responses, providers.OpenAI):
    def _body(self, country):
        return {"model": self.model, "max_tool_calls": SEARCHES,
                "tools": [{"type": "web_search", **_place(country, type="approximate")}], **self._effort()}

    def ask(self, prompt, country=""):
        r, said = self._open(prompt, **self._body(country))
        notes = Notes()
        for a in (a for c in said for a in c.annotations or [] if a.type == "url_citation"):
            notes.link(a.url, a.title)
        return Reply("\n\n".join(c.text for c in said), r.model, notes.rows(),
                     any(i.type == "web_search_call" for i in r.output))


class AskGemini(providers.Gemini):
    # Google bars collecting its search links
    def ask(self, prompt, country=""):
        r = self.guard(lambda: self._open(messages=[{"role": "user", "content": prompt}],
                                          max_tokens=providers.MAX_TOKENS, timeout=openai.Timeout(WAIT, connect=10)))
        if not r.choices:
            raise self.fail("ai_failed")
        why = r.choices[0].finish_reason
        if why == "content_filter":
            raise self.fail("ai_declined")
        if why in ("length", "model_length"):
            raise self.fail("ai_cut_short")
        return Reply(self._split(r.choices[0].message.content)[0], r.model or self.model)


class AskPerplexity(_Responses, providers.OpenAIStyle):
    id = "perplexity"
    label = "Perplexity"
    help_url = "https://console.perplexity.ai/"
    mark = "pplx-"
    base_url = "https://api.perplexity.ai/v1"
    # how hard it searches
    models = (("fast", "Fast"), ("low", "More searching"))

    def check(self):
        self.guard(lambda: self.client.models.list())

    def _body(self, country):
        tools = [{"type": "web_search", **_place(country)}]
        return {"extra_body": {"effort": self.model}, "tools": tools}

    def ask(self, prompt, country=""):
        r, said = self._open(prompt, **self._body(country))
        found = {}
        for item in r.output:
            if item.type == "search_results":
                for row in getattr(item, "results", None) or []:
                    row = row if isinstance(row, dict) else row.model_dump()
                    found[str(row.get("id"))] = row
        notes = Notes()

        def mark(m):
            row = found.get(m[1])
            return notes.link(row.get("url"), row.get("title")) if row else m[0]

        text = re.sub(r"\s?\[(?:web:)?(\d+)\](?!\()", mark, "\n\n".join(c.text for c in said))
        return Reply(text, r.model or "", notes.rows(), bool(found))

    # the levels always search
    def complete(self, system, user, max_tokens):
        said = self._open(user, model="openai/gpt-6-luna", instructions=system)[1]
        return {"text": "\n".join(c.text for c in said), "cut": False}


@dataclass(frozen=True)
class Company:
    id: str
    label: str
    asker: type
    # whose key it takes
    maker: str
    key_name: str
    searches: bool = True

    @property
    def provider(self):
        return self.asker.id


COMPANIES = {c.id: c for c in (
    Company("chatgpt", "ChatGPT", AskOpenAI, "OpenAI", "OpenAI key"),
    Company("gemini", "Gemini", AskGemini, "Google", "Gemini key", searches=False),
    Company("claude", "Claude", AskClaude, "Anthropic", "Claude key"),
    Company("perplexity", "Perplexity", AskPerplexity, "Perplexity", "Perplexity key"))}


def model_name(company, model):
    names = dict(COMPANIES[company].asker.models) if company in COMPANIES else {}
    return names.get(model, model)


def ask(company, key, model, prompt, country=""):
    asker = COMPANIES[company].asker(key, model)
    try:
        reply = asker.ask(prompt, country)
    finally:
        asker.close()
    reply.text = reply.text.replace("\x00", "").strip()[:MAX_TEXT]
    if not reply.text:
        raise asker.fail("ai_failed")
    return reply


def complete(company, key, model, system, user):
    asker = COMPANIES[company].asker(key, model)
    try:
        said = asker.complete(system, user, 50)
    finally:
        asker.close()
    if said["cut"]:
        raise asker.fail("ai_cut_short")
    return said["text"] or ""

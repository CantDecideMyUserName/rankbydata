import json
import time

from . import free
from .providers import CLASSES as REAL
from .providers import Base, Call, Turn

# last word of the key picks the problem
TROUBLE = {"bad": "ai_key_refused", "credit": "ai_no_credit", "limit": "ai_rate_limit", "down": "ai_down"}


class Client:
    def close(self):
        pass


class Fake(Base):
    def _client(self, key):
        self.word = key.rsplit("-", 1)[-1]
        self.heard = []
        return Client()

    def _tool(self, t):
        return t

    def check(self):
        if self.word == "bad":
            raise self.fail("ai_key_refused")

    def _turn(self, last):
        if self.word in TROUBLE:
            raise self.fail(TROUBLE[self.word])
        if not self.heard:
            time.sleep(8 if self.word == "slow" else 0)
            return Turn("tools", [Call("1", "get_performance", {}),
                                  Call("2", "get_top", {"what": "queries", "order": "lost", "limit": 3})])
        got = [json.loads(text).get("data", {}) for text in self.heard]
        t, rng, rows = got[0].get("totals", {}), got[0].get("range", {}), got[1].get("rows", [])
        said = (f"Test answer, no AI was used. Clicks went from {t.get('clicks_prev')} to {t.get('clicks')} between "
                f"{rng.get('start')} and {rng.get('end')}.\n\n"
                + "\n".join(f"- {r.get('label')}: {r.get('clicks_prev')} to {r.get('clicks')}" for r in rows)
                + "\n\n" + "Filler text for trying the page. " * 10)
        for word in said.split(" "):
            time.sleep(0.03)
            yield word + " "
        return Turn("answer")

    def answer(self, results):
        self.heard = [text for _, text, _ in results]

    def complete(self, system, user, max_tokens):
        return {"text": "{}", "tokens_in": 0, "tokens_out": 0, "model": self.model, "cut": False}


def _own(cls):
    names = ("id", "label", "help_url", "prefix", "mark", "note", "models", "any_model")
    return type(cls.__name__, (Fake,), {n: getattr(cls, n) for n in names})


CLASSES = tuple(_own(c) for c in REAL)


class Server(Fake):
    def __init__(self):
        self.label = free.host_name() or "The AI"
        super().__init__("server", "fake")

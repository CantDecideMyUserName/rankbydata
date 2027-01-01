import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field, replace
from urllib.parse import urlsplit

import requests
from urllib3.exceptions import NewConnectionError

from .. import shapes

log = logging.getLogger(__name__)

JOBS = {
    "positions": "Live Google positions",
    "volume": "Search volume and difficulty",
    "ideas": "Keyword ideas",
    "site_keywords": "Keywords a site ranks for",
    "compare": "Keywords a competitor has and you do not",
    "backlinks": "Backlinks",
    "authority": "Domain score",
    "prompts": "Prompts that name your brand in AI answers",
    "balance": "What is left on the account",
}
MESSAGES = {
    "key_refused": "{name} did not accept this key. Copy it again from your {name} account.",
    "no_credit": "Your {name} account has no {units} left. Add more at {name}, then try again.",
    "not_in_plan": "Your plan at {name} does not include this.",
    "too_many": "{name} is limiting how fast you can ask. Try again in a few minutes.",
    "account": "{name} needs you to log in there and sort out your account first.",
    "down": "{name} is not answering right now. Try again in a few minutes.",
    "refused": "{name} could not answer this question. Check the country, the address and the words.",
    "failed": "{name} sent an answer that could not be read.",
}
# the key's owner must act
OWNER_FIXES = ("key_refused", "no_credit", "not_in_plan", "account")
STATUS = {401: "key_refused", 402: "no_credit", 403: "not_in_plan", 429: "too_many"}
KEY = re.compile(r"[\x21-\x7e]{4,500}")
MAX_BYTES = 40 * 1024 * 1024
CONNECT = 10


class ToolError(Exception):
    def __init__(self, code, name="", text="", charged=0, units="credit"):
        super().__init__(text or MESSAGES[code].format(name=name, units=units))
        self.code = code
        # None: may have been charged
        self.charged = charged


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    secret: bool = True
    # what only this tool's keys look like
    pattern: str = ""
    hint: str = ""


@dataclass(frozen=True)
class Unit:
    # money is always US dollars
    kind: str
    one: str
    many: str


MONEY = Unit("money", "dollar", "credit")


@dataclass(frozen=True)
class Terms:
    source: str
    read: str
    note: str
    # days a result may stay here
    keep_days: int | None = None
    # on a link opened without login
    share: bool = False
    # given to an AI agent
    ai: bool = False
    # off until DATAKEYS_CONSENT names it
    consent: bool = False
    # results go when the key goes
    drop_with_key: bool = False


@dataclass(frozen=True)
class Ask:
    domain: str = ""
    keywords: tuple = ()
    keyword: str = ""
    # ideas or questions
    kind: str = "ideas"
    rival: str = ""
    part: str = ""
    country: str = "US"
    language: str = "en"
    device: str = "desktop"
    depth: int = 10
    limit: int = 100

    def but(self, **changes):
        return replace(self, **changes)


@dataclass
class Answer:
    data: object
    # None: the estimate stands
    cost: object = None


@dataclass
class Reply:
    status: int
    headers: dict = field(default_factory=dict)
    data: object = None


def never_sent(e):
    reason = getattr(e.args[0], "reason", None) if e.args else None
    return isinstance(e, requests.ConnectTimeout) or isinstance(reason, NewConnectionError)


def send(method, url, *, headers=None, params=None, data=None, auth=None, timeout=60):
    with requests.Session() as s:
        s.trust_env = False
        with s.request(method, url, headers=headers, params=params, json=data, auth=auth, stream=True,
                       allow_redirects=False, timeout=(CONNECT, timeout)) as res:
            raw = b""
            for chunk in res.iter_content(65536):
                raw += chunk
                if len(raw) > MAX_BYTES:
                    raise ValueError("answer too long")
            try:
                found = json.loads(raw) if raw else None
            except ValueError:
                found = None
            return Reply(res.status_code, dict(res.headers), found)


class Tool:
    slug = name = website = help_url = base = ""
    # one line each, on screen
    brings = plan = ""
    fields = (Field("key", "API key"),)
    unit = MONEY
    terms = None
    # start value of the monthly limit
    limit = None
    # is saving a key checked for free
    free_check = True
    # most keywords in one call
    batch = {}
    # most rows in one call
    most = {}
    parts = ("summary",)
    # calls at the same time
    together = 1
    # seconds between two calls
    gap = 0
    # shown beside a job
    notes = {}
    # jobs the tool never charges for
    free = ()
    # used only when nothing else can
    last_choice = ()
    # whose searches it counts
    engine = "Google"
    # days one number covers
    days = {}
    # most calls a day
    day = None
    # answers through a connected account
    linked = False

    def __init__(self, values):
        self.values = values
        self._lock, self._next = threading.Lock(), 0.0

    @classmethod
    def jobs(cls):
        return [j for j in JOBS if getattr(cls, j, None) is not None]

    @classmethod
    def can(cls, job):
        return job in cls.jobs()

    @classmethod
    def values_ok(cls, values):
        return {f.name: values[f.name] for f in cls.fields
                if KEY.fullmatch(values[f.name]) and (not f.pattern or re.fullmatch(f.pattern, values[f.name]))}

    # a free call only
    def check(self):
        return self.balance(Ask()).data if self.can("balance") else None

    # most it can use, before asking
    @classmethod
    def cost(cls, job, ask):
        raise NotImplementedError

    def headers(self):
        return {}

    def auth(self):
        return None

    # code for this answer, or None
    def explain(self, reply):
        return None

    def fail(self, code, charged=0):
        return ToolError(code, self.name, charged=charged, units=self.unit.many)

    def used_today(self):
        return 0

    def wait(self, seconds):
        time.sleep(seconds)

    def _pace(self):
        if not self.gap:
            return
        with self._lock:
            now = time.monotonic()
            at = max(now, self._next)
            self._next = at + self.gap
        if at > now:
            self.wait(at - now)

    def call(self, method, path, params=None, data=None, timeout=60):
        url = self.base + path
        # the address never moves
        if urlsplit(url)[:2] != urlsplit(self.base)[:2] or not self.base.startswith("https://"):
            raise self.fail("failed")
        self._pace()
        try:
            reply = send(method, url, headers={"Accept": "application/json", **self.headers()}, params=params,
                         data=data, auth=self.auth(), timeout=timeout)
        except (requests.RequestException, OSError) as e:
            raise self.fail("down", charged=0 if never_sent(e) else None) from None
        except ValueError:
            raise self.fail("failed", charged=None) from None
        code = self.explain(reply)
        if code is None and reply.status >= 300:
            code = STATUS.get(reply.status) or ("down" if reply.status >= 500 else "refused")
        if code:
            # their text can quote the key
            log.warning("%s said %s: %s", self.slug, reply.status, code)
            raise self.fail(code)
        if reply.data is None:
            raise self.fail("failed", charged=None)
        return reply

    def run(self, job, ask):
        try:
            answer = getattr(self, job)(ask)
            return Answer(shapes.clean(job, answer.data, ask), answer.cost)
        except ToolError:
            raise
        except (shapes.BadShape, KeyError, IndexError, TypeError, ValueError, AttributeError) as e:
            log.warning("%s %s could not be read: %s", self.slug, job, type(e).__name__)
            raise self.fail("failed", charged=None) from None

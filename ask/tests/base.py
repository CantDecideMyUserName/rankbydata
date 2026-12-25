import json
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from ask import free, providers
from ask.models import AiKey
from ask.providers import Call, Turn
from tracker.crypto import encrypt
from tracker.models import GoogleConnection, GscPageDay, GscQueryDay, GscSiteDay, Site

User = get_user_model()
SERVER_KEY = "server-secret-key-0123456789"
CLAUDE_KEY = "sk-ant-api03-stand-in-abcdWXYZ"
OPENAI_KEY = "sk-proj-stand-in-value-9876"
MINE, THEIRS = "mine.example", "theirs.example"
SERVER = {"DEEPSEEK_API_KEY": SERVER_KEY, "DEEPSEEK_BASE_URL": "https://ai.host.example/v1",
          "DEEPSEEK_MODEL": "house-model", "AI_HOST_NAME": "Host AI", "ASK_FREE_QUESTIONS": 3, "ASK_FAKE": False,
          "ASK_MAX_RUNNING": 2}


class Script:
    """What the pretend AI does, and everything it was told."""

    def __init__(self, *turns):
        self.turns, self.heard, self.opened, self.closed = list(turns), [], [], 0
        self.checks, self.done = [], None


def scripted(real, script):
    class Fake(real):
        def _client(self, key):
            script.opened.append((real.__name__, key, self.model))
            return mock.Mock(close=lambda: setattr(script, "closed", script.closed + 1))

        def check(self):
            script.checks.append(self.model)
            if script.done:
                raise self.fail(script.done)

        def _turn(self, last):
            script.heard.append({"system": self.system, "tools": self.tools, "items": list(self.items), "last": last})
            step = script.turns.pop(0) if script.turns else "Nothing left to say."
            if callable(step):
                step = step()
            if isinstance(step, str) and step in providers.MESSAGES:
                raise self.fail(step)
            if isinstance(step, Exception):
                raise step
            if isinstance(step, str):
                yield from [step[i:i + 9] for i in range(0, len(step), 9)]
                return Turn("answer")
            if isinstance(step, tuple):
                note, step = step
                yield note
            return Turn("tools", [Call(str(n), name, args) for n, (name, args) in enumerate(step)])

        def answer(self, results):
            script.heard.append({"results": [(c.name, json.loads(text), ok) for c, text, ok in results]})

        def complete(self, system, user, max_tokens):
            script.heard.append({"system": system, "user": user})
            step = script.turns.pop(0)
            if step in providers.MESSAGES:
                raise self.fail(step)
            return {"text": step, "tokens_in": 11, "tokens_out": 7, "model": self.model, "cut": False}

    return Fake


@override_settings(**SERVER)
class AskCase(TestCase):
    def setUp(self):
        # a finished answer closes it
        self.enterContext(mock.patch.object(connection, "close_if_unusable_or_obsolete"))
        cache.clear()
        self.boss = User.objects.create_user("boss", "boss@owner.example", is_staff=True)
        self.me = User.objects.create_user("me", "me@mail.example")
        self.other = User.objects.create_user("other", "other@mail.example")
        self.mine = self.site(MINE, self.me)
        self.theirs = self.site(THEIRS, self.other, clicks=777)
        self.house = self.site("house.example", None)
        self.client.force_login(self.me)
        self.script = Script("Clicks are flat.")
        names = [c.__name__ for c in providers.CLASSES]
        for name in (*names, "Server"):
            fake = scripted(getattr(providers, name), self.script)
            patch = mock.patch.object(providers, name, fake)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(providers, "CLASSES", tuple(getattr(providers, n) for n in names))
        patch.start()
        self.addCleanup(patch.stop)
        # nothing may reach the network
        for name in ("socket.getaddrinfo", "tracker.ai.client.requests.post"):
            patch = mock.patch(name, side_effect=AssertionError(f"{name} was called"))
            patch.start()
            self.addCleanup(patch.stop)
        # reports may ask Google for more
        patch = mock.patch("tracker.sources.gsc.fetch", return_value=[])
        patch.start()
        self.addCleanup(patch.stop)

    def site(self, domain, owner, clicks=10):
        conn = owner and GoogleConnection.objects.create(owner=owner, client_email=f"bot@{domain}", secret="x")
        site = Site.objects.create(name=domain, domain=domain, gsc_property=f"sc-domain:{domain}", google_conn=conn)
        end = timezone.localdate() - timedelta(days=3)
        for n in range(60):
            day = end - timedelta(days=n)
            now = clicks if n < 28 else clicks * 2
            GscSiteDay.objects.create(site=site, date=day, clicks=now, impressions=now * 20, position=5)
            GscQueryDay.objects.create(site=site, date=day, query=f"{domain} search", clicks=now,
                                       impressions=now * 20, position=5)
            GscPageDay.objects.create(site=site, date=day, page=f"https://{domain}/a", clicks=now,
                                      impressions=now * 20, position=5)
        return site

    def own_key(self, user=None, provider="claude", key=CLAUDE_KEY, model="claude-opus-5-6"):
        return AiKey.objects.create(user=user or self.me, provider=provider, model=model, secret=encrypt(key),
                                    hint=key[-4:], added=timezone.now())

    def agree(self, user=None):
        free.agree(user or self.me)

    def send(self, method, url, data=None, client=None):
        return (client or self.client).generic(method, url, json.dumps(data if data is not None else {}),
                                               content_type="application/json")

    def ask(self, question="Why did clicks change?", history=(), domain=MINE, client=None):
        return self.send("POST", reverse("ask:ask", args=[domain]), {"question": question, "history": list(history)},
                         client)

    def lines(self, res):
        out = [json.loads(x) for x in b"".join(res.streaming_content).decode().splitlines()]
        res.close()
        return out

    def said(self, lines):
        return "".join(x["text"] for x in lines if x["type"] == "text")

    def refused(self, res, status, code):
        self.assertEqual((res.status_code, res.json()["error"]["code"]), (status, code), res.content)
        return res.json()["error"]["message"]


def last_day():
    return timezone.localdate() - timedelta(days=3)


def span(days):
    end = last_day()
    return date.isoformat(end - timedelta(days=days - 1)), end.isoformat()

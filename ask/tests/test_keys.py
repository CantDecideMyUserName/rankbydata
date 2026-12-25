import json
import logging

from django.db import connection
from django.test import Client, override_settings
from django.urls import reverse

from ask.models import AiKey

from .base import CLAUDE_KEY, MINE, OPENAI_KEY, AskCase

URL = "/api/ai-key/"


class KeyTests(AskCase):
    def save(self, **data):
        return self.send("PUT", URL, {"provider": "claude", "key": CLAUDE_KEY, **data})

    def test_empty_state(self):
        body = self.client.get(URL).json()
        self.assertIsNone(body["key"])
        self.assertEqual([p["id"] for p in body["providers"]], ["claude", "openai", "gemini", "deepseek", "openrouter", "grok",
                                                                "mistral", "groq"])
        for p in body["providers"]:
            self.assertEqual(set(p), {"id", "label", "models", "help_url", "any_model", "note"})
            self.assertTrue(p["help_url"].startswith("https://") and p["models"][0]["id"])
        self.assertEqual(body["free"], {"limit": 3, "used": 0, "left": 3, "provider": "Host AI", "agreed": None})

    def test_saved_encrypted_after_a_check(self):
        res = self.save()
        self.assertEqual(res.status_code, 200)
        key = res.json()["key"]
        self.assertEqual(set(key), {"provider", "model", "hint", "added", "last_error"})
        self.assertEqual((key["provider"], key["model"], key["hint"]), ("claude", "claude-opus-5-6", f"ends {CLAUDE_KEY[-4:]}"))
        self.assertEqual(self.script.checks, ["claude-opus-5-6"])
        with connection.cursor() as c:
            c.execute("select * from ask_aikey")
            self.assertNotIn(CLAUDE_KEY, str(c.fetchall()))
        for res in (res, self.client.get(URL)):
            self.assertNotIn(CLAUDE_KEY, res.content.decode())
            self.assertEqual(res["Cache-Control"], "no-store")

    def test_wrong_key_is_not_saved_or_repeated(self):
        for code in ("ai_key_refused", "ai_no_credit", "ai_down", "ai_failed", "ai_model"):
            self.script.done = code
            with self.assertNoLogs(level=logging.ERROR):
                res = self.save()
            self.assertNotIn(CLAUDE_KEY, self.refused(res, 400, code))
            self.assertNotIn("stand-in", res.content.decode())
        self.assertFalse(AiKey.objects.exists())

    def test_a_working_key_survives_a_wrong_one(self):
        self.save()
        self.script.done = "ai_key_refused"
        self.refused(self.save(key="sk-ant-api03-another-wrong-key-1234"), 400, "ai_key_refused")
        self.assertEqual(AiKey.objects.get().hint, CLAUDE_KEY[-4:])

    def test_only_its_owner_sees_or_uses_it(self):
        self.save()
        for user in (self.other, self.boss):
            client = Client()
            client.force_login(user)
            body = client.get(URL)
            self.assertIsNone(body.json()["key"])
            self.assertNotIn(CLAUDE_KEY[-4:], body.content.decode())
            client.delete(URL)
        self.assertTrue(AiKey.objects.filter(user=self.me).exists())
        client = Client()
        client.force_login(self.boss)
        self.lines(self.ask(domain="house.example", client=client))
        self.assertEqual(self.script.opened[-1][0], "Server")

    def test_a_key_never_goes_to_the_wrong_company(self):
        for provider, key in (("openai", CLAUDE_KEY), ("claude", OPENAI_KEY), ("claude", "short"), ("claude", ""),
                              ("claude", None), ("claude", "sk-ant-" + "a" * 500), ("claude", "sk-ant-with space 12345"),
                              ("claude", ["x"]), ("other", CLAUDE_KEY), (None, CLAUDE_KEY)):
            self.refused(self.save(provider=provider, key=key), 400, "bad_input")
        self.assertEqual(self.script.opened, [])

    def test_it_names_the_right_company(self):
        for provider, key, right in (
                ("deepseek", OPENAI_KEY, "OpenAI"), ("openai", "sk-" + "0a" * 16, "DeepSeek"),
                ("openai", "sk-or-v1-" + "a" * 30, "OpenRouter"), ("gemini", "gsk_" + "a" * 30, "Groq"),
                ("mistral", CLAUDE_KEY, "Claude"), ("groq", "xai-" + "a" * 30, "Grok"), ("openrouter", "AIza" + "a" * 30, "Gemini")):
            self.assertIn(f"That is a {right} key.", self.refused(self.save(provider=provider, key=key), 400, "bad_input"))
        self.assertEqual(self.script.opened, [])

    def test_model(self):
        self.refused(self.save(model="gpt-6-luna"), 400, "bad_input")
        self.refused(self.save(model={"a": 1}), 400, "bad_input")
        self.assertEqual(self.save(model="claude-haiku-5-5").json()["key"]["model"], "claude-haiku-5-5")
        secret = AiKey.objects.get().secret
        # model alone keeps the key
        res = self.send("PUT", URL, {"provider": "claude", "model": "claude-sonnet-5-6"})
        self.assertEqual(res.json()["key"]["model"], "claude-sonnet-5-6")
        self.assertEqual(AiKey.objects.get().secret, secret)
        self.assertEqual(self.script.opened[-1][1], CLAUDE_KEY)
        self.refused(self.send("PUT", URL, {"provider": "openai", "model": "gpt-6-luna"}), 400, "bad_input")

    def test_any_model(self):
        key = "sk-or-v1-" + "a" * 40
        for model in ("has space", "x" * 101, "<b>", "-x", " "):
            self.refused(self.save(provider="openrouter", key=key, model=model), 400, "bad_input")
        self.assertEqual(self.script.opened, [])
        saved = self.save(provider="openrouter", key=key, model="moonshotai/kimi-k3:free").json()["key"]
        self.assertEqual((saved["provider"], saved["model"]), ("openrouter", "moonshotai/kimi-k3:free"))
        saved = self.send("PUT", URL, {"provider": "openrouter"}).json()["key"]
        self.assertEqual(saved["model"], "moonshotai/kimi-k3:free")
        self.lines(self.ask())
        self.assertEqual(self.script.opened[-1], ("OpenRouter", key, "moonshotai/kimi-k3:free"))

    def test_one_key_per_user(self):
        self.save()
        self.save(provider="openai", key=OPENAI_KEY)
        self.assertEqual(AiKey.objects.get(user=self.me).provider, "openai")

    def test_delete(self):
        self.save()
        self.assertIsNone(self.client.delete(URL).json()["key"])
        self.assertFalse(AiKey.objects.exists())

    def test_too_many_tries(self):
        self.script.done = "ai_key_refused"
        for _ in range(10):
            self.save()
        self.refused(self.save(), 429, "too_many")
        self.assertEqual(len(self.script.checks), 10)

    def test_login_method_and_csrf(self):
        self.assertEqual(Client().get(URL).status_code, 401)
        self.assertEqual(self.client.post(URL).status_code, 405)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.me)
        for method, url in (("PUT", URL), ("DELETE", URL), ("POST", reverse("ask:agree")),
                            ("POST", reverse("ask:ask", args=[MINE]))):
            self.refused(self.send(method, url, client=client), 403, "csrf")

    @override_settings(CREDENTIALS_KEY="")
    def test_unreadable_key(self):
        self.save()
        with override_settings(SECRET_KEY="changed"):
            self.client.force_login(self.me)
            self.refused(self.ask(), 409, "ai_key_refused")
        self.assertEqual(self.script.heard, [])

    def test_key_never_logged(self):
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger("x").debug("start")
            self.save()
            self.script.turns = [RuntimeError("boom")]
            self.lines(self.ask())
        self.assertNotIn(CLAUDE_KEY, json.dumps(logs.output))

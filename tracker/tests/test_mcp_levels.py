import json
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from tracker.mcp import auth, tools
from tracker.models import ApiKey, McpCall, Site

DOMAIN = "mypassdesk.example"


class Base(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="Trail Pass", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}")
        self.user = User.objects.create_user("owner", password="pw-test-123", is_staff=True)
        self.rkey, self.read = auth.new_key(self.user, "Reader")
        self.ckey, self.change = auth.new_key(self.user, "Changer", level="change")
        self.fkey, self.full = auth.new_key(self.user, "Admin", level="full")
        self.c = Client()

    def rpc(self, method, raw, params=None):
        r = self.c.post("/mcp/", data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                                                  "params": params or {}}),
                        content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["result"]

    def call(self, raw, tool, /, **args):
        return self.rpc("tools/call", raw, {"name": tool, "arguments": args})


class LevelTests(Base):
    def names(self, raw):
        return {t["name"] for t in self.rpc("tools/list", raw)["tools"]}

    def test_listing_follows_level(self):
        read, change, full = self.names(self.read), self.names(self.change), self.names(self.full)
        self.assertTrue(read < change < full)
        self.assertNotIn("create_note", read)
        self.assertIn("create_note", change)
        self.assertNotIn("list_audit_log", change)
        self.assertIn("list_audit_log", full)
        for name in read:
            self.assertEqual(tools.TOOLS[name]["level"], "read")

    def test_denied_messages(self):
        res = self.call(self.read, "create_note", domain=DOMAIN, date="2026-11-10", title="x")
        self.assertEqual((res["isError"], res["content"][0]["text"]), (True, tools.READ_ONLY))
        res = self.call(self.change, "list_audit_log")
        self.assertEqual((res["isError"], res["content"][0]["text"]), (True, tools.NOT_FULL))
        res = self.call(self.read, "list_audit_log")
        self.assertEqual(res["content"][0]["text"], tools.NOT_FULL)

    def test_denied_full_call_is_logged(self):
        self.call(self.change, "list_audit_log")
        row = McpCall.objects.get()
        self.assertEqual((row.tool, row.status, row.key_id, row.error), ("list_audit_log", "error", self.ckey.pk,
                                                                         tools.NOT_FULL))

    def test_only_full_tools_logged(self):
        self.assertFalse(self.call(self.full, "get_sites")["isError"])
        self.assertFalse(McpCall.objects.exists())
        self.assertFalse(self.call(self.full, "list_audit_log")["isError"])
        self.assertEqual(McpCall.objects.get().status, "done")

    def test_full_key_keeps_lower_tools(self):
        res = self.call(self.full, "create_note", domain=DOMAIN, date="2026-11-10", title="x")
        self.assertFalse(res["isError"], res)


class ConfirmTests(Base):
    def setUp(self):
        super().setUp()
        self.done = []

        def fn(request, a):
            self.done.append(a)
            return {"ok": a["name"]}

        def would(request, a):
            return f"Would remove {a['name']}." if a["name"] != "safe" else None

        tool = tools.T("Test tool.", {"name": tools.S("Name."), "password": tools.S("Secret."),
                                      "note": tools.S("Long text.")},
                       fn, required=("name",), level="full", confirm=would)
        patcher = mock.patch.dict(tools.TOOLS, {"zz_test": tool})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_schema_has_confirm(self):
        listed = {t["name"]: t for t in self.rpc("tools/list", self.full)["tools"]}
        self.assertIn("confirm", listed["zz_test"]["inputSchema"]["properties"])

    def test_preview_then_do(self):
        res = self.call(self.full, "zz_test", name="bob")
        out = res["structuredContent"]
        self.assertFalse(res["isError"])
        self.assertEqual(out, {"needs_confirm": True, "would": "Would remove bob.", "next": tools.CONFIRM_NEXT})
        self.assertEqual(self.done, [])
        self.assertEqual(McpCall.objects.get().status, "preview")
        res = self.call(self.full, "zz_test", name="bob", confirm=True)
        self.assertEqual(res["structuredContent"], {"ok": "bob"})
        self.assertEqual(len(self.done), 1)
        self.assertNotIn("confirm", self.done[0])
        self.assertEqual(McpCall.objects.first().status, "done")

    def test_confirm_false_still_previews(self):
        self.assertTrue(self.call(self.full, "zz_test", name="bob", confirm=False)["structuredContent"]
                        ["needs_confirm"])
        self.assertEqual(self.done, [])

    def test_no_confirm_needed(self):
        self.assertEqual(self.call(self.full, "zz_test", name="safe")["structuredContent"], {"ok": "safe"})

    def test_log_hides_secrets_and_trims(self):
        self.call(self.full, "zz_test", name="safe", password="hunter2-secret", note="x" * 1000)
        row = McpCall.objects.get()
        self.assertEqual(row.args["password"], "[hidden]")
        self.assertLess(len(row.args["note"]), 400)
        self.assertNotIn("hunter2-secret", json.dumps(row.args))

    def test_errors_logged(self):
        def boom(request, a):
            raise tools.ToolError("No such user.")

        tools.TOOLS["zz_test"]["fn"] = boom
        res = self.call(self.full, "zz_test", name="safe")
        self.assertTrue(res["isError"])
        row = McpCall.objects.get()
        self.assertEqual((row.status, row.error), ("error", "No such user."))


class KeyApiTests(Base):
    def setUp(self):
        super().setUp()
        self.c.force_login(self.user)
        self.url = reverse("rt:api:api_keys")

    def send(self, method, url, data):
        return getattr(self.c, method)(url, data=json.dumps(data), content_type="application/json")

    def test_create_levels(self):
        body = self.send("post", self.url, {"name": "Boss", "level": "full"}).json()
        self.assertEqual((body["item"]["level"], body["item"]["can_write"]), ("full", True))
        body = self.send("post", self.url, {"name": "Old client", "can_write": True}).json()
        self.assertEqual(body["item"]["level"], "change")
        body = self.send("post", self.url, {"name": "Plain"}).json()
        self.assertEqual(body["item"]["level"], "read")
        self.assertEqual(self.send("post", self.url, {"name": "x", "level": "root"}).status_code, 400)

    def test_patch_level(self):
        url = reverse("rt:api:api_key", args=[self.rkey.pk])
        self.assertEqual(self.send("patch", url, {"level": "full"}).json()["item"]["level"], "full")
        self.assertEqual(self.send("patch", url, {"can_write": False}).json()["item"]["level"], "read")
        self.assertEqual(self.send("patch", url, {"level": 2}).status_code, 400)

    def test_list_shows_log(self):
        self.call(self.full, "list_audit_log")
        body = self.c.get(self.url).json()
        self.assertEqual([r["tool"] for r in body["log"]], ["list_audit_log"])
        self.assertEqual(body["log"][0]["key"], self.fkey.prefix)


class AuditToolTests(Base):
    def test_filters(self):
        McpCall.objects.create(key=self.fkey, user=self.user, tool="create_user", args={}, status="done")
        McpCall.objects.create(key=self.fkey, user=self.user, tool="delete_connection", args={}, status="preview")
        out = self.call(self.full, "list_audit_log", status="preview")["structuredContent"]
        self.assertEqual([c["tool"] for c in out["calls"]], ["delete_connection"])
        self.assertEqual(out["calls"][0]["user"], "owner")
        out = self.call(self.full, "list_audit_log", tool="create_user")["structuredContent"]
        self.assertEqual(len(out["calls"]), 1)

    def test_key_model(self):
        self.assertTrue(self.fkey.allows("change") and self.fkey.allows("full"))
        self.assertFalse(self.ckey.allows("full"))
        self.assertFalse(ApiKey.objects.get(pk=self.rkey.pk).can_write)

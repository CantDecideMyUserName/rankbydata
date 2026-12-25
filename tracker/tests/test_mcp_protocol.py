import base64
import json

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from tracker.mcp import auth, server
from tracker.models import Site

NEW = "2026-07-28"
META = "io.modelcontextprotocol/"


class Base(TestCase):
    def setUp(self):
        Site.objects.create(name="A", domain="a.example")
        self.user = User.objects.create_user("owner", is_staff=True)
        _, self.raw = auth.new_key(self.user, "k", level="change")
        self.c = Client()

    def post(self, msg, **headers):
        return self.c.post("/mcp/", json.dumps(msg), content_type="application/json",
                           HTTP_AUTHORIZATION=f"Bearer {self.raw}", **headers)

    def new(self, method, params=None, meta=None, **headers):
        meta = {META + "protocolVersion": NEW, META + "clientCapabilities": {}} if meta is None else meta
        msg = {"jsonrpc": "2.0", "id": 7, "method": method, "params": {**(params or {}), "_meta": meta}}
        given = {"HTTP_MCP_PROTOCOL_VERSION": NEW, "HTTP_MCP_METHOD": method, **headers}
        return self.post(msg, **{k: v for k, v in given.items() if v is not None})

    def bad(self, r, code, status=400):
        self.assertEqual((r.status_code, r.json()["error"]["code"], r.json()["id"]), (status, code, 7), r.content)
        return r.json()["error"]


class OldVersionTests(Base):
    def test_newest_old_version(self):
        for asked, got in (("2025-11-25", "2025-11-25"), ("2024-11-05", "2024-11-05"), (NEW, "2025-11-25")):
            r = self.post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": asked}},
                          HTTP_MCP_PROTOCOL_VERSION=asked)
            self.assertEqual(r.json()["result"]["protocolVersion"], got)
        r = self.post({"jsonrpc": "2.0", "id": 1, "method": "ping"}, HTTP_MCP_PROTOCOL_VERSION="2025-11-25")
        self.assertEqual(r.json()["result"], {})

    def test_unknown_version_lists_ours(self):
        r = self.post({"jsonrpc": "2.0", "id": 7, "method": "ping"}, HTTP_MCP_PROTOCOL_VERSION="1999-01-01")
        data = self.bad(r, -32022)["data"]
        self.assertEqual((data["requested"], data["supported"][:2]), ("1999-01-01", [NEW, "2025-11-25"]))


class NewVersionTests(Base):
    def test_discover(self):
        res = self.new("server/discover").json()["result"]
        self.assertEqual((res["resultType"], res["supportedVersions"][0], res["cacheScope"]), ("complete", NEW, "private"))
        self.assertEqual(res["capabilities"], {"tools": {"listChanged": False}})
        self.assertEqual(res["_meta"][META + "serverInfo"], server.SERVER_INFO)
        self.assertGreater(res["ttlMs"], 0)

    def test_tools(self):
        res = self.new("tools/list").json()["result"]
        self.assertEqual((res["resultType"], res["cacheScope"]), ("complete", "private"))
        self.assertIn("get_sites", {t["name"] for t in res["tools"]})
        call = {"name": "get_sites", "arguments": {}}
        for name in ("get_sites", f"=?base64?{base64.b64encode(b'get_sites').decode()}?="):
            res = self.new("tools/call", call, HTTP_MCP_NAME=name).json()["result"]
            self.assertEqual((res["resultType"], res["isError"]), ("complete", False))
        self.bad(self.new("tools/call", {"name": "nope"}, HTTP_MCP_NAME="nope"), -32602, 200)

    def test_headers_must_match(self):
        for r in (self.new("tools/list", HTTP_MCP_METHOD="tools/call"), self.new("tools/list", HTTP_MCP_METHOD=None),
                  self.new("tools/list", HTTP_MCP_PROTOCOL_VERSION=None),
                  self.new("tools/list", HTTP_MCP_PROTOCOL_VERSION="2025-11-25"),
                  self.new("tools/call", {"name": "get_sites"}),
                  self.new("tools/call", {"name": "get_sites"}, HTTP_MCP_NAME="get_report"),
                  self.new("tools/call", {"name": "get_sites"}, HTTP_MCP_NAME="=?base64?%%?=")):
            self.bad(r, -32020)

    def test_meta_is_needed(self):
        for meta in ({}, {META + "protocolVersion": NEW}, {META + "clientCapabilities": {}}):
            self.bad(self.new("tools/list", meta=meta), -32602)

    def test_unknown_methods(self):
        for method in ("ping", "resources/list"):
            self.bad(self.new(method), -32601, 404)
        r = self.new("tools/list", meta={META + "protocolVersion": "2030-01-01", META + "clientCapabilities": {}},
                     HTTP_MCP_PROTOCOL_VERSION="2030-01-01")
        self.bad(r, -32022)

    def test_listen_ends_at_once(self):
        r = self.new("subscriptions/listen", {"notifications": {"toolsListChanged": True}})
        self.assertEqual((r["Content-Type"], r["X-Accel-Buffering"]), ("text/event-stream", "no"))
        first, last = [json.loads(part.split("data: ")[1]) for part in r.content.decode().strip().split("\n\n")]
        self.assertEqual(first["method"], "notifications/subscriptions/acknowledged")
        self.assertEqual(first["params"], {"_meta": {META + "subscriptionId": 7}, "notifications": {}})
        self.assertEqual((last["id"], last["result"]["resultType"]), (7, "complete"))

    def test_notifications(self):
        r = self.post({"jsonrpc": "2.0", "method": "notifications/cancelled"}, HTTP_MCP_PROTOCOL_VERSION=NEW)
        self.assertEqual((r.status_code, r.content), (202, b""))


@override_settings(SITE_URL="https://rank.test", MCP_ORIGINS=["https://claude.ai"])
class OriginTests(Base):
    def status(self, origin):
        return self.post({"jsonrpc": "2.0", "id": 1, "method": "ping"}, HTTP_ORIGIN=origin).status_code

    def test_origin(self):
        for origin in ("https://rank.test", "http://testserver", "https://claude.ai", "vscode-file://vscode-app",
                       "app://obsidian.md", ""):
            self.assertEqual(self.status(origin), 200, origin)
        for origin in ("https://evil.example", "http://rank.test", "https://claude.ai.evil.example", "null",
                       "http://localhost:3000"):
            self.assertEqual(self.status(origin), 403, origin)

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from django.test import SimpleTestCase

from hooks import wire


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.got.append((self.path, dict(self.headers), body))
        if self.path == "/slow":
            time.sleep(1.5)
        self.send_response({"/moved": 302, "/busy": 429}.get(self.path, 200))
        self.send_header("Location", "/second")
        self.send_header("Retry-After", "30")
        self.end_headers()
        self.wfile.write(b"x" * (200000 if self.path == "/big" else 5))

    def log_message(self, *args):
        pass


class WireTests(SimpleTestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.got = []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def open(self, path, **kw):
        with mock.patch("competitors.fetch.check_url"), mock.patch("competitors.fetch.ip_allowed", return_value=True):
            return wire.post(self.base + path, b"{}", **kw)

    def test_private_addresses_get_nothing(self):
        self.assertEqual(wire.post(self.base + "/", b"{}").error, "unsafe")
        # the name changed after the first look
        with mock.patch("competitors.fetch.check_url"):
            answer = wire.post(self.base + "/", b"{}")
        self.assertEqual((answer.error, answer.ok, self.server.got), ("unsafe", False, []))

    def test_answers(self):
        answer = self.open("/", headers={"webhook-id": "msg_1"})
        self.assertTrue(answer.ok)
        path, headers, body = self.server.got[0]
        self.assertEqual((headers["webhook-id"], headers["Content-Type"], body), ("msg_1", wire.JSON, b"{}"))
        self.assertEqual((self.open("/busy").status, self.open("/busy").wait), (429, 30))
        self.assertLessEqual(len(self.open("/big").text), wire.MOST)

    def test_redirects_are_not_followed(self):
        answer = self.open("/moved")
        self.assertEqual((answer.status, answer.ok), (302, False))
        self.assertEqual([p for p, _, _ in self.server.got], ["/moved"])

    def test_slow_and_dead_ones_stop(self):
        with mock.patch.object(wire, "READ", 0.2):
            answer = self.open("/slow")
        self.assertEqual((answer.error, answer.unsure), ("timeout", True))
        with mock.patch.object(wire, "TOTAL", 0.3):
            started = time.monotonic()
            answer = self.open("/slow")
        self.assertLess(time.monotonic() - started, 1.4)
        self.assertEqual((answer.error, answer.unsure), ("timeout", True))
        self.server.shutdown()
        self.server.server_close()
        answer = self.open("/")
        self.assertEqual((answer.error, answer.unsure), ("connection", False))

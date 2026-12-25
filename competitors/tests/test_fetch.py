import http.server
import shutil
import socketserver
import ssl
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock, skipUnless

from django.test import SimpleTestCase, override_settings

from competitors import fetch
from competitors.fetch import Fetcher, UnsafeURL, check_url, ip_allowed

from .helpers import HTML, TEXT, fake_fetcher, public_dns

HOSTS = {"example.com", "www.example.com"}


class SSRFTests(SimpleTestCase):
    def test_ip_ranges(self):
        for ip in ["127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254",
                   "0.0.0.0", "100.64.0.1", "224.0.0.1", "240.0.0.1", "::1", "fe80::1", "fc00::1",
                   "::ffff:127.0.0.1", "::ffff:10.0.0.1"]:
            self.assertFalse(ip_allowed(ip), ip)
        for ip in ["93.184.216.34", "1.1.1.1", "2606:4700:4700::1111"]:
            self.assertTrue(ip_allowed(ip), ip)

    def test_schemes_ports_and_userinfo(self):
        with public_dns():
            for url in ["ftp://example.com/", "file:///etc/passwd", "gopher://example.com/",
                        "http://example.com:8080/", "http://user:pw@example.com/", "javascript:alert(1)"]:
                with self.assertRaises(UnsafeURL, msg=url):
                    check_url(url)
            check_url("https://example.com/page")
            check_url("http://example.com:443/")

    def test_private_resolution_refused(self):
        for ips in (["10.0.0.5"], ["93.184.216.34", "127.0.0.1"], []):
            with mock.patch("competitors.fetch.resolve_host", return_value=ips):
                with self.assertRaises(UnsafeURL):
                    check_url("https://example.com/")
        with self.assertRaises(UnsafeURL):
            check_url("http://127.0.0.1/")
        with self.assertRaises(UnsafeURL):
            check_url("http://[::1]/")

    def test_fetch_refuses_private_host_without_request(self):
        fetcher, adapter, _ = fake_fetcher(HOSTS, {"https://example.com/": (200, HTML, "hi")})
        with mock.patch("competitors.fetch.resolve_host", return_value=["192.168.0.10"]):
            result = fetcher.get("https://example.com/")
        self.assertEqual(result.error, fetch.UNSAFE)
        self.assertEqual(adapter.calls, [])

    def test_redirect_rechecked(self):
        routes = {
            "https://example.com/a": (301, {"Location": "https://www.example.com/a"}, ""),
            "https://www.example.com/a": (200, HTML, "secret"),
        }
        fetcher, adapter, _ = fake_fetcher(HOSTS, routes)

        def resolve(host, port):
            return ["10.0.0.1"] if host.startswith("www.") else ["93.184.216.34"]

        with mock.patch("competitors.fetch.resolve_host", side_effect=resolve):
            result = fetcher.get("https://example.com/a")
            self.assertEqual(fetcher._request("https://www.example.com/a", {}, 1000).error, fetch.UNSAFE)
        self.assertEqual((result.status, result.redirect_to), (301, "https://www.example.com/a"))
        self.assertEqual(adapter.urls(), ["https://example.com/a"])

    def test_peer_address_checked_after_connect(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"internal")

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 8231), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            fetcher = Fetcher({"127.0.0.1"}, delay=0)
            with mock.patch("competitors.fetch.check_url"):
                result = fetcher.get("http://127.0.0.1:8231/")
            self.assertEqual(result.error, fetch.UNSAFE)
            self.assertEqual(result.content, b"")
        finally:
            server.shutdown()
            server.server_close()


class PolitenessTests(SimpleTestCase):
    def setUp(self):
        patcher = public_dns()
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_delay_between_requests(self):
        routes = {"https://example.com/%s" % i: (200, HTML, "x") for i in range(4)}
        fetcher, adapter, clock = fake_fetcher(HOSTS, routes, delay=1.5)
        for i in range(4):
            fetcher.get("https://example.com/%s" % i)
        self.assertEqual(clock.sleeps, [1.5, 1.5, 1.5])
        times = [c[2] for c in adapter.calls]
        self.assertTrue(all(b - a >= 1.5 for a, b in zip(times, times[1:])))
        self.assertEqual(adapter.calls[0][1]["User-Agent"], "RankByDataBot/1.0")

    def test_crawl_delay_honoured(self):
        robots = "User-agent: *\nCrawl-delay: 5\nDisallow: /private\n"
        routes = {"https://example.com/robots.txt": (200, TEXT, robots), "https://example.com/": (200, HTML, "x")}
        fetcher, _, clock = fake_fetcher(HOSTS, routes, delay=1.5)
        fetcher.load_robots("example.com")
        self.assertEqual(fetcher.delay, 5)
        fetcher.get("https://example.com/")
        self.assertEqual(clock.sleeps, [5])

    def test_robots_rules(self):
        robots = "User-agent: *\nDisallow: /private\n\nUser-agent: RankByDataBot\nDisallow: /no-bots\n"
        routes = {"https://example.com/robots.txt": (200, TEXT, robots)}
        fetcher, _, _ = fake_fetcher(HOSTS, routes)
        self.assertTrue(fetcher.allowed("https://example.com/ok"))
        self.assertFalse(fetcher.allowed("https://example.com/no-bots/page"))
        self.assertTrue(fetcher.allowed("https://example.com/private"))

    def test_robots_status_handling(self):
        for status, expect in [(404, True), (403, False)]:
            fetcher, _, _ = fake_fetcher(HOSTS, {"https://example.com/robots.txt": (status, TEXT, "")})
            self.assertEqual(fetcher.allowed("https://example.com/x"), expect, status)
        fetcher, _, _ = fake_fetcher(HOSTS, {"https://example.com/robots.txt": (503, TEXT, "")})
        self.assertIsNone(fetcher.load_robots("example.com"))
        self.assertFalse(fetcher.allowed("https://example.com/x"))

    def test_429_backs_off_with_retry_after(self):
        routes = {"https://example.com/": [(429, {"Retry-After": "12"}, ""), (200, HTML, "ok")]}
        fetcher, adapter, clock = fake_fetcher(HOSTS, routes, delay=1.5)
        result = fetcher.get("https://example.com/")
        self.assertEqual(result.status, 200)
        self.assertEqual(clock.sleeps, [12.0])
        self.assertEqual(fetcher.delay, 3.0)
        self.assertEqual(len(adapter.calls), 2)

    def test_5xx_retries_then_fails(self):
        routes = {"https://example.com/": [(503, {}, "")]}
        fetcher, adapter, clock = fake_fetcher(HOSTS, routes, delay=1)
        result = fetcher.get("https://example.com/")
        self.assertEqual(result.error, fetch.SERVER_ERROR)
        self.assertEqual(len(adapter.calls), 3)
        self.assertEqual(clock.sleeps, [2, 4])

    def test_redirect_loop(self):
        routes = {
            "https://example.com/a": (301, {"Location": "/b"}, ""),
            "https://example.com/b": (302, {"Location": "https://example.com/a"}, ""),
        }
        fetcher, _, _ = fake_fetcher(HOSTS, routes, delay=0)
        self.assertEqual(fetcher.get("https://example.com/a").error, fetch.REDIRECT_LOOP)

    def test_redirect_within_site_and_off_site(self):
        routes = {
            "https://example.com/a": (301, {"Location": "https://www.example.com/a/"}, ""),
            "https://www.example.com/a/": (200, HTML, "ok"),
            "https://example.com/out": (302, {"Location": "https://other.com/"}, ""),
        }
        fetcher, adapter, _ = fake_fetcher(HOSTS, routes, delay=0)
        result = fetcher.get("https://example.com/a")
        self.assertEqual((result.status, result.redirect_to), (200, "https://www.example.com/a/"))
        result = fetcher.get("https://example.com/out")
        self.assertEqual((result.status, result.redirect_to), (302, "https://other.com/"))
        self.assertNotIn("https://other.com/", adapter.urls())

    @override_settings(COMPETITORS_MAX_BYTES=100)
    def test_too_large(self):
        routes = {
            "https://example.com/big": (200, HTML, "x" * 500),
            "https://example.com/declared": (200, dict(HTML, **{"Content-Length": "999999"}), "x"),
        }
        fetcher, _, _ = fake_fetcher(HOSTS, routes, delay=0)
        self.assertEqual(fetcher.get("https://example.com/big").error, fetch.TOO_LARGE)
        self.assertEqual(fetcher.get("https://example.com/declared").error, fetch.TOO_LARGE)

    def test_timeout(self):
        import requests

        routes = {"https://example.com/": requests.ConnectTimeout()}
        fetcher, adapter, _ = fake_fetcher(HOSTS, routes, delay=0)
        self.assertEqual(fetcher.get("https://example.com/").error, fetch.TIMEOUT)
        self.assertEqual(len(adapter.calls), 3)


class RobotsTests(SimpleTestCase):
    def setUp(self):
        patcher = public_dns()
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_wildcards_and_longest_match(self):
        robots = (
            "User-agent: *\nAllow: /\nDisallow: /private/\nAllow: /private/ok\n"
            "Disallow: /*?s=\nDisallow: /*.php$\n"
        )
        fetcher, _, _ = fake_fetcher(HOSTS, {"https://example.com/robots.txt": (200, TEXT, robots)})
        for path, expect in [
            ("/private/x", False), ("/private/ok", True), ("/blog/?s=term", False), ("/a.php", False),
            ("/a.php?x=1", True), ("/ok", True), ("/", True),
        ]:
            self.assertEqual(fetcher.allowed("https://example.com" + path), expect, path)

    def test_oversize_robots_read_in_part(self):
        robots = "User-agent: *\nDisallow: /\n" + "# filler line\n" * 45000
        routes = {"https://example.com/robots.txt": (200, dict(TEXT, **{"Content-Length": str(len(robots))}), robots)}
        fetcher, _, _ = fake_fetcher(HOSTS, routes)
        self.assertGreater(len(robots), fetch.ROBOTS_MAX_BYTES)
        self.assertFalse(fetcher.allowed("https://example.com/secret"))

    def test_cut_last_line_dropped(self):
        head = "User-agent: *\n" + "#" * (fetch.ROBOTS_MAX_BYTES - 30) + "\n"
        robots = head + "Allow: /private-area-that-is-long\nDisallow: /\n"
        fetcher, _, _ = fake_fetcher(HOSTS, {"https://example.com/robots.txt": (200, TEXT, robots)})
        self.assertTrue(fetcher.allowed("https://example.com/private-area-that-is-long"))
        rp = fetcher.robots["example.com"]
        self.assertTrue(rp.can_fetch("https://example.com/private-area", fetcher.user_agent))

    def test_redirect_into_blocked_path_not_followed(self):
        routes = {
            "https://example.com/robots.txt": (200, TEXT, "User-agent: *\nDisallow: /private/\n"),
            "https://example.com/a": (301, {"Location": "/private/a"}, ""),
            "https://example.com/private/a": (200, HTML, "secret"),
        }
        fetcher, adapter, _ = fake_fetcher(HOSTS, routes, delay=0)
        result = fetcher.get("https://example.com/a")
        self.assertEqual((result.status, result.redirect_to), (301, "https://example.com/private/a"))
        self.assertNotIn("https://example.com/private/a", adapter.urls())

    def test_control_chars_in_urls(self):
        self.assertEqual(fetch.normalize_url("/a\x00b", "https://example.com/"), "https://example.com/a%00b")
        self.assertEqual(fetch.normalize_url(" \x00https://example.com/x\n "), "https://example.com/x")


    def test_redirect_to_a_malformed_address(self):
        for place in ("http://[bad", "//[", "mailto:a@b.c"):
            fetcher, _, _ = fake_fetcher(HOSTS, {"https://example.com/a": (301, {"Location": place}, "")}, delay=0)
            result = fetcher.get("https://example.com/a")
            self.assertEqual((result.status, result.error, result.redirect_to), (301, "", ""), place)


class DeadlineTests(SimpleTestCase):
    def serve(self, port, chunks, tls=None):
        stop = threading.Event()

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                try:
                    if tls:
                        self.request = tls.wrap_socket(self.request, server_side=True)
                    for piece, pause in chunks:
                        if stop.wait(pause):
                            return
                        self.request.sendall(piece)
                except OSError:
                    pass

        socketserver.ThreadingTCPServer.allow_reuse_address = True
        server = socketserver.ThreadingTCPServer(("127.0.0.1", port), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def close():
            stop.set()
            server.shutdown()
            server.server_close()

        self.addCleanup(close)
        patches = [mock.patch("competitors.fetch.check_url"), mock.patch("competitors.fetch.ip_allowed", return_value=True)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    @override_settings(COMPETITORS_TIMEOUT=0.5, COMPETITORS_RETRIES=0)
    def test_slow_body_cut_at_deadline(self):
        head = b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 100000\r\n\r\n"
        self.serve(8232, [(head, 0)] + [(b"x", 0.1)] * 400)
        fetcher = Fetcher({"127.0.0.1"}, delay=0)
        start = time.monotonic()
        result = fetcher.get("http://127.0.0.1:8232/")
        took = time.monotonic() - start
        self.assertEqual(result.error, fetch.TIMEOUT)
        self.assertLess(took, 4)

    @override_settings(COMPETITORS_TIMEOUT=0.5, COMPETITORS_RETRIES=0)
    def test_slow_headers_cut_at_deadline(self):
        self.serve(8233, [(b"HTTP/1.1 200 OK\r\nX-Slow: ", 0)] + [(b"a", 0.1)] * 400)
        fetcher = Fetcher({"127.0.0.1"}, delay=0)
        start = time.monotonic()
        result = fetcher.get("http://127.0.0.1:8233/")
        self.assertEqual(result.error, fetch.TIMEOUT)
        self.assertLess(time.monotonic() - start, 4)

    def slow(self, url, limit=4):
        fetcher = Fetcher({"127.0.0.1"}, delay=0)
        fetcher.session.verify = False
        start = time.monotonic()
        result = fetcher.get(url)
        self.assertLess(time.monotonic() - start, limit)
        self.assertEqual((result.error, result.content), (fetch.TIMEOUT, b""))

    @override_settings(COMPETITORS_TIMEOUT=0.5, COMPETITORS_RETRIES=0)
    def test_slow_body_without_a_length_is_cut(self):
        for port, extra in ((8234, b""), (8235, b"Connection: close\r\n"),
                            (8236, b"Transfer-Encoding: chunked\r\nConnection: close\r\n")):
            piece = b"1\r\nx\r\n" if b"chunked" in extra else b"x"
            self.serve(port, [(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n" + extra + b"\r\n", 0)]
                       + [(piece, 0.1)] * 80)
            self.slow("http://127.0.0.1:%s/" % port)

    @skipUnless(shutil.which("openssl"), "needs openssl")
    @override_settings(COMPETITORS_TIMEOUT=0.5, COMPETITORS_RETRIES=0)
    def test_slow_tls_answers_are_cut(self):
        with tempfile.TemporaryDirectory() as folder:
            cert, key = Path(folder) / "cert.pem", Path(folder) / "key.pem"
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj",
                            "/CN=127.0.0.1", "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(cert, key)
        head = b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n"
        self.serve(8237, [(head, 0)] + [(b"x", 0.1)] * 80, tls)
        self.serve(8238, [(b"HTTP/1.1 200 OK\r\nX-Slow: ", 0)] + [(b"a", 0.1)] * 80, tls)
        self.slow("https://127.0.0.1:8237/")
        self.slow("https://127.0.0.1:8238/")

    @override_settings(COMPETITORS_TIMEOUT=0.5, COMPETITORS_RETRIES=0)
    def test_slow_robots_txt_is_cut(self):
        self.serve(8239, [(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n", 0)] + [(b"#", 0.1)] * 80)
        fetcher = Fetcher({"127.0.0.1"}, delay=0)
        start = time.monotonic()
        self.assertIsNone(fetcher.load_robots("127.0.0.1:8239", "http"))
        self.assertLess(time.monotonic() - start, 4)

    def test_smaller_budget_wins(self):
        self.serve(8240, [(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n", 0)] + [(b"x", 0.1)] * 80)
        fetcher = Fetcher({"127.0.0.1"}, delay=0)
        fetcher.deadline = time.monotonic() + 1
        start = time.monotonic()
        self.assertEqual(fetcher.get("http://127.0.0.1:8240/").error, fetch.TIMEOUT)
        self.assertLess(time.monotonic() - start, 3)

    def test_no_request_is_given_more_than_thirty_seconds(self):
        with public_dns(), mock.patch("competitors.fetch.Watchdog", wraps=fetch.Watchdog) as watch:
            fetcher, _, _ = fake_fetcher(HOSTS, {"https://example.com/": (200, HTML, "x")})
            fetcher.get("https://example.com/")
        self.assertEqual(watch.call_args[0][0], 30)

    @override_settings(COMPETITORS_TIMEOUT=0.3, COMPETITORS_RETRIES=0)
    def test_many_dead_addresses_share_one_deadline(self):
        asked = []

        def dial(address, timeout, **kwargs):
            asked.append(address[0])
            time.sleep(min(timeout, 0.4))
            raise TimeoutError("timed out")

        ips = ["93.184.216.%s" % n for n in range(1, 60)]
        with mock.patch("competitors.fetch.resolve_host", return_value=ips), \
                mock.patch("urllib3.util.connection.create_connection", dial):
            start = time.monotonic()
            result = Fetcher(HOSTS, delay=0).get("https://example.com/")
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(result.error, fetch.TIMEOUT)
        self.assertTrue(1 < len(asked) < 10, asked)

    def test_run_deadline_stops_requests(self):
        with public_dns():
            fetcher, adapter, clock = fake_fetcher(HOSTS, {"https://example.com/": (200, HTML, "x")}, delay=30)
            fetcher.deadline = clock.now + 10
            self.assertEqual(fetcher.get("https://example.com/").status, 200)
            result = fetcher.get("https://example.com/")
        self.assertEqual(result.error, fetch.TIMEOUT)
        self.assertEqual(len(adapter.calls), 1)
        self.assertEqual(clock.sleeps, [10])
        self.assertTrue(fetcher.expired())

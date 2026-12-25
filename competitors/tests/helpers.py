import io
import os
from unittest import mock

import requests
from requests.adapters import BaseAdapter
from requests.structures import CaseInsensitiveDict

from competitors import running
from competitors.fetch import Fetcher, Session

PUBLIC_IP = "93.184.216.34"


# as if another process checks it, returns the end
def hold_check(test, competitor):
    fd = running.take(competitor.domain)

    def end():
        nonlocal fd
        if fd is not None:
            os.close(fd)
        fd = None
    test.addCleanup(end)
    return end


class FakeClock:
    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class FakeAdapter(BaseAdapter):
    def __init__(self, routes=None, clock=None):
        super().__init__()
        self.routes = routes if routes is not None else {}
        self.calls = []
        self.clock = clock

    def send(self, request, **kwargs):
        self.calls.append((request.url, dict(request.headers), self.clock.now if self.clock else None))
        spec = self.routes.get(request.url)
        if callable(spec):
            spec = spec(request)
        if isinstance(spec, list):
            spec = spec.pop(0) if len(spec) > 1 else spec[0]
        if spec is None:
            spec = (404, {}, "")
        if isinstance(spec, Exception):
            raise spec
        status, headers, body = spec
        if isinstance(body, str):
            body = body.encode("utf-8")
        resp = requests.Response()
        resp.status_code = status
        resp.headers = CaseInsensitiveDict(headers)
        resp.raw = io.BytesIO(body)
        resp.url = request.url
        resp.request = request
        return resp

    def close(self):
        pass

    def urls(self):
        return [c[0] for c in self.calls]


def fake_fetcher(hosts, routes, delay=1.5):
    clock = FakeClock()
    adapter = FakeAdapter(routes, clock)
    session = Session()
    session.trust_env = False
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    fetcher = Fetcher(hosts, delay=delay, session=session, sleep=clock.sleep, clock=clock.clock)
    return fetcher, adapter, clock


def public_dns():
    return mock.patch("competitors.fetch.resolve_host", return_value=[PUBLIC_IP])


def html(title="Page", body="", description="", head=""):
    return (
        "<!doctype html><html><head><title>%s</title>"
        '<meta name="description" content="%s">%s</head><body>%s</body></html>'
        % (title, description, head, body)
    )


def urlset(urls):
    items = "".join("<url><loc>%s</loc></url>" % u for u in urls)
    return '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">%s</urlset>' % items


def sitemapindex(urls):
    items = "".join("<sitemap><loc>%s</loc></sitemap>" % u for u in urls)
    return '<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">%s</sitemapindex>' % items


HTML = {"Content-Type": "text/html; charset=utf-8"}
XML = {"Content-Type": "application/xml"}
TEXT = {"Content-Type": "text/plain"}


class FakeSite:
    def __init__(self, domain="example.com", robots="User-agent: *\nDisallow:\n", sitemap=True):
        self.domain = domain
        self.base = "https://%s" % domain
        self.robots = robots
        self.pages = {}
        self.sitemap = sitemap
        self.extra = {}

    def url(self, path):
        return self.base + path

    def routes(self):
        out = {self.url("/robots.txt"): (200, TEXT, self.robots)}
        if self.sitemap:
            out[self.url("/sitemap.xml")] = (200, XML, urlset([self.url(p) for p in self.pages]))
        for path, body in self.pages.items():
            out[self.url(path)] = (200, HTML, body) if isinstance(body, str) else body
        out.update(self.extra)
        return out

    def fetcher(self, delay=1.5):
        return fake_fetcher({self.domain, "www." + self.domain}, self.routes(), delay=delay)

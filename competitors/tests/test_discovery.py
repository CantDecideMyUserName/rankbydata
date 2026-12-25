import gzip

from django.test import SimpleTestCase

from competitors.discovery import Discovery, parse_sitemap

from .helpers import HTML, TEXT, XML, fake_fetcher, public_dns, sitemapindex, urlset

HOSTS = {"example.com", "www.example.com"}
HOME = "https://example.com/"


class DiscoveryTests(SimpleTestCase):
    def setUp(self):
        patcher = public_dns()
        patcher.start()
        self.addCleanup(patcher.stop)

    def discover(self, routes):
        fetcher, adapter, _ = fake_fetcher(HOSTS, routes, delay=0)
        fetcher.load_robots("example.com")
        d = Discovery(fetcher, HOSTS)
        return d.from_sitemaps(HOME), adapter, d

    def test_robots_sitemap_lines_first(self):
        routes = {
            "https://example.com/robots.txt": (200, TEXT, "User-agent: *\nDisallow:\nSitemap: https://example.com/sm-a.xml\n"),
            "https://example.com/sm-a.xml": (200, XML, urlset(["https://example.com/a", "https://example.com/b"])),
            "https://example.com/sitemap.xml": (200, XML, urlset(["https://example.com/z"])),
        }
        pages, adapter, _ = self.discover(routes)
        self.assertEqual(pages, ["https://example.com/a", "https://example.com/b"])
        self.assertNotIn("https://example.com/sitemap.xml", adapter.urls())

    def test_falls_back_to_sitemap_xml(self):
        routes = {
            "https://example.com/robots.txt": (200, TEXT, "User-agent: *\nDisallow:\n"),
            "https://example.com/sitemap.xml": (200, XML, urlset(["https://example.com/z"])),
        }
        pages, _, _ = self.discover(routes)
        self.assertEqual(pages, ["https://example.com/z"])

    def test_listed_sitemap_missing_then_fallback(self):
        routes = {
            "https://example.com/robots.txt": (200, TEXT, "Sitemap: https://example.com/gone.xml\n"),
            "https://example.com/sitemap.xml": (200, XML, urlset(["https://example.com/z"])),
        }
        pages, _, _ = self.discover(routes)
        self.assertEqual(pages, ["https://example.com/z"])

    def test_index_recursion_with_gzip(self):
        child = gzip.compress(urlset(["https://example.com/g1", "https://www.example.com/g2"]).encode())
        routes = {
            "https://example.com/robots.txt": (200, TEXT, "Sitemap: https://example.com/index.xml\n"),
            "https://example.com/index.xml": (200, XML, sitemapindex([
                "https://example.com/posts.xml.gz", "https://example.com/nested.xml", "https://evil.com/x.xml",
            ])),
            "https://example.com/posts.xml.gz": (200, {"Content-Type": "application/gzip"}, child),
            "https://example.com/nested.xml": (200, XML, sitemapindex(["https://example.com/leaf.xml"])),
            "https://example.com/leaf.xml": (200, XML, urlset(["https://example.com/leaf", "https://other.com/x"])),
        }
        pages, adapter, _ = self.discover(routes)
        self.assertEqual(pages, ["https://example.com/g1", "https://www.example.com/g2", "https://example.com/leaf"])
        self.assertNotIn("https://evil.com/x.xml", adapter.urls())

    def test_no_sitemap_returns_none(self):
        routes = {"https://example.com/robots.txt": (200, TEXT, "User-agent: *\nDisallow:\n")}
        pages, _, _ = self.discover(routes)
        self.assertIsNone(pages)

    def test_broken_fallback_means_no_sitemap(self):
        routes = {
            "https://example.com/robots.txt": (200, TEXT, ""),
            "https://example.com/sitemap.xml": (200, XML, "<urlset><url><loc>"),
        }
        pages, _, d = self.discover(routes)
        self.assertIsNone(pages)
        self.assertEqual(d.failures, [])
        self.assertFalse(d.errored)

    def test_broken_listed_sitemap_reported(self):
        routes = {
            "https://example.com/robots.txt": (200, TEXT, "Sitemap: https://example.com/sm.xml\n"),
            "https://example.com/sm.xml": (200, XML, "<urlset><url><loc>"),
        }
        pages, _, d = self.discover(routes)
        self.assertIsNone(pages)
        self.assertEqual(d.failures, [{"url": "https://example.com/sm.xml", "reason": "bad sitemap"}])

    def test_entities_refused(self):
        bomb = (
            '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;">]>'
            '<urlset><url><loc>&lol2;</loc></url></urlset>'
        )
        routes = {
            "https://example.com/robots.txt": (200, TEXT, "Sitemap: https://example.com/sitemap.xml\n"),
            "https://example.com/sitemap.xml": (200, XML, bomb),
        }
        pages, _, d = self.discover(routes)
        self.assertIsNone(pages)
        self.assertEqual(d.failures[0]["reason"], "bad sitemap")

    def test_soft_404_and_redirect_home_mean_no_sitemap(self):
        page = "<!doctype html><html><head><title>Not found</title></head><body><p>Sorry</p></body></html>"
        for route in [(200, HTML, page), (301, {"Location": "https://example.com/"}, "")]:
            routes = {
                "https://example.com/robots.txt": (200, TEXT, ""),
                "https://example.com/sitemap.xml": route,
                "https://example.com/": (200, HTML, page),
            }
            pages, _, d = self.discover(routes)
            self.assertIsNone(pages, route)
            self.assertEqual(d.failures, [])

    def test_transport_error_flagged(self):
        routes = {
            "https://example.com/robots.txt": (200, TEXT, ""),
            "https://example.com/sitemap.xml": [(503, {}, "")],
        }
        pages, _, d = self.discover(routes)
        self.assertIsNone(pages)
        self.assertTrue(d.errored)
        self.assertFalse(d.complete)

    def test_bom_sitemap(self):
        body = b"\xef\xbb\xbf" + urlset(["https://example.com/a"]).encode()
        self.assertEqual(parse_sitemap(body), ([], ["https://example.com/a"]))
        routes = {
            "https://example.com/robots.txt": (200, TEXT, ""),
            "https://example.com/sitemap.xml": (200, XML, body),
        }
        pages, _, _ = self.discover(routes)
        self.assertEqual(pages, ["https://example.com/a"])

    def test_known_urls_and_limit(self):
        urls = ["https://example.com/p%s" % i for i in range(10)]
        routes = {
            "https://example.com/robots.txt": (200, TEXT, ""),
            "https://example.com/sitemap.xml": (200, XML, urlset(urls + urls[:2])),
        }
        fetcher, _, _ = fake_fetcher(HOSTS, routes, delay=0)
        fetcher.load_robots("example.com")
        known = {urls[0]: None, urls[1]: None}
        d = Discovery(fetcher, HOSTS, accept=lambda u: not u.endswith("p9"), known=known, limit=3)
        pages = d.from_sitemaps(HOME)
        self.assertEqual(pages, urls[2:5])
        self.assertEqual(d.listed, {urls[0], urls[1]})
        self.assertEqual((d.extra, d.found), (4, 9))
        self.assertFalse(d.complete)

    def test_text_sitemap(self):
        self.assertEqual(parse_sitemap(b"https://example.com/a\n\nhttps://example.com/b\n"),
                         ([], ["https://example.com/a", "https://example.com/b"]))

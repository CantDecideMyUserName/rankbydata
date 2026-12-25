from django.test import SimpleTestCase

from measure.mentions import Names, is_own, links, place, plain, read, tidy

SHOP = "shop.example"


class NamedTests(SimpleTestCase):
    def named(self, text, *names, domain=SHOP):
        return plain(text) in Names(domain, names)

    def test_the_address(self):
        for text in ("Try shop.example.", "Try www.shop.example/a today", "(Shop.Example)", "blog.shop.example",
                     "See https://shop.example/x", "[shop.example](https://shop.example)"):
            self.assertTrue(self.named(text), text)
        for text in ("myshop.example", "my-shop.example", "shop.example.com", "shop example", "A shop"):
            self.assertFalse(self.named(text), text)

    def test_names(self):
        name = "Find My Coffee Shop"
        for text in (f"Use {name}.", "**FindMyCoffeeShop**", "findmycoffeeshop", "Find-My-Coffee-Shop",
                     "Find My Coffee Shop's tool"):
            self.assertTrue(self.named(text, name), text)
        for text in ("How do I find my coffee shop?", "Find My Coffee", "Refind My Coffee Shop"):
            self.assertFalse(self.named(text, name), text)
        self.assertTrue(self.named("the ACME store", "Acme"))
        self.assertTrue(self.named("the acme store", "acme"))
        self.assertFalse(self.named("the acmes store", "acme"))
        self.assertTrue(self.named("Try Café Noir", "café noir"))

    def test_a_source_is_not_a_mention(self):
        self.assertFalse(self.named("Rates rose ([shop.example](https://shop.example/a)).", "Shop"))
        self.assertFalse(self.named("Rates rose [1](https://shop.example/a) and [web:2](https://shop.example/b).", "Shop"))
        self.assertFalse(self.named("x ([a.com](https://a.com/x_(y)), [shop.example](https://shop.example)).", "Shop"))
        self.assertTrue(self.named("Try [Shop](https://shop.example/a).", "Shop"))

    def test_odd_names(self):
        self.assertFalse(self.named("anything", "", "  ", "!!"))
        self.assertTrue(self.named("Use A+B tools", "A+B"))


class PlaceTests(SimpleTestCase):
    def at(self, text, *want):
        self.assertEqual(place(text, Names(SHOP, ["Shop"])), want or (None, None), text)

    def test_numbered(self):
        self.at("Here:\n\n1. **Foo** - good\n2. **Shop** - better\n3. Bar\n\nI would pick Foo.", 2, 3)
        self.at("1. Foo\n   - cheaper than Shop\n2. Shop\n   - fine", 2, 2)
        self.at("1. Foo\n\nLong text.\n\n2. Shop\n\nMore text.\n\n3. Bar", 2, 3)
        self.at("1. Foo\n2. Bar\n\nShop is not in this list.")
        self.at("1) Foo\n2) Compare it on Shop\n3) Bar", 2, 3)

    def test_headings(self):
        self.at("### 1. Foo\nText\n### 2. Shop\nText\n- a\n- b\n### 3. Bar\nText", 2, 3)
        self.at("**1. Foo**\nText\n\n**2. Shop**\nText", 2, 2)
        self.at("## Best overall: Shop\nText\n- a\n- b\n## Best price: Foo\nText", 1, 2)
        self.at("**Foo** is good.\n\n**Shop** is better.", 2, 2)
        self.at("### 1. Foo\nText\n### 2. Bar\nText\n\n## My pick\nShop wins.")
        self.at("## What Shop offers\nText\n## Prices\nText")

    def test_bullets_and_tables(self):
        self.at("- Foo\n- [Shop](https://shop.example)\n- Bar", 2, 3)
        self.at("| Tool | Price |\n|---|---|\n| Foo | 1 |\n| Shop | 2 |\n| Bar | 3 |", 2, 3)
        self.at("| | Foo | Shop |\n|---|---|---|\n| Price | 1 | 2 |\n| Speed | 1 | 2 |", 2, 2)

    def test_no_list(self):
        self.at("Shop is good.")
        self.at("- Shop")
        self.at("")


class LinkTests(SimpleTestCase):
    def test_tidy(self):
        self.assertEqual(tidy("https://a.com/x?utm_source=openai&b=1#:~:text=hi"), "https://a.com/x?b=1")
        self.assertEqual(tidy("https://a.com/x."), "https://a.com/x")
        for bad in ("javascript:alert(1)", "ftp://a.com", "https://", "http://[bad", "https://a.com/" + "x" * 700):
            self.assertEqual(tidy(bad), "", bad)

    def test_own(self):
        self.assertTrue(is_own("https://www.shop.example/a", SHOP))
        self.assertTrue(is_own("https://blog.shop.example/a", SHOP))
        self.assertFalse(is_own("https://myshop.example/a", SHOP))
        self.assertFalse(is_own("https://shop.example.evil.com/a", SHOP))

    def test_links(self):
        text = "[Foo](https://foo.com/a_(b)) [1](https://bar.com/x) https://baz.com/y, and [Foo](https://foo.com/a_(b))"
        self.assertEqual(links(text), [{"url": "https://foo.com/a_(b)", "title": "Foo"},
                                       {"url": "https://bar.com/x", "title": ""}, {"url": "https://baz.com/y", "title": ""}])

    def test_read(self):
        out = read("1. Foo\n2. Shop ([shop.example](https://shop.example/a?utm_source=openai))",
                   [{"url": "https://shop.example/a?utm_source=openai", "title": "A"}, {"url": "https://foo.com", "title": ""}],
                   SHOP, ["Shop"])
        self.assertEqual((out["named"], out["cited"], out["place"], out["places"]), (True, True, 2, 2))
        self.assertEqual([(s["url"], s["own"]) for s in out["sources"]],
                         [("https://shop.example/a", True), ("https://foo.com", False)])

    def test_long_text_is_quick(self):
        read("[" * 20000 + "(" * 20000 + "1. " * 5000 + "|-" * 9000, [], SHOP, ["Shop"])
        read("Shop " * 8000 + "\n1. Shop" * 3000, [], SHOP, ["Shop My Shop"])

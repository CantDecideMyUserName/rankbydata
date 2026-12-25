import re
from unittest import mock

from django.test import SimpleTestCase

from competitors.models import Snapshot
from editor import clean, hints, source
from tracker.analytics.opps.benchmark import expected_ctr
from tracker.models import GscQueryPageDay

from .base import HOME, EditorCase


class SourceTests(EditorCase):
    def html(self, path="/sheds"):
        return source.live(self.site, f"{HOME}{path}")["html"]

    def test_headings_and_tables_come_back(self):
        self.assertEqual(self.html(), "\n".join([
            "<h1>Sheds in the rain</h1>",
            "<p>A dry shed keeps your tools safe. Read our guide to shed roofs before you buy.</p>",
            "<h2>Which size</h2>", "<p>Most gardens have room for a small shed.</p>",
            "<table><tbody><tr><th>Size</th><th>Price</th></tr><tr><td>Small</td><td>200</td></tr></tbody></table>"]))

    def test_links_come_back(self):
        Snapshot.objects.filter(page=self.live).update(links=[
            [f"{HOME}/roofs", "guide to shed roofs", "main"], [f"{HOME}/menu", "Most gardens", "nav"],
            ["javascript:alert(1)", "small shed", "main"]])
        self.assertEqual(clean.hrefs(self.html()), [f"{HOME}/roofs"])
        self.assertIn(f'<a href="{HOME}/roofs">guide to shed roofs</a>', self.html())

    def test_many_links_cost_little(self):
        lines = [f"Line {n} says little" for n in range(500)] + ["Read about roof 7 here"]
        self.page("/many", text="\n".join(lines), headings=[["h1", "Many"]],
                  links=[[f"{HOME}/r{n}", f"roof {n}", "main"] for n in range(250)])
        with mock.patch.object(source, "re", wraps=re) as used:
            html = self.html("/many")
        self.assertEqual(clean.hrefs(html), [f"{HOME}/r7"])
        self.assertLess(used.search.call_count, 5)
        Snapshot.objects.filter(page__url=f"{HOME}/many").update(
            links=[[f"{HOME}/r{n}", f"roof {n}", "main"] for n in range(2000)])
        page = source.find(self.site, f"{HOME}/many")
        self.assertEqual(len(source._links(page, page.latest_snapshot())), source.MOST_LINKS)

    def test_page_text_is_never_code(self):
        self.page("/bad", text="<script>alert(1)</script>\n<img src=x onerror=alert(1)> | <b>x</b>\n\"><svg onload=x>",
                  headings=[["h1", "<script>alert(1)</script>"], ["script", "x"]])
        html = self.html("/bad")
        self.assertNotIn("<script", html)
        self.assertNotIn("<img", html)
        self.assertNotIn("<svg", html)
        self.assertTrue(html.startswith("<h1>&lt;script&gt;"))
        self.assertEqual(clean.clean(html), html)

    def test_the_way_here_and_the_contents_list_go(self):
        self.page("/long", text="Home\nGuides\nLong page\nIntro.\nOne thing\nTwo things\nThree things\nOne thing\nA\n"
                                "Two things\nB\nThree things\nC",
                  headings=[["h1", "Long page"], ["h2", "One thing"], ["h2", "Two things"], ["h2", "Three things"]])
        self.assertEqual([(t, x) for t, x, _ in clean.blocks(self.html("/long"))], [
            ("h1", "Long page"), ("p", "Intro."), ("h2", "One thing"), ("p", "A"), ("h2", "Two things"), ("p", "B"),
            ("h2", "Three things"), ("p", "C")])

    def test_jump_to_list_with_shorter_names_goes(self):
        self.page("/jump", text="Shed guide\nJump to:\nSize\nThe price\nRoof kinds\nWhat size do you need\nA\n"
                                "What is the price of a shed\nB\nWhich roof kinds are there\nC",
                  headings=[["h1", "Shed guide"], ["h2", "What size do you need"], ["h2", "What is the price of a shed"],
                            ["h2", "Which roof kinds are there"]])
        self.assertNotIn("Jump to", self.html("/jump"))
        self.assertEqual(self.html("/jump").count("<p>"), 3)

    def test_text_a_script_moves_is_said_to_be_unread(self):
        self.page("/moved", text="", title="Metal shed", headings=[["h1", "Metal shed"], ["h2", "Size"]])
        self.query("/moved", "wooden shed", 900, 4)
        self.assertTrue(source.live(self.site, f"{HOME}/moved")["moved"])
        self.assertFalse(source.live(self.site, f"{HOME}/sheds")["moved"])
        row = next(r for r in hints.worth(self.site, self.own, hints.span(self.site)) if r["page"] == f"{HOME}/moved")
        self.assertEqual((row["queries"], row["missing"], row["missed"]), (1, None, 0))

    def test_newest_read_is_used(self):
        self.check()
        self.page("/sheds", text="New text", headings=[])
        self.assertEqual(self.html(), "<p>New text</p>")

    def test_only_pages_of_this_site(self):
        self.assertIsNone(source.live(self.site, "https://other.com/sheds"))
        self.robots("User-agent: *")
        self.assertIsNone(source.live(self.site, f"{HOME}/robots.txt"))


class HintTests(EditorCase):
    def data(self, path="/sheds"):
        live = source.live(self.site, f"{HOME}{path}")
        return hints.build(self.site, self.own, live["url"], "", live["title"], live["h1"]), live

    def state(self, data, live, **change):
        live = {**live, **change}
        return hints.state(data, live["url"], live["title"], live["description"], live["html"])

    def test_queries_and_what_is_missing(self):
        data, live = self.data()
        self.assertEqual([(r["query"], r["impressions"], r["position"]) for r in data["queries"]],
                         [("dry shed", 900, 4), ("metal shed", 500, 9)])
        now = self.state(data, live)
        self.assertEqual(now["missing"]["metal shed"], ["metal"])
        self.assertNotIn("dry shed", now["missing"])
        self.assertEqual((now["covered"], now["queries"]), (1, 2))
        self.assertAlmostEqual(now["share"], 900 / 1400)

    def test_covered_moves_with_the_text(self):
        data, live = self.data()
        better = self.state(data, live, html=live["html"] + "<p>A shed of metal lasts longer.</p>")
        self.assertEqual((better["covered"], better["share"]), (2, 1))

    def test_description_does_not_count_as_text(self):
        data, live = self.data()
        self.assertEqual(self.state(data, live, description="metal shed")["covered"], 1)

    def test_questions(self):
        data, live = self.data()
        self.assertEqual({r["query"]: r["here"] for r in data["questions"]},
                         {"which size shed": True, "how to anchor a shed": True})
        asked = self.state(data, live)["asked"]
        self.assertEqual((asked["how to anchor a shed"], asked["which size shed"]), ("", "text"))
        asked = self.state(data, live, html=live["html"] + "<h2>How to anchor your shed</h2>")["asked"]
        self.assertEqual(asked["how to anchor a shed"], "heading")

    def test_pages_that_compete(self):
        data, _ = self.data()
        self.assertEqual([(r["page"], r["queries"], r["ahead"]) for r in data["others"]],
                         [(f"{HOME}/roofs", ["metal shed"], 1)])

    def test_links_from_this_page(self):
        data, live = self.data()
        now = self.state(data, live)
        self.assertEqual([(r["page"], r["anchor"]) for r in now["links_out"]], [(f"{HOME}/roofs", "shed roofs")])
        linked = live["html"].replace("shed roofs", f'<a href="{HOME}/roofs">shed roofs</a>')
        self.assertEqual(self.state(data, live, html=linked)["links_out"], [])

    def test_links_to_this_page(self):
        data, _ = self.data("/roofs")
        self.assertEqual([(r["page"], r["anchor"]) for r in data["links_in"]], [(f"{HOME}/sheds", "shed roofs")])

    def test_click_rate_against_the_usual(self):
        data, _ = self.data()
        self.assertAlmostEqual(data["rate"]["ctr"], 40 / 1540)
        usual = [expected_ctr(p, False) * i for p, i in ((4, 900), (9, 500), (6, 80), (12, 60))]
        self.assertAlmostEqual(data["rate"]["usual"], sum(usual) / 1540)
        self.assertTrue(data["rate"]["source"] and data["rate"]["published"])

    def test_facts_to_fill_in_and_long_titles(self):
        data, live = self.data()
        now = self.state(data, live, html="<p>It costs [ADD: price] and [ADD: tax].</p>", title="Sheds " * 20)
        self.assertEqual((now["facts"], now["title"]["long"], now["description"]["long"]), (2, True, False))

    def test_new_page_for_a_query(self):
        data = hints.build(self.site, self.own, "", "metal shed")
        self.assertEqual(data["queries"][0]["query"], "metal shed")
        self.assertEqual({r["page"] for r in data["others"]}, {f"{HOME}/sheds", f"{HOME}/roofs"})

    def test_pages_to_improve_come_by_what_they_miss(self):
        rows = hints.worth(self.site, self.own, hints.span(self.site))
        self.assertEqual([r["page"] for r in rows][:2], [f"{HOME}/roofs", f"{HOME}/sheds"])
        self.assertEqual((rows[0]["queries"], rows[0]["missing"], rows[0]["missed"]), (2, 1, 700))

    def test_no_search_data(self):
        GscQueryPageDay.objects.all().delete()
        data, live = self.data()
        now = self.state(data, live)
        self.assertEqual((now["queries"], now["share"], data["rate"]), (0, None, None))


class SaidTests(SimpleTestCase):
    def test_word_forms_count_as_the_word(self):
        said = hints.Said("Renting a shed: what tenants pay")
        self.assertEqual(said.missing("sheds to rent"), [])
        self.assertEqual(said.missing("shed insurance"), ["insurance"])

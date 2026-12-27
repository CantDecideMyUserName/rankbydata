from django.test import SimpleTestCase
from django.utils import timezone

from moved import pairs
from moved.join import Moves, ends, moves_of
from moved.models import Redirect

from .base import DOMAIN, HOME, Base, url


class EndTests(SimpleTestCase):
    def test_chains(self):
        self.assertEqual(ends({"a": "b", "b": "c", "x": "y"}), {"a": "c", "b": "c", "x": "y"})
        self.assertEqual(ends({"b": "c", "a": "b", "z": "a"}), {"a": "c", "b": "c", "z": "c"})

    def test_a_loop_leads_nowhere(self):
        self.assertEqual(ends({"a": "b", "b": "a", "c": "a", "d": "e"}), {"d": "e"})
        self.assertEqual(ends({"a": "a"}), {})

    def test_long_chain(self):
        long = {str(n): str(n + 1) for n in range(1000)}
        self.assertEqual(set(ends(long).values()), {"1000"})

    def test_rows_of_one_page_become_one(self):
        now = timezone.now()
        moves = Moves([("a", "b", now)])
        rows = [("q", "a", 1, 10, 30.0), ("q", "b", 2, 20, 40.0), ("p", "a", 5, 50, None), ("q", "c", 9, 9, 9.0)]
        self.assertEqual(sorted(map(tuple, moves.fold(rows, 1, 2)), key=str),
                         sorted([("q", "c", 9, 9, 9.0), ("q", "b", 3, 30, 70.0), ("p", "b", 5, 50, None)], key=str))
        self.assertEqual(moves.reach(["b", "c"]), ["b", "c", "a"])
        self.assertEqual(list(Moves([]).fold(rows, 1, 2)), rows)


class SplitTests(SimpleTestCase):
    def test_between_two_addresses(self):
        for line in ("/a\t/b", "/a /b", "/a,/b", "/a, /b", '"/a","/b"', "  /a   /b  ", "/a\t /b,", "/a;\t/b"):
            self.assertEqual(pairs.split(line), ["/a", "/b"], line)

    def test_commas_inside_an_address(self):
        self.assertEqual(pairs.split("/a?x=1,2,/b,3"), ["/a?x=1,2", "/b,3"])
        self.assertEqual(pairs.split("https://x.example/a,b https://x.example/c"),
                         ["https://x.example/a,b", "https://x.example/c"])


class AddTests(Base):
    def add(self, *lines):
        return pairs.add(self.site, list(enumerate(lines, 1)))

    def why(self, line):
        out = self.add(line)
        self.assertEqual(out["added"], 0, line)
        return out["problems"][0]["message"]

    def test_paths_get_the_site_address(self):
        self.assertEqual(self.add("/old /new")["added"], 1)
        row = Redirect.objects.get()
        self.assertEqual((row.old, row.new, row.site), (url("/old"), url("/new"), self.site))

    def test_same_address_as_google_writes_it(self):
        self.add(f"HTTPS://{DOMAIN.upper()}/Caf\u00e9#part {DOMAIN}", f"http://www.{DOMAIN}/x /y?a=b%20c")
        self.assertEqual(set(Redirect.objects.values_list("old", "new")), {
            (f"{HOME}/Caf%C3%A9", f"{HOME}/"), (f"http://www.{DOMAIN}/x", f"{HOME}/y?a=b%20c")})

    def test_address_of_the_property(self):
        self.site.gsc_property = f"https://www.{DOMAIN}/"
        self.site.save()
        self.add("/one /two")
        self.assertEqual(Redirect.objects.get().old, f"https://www.{DOMAIN}/one")
        # only the other form seen
        self.add("/old /two")
        self.assertEqual(Redirect.objects.first().old, url("/old"))

    def test_messages(self):
        self.move("/a /b", "/b /c")
        self.assertEqual(self.why("/x /x"), "/x points to itself.")
        self.assertEqual(self.why(f"/x {HOME}/x#top"), "/x points to itself.")
        self.assertEqual(self.why("/a /d"), "/a already points to /b. Remove that one first.")
        self.assertEqual(self.why("/c /a"), "This goes in a circle: /c to /a to /b to /c.")
        self.assertEqual(self.why("https://other.example/a /b"), f"https://other.example/a is not on {DOMAIN}.")
        self.assertEqual(self.why(f"/a2 https://not{DOMAIN}/b"), f"https://not{DOMAIN}/b is not on {DOMAIN}.")
        self.assertEqual(self.why("old /b"), "old is not an address. Start with / or https://.")
        self.assertEqual(self.why("/only"), "Write one old and one new address on each line.")
        self.assertEqual(self.why("/a /b /c"), "Write one old and one new address on each line.")
        self.assertEqual(self.why(f"/{'x' * 700} /b"), "An address can have 600 characters at most.")
        self.assertEqual(self.why("javascript://x/y /b"), "javascript://x/y is not an address. Start with / or https://.")

    def test_good_lines_stay(self):
        out = self.add("/a /b", "/a /c", "/d /e", "/b /a")
        self.assertEqual((out["added"], [(p["line"], p["message"]) for p in out["problems"]]), (
            2, [(2, "/a is in your list twice."), (4, "This goes in a circle: /b to /a to /b.")]))

    def test_the_same_pair_again(self):
        self.move("/a /b")
        out = self.add("/a /b", "/c /b")
        self.assertEqual((out["added"], out["had"], out["problems"]), (1, 1, []))

    def test_up_to_1000(self):
        out = self.add(*[f"/a{n} /b" for n in range(1001)])
        self.assertEqual((out["added"], out["problems"][0]["line"], out["problems"][0]["message"]),
                         (1000, 1001, "You can have 1,000 redirects for each site."))
        self.assertEqual(self.add("/a1 /b")["had"], 1)

    def test_listed_with_the_end_of_a_chain(self):
        self.move("/a /b", "/b /c")
        self.assertEqual({r["old"]: r["counts_under"] for r in pairs.listed(self.site)},
                         {url("/a"): url("/c"), url("/b"): url("/c")})

    def test_the_version_changes_each_time(self):
        seen = [moves_of(self.site).version]
        for step in (lambda: self.move("/a /b"), lambda: self.move("/c /d", "/e /f"),
                     lambda: Redirect.objects.get(old=url("/c")).delete(), lambda: self.move("/c /g"),
                     lambda: Redirect.objects.get(old=url("/a")).delete()):
            step()
            seen.append(moves_of(self.site).version)
        self.assertEqual(len(set(seen)), len(seen))

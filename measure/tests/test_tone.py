from unittest import mock

from django.test import SimpleTestCase

from measure import tone

ANSWER = """Three shops are worth a look:

1. **Foo**
   - Big range. [1](https://foo.com/a)
2. **[Shop](https://shop.example/a)**
   - Quick, but e.g. returns are slow! Avoid it for shoes.

---

| Name | Price |
|---|---|
| Bar | \u00a35 |
"""


class ToneTests(SimpleTestCase):
    def said(self, reply, lines=None):
        with mock.patch("measure.askers.complete", return_value=reply) as call:
            self.found = tone.read("claude", "k", "m", "Which?", lines or {3: "Shop is fine.", 4: "It is slow."}, ["Shop"])
        return call.call_args.args

    def test_sentences(self):
        self.assertEqual(tone.sentences(ANSWER), [
            "Three shops are worth a look:", "Foo", "Big range.", "Shop", "Quick, but e.g. returns are slow!",
            "Avoid it for shoes.", "Name, Price", "Bar, \u00a35"])

    def test_only_the_part_about_the_site(self):
        text = "\n".join([f"Line {n}." for n in range(40)] + ["Shop is good."] + [f"Line {n}." for n in range(40)])
        lines = tone.around(text, "shop.example", ["Shop"])
        self.assertEqual((min(lines), max(lines), lines[41]), (36, 46, "Shop is good."))
        self.assertEqual(tone.around("Nothing here.", "shop.example", ["Shop"]), {})
        self.assertLessEqual(len(tone.around("Shop is good.\n" * 500, "shop.example", ["Shop"])), tone.MAX_LINES)

    def test_replies(self):
        for reply, want in (("bad 4", ("bad", "It is slow.")), ("**Good** 3", ("good", "Shop is fine.")),
                            ("Neutral, line 3", ("neutral", "Shop is fine.")), ("neutral 1\nbad 4", ("bad", "It is slow.")),
                            ("bad 9", ("unclear", "")), ("good", ("unclear", "")), ("", ("unclear", "")),
                            ("I cannot say", ("unclear", "")), ("goodness 3", ("unclear", ""))):
            args = self.said(reply)
            self.assertEqual(self.found, want, reply)
        self.assertIn("Names: Shop\nQuestion: Which?\nAnswer:\n3: Shop is fine.\n4: It is slow.", args[4])

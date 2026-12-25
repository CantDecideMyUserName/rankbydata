import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

import requests
from django.test import SimpleTestCase
from urllib3.exceptions import NewConnectionError

from datakeys import places, providers, shapes
from datakeys.fake import Fake
from datakeys.providers import base
from datakeys.providers.base import Ask, Reply, ToolError

DOC = Path(providers.__file__).parent.parent / "PROVIDERS.md"


class ToolTests(SimpleTestCase):
    def test_the_example_in_the_guide_works(self):
        tool, test = re.findall(r"```python\n(.*?)```", DOC.read_text(), re.S)
        module = types.ModuleType("datakeys.providers.rankly")
        module.__package__ = "datakeys.providers"
        exec(compile(tool, "rankly.py", "exec"), module.__dict__)
        checks = types.ModuleType("datakeys.tests.test_rankly")
        checks.__package__ = "datakeys.tests"
        with mock.patch.dict(sys.modules, {module.__name__: module}), \
                mock.patch.object(providers, "found", lambda: {"rankly": module.Rankly}):
            exec(compile(test, "test_rankly.py", "exec"), checks.__dict__)
            result = unittest.TestResult()
            unittest.defaultTestLoader.loadTestsFromTestCase(checks.RanklyTests).run(result)
        self.assertEqual((result.errors, result.failures, result.testsRun), ([], [], 3))

    def test_every_tool_is_in_the_guide(self):
        text = DOC.read_text().split("## Tools", 1)[1]
        for cls in providers.found().values():
            self.assertIn(f"| {cls.name} |", text)

    def test_every_tool_has_a_test_file(self):
        for slug in providers.found():
            self.assertTrue((Path(__file__).parent / f"test_{slug}.py").is_file(), slug)

    def test_the_address_never_moves(self):
        tool = Fake({"key": "secret-key"})
        with mock.patch.object(base, "send", side_effect=AssertionError("sent")):
            for path in ("@evil.example/", ".evil.example/", ":99/"):
                with self.assertRaises(ToolError):
                    tool.call("GET", path)

    def test_every_answer_has_a_reason(self):
        tool = Fake({"key": "secret-key"})
        for reply, code in ((Reply(401), "key_refused"), (Reply(402), "no_credit"), (Reply(403), "not_in_plan"),
                            (Reply(404), "refused"), (Reply(429), "too_many"), (Reply(302), "refused"), (Reply(503), "down"),
                            (Reply(200), "failed")):
            with mock.patch.object(base, "send", return_value=reply), self.assertRaises(ToolError) as caught:
                tool.call("GET", "/x")
            self.assertEqual(caught.exception.code, code)
            self.assertNotIn("secret-key", str(caught.exception))
        for error, charged in ((requests.ConnectTimeout(), 0), (requests.ReadTimeout(), None), (requests.ConnectionError("cut"), None),
                               (requests.ConnectionError(mock.Mock(reason=NewConnectionError(None, "x"))), 0), (ValueError(), None)):
            with mock.patch.object(base, "send", side_effect=error), self.assertRaises(ToolError) as caught:
                tool.call("GET", "/x")
            self.assertEqual(caught.exception.charged, charged, error)

    def test_every_place_is_known(self):
        self.assertEqual({p.language for p in places.ALL.values()} - set(places.LANGUAGES), set())
        self.assertEqual((places.ALL["GB"].number, places.for_domain("a.co.uk").code, places.for_domain("a.com")), (826, "GB", None))


class ShapeTests(SimpleTestCase):
    def test_our_place(self):
        ask = Ask(domain="mine.example", keywords=("a",), depth=20)
        rows = [{"position": 3, "url": "https://www.mine.example/b"}, {"position": 1, "url": "https://notmine.example/"},
                {"position": 2, "domain": "shop.mine.example"}, {"position": 0, "url": "https://mine.example/ad"}]
        got = shapes.clean("positions", [{"keyword": "a", "results": rows}], ask)[0]
        self.assertEqual((got["position"], got["depth"], got["live"], len(got["results"])), (2, 20, True, 3))
        got = shapes.clean("positions", [{"keyword": "a", "results": rows[1:2]}], ask)[0]
        self.assertEqual((got["position"], got["url"]), (None, ""))
        got = shapes.clean("positions", [{"keyword": "a", "position": 7, "url": "https://mine.example/"}], ask)[0]
        self.assertEqual(got["position"], 7)

    def test_odd_values_become_nothing(self):
        got = shapes.clean("volume", [{"keyword": " Blue  shoes ", "volume": "12", "difficulty": 140, "cpc": -1, "competition": True,
                                       "intent": ["informational", "odd"], "history": [{"month": "2026-02-01", "volume": 50},
                                                                                       {"month": "2026-01", "volume": 100}]}])[0]
        self.assertEqual((got["keyword"], got["volume"], got["difficulty"], got["cpc"], got["competition"], got["intent"]),
                         ("Blue shoes", 12, 100, None, None, ["informational"]))
        self.assertEqual(got["trend"], [100, 50])
        link = shapes.clean("backlinks", {"links": [{"from": "javascript:alert(1)", "to": "https://a.example/"}]}, Ask(part="links"))
        self.assertEqual((link["links"][0]["from"], link["links"][0]["follow"]), ("", None))

    def test_wrong_shapes_are_refused(self):
        for job, data, ask in (("volume", {}, None), ("volume", [{"word": "a"}], None), ("ideas", [], None),
                               ("ideas", {"rows": {}}, None), ("backlinks", {"links": []}, Ask(part="summary"))):
            with self.assertRaises(shapes.BadShape):
                shapes.clean(job, data, ask)

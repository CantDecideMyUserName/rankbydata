from django.contrib.auth.models import User
from django.test import TestCase

from tracker.mcp import tools
from tracker.mcp.hints import OUTSIDE, REPLACES


class HintTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("owner", is_staff=True)

    def all(self):
        return {t["name"]: (t["annotations"], tools.TOOLS[t["name"]]) for t in tools.listing(self.user)}

    def test_every_tool_has_every_hint(self):
        self.assertEqual(set(self.all()), set(tools.TOOLS))
        for name, (ann, _) in self.all().items():
            self.assertEqual({k: type(v) for k, v in ann.items()},
                             {"readOnlyHint": bool, "destructiveHint": bool, "openWorldHint": bool}, name)

    def test_changing_tools_are_never_read_only(self):
        for name, (ann, tool) in self.all().items():
            if tool["level"] == "change":
                self.assertFalse(ann["readOnlyHint"], name)
            if tool["level"] == "read":
                self.assertTrue(ann["readOnlyHint"], name)
            if ann["readOnlyHint"]:
                self.assertRegex(name, "^(get|list|preview)_")
                self.assertFalse(ann["destructiveHint"], name)

    def test_tools_that_lose_something_say_so(self):
        for name, (ann, tool) in self.all().items():
            loses = tool["destructive"] or name.startswith(("delete_", "remove_", "update_", "set_", "revoke_"))
            if loses:
                self.assertTrue(ann["destructiveHint"], name)
        self.assertFalse(self.all()["create_note"][0]["destructiveHint"])
        self.assertTrue(self.all()["create_share_link"][0]["destructiveHint"])

    def test_named_tools_exist(self):
        self.assertEqual((OUTSIDE | REPLACES) - set(tools.TOOLS), set())
        self.assertTrue(self.all()["start_competitor_check"][0]["openWorldHint"])
        self.assertFalse(self.all()["get_report"][0]["openWorldHint"])

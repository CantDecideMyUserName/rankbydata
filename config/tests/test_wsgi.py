from django.test import SimpleTestCase

from config.wsgi import under_prefix


class PrefixTest(SimpleTestCase):
    def ask(self, path, prefix="/dashboard", script=""):
        seen = {}

        def app(environ, start_response):
            seen.update(environ)
            return []

        under_prefix(app, prefix)({"PATH_INFO": path, "SCRIPT_NAME": script}, lambda *a: None)
        return (seen["SCRIPT_NAME"], seen["PATH_INFO"]) if seen else None

    def test_app_paths(self):
        self.assertEqual(self.ask("/dashboard/mcp/"), ("/dashboard", "/mcp/"))
        self.assertEqual(self.ask("/mcp/", script="/dashboard"), ("/dashboard", "/mcp/"))
        self.assertIsNone(self.ask("/mcp/"))
        self.assertIsNone(self.ask("/dashboardx/"))

    def test_sign_in_details_at_the_root(self):
        for asked, got in (
            ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource"),
            ("/.well-known/oauth-protected-resource/dashboard/mcp/", "/.well-known/oauth-protected-resource/mcp/"),
            ("/.well-known/oauth-protected-resource/dashboard/mcp", "/.well-known/oauth-protected-resource/mcp"),
            ("/.well-known/oauth-authorization-server", "/.well-known/oauth-authorization-server"),
            ("/.well-known/oauth-authorization-server/dashboard", "/.well-known/oauth-authorization-server"),
        ):
            self.assertEqual(self.ask(asked), ("/dashboard", got))

    def test_nothing_else_gets_in_from_the_root(self):
        for path in ("/.well-known/oauth-protected-resource/mcp/", "/.well-known/oauth-protected-resource-x",
                     "/.well-known/openid-configuration", "/.well-known/acme-challenge/x",
                     "/x/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/dashboardx"):
            self.assertIsNone(self.ask(path), path)

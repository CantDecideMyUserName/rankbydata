import io
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings

from tracker.models import Site
from tracker.sources import creds

NONE = "/nowhere/key"


@override_settings(GOOGLE_KEY_FILE=NONE, BING_KEY_FILE=NONE)
class DiscoverSitesTests(TestCase):
    def setUp(self):
        # other tests leave a login behind
        creds.forget(None)
        creds.forget_bing(None)

    def run_it(self):
        out = io.StringIO()
        call_command("discover_sites", stdout=out)
        return out.getvalue()

    def test_no_keys_says_what_to_set(self):
        with self.assertRaisesMessage(CommandError, "Set GOOGLE_KEY_FILE or BING_KEY_FILE"):
            self.run_it()

    def test_bing_alone_is_enough(self):
        with mock.patch("tracker.sources.bing.list_sites", return_value=["https://kettle.example/"]):
            out = self.run_it()
        self.assertIn("Google: no key file on this server, left out.", out)
        self.assertEqual(Site.objects.get().bing_site_url, "https://kettle.example/")

    def test_a_refused_key_is_told_in_words(self):
        with mock.patch("tracker.sources.gsc.list_properties", side_effect=RuntimeError("403 {json}")):
            with self.assertRaisesMessage(CommandError, "Google: Access was refused."):
                self.run_it()

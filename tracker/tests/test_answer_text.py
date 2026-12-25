from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from tracker.sources import bing, creds, google

PAGE = "\n<!DOCTYPE html PUBLIC '-//W3C//DTD XHTML 1.0'><html xmlns='http://www.w3.org/1999/xhtml'><style>body {}</style></html>"


def answer(status, text):
    return SimpleNamespace(status_code=status, text=text)


class AnswerTextTests(SimpleTestCase):
    def test_web_page_becomes_a_sentence(self):
        self.assertEqual(creds.answer_text(answer(503, PAGE)), "The answer was an error page.")

    def test_other_text_is_kept_and_cut(self):
        self.assertEqual(creds.answer_text(answer(400, ' {"ErrorCode": 3} ')), '{"ErrorCode": 3}')
        self.assertEqual(len(creds.answer_text(answer(400, "x" * 900), 200)), 200)

    def test_bing_error_has_no_markup(self):
        with mock.patch("tracker.sources.creds.bing_login", return_value=("", "key")), \
                mock.patch("tracker.sources.bing.requests.get", return_value=answer(503, PAGE)), \
                self.assertRaisesMessage(RuntimeError, "Could not reach Bing (503). The answer was an error page."):
            bing.call("GetUserSites")

    def test_google_error_has_no_markup(self):
        with mock.patch("tracker.sources.google.session") as session, mock.patch("tracker.sources.google.limits.wait_for"):
            session.return_value.get.return_value = answer(502, PAGE)
            with self.assertRaisesMessage(RuntimeError, "502 The answer was an error page."):
                google.get("https://example.com")

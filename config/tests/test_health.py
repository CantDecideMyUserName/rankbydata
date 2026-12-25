from unittest import mock

from django.db import OperationalError
from django.test import TestCase


class HealthTest(TestCase):
    def test_answers_without_a_login(self):
        resp = self.client.get("/healthz/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"ok": True})
        self.assertIn("no-store", resp["Cache-Control"])

    def test_says_when_the_database_is_gone(self):
        with mock.patch("config.health.connection.cursor", side_effect=OperationalError("password=secret")):
            resp = self.client.get("/healthz/")
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json(), {"ok": False})

import threading

from django.conf import settings
from django.core.handlers.wsgi import WSGIRequest
from django.http import HttpResponseNotFound
from django.test import Client, override_settings
from django.test.client import ClientHandler
from django.urls import get_script_prefix, set_script_prefix

from config.wsgi import under_prefix

PREFIX = "/dashboard"


class PrefixHandler(ClientHandler):
    def __call__(self, environ):
        answers = []
        inside = super().__call__
        # same wrapper as gunicorn uses
        under_prefix(lambda inner, start: answers.append(inside(inner)), settings.APP_PREFIX)(environ, lambda *a: None)
        if not answers:
            answers.append(HttpResponseNotFound("Not found"))
            answers[0].wsgi_request = WSGIRequest(environ)
        return answers[0]


class PrefixClient(Client):
    def __init__(self, enforce_csrf_checks=False, **options):
        super().__init__(enforce_csrf_checks, **options)
        self.handler = PrefixHandler(enforce_csrf_checks)


class PrefixMixin:
    client_class = PrefixClient

    def setUp(self):
        change = override_settings(APP_PREFIX=PREFIX, FORCE_SCRIPT_NAME=PREFIX, STATIC_URL=f"{PREFIX}/static/",
                                   SESSION_COOKIE_PATH=PREFIX, CSRF_COOKIE_PATH=PREFIX)
        change.enable()
        self.addCleanup(change.disable)
        self.addCleanup(set_script_prefix, get_script_prefix())
        set_script_prefix(PREFIX + "/")
        super().setUp()


# threads share the memory database
def one_at_a_time(app):
    lock = threading.Lock()

    def run(environ, start_response):
        with lock:
            return app(environ, start_response)

    return run

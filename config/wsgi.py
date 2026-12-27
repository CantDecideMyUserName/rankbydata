import os
import re

from django.conf import settings
from django.core.wsgi import get_wsgi_application
from django.urls import get_resolver

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")


# RFC 8414, RFC 9728
WELL_KNOWN = re.compile(r"(/\.well-known/oauth-(?:authorization-server|protected-resource))(/.*)?", re.S)


def from_root(path, prefix):
    hit = WELL_KNOWN.fullmatch(path)
    if not hit:
        return path
    rest = hit[2] or ""
    if rest == prefix or rest.startswith(prefix + "/"):
        rest = rest[len(prefix):]
    elif rest:
        return path
    return prefix + hit[1] + rest


def under_prefix(app, prefix):
    if not prefix:
        return app

    def wrapped(environ, start_response):
        # gunicorn may have split it
        path = from_root(environ.get("SCRIPT_NAME", "") + environ.get("PATH_INFO", ""), prefix)
        if path != prefix and not path.startswith(prefix + "/"):
            start_response("404 Not Found", [("Content-Type", "text/plain"), ("X-Robots-Tag", "noindex")])
            return [b"Not found"]
        return app({**environ, "SCRIPT_NAME": prefix, "PATH_INFO": path[len(prefix):] or "/"}, start_response)

    return wrapped


application = under_prefix(get_wsgi_application(), settings.APP_PREFIX)
# loads every page, takes seconds
get_resolver().url_patterns

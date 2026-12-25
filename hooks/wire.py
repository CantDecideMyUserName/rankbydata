import json
import logging
import threading
import time
from dataclasses import dataclass, field

import requests
import urllib3

from competitors import fetch

CONNECT, READ, TOTAL = 5, 8, 12
MOST = 4096
AGENT = "RankByData-Webhooks/1.0"
JSON = "application/json; charset=utf-8"

_busy = threading.local()


# urllib3 logs our secret addresses
def _quiet(record):
    return not getattr(_busy, "on", False)


for name in ("urllib3.connectionpool", "urllib3.util.retry"):
    logging.getLogger(name).addFilter(_quiet)


@dataclass
class Answer:
    status: int = 0
    text: str = ""
    error: str = ""
    # it may have got through
    unsure: bool = False
    headers: dict = field(default_factory=dict)

    @property
    def ok(self):
        return not self.error and 200 <= self.status < 300

    @property
    def json(self):
        try:
            data = json.loads(self.text)
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    @property
    def wait(self):
        return fetch.retry_after_seconds(self.headers.get("retry-after"))


def _read(resp, until, most):
    out = bytearray()
    try:
        for chunk in resp.iter_content(1024):
            out += chunk
            if len(out) >= most or time.monotonic() > until:
                break
    except (requests.RequestException, urllib3.exceptions.HTTPError, OSError):
        pass
    finally:
        resp.close()
    return out[:most].decode("utf-8", "replace")


def _started(e):
    # refused before anything was sent
    causes = (urllib3.exceptions.NewConnectionError, urllib3.exceptions.SSLError, urllib3.exceptions.ProxyError)
    reason = getattr(e.args[0] if e.args else None, "reason", None)
    return not (isinstance(e, (requests.ConnectTimeout, requests.exceptions.SSLError)) or isinstance(reason, causes))


def post(url, payload, headers=None, most=MOST):
    _busy.on = True
    try:
        return _post(url, payload, headers, most)
    finally:
        _busy.on = False


def _post(url, payload, headers, most):
    try:
        fetch.check_url(url)
    except fetch.UnsafeURL as e:
        return Answer(error="dns" if str(e) == "dns" else "unsafe")
    until = time.monotonic() + TOTAL
    sent = {"Content-Type": JSON, "User-Agent": AGENT, **(headers or {})}
    with fetch.Watchdog(TOTAL) as watch, fetch.make_session() as session:
        try:
            resp = session.post(url, data=payload, headers=sent, timeout=(CONNECT, READ), allow_redirects=False,
                                stream=True)
        except fetch.UnsafeURL:
            return Answer(error="unsafe")
        except requests.Timeout as e:
            return Answer(error="timeout", unsure=_started(e))
        except (requests.RequestException, urllib3.exceptions.HTTPError, OSError) as e:
            started = _started(e) if isinstance(e, requests.RequestException) else True
            return Answer(error="timeout" if watch.fired else "connection", unsure=started)
        status, headers = resp.status_code, {k.lower(): v for k, v in resp.headers.items()}
        return Answer(status=status, text=_read(resp, until, most), headers=headers)

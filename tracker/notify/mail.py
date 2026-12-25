from email.utils import formataddr, parseaddr

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection

from .. import setup_status

PREVIEW_BACKEND = "django.core.mail.backends.console.EmailBackend"
NOT_CONFIGURED = "Email is not set up. Nothing sent."


def configured():
    return setup_status.email()["ready"]


def preview_connection(stream=None):
    return get_connection(PREVIEW_BACKEND, stream=stream) if stream is not None else get_connection(PREVIEW_BACKEND)


def sender():
    name, address = parseaddr(settings.DEFAULT_FROM_EMAIL or "rank-by-data@localhost")
    return formataddr((name or "Rank by Data", address))


def send(to, subject, text, html=None, connection=None):
    to = [a for a in (to or []) if a]
    if connection is None and not configured():
        return {"sent": False, "note": "not_configured"}
    if not to:
        return {"sent": False, "note": "no_address"}
    msg = EmailMultiAlternatives(subject, text, sender(), to,
                                 connection=connection, headers={"Auto-Submitted": "auto-generated"})
    if html:
        msg.attach_alternative(html, "text/html")
    try:
        n = msg.send()
    except Exception as e:
        # class name only, messages can hold credentials
        return {"sent": False, "note": f"failed: {type(e).__name__}"}
    return {"sent": bool(n), "note": "" if n else "failed: nothing sent"}

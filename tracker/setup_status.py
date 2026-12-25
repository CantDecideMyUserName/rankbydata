from django.conf import settings

from .access import is_admin


# server details only for admins
def _status(user, key, ready, title, body, env_vars, off, plain, show=None):
    if not is_admin(user):
        return {"key": key, "ready": ready, "show": not ready, "title": off, "body": plain, "env": []}
    return {"key": key, "ready": ready, "show": (not ready) if show is None else show, "title": title,
            "body": body, "env": list(env_vars)}


def email(user=None):
    ready = bool(settings.EMAIL_HOST and settings.DEFAULT_FROM_EMAIL)
    return _status(
        user, "email", ready, "Email is not set up",
        "Nothing is sent until the server has a mail account. Add these to the .env file on the server "
        "and restart the app. Alerts still show on this page.",
        ["EMAIL_HOST", "EMAIL_PORT", "EMAIL_HOST_USER", "EMAIL_HOST_PASSWORD", "DEFAULT_FROM_EMAIL"],
        "Emails are off", "Emails are off for now. Alerts still show on this page.",
    )


def share(user=None):
    ready = bool(settings.SITE_URL) or settings.DEBUG
    body = ("Share links need the address people open this app at. Add SITE_URL to the .env file on the "
            "server, for example https://rank.example.com, and restart the app.")
    if ready and not settings.SITE_URL:
        body = "SITE_URL is not set, so links use this computer's address. Set it before you share a link."
    return _status(user, "share", ready, "Public address is not set", body, ["SITE_URL"],
                   "Share links are off", "Share links are not set up on this server.", show=not settings.SITE_URL)


def ai(user=None):
    return _status(
        user, "ai", bool(settings.DEEPSEEK_API_KEY), "AI is not set up",
        "Add your own AI key under Account, AI. For one key that everyone uses, add DEEPSEEK_API_KEY to the .env file "
        "on the server and restart the app.",
        ["DEEPSEEK_API_KEY"], "One-click setup is off", "One-click setup is not set up on this server.",
    )


def base_url(request=None):
    if settings.SITE_URL:
        return settings.SITE_URL
    if request is not None and settings.DEBUG:
        return f"{request.scheme}://{request.get_host()}"
    return ""

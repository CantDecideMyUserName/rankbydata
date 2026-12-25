import base64
import re
import secrets
from urllib.parse import parse_qs, urlsplit

from competitors import fetch
from tracker import crypto
from tracker.api.common import BadInput

from .models import Channel

MAX = 2000
SLACK_HOSTS = {"hooks.slack.com", "hooks.slack-gov.com"}
DISCORD_HOSTS = {"discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com"}
TEAMS_HOST = ".environment.api.powerplatform.com"
TELEGRAM_HOST = "api.telegram.org"
SLACK_PATH = re.compile(r"/services/\w+/\w+/\w+/?$")
DISCORD_PATH = re.compile(r"/api(/v\d+)?/webhooks/\d+/[\w-]+/?$")
TEAMS_PATH = re.compile(r"/workflows/[\w-]+/triggers/[\w-]+/paths/invoke/?$")
WRONG = {
    Channel.SLACK: "Paste the webhook address from Slack. It starts with https://hooks.slack.com/services/.",
    Channel.DISCORD: "Paste the webhook address from Discord. It starts with https://discord.com/api/webhooks/.",
    Channel.TEAMS: "Paste the webhook address from the Workflows app in Teams. "
                   "Its host ends with environment.api.powerplatform.com.",
}


def _slack(parts):
    if parts.hostname in SLACK_HOSTS and parts.path.startswith(("/triggers/", "/workflows/")):
        raise BadInput("That address starts a Slack workflow. Make an incoming webhook instead.")
    return parts.hostname in SLACK_HOSTS and SLACK_PATH.match(parts.path)


def _discord(parts):
    if parts.hostname in DISCORD_HOSTS and parts.path.rstrip("/").endswith(("/slack", "/github")):
        raise BadInput("Remove /slack or /github from the end of the address.")
    return parts.hostname in DISCORD_HOSTS and DISCORD_PATH.match(parts.path)


def _teams(parts):
    host = parts.hostname
    # retired May 2026
    if host.endswith((".webhook.office.com", "outlook.office.com")):
        raise BadInput("Microsoft switched these old addresses off. Make a new one in the Workflows app in Teams.")
    # retired 30 November 2025
    if host.endswith(".logic.azure.com"):
        raise BadInput("Microsoft switched these old addresses off. Open the workflow in Teams and copy its new one.")
    if not (host.endswith(TEAMS_HOST) and TEAMS_PATH.search(parts.path)):
        return False
    if not parse_qs(parts.query).get("sig"):
        raise BadInput("The address is cut off. Copy it again from the workflow in Teams.")
    return True


CHECKS = {Channel.SLACK: _slack, Channel.DISCORD: _discord, Channel.TEAMS: _teams}


def clean(kind, raw):
    url = raw.strip() if isinstance(raw, str) else ""
    if not url or len(url) > MAX or re.search(r"[\s\x00-\x1f\x7f\\]", url):
        raise BadInput(WRONG.get(kind, "Paste the address, starting with https://."), extra={"field": "address"})
    try:
        parts = urlsplit(url)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        raise BadInput("That address does not look right.", extra={"field": "address"}) from None
    if parts.scheme != "https" or not host or parts.username or parts.password:
        raise BadInput(WRONG.get(kind, "The address must start with https://."), extra={"field": "address"})
    if port not in (None, 443):
        raise BadInput("Use an address without a port number.", extra={"field": "address"})
    if kind in CHECKS:
        if not CHECKS[kind](parts):
            raise BadInput(WRONG[kind], extra={"field": "address"})
    else:
        if host in SLACK_HOSTS | DISCORD_HOSTS | {TELEGRAM_HOST} or host.endswith(TEAMS_HOST):
            raise BadInput("Pick Slack, Teams, Discord or Telegram above for this address.", extra={"field": "address"})
        try:
            fetch.check_url(url)
        except fetch.UnsafeURL as e:
            gone = str(e) == "dns"
            raise BadInput("No server was found at that address." if gone
                           else "That address is private, so it cannot be reached.", extra={"field": "address"}) from None
    return url


def hint(kind, url):
    parts = urlsplit(url)
    host = "powerplatform.com" if kind == Channel.TEAMS else parts.hostname
    return f"{host[:100]}, ends in {url.rstrip('/')[-4:]}"


def taken(user, url, but=None):
    for c in Channel.objects.filter(user=user).exclude(pk=but):
        try:
            if crypto.decrypt(c.secret) == url:
                return c
        except crypto.CryptoError:
            continue
    return None


def new_signing():
    return "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()

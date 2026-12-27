import base64
import hashlib
import hmac
import html
import json
import re

from tracker.notify.render import plural

from .messages import MAX_LINES, MAX_SITES, OPEN
from .models import Channel

BLUE = "#1D4FD8"
NAME = "Rank by Data"
SLACK_BLOCKS, SLACK_TEXT, SLACK_HEAD = 50, 3000, 150
# 28 KB is the limit
TEAMS_BYTES = 24000
DISCORD_ALL, DISCORD_TEXT, DISCORD_TITLE = 6000, 4096, 256
# it drops formatting past 100
TELEGRAM_TEXT, TELEGRAM_BYTES, TELEGRAM_TAGS = 4096, 32000, 100


def _cut(text, most):
    text = " ".join(str(text).split())
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


def _name(site):
    return site.get("name") or site["domain"]


def _parts(message, lines, most):
    for s in message["sites"][:most]:
        rows = s["lines"][:lines]
        yield s, rows, s["count"] - len(rows)


def _rest(message, most):
    left = len(message["sites"]) - most
    return f"And {plural(left, 'more site')}." if left > 0 else ""


def _slack_text(text, most=200):
    return _cut(text, most).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _slack_link(url, text):
    safe = url.replace("|", "%7C").replace("<", "%3C").replace(">", "%3E").replace("&", "&amp;")
    return f"<{safe}|{text}>" if url else text


def _mrkdwn(text):
    # no surprise mentions
    return {"type": "mrkdwn", "text": text, "verbatim": True}


def slack(message, lines=MAX_LINES, most=MAX_SITES):
    many = len(message["sites"]) > 1
    blocks = [{"type": "header", "text": {"type": "plain_text", "text": _cut(message["title"], SLACK_HEAD)}}]
    for s, rows, more in _parts(message, lines, most):
        text = [f"*{_slack_link(s['link'], _slack_text(_name(s)))}*"] if many and s["domain"] else []
        text += [f"• {_slack_link(r['link'], _slack_text(r['label']))}: {_slack_text(r['text'], 400)}" for r in rows]
        if more > 0:
            text.append(_slack_link(s["link"], f"{more:,} more"))
        blocks.append({"type": "section", "text": _mrkdwn("\n".join(text))})
        if s["when"]:
            blocks.append({"type": "context", "elements": [_mrkdwn(_slack_text(s["when"]))]})
    if rest := _rest(message, most):
        blocks.append({"type": "section", "text": _mrkdwn(rest)})
    if message["link"]:
        blocks.append({"type": "section", "text": _mrkdwn(f"*{_slack_link(message['link'], OPEN)}*")})
    return {"text": _slack_text(message["title"], SLACK_HEAD), "blocks": blocks, "unfurl_links": False,
            "unfurl_media": False}


def _slack_fits(body):
    texts = [b["text"]["text"] for b in body["blocks"] if b["type"] == "section"]
    return len(body["blocks"]) <= SLACK_BLOCKS and all(len(t) <= SLACK_TEXT for t in texts)


def _run(text, url="", **more):
    run = {"type": "TextRun", "text": text, **more}
    if url:
        run.update(color="Accent", selectAction={"type": "Action.OpenUrl", "url": url})
    return run


def teams(message, lines=MAX_LINES, most=MAX_SITES):
    many = len(message["sites"]) > 1
    # rich text shows typed text as is
    rich = lambda *runs, **more: {"type": "RichTextBlock", "inlines": list(runs), **more}  # noqa: E731
    body = [rich(_run(_cut(message["title"], 200), weight="Bolder", size="Medium"))]
    for s, rows, more in _parts(message, lines, most):
        if many and s["domain"]:
            body.append(rich(_run(_name(s), s["link"], weight="Bolder"), spacing="Medium"))
        for r in rows:
            body.append(rich(_run(_cut(r["label"], 200), r["link"]), _run(f": {_cut(r['text'], 400)}"), spacing="Small"))
        if more > 0:
            body.append(rich(_run(f"{more:,} more", s["link"]), spacing="Small"))
        if s["when"]:
            body.append(rich(_run(s["when"], isSubtle=True, size="Small"), spacing="Small"))
    if rest := _rest(message, most):
        body.append(rich(_run(rest)))
    card = {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard", "version": "1.4",
            "msteams": {"width": "Full"}, "body": body}
    if message["link"]:
        card["actions"] = [{"type": "Action.OpenUrl", "title": OPEN, "url": message["link"]}]
    return {"type": "message", "attachments": [
        {"contentType": "application/vnd.microsoft.card.adaptive", "contentUrl": None, "content": card}]}


def _discord_text(text, most=200):
    return re.sub(r"([\\*_~`|>\[\]()#])", r"\\\1", _cut(text, most))


def _discord_link(url, text):
    return f"[{text}]({url.replace('(', '%28').replace(')', '%29')})" if url else text


def discord(message, lines=MAX_LINES, most=MAX_SITES):
    many = len(message["sites"]) > 1
    embeds, color = [], int(BLUE[1:], 16)
    for s, rows, more in _parts(message, lines, most):
        text = [f"{_discord_link(r['link'], _discord_text(r['label']))}: {_discord_text(r['text'], 400)}" for r in rows]
        if more > 0:
            text.append(_discord_link(s["link"], f"{more:,} more"))
        if message["link"] and not many:
            text.append(f"**{_discord_link(message['link'], OPEN)}**")
        embed = {"title": _cut(_name(s) if many else message["title"], DISCORD_TITLE), "color": color,
                 "description": "\n".join(text)}
        if s["link"] or message["link"]:
            embed["url"] = s["link"] if many else message["link"]
        if s["when"]:
            embed["footer"] = {"text": s["when"]}
        embeds.append(embed)
    out = {"username": NAME, "embeds": embeds, "allowed_mentions": {"parse": []}}
    said = [f"**{_discord_text(message['title'])}**"] if many else []
    if rest := _rest(message, most):
        said.append(rest)
    if message["link"] and many:
        said.append(_discord_link(message["link"], OPEN))
    if said:
        out["content"] = "\n".join(said)
    return out


def _discord_fits(body):
    size = sum(len(e["title"]) + len(e["description"]) + len(e.get("footer", {}).get("text", "")) for e in body["embeds"])
    return size <= DISCORD_ALL and all(len(e["description"]) <= DISCORD_TEXT for e in body["embeds"])


def _telegram_text(text, most=200):
    # a hidden character stops mentions
    return html.escape(_cut(text, most), quote=False).replace("@", "@\u2060")


def _telegram_link(url, text):
    return f'<a href="{html.escape(url)}">{text}</a>' if url else text


def telegram(message, lines=MAX_LINES, most=MAX_SITES):
    many = len(message["sites"]) > 1
    parts = [f"<b>{_telegram_text(message['title'])}</b>"]
    for s, rows, more in _parts(message, lines, most):
        text = [f"<b>{_telegram_link(s['link'], _telegram_text(_name(s)))}</b>"] if many and s["domain"] else []
        text += [f"• {_telegram_link(r['link'], _telegram_text(r['label']))}: {_telegram_text(r['text'], 400)}"
                 for r in rows]
        if more > 0:
            text.append(_telegram_link(s["link"], f"{more:,} more"))
        if s["when"]:
            text.append(f"<i>{_telegram_text(s['when'])}</i>")
        parts.append("\n".join(text))
    if rest := _rest(message, most):
        parts.append(rest)
    if message["link"]:
        parts.append(f"<b>{_telegram_link(message['link'], OPEN)}</b>")
    return {"text": "\n\n".join(parts), "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}}


def _telegram_fits(body):
    text, tag = body["text"], r"<(?:a|b|i)\b[^>]*>"
    shown = html.unescape(re.sub(r"<[^>]+>", "", text))
    return (len(shown.encode("utf-16-le")) // 2 <= TELEGRAM_TEXT and len(text.encode()) <= TELEGRAM_BYTES
            and len(re.findall(tag, text)) <= TELEGRAM_TAGS)


def _dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


CHAT = {Channel.SLACK: (slack, _slack_fits), Channel.TEAMS: (teams, lambda b: len(_dump(b)) <= TEAMS_BYTES),
        Channel.DISCORD: (discord, _discord_fits), Channel.TELEGRAM: (telegram, _telegram_fits)}


def webhook(delivery):
    m = delivery.message
    return {"id": delivery.uid, "type": f"alert.{delivery.alert}" if delivery.alert else "test",
            "timestamp": delivery.created.isoformat(), "title": m["title"], "link": m["link"], "data": m["data"]}


def chat(delivery):
    write, fits = CHAT[delivery.channel.kind]
    # fewer lines first, then fewer sites
    sizes = [(n, MAX_SITES) for n in range(MAX_LINES, 0, -1)] + [(1, n) for n in range(MAX_SITES - 1, 0, -1)]
    for lines, most in sizes:
        out = write(delivery.message, lines, most)
        if fits(out):
            break
    return out


def body(delivery):
    return _dump(webhook(delivery) if delivery.channel.kind == Channel.WEBHOOK else chat(delivery))


# standardwebhooks.com, version 1
def signature(secret, uid, stamp, payload):
    key = base64.b64decode(secret.removeprefix("whsec_"))
    digest = hmac.new(key, f"{uid}.{stamp}.".encode() + payload, hashlib.sha256).digest()
    return f"v1,{base64.b64encode(digest).decode()}"

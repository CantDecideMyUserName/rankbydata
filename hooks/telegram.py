import json
import re
from urllib.parse import parse_qs, urlsplit

from tracker import crypto
from tracker.api.common import BadInput

from . import wire
from .models import Channel

# core.telegram.org/bots/api, version 10.5
HOST = "https://api.telegram.org"
TOKEN = re.compile(r"[1-9][0-9]{0,19}:[A-Za-z0-9_-]{8,}")
TOKEN_MOST = 80
CHAT = re.compile(r"-?[1-9][0-9]{0,18}")
# 100 updates with long texts
READ = 4_000_000
SEEN = ("message", "edited_message", "channel_post", "edited_channel_post", "my_chat_member")
TYPES = {"private": "Private chat", "group": "Group", "supergroup": "Group", "channel": "Channel"}
OUT = {"left", "kicked"}


def clean(raw):
    token = raw.strip() if isinstance(raw, str) else ""
    if len(token) > TOKEN_MOST or not TOKEN.fullmatch(token):
        raise BadInput("Paste the token BotFather gave you. It looks like 123456:ABC-DEF.", extra={"field": "token"})
    return token


def address(token, chat):
    return f"{HOST}/bot{token}/sendMessage?chat_id={chat}"


def split(url):
    parts = urlsplit(url)
    return parts.path.split("/")[1].removeprefix("bot"), int(parse_qs(parts.query)["chat_id"][0])


def _call(token, method, most=wire.MOST, **data):
    return wire.post(f"{HOST}/bot{token}/{method}", json.dumps(data, ensure_ascii=False).encode(), most=most)


def _ask(token, method, most=wire.MOST, **data):
    answer = _call(token, method, most, **data)
    if answer.ok and "result" in answer.json:
        return answer.json["result"]
    if answer.status in (401, 404):
        raise BadInput("Telegram does not know this token. Copy it again from BotFather.", extra={"field": "token"})
    if answer.status == 409:
        raise BadInput("Another app already uses this bot. Make a new one with BotFather.", extra={"field": "token"})
    if answer.status == 429:
        raise BadInput("Telegram asked to slow down. Try again in a minute.", code="rate_limited", status=429)
    if answer.status in (400, 403):
        raise BadInput("The bot cannot see that chat. Press Find chats and pick it again.", extra={"field": "chat"})
    raise BadInput("Telegram did not answer. Try again in a minute.")


def _dict(value):
    return value if isinstance(value, dict) else {}


def _title(chat):
    names = [chat.get("title")] if chat.get("title") else [chat.get("first_name"), chat.get("last_name")]
    text = " ".join(" ".join(n for n in names if isinstance(n, str)).split())
    return text[:80] or (f"@{chat['username']}" if isinstance(chat.get("username"), str) else "No name")


def _bot(token):
    name = _dict(_ask(token, "getMe")).get("username")
    return name if isinstance(name, str) else "bot"


def _found(updates):
    out = {}
    for update in updates if isinstance(updates, list) else []:
        for key in SEEN:
            part = _dict(_dict(update).get(key))
            chat = _dict(part.get("chat"))
            pk = chat.get("id")
            if not isinstance(pk, int) or chat.get("type") not in TYPES:
                continue
            # last one goes first
            out.pop(pk, None)
            if _dict(part.get("new_chat_member")).get("status") in OUT:
                continue
            # groups can change their id
            moved = part.get("migrate_to_chat_id")
            pk = moved if isinstance(moved, int) else pk
            out[pk] = {"id": str(pk), "title": _title(chat), "type": TYPES[chat["type"]]}
    return list(out.values())[::-1]


def chats(token):
    bot = _bot(token)
    # an offset would delete updates
    return bot, _found(_ask(token, "getUpdates", READ))


def place(token, chat):
    if not isinstance(chat, str) or not CHAT.fullmatch(chat):
        raise BadInput("Press Find chats and pick one.", extra={"field": "chat"})
    bot, found = _bot(token), _dict(_ask(token, "getChat", READ, chat_id=int(chat)))
    return address(token, chat), f"@{bot[:32]}, {_title(found)}"


def wait(answer):
    after = _dict(answer.json.get("parameters")).get("retry_after")
    return after if isinstance(after, int) and after > 0 else 0


def send(channel, message):
    token, chat = split(crypto.decrypt(channel.secret))
    answer = _call(token, "sendMessage", chat_id=chat, **message)
    moved = _dict(answer.json.get("parameters")).get("migrate_to_chat_id")
    if answer.status == 400 and isinstance(moved, int):
        # the group became a supergroup
        secret = crypto.encrypt(address(token, moved))
        Channel.objects.filter(pk=channel.pk, secret=channel.secret).update(secret=secret)
        answer = _call(token, "sendMessage", chat_id=moved, **message)
    return answer

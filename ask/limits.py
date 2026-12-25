import time
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.ratelimit import too_many
from tracker.api.common import BadInput

from . import free, keys
from .models import AskSlot

QUESTION_CHARS = 4000
HISTORY_TURNS = 10
HISTORY_CHARS = 4000
ROUNDS = 6
CALLS_PER_ROUND = 5
# under gunicorn's 120 seconds
SECONDS = 90
KEEPALIVE = 1
# a closed answer needs a moment
SLOT_WAIT = 3
ASKS = ((20, 600), (200, 86400))
# all members together, the owner not counted
TEAM_A_DAY = 300
KEY_CHECKS = ((10, 600),)
MAX_SOURCES = 4
# leaving sooner is not counted
ANSWER_CHARS = 240
# not the asker's doing
OUR_FAULT = ("ai_down", "ai_rate_limit", "ai_no_credit", "ai_key_refused", "ai_model", "ai_not_allowed")
HOLD_CHARS = 160


def question(data):
    text = data.get("question")
    text = text.strip() if isinstance(text, str) else ""
    if not text:
        raise BadInput("Type a question first.")
    if len(text) > QUESTION_CHARS:
        raise BadInput(f"Keep the question under {QUESTION_CHARS:,} characters.", code="too_long")
    return text


def history(data):
    rows = data.get("history") or []
    if not isinstance(rows, list):
        raise BadInput("history must be a list.")
    out = []
    for row in rows[-HISTORY_TURNS:]:
        if not isinstance(row, dict) or row.get("role") not in ("user", "assistant") \
                or not isinstance(row.get("text"), str):
            raise BadInput("Each history item needs a role and text.")
        text = row["text"].strip()[:HISTORY_CHARS]
        if text and (out or row["role"] == "user"):
            out.append({"role": row["role"], "text": text})
    return out


def rate(user, scope, rules, message):
    if any([too_many(f"{scope}-{seconds}", user.pk, limit, seconds) for limit, seconds in rules]):
        raise BadInput(message, code="too_many", status=429)


def team_rate(user, holder):
    if holder != user and too_many("ask-team", holder.pk, TEAM_A_DAY, 86400):
        raise BadInput(f"Your team has asked its {TEAM_A_DAY} questions for today. Ask again tomorrow.", code="too_many",
                       status=429)


def _clear_stale():
    for slot in AskSlot.objects.filter(expires__lt=timezone.now()):
        free_slot(slot, refund=True)


def _wait(user):
    until = time.monotonic() + SLOT_WAIT
    while AskSlot.objects.filter(user=user).exists() and time.monotonic() < until:
        time.sleep(0.2)


def _place(user, counted, holder):
    # write first, SQLite cannot wait otherwise
    until = timezone.now() + timedelta(seconds=SECONDS + 60)
    for number in range(max(1, settings.ASK_MAX_RUNNING)):
        try:
            with transaction.atomic():
                return AskSlot.objects.create(number=number, user=user, expires=until, counted=counted, holder=holder)
        except IntegrityError:
            continue
    if AskSlot.objects.filter(user=user).exists():
        raise BadInput("Your last question is still being answered. Try again in a few seconds.", code="ask_running",
                       status=429)
    raise BadInput("A lot of questions are being answered right now. Try again in a minute.", code="ask_busy",
                   status=503)


def take_slot(user, counted=False, holder=None):
    holder = holder or user
    _clear_stale()
    _wait(user)
    with transaction.atomic():
        slot = _place(user, counted, holder)
        if counted and not free.reserve(holder):
            raise keys.used_up()
    return slot


def free_slot(slot, refund=False):
    # only the call that deletes refunds
    if AskSlot.objects.filter(pk=slot.pk).delete()[0] and refund and slot.counted:
        free.refund(slot.holder_id or slot.user_id)

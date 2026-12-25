from .models import Channel

NAMES = {Channel.SLACK: "Slack", Channel.TEAMS: "Teams", Channel.DISCORD: "Discord", Channel.TELEGRAM: "Telegram"}
GONE = {"no_service": "Slack says this webhook was removed", "no_service_id": "Slack says this webhook was removed",
        "no_active_hooks": "Slack says this webhook is switched off", "no_team": "Slack does not know this workspace",
        "team_disabled": "This Slack workspace is closed", "invalid_token": "Slack says this webhook is not valid",
        "channel_is_archived": "That Slack channel is archived", "channel_not_found": "That Slack channel is gone"}
SLACK = {"action_prohibited": "A Slack admin does not allow posting there",
         "posting_to_general_channel_denied": "This webhook may not post to the general channel"}
ERRORS = {"unsafe": "The address is private or not allowed", "dns": "No server was found at that address",
          "timeout": "No answer in time", "connection": "Could not connect"}
DISCORD_GONE = 10015
TELEGRAM_MUTE = ("not enough rights", "have no rights", "administrator rights", "chat_write_forbidden",
                 "chat_restricted", "topic_closed")
# clear refusals, nothing was posted
RETRY = {429, 500, 503}
UNCLEAR = {408, 502, 504}


def _telegram(answer):
    says = str(answer.json.get("description", "")).lower()
    if answer.status in (401, 404):
        return "Telegram no longer accepts this bot's token. Paste its new one.", True, False
    if answer.status == 403:
        return "The bot was removed from the chat or blocked. Add it back.", True, False
    if answer.status == 400 and "chat not found" in says:
        return "Telegram says this chat is gone", True, False
    if answer.status == 400 and any(w in says for w in TELEGRAM_MUTE):
        return "The bot may not write in this chat. Allow it to post there.", False, False
    return None


# (why, gone for good, worth another try)
def read(kind, answer):
    if answer.error:
        # a chat message cannot be told apart
        again = answer.error != "unsafe" and (kind == Channel.WEBHOOK or not answer.unsure)
        return ERRORS[answer.error], False, again
    status, who = answer.status, NAMES.get(kind)
    if 300 <= status < 400:
        return "The address leads somewhere else. Paste the final address.", False, False
    if kind == Channel.WEBHOOK:
        if status == 410:
            return "The address said it is gone (410)", True, False
        return f"The address answered {status}", False, True
    if kind == Channel.SLACK:
        code = answer.text.strip()[:60]
        if code in GONE or status in (404, 410):
            return GONE.get(code, "Slack says this webhook was removed"), True, False
        if code in SLACK:
            return SLACK[code], False, False
    if kind == Channel.DISCORD and (status == 404 or answer.json.get("code") == DISCORD_GONE):
        return "Discord says this webhook was removed", True, False
    if kind == Channel.TEAMS and status in (401, 403):
        return "Teams refused it. Set the workflow so anyone can trigger it.", False, False
    if kind == Channel.TEAMS and status in (404, 410):
        return "Teams says this workflow was deleted", True, False
    if kind == Channel.TELEGRAM and (known := _telegram(answer)):
        return known
    if status == 429:
        return f"{who} asked to slow down", False, True
    return f"{who} answered {status}", False, status in RETRY

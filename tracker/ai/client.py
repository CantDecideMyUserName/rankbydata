import json
import re

import requests
from django.conf import settings

TIMEOUT = 120
_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.I)


class NotConfigured(Exception):
    pass


class AiError(Exception):
    pass


def _repair(text):
    # cut a truncated answer back to its last complete value
    stack, in_str, esc, cuts = [], False, False, []
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if not stack or stack[-1] != ch:
                break
            stack.pop()
            if stack:
                cuts.append((i + 1, "".join(reversed(stack))))
        elif ch == "," and stack:
            cuts.append((i, "".join(reversed(stack))))
    for pos, closers in reversed(cuts[-300:]):
        try:
            value = json.loads(text[:pos] + closers)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


def parse_json(text, who="DeepSeek"):
    if not isinstance(text, str) or not text.strip():
        raise AiError(f"{who} sent an empty answer.")
    text = _FENCE.sub("", text.strip())
    start = text.find("{")
    if start < 0:
        raise AiError(f"{who} did not send JSON.")
    text = text[start:]
    try:
        value = json.loads(text)
    except ValueError:
        end = text.rfind("}")
        value = None
        if end > 0:
            try:
                value = json.loads(text[:end + 1])
            except ValueError:
                value = None
        if value is None:
            value = _repair(text)
            if value is None:
                raise AiError(f"{who} sent JSON that could not be read.") from None
            return value, True
    if not isinstance(value, dict):
        raise AiError(f"{who} did not send a JSON object.")
    return value, False


def _int(value):
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def chat(system, user, max_tokens=4000, temperature=0.2):
    key = settings.DEEPSEEK_API_KEY
    if not key:
        raise NotConfigured("AI is not set up.")
    body = {
        "model": settings.DEEPSEEK_MODEL,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
        # reasoning used up max_tokens
        "chat_template_kwargs": {"thinking": False},
    }
    url = settings.DEEPSEEK_BASE_URL.rstrip("/") + "/chat/completions"
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
    try:
        resp = requests.post(url, json=body, timeout=TIMEOUT, headers=headers)
        if resp.status_code == 400 and body.pop("chat_template_kwargs", None):
            resp = requests.post(url, json=body, timeout=TIMEOUT, headers=headers)
    except requests.Timeout:
        raise AiError("DeepSeek did not answer in time.") from None
    except requests.RequestException as e:
        raise AiError(f"Could not reach DeepSeek ({type(e).__name__}).") from None
    if resp.status_code in (401, 403):
        raise AiError(f"DeepSeek did not accept the API key ({resp.status_code}).")
    if resp.status_code == 402:
        raise AiError("The DeepSeek account is out of credit (402).")
    if resp.status_code == 429:
        raise AiError("DeepSeek is busy (429). Try again in a minute.")
    if resp.status_code != 200:
        raise AiError(f"DeepSeek answered with an error ({resp.status_code}).")
    try:
        data = resp.json()
        choice = data["choices"][0]
        content = choice["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise AiError("DeepSeek sent an answer that could not be read.") from None
    if not (content or "").strip() and choice.get("finish_reason") == "length":
        raise AiError("DeepSeek ran out of room before it answered. Try again.")
    parsed, repaired = parse_json(content)
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    return {
        "content": parsed,
        "tokens_in": _int(usage.get("prompt_tokens")),
        "tokens_out": _int(usage.get("completion_tokens")),
        "model": str(data.get("model") or settings.DEEPSEEK_MODEL)[:60],
        "partial": repaired or choice.get("finish_reason") == "length",
    }

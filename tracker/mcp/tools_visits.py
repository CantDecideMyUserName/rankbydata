from django.utils.text import get_text_list

from bots.report import RANGES as BOT_RANGES
from datakeys import jobs, keys, live, places, providers
from datakeys.models import LiveSetting
from datakeys.site import shown_jobs
from measure import answers
from measure.askers import COMPANIES
from measure.models import AnswerPrompt
from measure.tone import TONES

from ..access import owner_of
from ..api.common import BadInput
from ..models import Keyword
from .tools import A, B, DOMAIN, E, END, I, S, START, T, ToolError, _site, _state, call
from .tools_keywords import guard

ANSWER_REPORTS = ("summary", "tone", "source", "suggestions")
DAYS = {"day": 1, "week": 7, "month": 30}
# these change what is paid
SPENDS = {"on", "companies", "every", "limit", "tone"}
NO_VISITS = "No bot visits are counted yet."
CONNECT = " The owner of this site can connect Cloudflare or send a server log in Rank by Data, under AI bots."


# dash loads this file too
def _answers():
    from dash.api import ai_answers
    return ai_answers


def _bots():
    from dash.api import bots
    return bots


def _keys():
    from dash.api import data_keys
    return data_keys


def _many(n, word):
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def _whose(request, owner):
    return "your" if owner is None or owner == request.user else "the site owner's"


def _labels(ids):
    ids = set(ids)
    return get_text_list([c.label for c in COMPANIES.values() if c.id in ids], "and")


def _reply(r):
    return {"answer_id": r["id"], "assistant": r["company"], **{k: v for k, v in r.items() if k not in ("id", "company")}}


def _answer_settings(s):
    return {"on": s["on"], "asking_now": s["waiting"], "last_run": s["checked"], "can_change_settings": s["manage"],
            "assistants": [{"id": c["id"], "name": c["label"], "on": c["on"], "model": c["model"], "has_key": c["key"],
                            "gives_sources": c["searches"], "problem": c["problem"]} for c in s["companies"]],
            "every_days": s["every"], "limit": s["limit"], "used_this_month": s["used"],
            "expected_a_month": s["expected"], "country": s["country"], "names": s["names"], "read_tone": s["tone"]}


def _by_date(body):
    return [{"date": day, "assistants": {c: rows[n] for c, rows in body["series"].items() if rows[n]}}
            for n, day in enumerate(body["buckets"])]


def get_ai_answers(request, a):
    site, views, report = _site(request, a["domain"]), _answers(), a["report"]
    params = {"range": a["range"], "company": a.get("assistant")}
    out = {"domain": site.domain, "report": report}
    if report == "suggestions":
        body = call(request, views.question_list, domain=site.domain)
        return {**out, "days": body["days"], "suggestions": body["found"]}
    if report == "tone":
        body = call(request, views.tones, params={**params, "tone": a.get("tone")}, domain=site.domain)
        return {**out, "total": body["count"], "sentences": [
            {"answer_id": s["answer"], "question_id": s["question"], "question": s["asked"], "assistant": s["company"],
             "at": s["at"], "tone": s["tone"], "sentence": s["text"]} for s in body["sentences"]]}
    if report == "source":
        if not a.get("host"):
            raise ToolError("Send host, one of other_sites in the summary.")
        body = call(request, views.source, params={**params, "host": a["host"]}, domain=site.domain)
        return {**out, "host": body["host"], "pages": body["pages"], "questions": [
            {"question_id": q["id"], "question": q["text"], "assistants": q["companies"]} for q in body["questions"]]}
    body = call(request, views.report, params=params, domain=site.domain)
    out |= {"range": body["range"], "settings": _answer_settings(body["setup"]), "totals": body["now"],
            "totals_before": body["before"], "by_assistant": body["by_company"],
            "questions": [{"question_id": q["id"], "question": q["text"],
                           **{k: v for k, v in q.items() if k not in ("id", "text", "latest")},
                           "latest": [_reply(r) for r in q["latest"].values()]} for q in body["questions"]],
            "own_pages": body["own"], "own_pages_total": body["own_count"], "other_sites": body["others"],
            "other_sites_total": body["others_count"]}
    if a["by_date"]:
        out["by_date"] = _by_date(body)
    return out


def get_ai_answer(request, a):
    site = _site(request, a["domain"])
    params = {"company": a.get("assistant"), "answer": a.get("answer_id")}
    body = call(request, _answers().question, params=params, domain=site.domain, question=a["question_id"])
    return {"question_id": body["id"], "question": body["text"], "assistants": body["companies"],
            "answer": _reply(body["answer"]) if body["answer"] else None,
            "earlier_answers": [_reply(r) for r in body["history"] if r["id"] != (body["answer"] or {}).get("id")]}


def _would_add(request, a):
    site, views = _site(request, a["domain"]), _answers()
    new, state = views.new_questions(site, a["questions"]), views._state(site)
    if not (new and state and state.on):
        return None
    calls = answers.per_month(AnswerPrompt.objects.filter(site=site).count() + len(new), len(state.companies), state.every)
    return (f"Add {_many(len(new), 'question')}. {_labels(state.companies)} will be asked {answers.EVERY[state.every]} on "
            f"{_whose(request, owner_of(site))} AI keys. All questions together take about {_many(calls, 'call')} a month, "
            f"with a limit of {state.limit:,}.")


def add_ai_questions(request, a):
    site = _site(request, a["domain"])
    return call(request, _answers().question_list, "POST", data={"texts": a["questions"]}, domain=site.domain)


def delete_ai_question(request, a):
    site = _site(request, a["domain"])
    call(request, _answers().question, "DELETE", domain=site.domain, question=a["question_id"])
    return {"deleted": True}


def _would_ask(request, a):
    site = _site(request, a["domain"])
    state, due = _answers().to_ask(request, site, a.get("question_id"))
    if due is None:
        return None
    used = answers.used(state)
    text = (f"Ask {_many(len({p.pk for p, _ in due}), 'question')} to {_labels(c for _, c in due)}. That takes about "
            f"{_many(min(len(due), state.limit - used), 'call')} on {_whose(request, owner_of(site))} AI keys. {used:,} of "
            f"{state.limit:,} calls are used this month.")
    return text + (" Each answer that names the site takes one more call to read the tone." if state.tone else "")


def run_ai_questions(request, a):
    site, pk = _site(request, a["domain"]), a.get("question_id")
    body = call(request, _answers().ask_now, "POST", data={} if pk is None else {"question": pk}, domain=site.domain)
    if not body["calls"]:
        return {"started": False, "message": "The questions are being asked already."}
    return {"started": True, "calls": body["calls"], "message": "The answers are in get_ai_answers in a few minutes."}


def _new_answer_settings(request, site, a):
    data = {k: a[k] for k in ("on", "limit", "country", "names") if a.get(k) is not None}
    if a.get("every"):
        data["every"] = DAYS[a["every"]]
    if a.get("read_tone") is not None:
        data["tone"] = a["read_tone"]
    if a.get("assistants") is not None:
        views = _answers()
        now = views._setup(request.user, site, views._state(site))
        data["companies"] = {c["id"]: c["model"] for c in now["companies"] if c["id"] in a["assistants"]}
    if not data:
        raise ToolError("Send something to change.")
    return data


def _would_change_answers(request, a):
    site = _site(request, a["domain"])
    data = _new_answer_settings(request, site, a)
    state, was = _answers().changed(request, site, data)
    if not state.on or not SPENDS & data.keys():
        return None
    count = AnswerPrompt.objects.filter(site=site).count()
    calls = answers.per_month(count, len(state.companies), state.every)
    return (f"Ask {_many(count, 'question')} to {_labels(state.companies)} {answers.EVERY[state.every]}. That takes about "
            f"{_many(calls, 'call')} a month on {_whose(request, owner_of(site))} AI keys, with a limit of {state.limit:,}."
            + (f" Reading the tone takes up to {calls:,} more." if state.tone else "")
            + ("" if was[0] else " The first run starts at once."))


def update_ai_answers_settings(request, a):
    site = _site(request, a["domain"])
    data = _new_answer_settings(request, site, a)
    return {"settings": _answer_settings(call(request, _answers().setup, "POST", data=data, domain=site.domain)["setup"])}


def get_ai_bot_visits(request, a):
    site, n = _site(request, a["domain"]), a["limit"]
    params = {**_state(a), "source": a.get("source"), "bot": a.get("bot")}
    body = call(request, _bots().bots, params=params, domain=site.domain)
    cf = body["cloudflare"]
    out = {"domain": site.domain, "cloudflare": {
        "read_to": cf["read_to"], "up_to_date": cf["up_to_date"],
        "problem": (cf["problem"] or {}).get("text")} if cf else None}
    if body.get("pages") is None:
        return {**out, "note": NO_VISITS + ("" if cf else CONNECT)}
    if not a.get("bot"):
        out |= {"source": body["source"], "sources": body["sources"], "range": body["range"], "first_day": body["first"], "last_day": body["last"],
                "totals": body["total"], "totals_before": body["before"], "purposes": body["purposes"],
                "bots": [{k: v for k, v in b.items() if k != "series"} for b in body["bots"]], "fakes": body["fakes"]}
        if a["by_date"]:
            out["by_date"] = [{**when, "visits": {b["id"]: b["series"][i] for b in body["bots"] if b["series"][i]}}
                              for i, when in enumerate(body["buckets"])]
    return {**out, "pages": body["pages"]["rows"][:n], "pages_total": body["pages"]["total"],
            "problems": body["wrong"]["rows"][:n], "problems_total": body["wrong"]["total"],
            "pages_from": body["pages_from"]}


def _uses(request, site, row):
    # what this row would use
    found = live.per_month(site, keys.holder(request.user, site), row)
    if found is None:
        return None
    uses = found["uses"][row.depth]
    return {"tool": found["tool"], "keywords": found["words"], "one_check": uses["once"], "a_month": uses.get(row.every)}


def get_live_positions(request, a):
    site, start = _site(request, a["domain"]), a["offset"]
    row, ids = live.setting(site), dict(Keyword.objects.filter(site=site).values_list("text", "pk"))
    found = sorted(live.board(site, row, live.for_agents()).items(),
                   key=lambda r: (r[1]["position"] is None, r[1]["position"], r[0]))
    rows = [{"id": r["id"], "keyword_id": ids.get(text), "keyword": text,
             **{k: v for k, v in r.items() if k not in ("id", "days")},
             **({"history": [{"day": d, "position": p} for d, p in r["days"]]} if a["include_history"] else {})}
            for text, r in found[start:start + a["limit"]]]
    notes = [live.not_for_agents(name) for name in live.kept_back(site, row)]
    try:
        keys.need(keys.holder(request.user, site), "positions")
    except BadInput as e:
        notes.append(str(e))
    out = {"domain": site.domain, "settings": _keys()._setting(row), "uses": _uses(request, site, row),
           "can_check": keys.may_spend(request.user, site) and site.active,
           "checks": [jobs.as_json(j) for j in shown_jobs(site, "positions")],
           "tracked_keywords": len(ids), "total": len(found), "keywords": rows}
    return {**out, "notes": notes} if notes else out


def get_live_position(request, a):
    return live.one(_site(request, a["domain"]), a["id"], live.for_agents())


def _where(row):
    return f"from {places.ALL[row.country].name} on a {row.DEVICES[row.device].lower()}"


def _quote(request, a):
    site = _site(request, a["domain"])
    jobs.may_start(request.user, site)
    data = {"job": "positions", "ids": a.get("ids")}
    return site, data, call(request, _keys().quote, "POST", data=data, domain=site.domain)


def _price(request, site, q):
    whose = _whose(request, keys.holder(request.user, site))
    if not q["enough"]:
        raise ToolError(f"This needs about {q['uses']} and {q['left_text']} is left of {whose} monthly limit for {q['name']}. "
                        "Raise the limit under Data keys, or ask for fewer keywords.")
    text = (f"Look up {_many(q['ask'], 'keyword')} on Google {_where(live.setting(site))}. This uses about {q['uses']} of "
            f"{whose} {q['name']} account.")
    if q["left_text"]:
        text += f" {q['left_text']} is left of the monthly limit."
    if q["saved"]:
        text += f" {_many(q['saved'], 'keyword')} checked in the last 12 hours {'is' if q['saved'] == 1 else 'are'} left out."
    if q["note"]:
        text += f" {q['note']}"
    if q["tool"] not in live.for_agents():
        text += f" {live.not_for_agents(q['name'])}"
    return f"{text} To agree, send cost: {str(q['cost']).removesuffix('.0')} with confirm: true."


def _would_check(request, a):
    site, _, q = _quote(request, a)
    return _price(request, site, q) if q["ask"] else None


def start_position_check(request, a):
    site, data, q = _quote(request, a)
    # the price is agreed first
    if q["ask"] and a.get("cost") is None:
        raise ToolError(_price(request, site, q))
    job = call(request, _keys().start, "POST", data={**data, "price": a.get("cost")}, domain=site.domain)["job"]
    if job is None:
        return {"started": False, "message": "These keywords were checked in the last 12 hours."}
    return {"started": True, "check": job, "message": "The positions are in get_live_positions in a few minutes."}


def _new_position_settings(a):
    data = {k: a[k] for k in ("country", "language", "device", "depth", "every") if a.get(k) is not None}
    if not data:
        raise ToolError("Send something to change.")
    return data


def _would_change_positions(request, a):
    site, data = _site(request, a["domain"]), _new_position_settings(a)
    jobs.may_start(request.user, site)
    row = live.changed(request.user, site, data)
    if row.every == LiveSetting.HAND:
        return None
    uses, whose = _uses(request, site, row), _whose(request, keys.holder(request.user, site))
    text = f"Check the tracked keywords {row.EVERY[row.every].lower()}, {_where(row)}, through the first {row.depth} results."
    if uses is None:
        return f"{text} This starts to use credits when an SEO tool key is added under Data keys."
    return (f"{text} {_many(uses['keywords'], 'keyword')} now, so about {uses['a_month']} a month of {whose} {uses['tool']} "
            "account.")


def update_position_settings(request, a):
    site, data = _site(request, a["domain"]), _new_position_settings(a)
    jobs.may_start(request.user, site)
    row = live.change(request.user, site, data)
    return {"settings": _keys()._setting(row), "uses": _uses(request, site, row)}


ASSISTANT = E("Only this assistant.", tuple(COMPANIES))
QUESTION = I("Question id from get_ai_answers.", lo=1)
ANSWER_RANGE = E("The last 4 weeks, 3 months or 12 months.", ("4w", "3m", "12m"), "3m")
BY_DATE = B("Add rows by date for a chart.", False)

TOOLS = {
    "get_ai_answers": T(
        "What ChatGPT, Gemini, Claude and Perplexity answer to the questions kept for this site. For Google's AI answers use "
        "search_type ai in get_search_traffic. summary has the settings, the questions with their latest answers, and the pages "
        "used as a source. tone has the sentences about the site, source the pages of one other site, suggestions has questions "
        "from the site's own searches. In the counts asked is all answers, named the ones that name the site, and cited the "
        "ones that link to it, out of search. place is the average place in a list.",
        {"domain": DOMAIN, "report": E("Report.", ANSWER_REPORTS, "summary"), "range": ANSWER_RANGE, "assistant": ASSISTANT,
         "tone": E("For report tone: only this tone.", TONES), "host": S("For report source: a host from other_sites."),
         "by_date": BY_DATE},
        get_ai_answers),
    "get_ai_answer": T(
        "One question with the full text and sources of an answer, and a list of the earlier answers. The newest answer when "
        "answer_id is left out.",
        {"domain": DOMAIN, "question_id": QUESTION, "assistant": ASSISTANT, "answer_id": I("Answer id, for an earlier answer.",
                                                                                          lo=1)},
        get_ai_answer, required=("domain", "question_id")),
    "add_ai_questions": T(
        "Add questions to ask the assistants. When AI answers are on, they are asked in the next daily run on the site "
        "owner's own AI keys, so that needs confirm.",
        {"domain": DOMAIN, "questions": A("Questions the way people ask them, 5 to 300 characters.")},
        guard(add_ai_questions), required=("domain", "questions"), write=True, confirm=guard(_would_add)),
    "delete_ai_question": T("Delete a question with all its answers.", {"domain": DOMAIN, "question_id": QUESTION},
                            delete_ai_question, required=("domain", "question_id"), write=True, destructive=True),
    "run_ai_questions": T(
        "Ask the assistants now instead of in the next daily run. Uses the site owner's own AI keys, so it needs confirm. What "
        "was asked in the last 20 hours is left out.",
        {"domain": DOMAIN, "question_id": I("One question. All when left out.", lo=1)},
        run_ai_questions, write=True, confirm=guard(_would_ask)),
    "update_ai_answers_settings": T(
        "Turn AI answers on or off and choose the assistants, how often they are asked and the most calls a month. Only for the "
        "owner of the site. Needs confirm when it changes what is spent. AI keys and models are set in Rank by Data.",
        {"domain": DOMAIN, "on": B("Ask the questions."),
         "assistants": A("Assistants to ask. Replaces the choice.", E("Assistant", tuple(COMPANIES))),
         "every": E("Ask each question every day, week or month.", tuple(DAYS)), "limit": I("Most calls in one month."),
         "country": S("Search from this country, two letters like GB. Empty for none."),
         "names": A("Names that count as the site, up to 10. Replaces the list."),
         "read_tone": B("Read how the answers speak about the site. One more call for each answer that names it.")},
        update_ai_answers_settings, write=True, confirm=guard(_would_change_answers)),
    "get_ai_bot_visits": T(
        "Visits of AI and search bots such as GPTBot, ClaudeBot and Googlebot, from Cloudflare or a server log: each bot with "
        "its company and purpose, the pages they read and the pages that gave them a problem (gone, refused or failed). real "
        "counts visits from an address the company publishes, fakes are others that use the name. With bot, only the pages of "
        "that bot.",
        {"domain": DOMAIN, "range": E("Date range. Ignored when start and end are set.", BOT_RANGES, "28d"), "start": START,
         "end": END, "source": E("Where the numbers come from. The newest when left out.", ("cloudflare", "log")),
         "bot": S("Bot id from bots, for example gptbot."), "by_date": BY_DATE,
         "limit": I("Rows per list of pages.", 50, 1, 200)},
        get_ai_bot_visits),
    "get_live_positions": T(
        "Google positions looked up with the site owner's own SEO tool key, for the tracked keywords: position, page, day, the check "
        "before and what else was on the results page. position is empty when the site was not in the first depth results. live "
        "is false when the tool gave its own saved page. Also the settings, what one check uses, and a running or failed check. "
        "Reading is free.",
        {"domain": DOMAIN, "include_history": B("Add the earlier checks of each keyword.", False),
         "limit": I("Keywords to return, best position first.", 100, 1, 1000), "offset": I("Keywords to skip.", 0, 0, 100000)},
        get_live_positions),
    "get_live_position": T("The top 10 Google results of one checked keyword, with your own site marked.",
                           {"domain": DOMAIN, "id": I("Id from get_live_positions.", lo=1)}, guard(get_live_position),
                           required=("domain", "id")),
    "start_position_check": T(
        "Look up live Google positions of tracked keywords now. This uses paid credits of the site owner's own SEO tool "
        "account. The first answer says how many keywords and what it costs. To start it, send that cost with confirm.",
        {"domain": DOMAIN, "ids": A("Tracked keyword ids from list_tracked_keywords. All when left out.", {"type": "integer"}),
         "cost": {"type": "number", "description": "The cost from the first answer. It does not start when it would cost more."}},
        guard(start_position_check), write=True, confirm=guard(_would_check)),
    "update_position_settings": T(
        "Change how live positions are checked: country, language, device, how many results and how often. Daily and weekly "
        "checks use credits of the site owner's own SEO tool account, so they need confirm.",
        {"domain": DOMAIN, "country": S("Two letters, like GB."), "language": S("Language code, like en."),
         "device": E("Computer or phone.", tuple(LiveSetting.DEVICES)),
         "depth": I(f"How many results to look through: {', '.join(map(str, LiveSetting.DEPTHS))}."),
         "every": E("How often. hand is only when you ask.", tuple(LiveSetting.EVERY))},
        guard(update_position_settings), write=True, confirm=guard(_would_change_positions)),
}

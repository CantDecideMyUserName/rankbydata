from collections import Counter, defaultdict
from datetime import datetime, time, timedelta

from django.db.models import Max
from django.http import JsonResponse
from django.urls import path
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from ask import limits
from competitors.models import Competitor
from measure import answer_keys, answers, askers, mentions, questions, tone
from measure.models import Answer, AnswerPrompt, AnswerSite
from tracker import access
from tracker.analytics.countries import COUNTRIES
from tracker.api.common import BadInput, api, body, get_site

RANGES = {"4w": 28, "3m": 91, "12m": 364}
# a run is lost after this
LOST = timedelta(hours=2)
HISTORY = 60
# newest answers read for the source lists
SOURCES = 5000
TOP = 60
SENTENCES = 200
PLACES = {iso2.upper(): name for iso2, name in COUNTRIES.values() if iso2}
SETTINGS = ["by", "on", "companies", "every", "limit", "country", "names", "tone", "problems"]
TROUBLE = {
    "no_key": "Add a {key} to ask {label}.",
    "ai_key_refused": "{maker} did not accept the key. Add a new one.",
    "ai_no_credit": "The {maker} account is out of credit or over its spend limit.",
    "ai_not_allowed": "{maker} did not allow this. Check that the key may use web search.",
    "ai_model": "The {maker} account cannot use this model. Pick another one.",
    "ai_rate_limit": "{maker} is limiting the account. The rest is asked in the next daily run.",
    "ai_down": "{maker} did not answer every question. The rest is asked in the next daily run.",
    "ai_failed": "{maker} could not answer every question. The rest is asked in the next daily run.",
}


def _editable(request, site):
    if not access.can_edit(request.user, site):
        raise BadInput("You can look at this site, not change it.", code="read_only", status=403)


def _managed(request, site):
    _editable(request, site)
    if not answer_keys.manages(request.user, site):
        raise BadInput("Only the owner of this site can change this.", code="owner_only", status=403)


def _state(site):
    return AnswerSite.objects.select_related("by").filter(site=site).first()


def _holder(user, site, state):
    if answer_keys.manages(user, site):
        return access.owner_of(site) or user
    return answer_keys.holder(site, state)


def _setup(user, site, state):
    manage = answer_keys.manages(user, site)
    held = answer_keys.held(_holder(user, site, state))
    chosen, problems = (state.companies, state.problems) if state else ({}, {})
    companies = []
    for c in askers.COMPANIES.values():
        key, code = held.get(c.id), problems.get(c.id)
        trouble = TROUBLE.get(code if key and code != "no_key" else None if key else "no_key") if c.id in chosen else None
        companies.append({
            "id": c.id, "label": c.label, "maker": c.maker, "key_name": c.key_name, "searches": c.searches,
            "on": c.id in chosen, "model": chosen.get(c.id) or (key.row.model if key and key.shared
                                                                else c.asker.default()),
            "models": [{"id": m, "label": name} for m, name in c.asker.models], "help_url": c.asker.help_url,
            "key": bool(key), "shared": bool(key and key.shared), "hint": key.hint if key and manage else "",
            "problem": trouble.format(key=c.key_name, label=c.label, maker=c.maker) if trouble else ""})
    count = AnswerPrompt.objects.filter(site=site).count()
    every = state.every if state else 7
    return {
        "on": bool(state and state.on), "ready": state is not None, "manage": manage,
        "can": access.can_edit(user, site), "companies": companies, "every": every,
        "limit": state.limit if state else 100, "country": state.country if state else "",
        "tone": bool(state and state.tone), "names": state.names if state else answers.names_of(site), "used": answers.used(state) if state else 0,
        "expected": answers.per_month(count, len(chosen), every), "max_questions": answers.MAX_PROMPTS,
        "max_limit": answers.MAX_LIMIT, "waiting": bool(state and state.asked and state.asked > timezone.now() - LOST),
        "checked": state.checked.isoformat() if state and state.checked else None}


def _step(every, name):
    return "month" if name == "12m" else "day" if every == 1 and name == "4w" else "week"


def _bucket(day, step):
    return day if step == "day" else day.replace(day=1) if step == "month" else day - timedelta(days=day.weekday())


def _buckets(first, last, step):
    out, at = [], _bucket(first, step)
    while at <= last:
        out.append(at)
        at = _bucket(at + timedelta(days={"day": 1, "week": 7, "month": 32}[step]), step)
    return out


class Tally:
    def __init__(self):
        self.asked = self.named = self.search = self.cited = 0
        self.places = []
        self.tones = Counter()

    def add(self, company, named, cited, place, how):
        self.asked += 1
        self.named += named
        # only assistants that search give sources
        if askers.COMPANIES[company].searches:
            self.search += 1
            self.cited += cited
        if place:
            self.places.append(place)
        if how in tone.TONES:
            self.tones[how] += 1

    def row(self):
        return {"asked": self.asked, "named": self.named, "search": self.search, "cited": self.cited,
                "place": round(sum(self.places) / len(self.places), 1) if self.places else None,
                "listed": len(self.places), **{t: self.tones[t] for t in tone.TONES}}


def _midnight(day):
    return timezone.make_aware(datetime.combine(day, time.min))


def _sources(rows):
    own, others = {}, defaultdict(lambda: {"answers": 0, "pages": Counter()})
    for found in rows:
        hosts = set()
        for s in found:
            if s.get("own"):
                page = own.setdefault(s["url"], {"url": s["url"], "title": s["title"], "answers": 0})
                page["answers"] += 1
                continue
            host = mentions.host_of(s["url"])
            hosts.add(host)
            others[host]["pages"][s["url"]] += 1
        for host in hosts:
            others[host]["answers"] += 1
    return (sorted(own.values(), key=lambda p: (-p["answers"], p["url"])),
            sorted(({"host": h, "answers": o["answers"], "pages": len(o["pages"])} for h, o in others.items()),
                   key=lambda o: (-o["answers"], o["host"])))


@api(("GET",))
def report(request, domain):
    site = get_site(request.user, domain)
    name = request.GET.get("range") or "3m"
    if name not in RANGES:
        raise BadInput("Pick 4w, 3m or 12m.")
    only = request.GET.get("company") or ""
    if only and only not in askers.COMPANIES:
        raise BadInput("Pick an assistant.")
    state, today = _state(site), timezone.localdate()
    setup = _setup(request.user, site, state)
    prompts = list(AnswerPrompt.objects.filter(site=site))
    days, step = RANGES[name], _step(setup["every"], name)
    first = today - timedelta(days=days - 1)
    rows = Answer.objects.filter(site=site, company__in=askers.COMPANIES)
    newest = rows.order_by().values("prompt", "company").annotate(last=Max("pk")).values("last")
    latest = {(a.prompt_id, a.company): _answer(a) for a in Answer.objects.filter(pk__in=newest).defer("text", "sources")}
    good = rows.filter(error="", at__gte=_midnight(first - timedelta(days=days)))
    if only:
        good = good.filter(company=only)
    now, before, by_company = Tally(), Tally(), defaultdict(Tally)
    by_prompt, series = defaultdict(Tally), defaultdict(Tally)
    for at, prompt, company, *found in good.order_by("at").values_list(
            "at", "prompt", "company", "named", "cited", "place", "tone"):
        day = timezone.localtime(at).date()
        if day < first:
            before.add(company, *found)
            continue
        for tally in (now, by_company[company], by_prompt[prompt], series[company, _bucket(day, step)]):
            tally.add(company, *found)
    # start where the answers start
    seen = [b for _, b in series]
    buckets = [b for b in _buckets(first, today, step) if not seen or b >= min(seen)]
    named = good.filter(at__gte=_midnight(first)).exclude(sources=[]).order_by("-at")
    own, others = _sources(named.values_list("sources", flat=True)[:SOURCES])
    rivals = set(Competitor.objects.filter(site=site, is_own_site=False).values_list("domain", flat=True))
    for o in others:
        o["rival"] = any(o["host"] == r or o["host"].endswith(f".{r}") for r in rivals)
    return JsonResponse({
        "ok": True, "setup": setup, "range": name, "step": step, "company": only,
        "answers": rows.count(), "now": now.row(), "before": before.row(),
        "by_company": {c: t.row() for c, t in by_company.items()},
        "buckets": [b.isoformat() for b in buckets],
        "series": {c: [series[c, b].row() if (c, b) in series else None for b in buckets] for c in by_company},
        "questions": [{"id": p.pk, "text": p.text, "added": p.added.isoformat(), **by_prompt[p.pk].row(),
                       "latest": {c: latest[p.pk, c] for c in askers.COMPANIES if (p.pk, c) in latest}}
                      for p in prompts],
        "own": own[:TOP], "own_count": len(own), "others": others[:TOP], "others_count": len(others)})


# the ones not there yet, unsaved
def new_questions(site, texts):
    if not isinstance(texts, list) or not texts:
        raise BadInput("Type a question first.")
    have = list(AnswerPrompt.objects.filter(site=site).values_list("text", flat=True))
    known, new = {t.lower() for t in have}, []
    for text in map(answers.clean_prompt, texts):
        if len(text) < 5 or len(text) > 300:
            raise BadInput("A question has 5 to 300 characters.")
        if text.lower() not in known:
            known.add(text.lower())
            new.append(AnswerPrompt(site=site, text=text))
    if len(have) + len(new) > answers.MAX_PROMPTS:
        raise BadInput(f"A site can have {answers.MAX_PROMPTS} questions. Remove some first.", code="too_many_questions")
    return new


@api(("GET", "POST"))
def question_list(request, domain):
    site = get_site(request.user, domain)
    if request.method == "GET":
        state, have = _state(site), list(AnswerPrompt.objects.filter(site=site).values_list("text", flat=True))
        return JsonResponse({"ok": True, "found": questions.suggest(
            site, state.names if state else answers.names_of(site), have), "places": PLACES, "days": questions.DAYS})
    _editable(request, site)
    new = new_questions(site, body(request).get("texts"))
    AnswerPrompt.objects.bulk_create(new, ignore_conflicts=True)
    return JsonResponse({"ok": True, "added": len(new)}, status=201 if new else 200)


def _answer(a, full=False):
    row = {"id": a.pk, "company": a.company, "at": a.at.isoformat(), "named": a.named, "cited": a.cited,
           "place": a.place, "places": a.places, "error": a.error,
           "tone": a.tone if a.named and a.tone in tone.TONES else "", "tone_text": a.tone_text if a.named else ""}
    if full:
        row |= {"text": a.text, "model": askers.model_name(a.company, a.model), "searched": a.searched,
                "sources": a.sources}
    return row


@api(("GET", "DELETE"))
def question(request, domain, question):
    site = get_site(request.user, domain)
    prompt = AnswerPrompt.objects.filter(site=site, pk=question).first()
    if prompt is None:
        raise BadInput("There is no such question.", code="not_found", status=404)
    if request.method == "DELETE":
        _editable(request, site)
        prompt.delete()
        return JsonResponse({"ok": True})
    company, pk = request.GET.get("company") or "", request.GET.get("answer") or ""
    rows = Answer.objects.filter(prompt=prompt, company__in=askers.COMPANIES).order_by("-at", "-pk")
    have = [c for c in askers.COMPANIES if rows.filter(company=c).exists()]
    if pk.isdigit() and len(pk) < 19 and not company:
        company = rows.filter(pk=pk).values_list("company", flat=True).first() or ""
    if company not in have:
        company = have[0] if have else ""
    mine = rows.filter(company=company)
    shown = mine.filter(pk=pk).first() if pk.isdigit() and len(pk) < 19 else mine.first()
    if pk and shown is None:
        raise BadInput("There is no such answer.", code="not_found", status=404)
    return JsonResponse({"ok": True, "id": prompt.pk, "text": prompt.text, "companies": have, "company": company,
                         "answer": _answer(shown, full=True) if shown else None,
                         "history": [_answer(a) for a in mine.defer("text", "sources")[:HISTORY]]})


@api(("GET",))
def source(request, domain):
    # where one other site was a source
    site = get_site(request.user, domain)
    host, days = request.GET.get("host", "").lower()[:200], RANGES.get(request.GET.get("range") or "3m", 91)
    rows = Answer.objects.filter(site=site, error="", company__in=askers.COMPANIES,
                                 at__gte=_midnight(timezone.localdate() - timedelta(days=days - 1)))
    if request.GET.get("company"):
        rows = rows.filter(company=request.GET["company"])
    pages, asked = {}, {}
    for company, prompt, text, found in rows.exclude(sources=[]).order_by("-at").values_list(
            "company", "prompt", "prompt__text", "sources")[:SOURCES]:
        for s in found:
            if host and mentions.host_of(s["url"]) == host:
                page = pages.setdefault(s["url"], {"url": s["url"], "title": s["title"], "answers": 0})
                page["answers"] += 1
                asked.setdefault(prompt, {"id": prompt, "text": text, "companies": set()})["companies"].add(company)
    if not pages:
        raise BadInput("No answer used this site.", code="not_found", status=404)
    return JsonResponse({"ok": True, "host": host, "pages": sorted(pages.values(), key=lambda p: -p["answers"])[:TOP],
                         "questions": [{**q, "companies": sorted(q["companies"])} for q in asked.values()]})


@api(("GET",))
def tones(request, domain):
    # the sentences behind the tone
    site = get_site(request.user, domain)
    how, days = request.GET.get("tone") or "", RANGES.get(request.GET.get("range") or "3m", 91)
    if how and how not in tone.TONES:
        raise BadInput("Pick good, neutral or bad.")
    rows = Answer.objects.filter(site=site, error="", named=True, company__in=askers.COMPANIES,
                                 tone__in=[how] if how else tone.TONES,
                                 at__gte=_midnight(timezone.localdate() - timedelta(days=days - 1)))
    if request.GET.get("company"):
        rows = rows.filter(company=request.GET["company"])
    return JsonResponse({"ok": True, "count": rows.count(), "sentences": [
        {"answer": pk, "question": prompt, "asked": text, "company": company, "at": at.isoformat(), "tone": how,
         "text": line} for pk, prompt, text, company, at, how, line in rows.order_by("-at", "-pk").values_list(
            "pk", "prompt", "prompt__text", "company", "at", "tone", "tone_text")[:SENTENCES]]})


@api(("POST", "DELETE"))
@sensitive_variables("data")
def key(request, domain):
    site = get_site(request.user, domain)
    _managed(request, site)
    data = body(request)
    company, user = answer_keys.company(data.get("company")), access.owner_of(site) or request.user
    if request.method == "DELETE":
        answer_keys.remove(user, company)
    else:
        limits.rate(request.user, "ai-key", limits.KEY_CHECKS, "Too many tries. Wait ten minutes, then try again.")
        answer_keys.save(user, company, data.get("key"))
        for state in AnswerSite.objects.select_related("site", "by").filter(problems__has_key=company.id):
            if answer_keys.holder(state.site, state) == user:
                state.problems.pop(company.id)
                state.save(update_fields=["problems"])
    return JsonResponse({"ok": True, "setup": _setup(request.user, site, _state(site))})


def _companies(value):
    if not isinstance(value, dict):
        raise BadInput("Pick an assistant.")
    out = {}
    for name, model in value.items():
        c = answer_keys.company(name)
        if not isinstance(model, str) or not (model in dict(c.asker.models)
                                              or c.asker.any_model and answer_keys.ask_keys.MODEL.fullmatch(model)):
            raise BadInput(f"Pick a model for {c.label}.")
        out[c.id] = model
    return {c: out[c] for c in askers.COMPANIES if c in out}


def _names(value):
    if not isinstance(value, list) or not all(isinstance(n, str) for n in value):
        raise BadInput("names must be a list.")
    out = {n.lower(): n for n in (" ".join(n.split()) for n in reversed(value)) if n}
    names = list(out.values())[::-1]
    if len(names) > answers.MAX_NAMES:
        raise BadInput(f"Up to {answers.MAX_NAMES} names.")
    if any(len(n) < 2 or len(n) > 80 or not any(ch.isalnum() for ch in n) for n in names):
        raise BadInput("A name has 2 to 80 characters.")
    return names


def _number(value, low, high, text):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise BadInput(text)
    return value


# checked, not saved
def changed(request, site, data):
    _managed(request, site)
    state = _state(site) or AnswerSite(site=site, names=answers.names_of(site))
    was = (state.on, list(state.names), state.tone)
    if "companies" in data:
        state.companies = _companies(data["companies"])
        state.problems = {c: p for c, p in state.problems.items() if c in state.companies and p != "ai_model"}
    if "every" in data:
        state.every = _number(data["every"], 1, 30, "Pick every day, week or month.")
        if state.every not in answers.EVERY:
            raise BadInput("Pick every day, week or month.")
    if "limit" in data:
        state.limit = _number(data["limit"], 1, answers.MAX_LIMIT,
                              f"The limit is a number from 1 to {answers.MAX_LIMIT:,}.")
    if "country" in data:
        state.country = data["country"] or ""
        if not isinstance(state.country, str) or state.country and state.country not in PLACES:
            raise BadInput("Pick a country.")
    if "names" in data:
        state.names = _names(data["names"])
    if "tone" in data:
        if not isinstance(data["tone"], bool):
            raise BadInput("tone must be true or false.")
        state.tone = data["tone"]
    if "on" in data:
        if not isinstance(data["on"], bool):
            raise BadInput("on must be true or false.")
        state.on = data["on"]
    if state.on:
        held = answer_keys.held(access.owner_of(site) or request.user)
        if not state.companies:
            raise BadInput("Pick an assistant first.")
        missing = next((askers.COMPANIES[c] for c in state.companies if c not in held), None)
        if missing:
            raise BadInput(f"Add a {missing.key_name} to ask {missing.label}.", code="no_ai_key", status=409)
        if not AnswerPrompt.objects.filter(site=site).exists():
            raise BadInput("Add a question first.")
        if not was[0]:
            _runs(site)
    state.by = request.user
    return state, was


@api(("POST",))
def setup(request, domain):
    site = get_site(request.user, domain)
    state, was = changed(request, site, body(request))
    old = state.pk is not None
    # a run may be counting calls
    state.save(update_fields=SETTINGS if old else None)
    if old and state.names != was[1]:
        answers.names_changed(state)
    if state.on and not was[0]:
        answers.start(site)
    elif state.on and state.tone and not was[2] and site.active:
        answers.start(site, asking=False)
    return JsonResponse({"ok": True, "setup": _setup(request.user, site, _state(site))})


def _runs(site):
    if not site.active:
        raise BadInput("This site is switched off.", code="off", status=409)


# jobs is None while asking
def to_ask(request, site, pk=None):
    _editable(request, site)
    state = _state(site)
    if pk is not None and (isinstance(pk, bool) or not isinstance(pk, int)
                           or not AnswerPrompt.objects.filter(site=site, pk=pk).exists()):
        raise BadInput("There is no such question.", code="not_found", status=404)
    if not (state and state.on):
        raise BadInput("AI mentions are not switched on for this site.", code="off", status=409)
    _runs(site)
    if answers.busy(site):
        return state, None
    jobs = answers.due(state, forced=True, prompt=pk)
    if not jobs:
        raise BadInput("Everything was asked in the last day.", code="wait", status=409)
    if answers.used(state) >= state.limit:
        raise BadInput("This month's limit is used up.", code="limit", status=409)
    return state, jobs


@api(("POST",))
def ask_now(request, domain):
    site, pk = get_site(request.user, domain), body(request).get("question")
    jobs = to_ask(request, site, pk)[1]
    if jobs is None:
        return JsonResponse({"ok": True, "waiting": True, "calls": 0})
    limits.rate(request.user, "ai-answers-now", ((12, 3600),), "Too many tries. Wait an hour, then try again.")
    answers.start(site, pk)
    return JsonResponse({"ok": True, "waiting": True, "calls": len(jobs)}, status=202)


urlpatterns = [
    path("s/<str:domain>/ai-answers/", report, name="ai_answers"),
    path("s/<str:domain>/ai-answers/setup/", setup, name="ai_answers_setup"),
    path("s/<str:domain>/ai-answers/key/", key, name="ai_answers_key"),
    path("s/<str:domain>/ai-answers/ask/", ask_now, name="ai_answers_ask"),
    path("s/<str:domain>/ai-answers/source/", source, name="ai_answers_source"),
    path("s/<str:domain>/ai-answers/tones/", tones, name="ai_answers_tones"),
    path("s/<str:domain>/ai-answers/questions/", question_list, name="ai_answers_questions"),
    path("s/<str:domain>/ai-answers/questions/<int:question>/", question, name="ai_answers_question"),
]

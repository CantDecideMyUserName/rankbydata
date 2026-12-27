import logging
import math
import os
import re
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import timedelta

from django.db.models import F, Max
from django.utils import timezone

from ask import providers
from tracker.connections import service
from tracker.models import Site

from . import answer_keys, mentions, tone
from .askers import COMPANIES, ask
from .models import Answer, AnswerPrompt, AnswerSite

log = logging.getLogger(__name__)

EVERY = {1: "every day", 7: "every week", 30: "every month"}
MAX_PROMPTS = 50
MAX_LIMIT = 10000
MAX_NAMES = 10
AT_ONCE = 6
# "Ask now" skips what is this fresh
FRESH = timedelta(hours=20)
# the daily run may start a little earlier
EARLY = timedelta(hours=6)
# these cost nothing at the company
UNPAID = (*providers.OWNER_FIXES, "ai_rate_limit")
# an answer of its own kind
FINAL = ("ai_declined", "ai_cut_short")
GIVE_UP = 3
READ_NOW = 300


def names_of(site):
    # as typed, capitals matter
    typed = [" ".join(t.split()) for t in site.brand_keywords.split(",")]
    label = site.domain.removeprefix("www.").split(".")[0]
    name = site.name if "." not in site.name else ""
    found = [n for n in (name, *typed, label if len(label) > 5 else "") if len(n) > 1]
    return list({n.lower(): n for n in reversed(found)}.values())[::-1][:MAX_NAMES]


def month(now=None):
    return timezone.localtime(now).strftime("%Y-%m")


def used(state):
    return state.used if state.month == month() else 0


def per_month(prompts, companies, every):
    return math.ceil(prompts * companies * 365 / 12 / every) if every < 28 else prompts * companies


def _take(state):
    # two runs cannot pass the limit
    now = month()
    rows = AnswerSite.objects.filter(pk=state.pk)
    rows.exclude(month=now).update(month=now, used=0)
    return bool(rows.filter(used__lt=F("limit")).update(used=F("used") + 1))


def _count(state, calls):
    if calls:
        AnswerSite.objects.filter(pk=state.pk, month=month(), used__gte=-calls).update(used=F("used") + calls)


def last_asked(site):
    return {(p, c): at for p, c, at in Answer.objects.filter(site=site).order_by()
            .values_list("prompt", "company").annotate(at=Max("at"))}


def due(state, now=None, forced=False, prompt=None):
    now, seen = now or timezone.now(), last_asked(state.site)
    before = now - (FRESH if forced else timedelta(days=state.every) - EARLY)
    prompts = AnswerPrompt.objects.filter(site=state.site)
    if prompt is not None:
        prompts = prompts.filter(pk=prompt)
    # longest waiting first
    jobs = [(seen.get((p.pk, c)), p, c) for p in prompts for c in COMPANIES if c in state.companies]
    jobs = [j for j in jobs if j[0] is None or j[0] < before]
    jobs.sort(key=lambda j: (j[0] is not None, j[0] or now, j[1].pk))
    return [(p, c) for _, p, c in jobs]


def _save(state, prompt, company, model, reply=None, error=""):
    row = Answer(site=state.site, prompt=prompt, company=company, model=model, error=error)
    if reply:
        found = mentions.read(reply.text, reply.sources, state.site.domain, state.names)
        row.text, row.model, row.searched = reply.text, (reply.model or model)[:100], reply.searched
        row.named, row.cited, row.sources = found["named"], found["cited"], found["sources"]
        row.place, row.places = found["place"], found["places"]
    # removed while it was asked
    if AnswerPrompt.objects.filter(pk=prompt.pk).exists():
        row.save()


def _each(state, jobs, send, keep):
    keys = answer_keys.held(answer_keys.holder(state.site, state))
    # stopped for this run, or one failed
    secrets, stopped, missed, faults, done, full = {}, {}, {}, {}, 0, False
    for c in {c for _, c in jobs}:
        try:
            secrets[c] = keys[c].secret() if c in keys else None
        except providers.ProviderError as e:
            stopped[c] = e.code
        if c not in keys:
            stopped[c] = "no_key"
    left, running = list(jobs), {}
    with ThreadPoolExecutor(AT_ONCE) as pool:
        while left or running:
            while left and len(running) < AT_ONCE and not full:
                item, c = left.pop(0)
                if c in stopped:
                    continue
                if not _take(state):
                    full = True
                    break
                model = state.companies[c]
                # threads only use the network
                running[pool.submit(*send(item, c, secrets[c], model))] = (item, c, model)
            if full:
                left = []
            for f in wait(running, return_when=FIRST_COMPLETED).done if running else ():
                item, c, model = running.pop(f)
                try:
                    reply = f.result()
                except providers.ProviderError as e:
                    if e.code in UNPAID:
                        _count(state, -1)
                    if e.code in FINAL:
                        keep(item, c, model, None, e.code)
                        done += 1
                        continue
                    keys[c].mark(e)
                    faults[c] = faults.get(c, 0) + 1
                    missed[c] = e.code
                    if e.code in UNPAID or faults[c] >= GIVE_UP:
                        stopped[c] = e.code
                    continue
                except Exception:  # noqa: BLE001
                    log.exception("asking %s failed", c)
                    stopped[c] = "ai_failed"
                    continue
                keys[c].mark()
                _count(state, getattr(reply, "calls", 1) - 1)
                keep(item, c, model, reply, "")
                done += 1
    return done, {**missed, **stopped}


def ask_all(state, jobs):
    return _each(state, jobs, lambda p, c, key, model: (ask, c, key, model, p.text, state.country),
                 lambda p, c, model, reply, error: _save(state, p, c, model, reply, error))


# newest answers that name the site
def toneless(state, prompt=None):
    rows = Answer.objects.filter(site=state.site, company__in=list(state.companies))
    if prompt is not None:
        rows = rows.filter(prompt=prompt)
    newest = rows.order_by().values("prompt", "company").annotate(last=Max("pk")).values("last")
    return list(Answer.objects.filter(pk__in=newest, named=True, error="", tone="").select_related("prompt"))


def read_tones(state, rows):
    names = [state.site.domain, *state.names]
    parts = {a.pk: tone.around(a.text, state.site.domain, state.names) for a in rows}

    def keep(a, found, line):
        Answer.objects.filter(pk=a.pk).update(tone=found, tone_text=line)

    for a in rows:
        if not parts[a.pk]:
            keep(a, tone.UNCLEAR, "")
    return _each(state, [(a, a.company) for a in rows if parts[a.pk]],
                 lambda a, c, key, model: (tone.read, c, key, model, a.prompt.text, parts[a.pk], names),
                 lambda a, c, model, reply, error: keep(a, *(reply or (tone.UNCLEAR, ""))))


def _lock(site):
    return service.lock(f"answers-{site.pk}-{service.db_tag()}")


def busy(site):
    fd = _lock(site)
    if fd is not None:
        os.close(fd)
    return fd is None


def check(site, forced=False, prompt=None, asking=True):
    fd = _lock(site)
    if fd is None:
        return None
    try:
        state = AnswerSite.objects.select_related("site", "by").filter(site=site, on=True).first()
        if state is None:
            return 0
        jobs = due(state, forced=forced, prompt=prompt) if asking else []
        asked = {c for _, c in jobs}
        done, problems = ask_all(state, jobs) if jobs else (0, {})
        rows = [a for a in toneless(state, prompt) if a.company not in problems] if state.tone else []
        if rows:
            asked |= {a.company for a in rows}
            problems |= read_tones(state, rows)[1]
        # untouched companies keep their note
        old = {c: p for c, p in state.problems.items() if c not in asked and c in state.companies}
        AnswerSite.objects.filter(pk=state.pk).update(problems={**old, **problems}, checked=timezone.now(),
                                                      asked=None)
        return done
    finally:
        os.close(fd)


def run(say=lambda text: None):
    # longest waiting site first
    rows = AnswerSite.objects.filter(on=True, site__active=True, site__platform="", site__trashed_at__isnull=True)
    total = 0
    for pk in rows.order_by(F("checked").asc(nulls_first=True), "pk").values_list("site", flat=True):
        site = Site.objects.filter(pk=pk).first()
        if site is None:
            continue
        try:
            done = check(site)
        except Exception:  # noqa: BLE001
            log.exception("AI mentions failed for %s", site.domain)
            say(f"{site.domain}: failed")
            continue
        total += 1
        say(f"{site.domain}: busy" if done is None else f"{site.domain}: {done} answers")
    return total


def start(site, prompt=None, asking=True):
    AnswerSite.objects.filter(site=site).update(asked=timezone.now())
    try:
        service.spawn(["ask_ai_answers", "--site", site.domain, "--now" if asking else "--read-tone",
                       *(["--question", str(prompt)] if prompt else [])])
    except OSError:
        # the daily run picks it up
        log.exception("could not start ask_ai_answers")


# the names changed, read again
def reread(state):
    rows = []
    for a in Answer.objects.filter(site=state.site, error="").iterator(chunk_size=500):
        found = mentions.read(a.text, a.sources, state.site.domain, state.names)
        new = (found["named"], found["cited"], found["place"], found["places"])
        if new != (a.named, a.cited, a.place, a.places):
            a.named, a.cited, a.place, a.places = new
            if not a.named:
                a.tone = a.tone_text = ""
            rows.append(a)
    Answer.objects.bulk_update(rows, ["named", "cited", "place", "places", "tone", "tone_text"], batch_size=200)
    return len(rows)


def names_changed(state):
    if Answer.objects.filter(site=state.site).count() <= READ_NOW:
        return reread(state)
    try:
        service.spawn(["ask_ai_answers", "--site", state.site.domain, "--read-again"])
    except OSError:
        log.exception("could not read the answers again")


def clean_prompt(value):
    return re.sub(r"\s+", " ", value.replace("\x00", "")).strip() if isinstance(value, str) else ""

from collections import defaultdict
from datetime import date

from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.urls import reverse
from django.utils import timezone

from accounts.ratelimit import too_many
from competitors.models import Change, LinkTarget
from tracker import profiles, setup_status
from tracker.access import RANK, can_access, can_contribute, name_for, people_for, roles_on
from tracker.analytics.filters import url_path
from tracker.analytics.opps import action, plan
from tracker.analytics.opps.common import ACTION_KINDS
from tracker.analytics.opps.results import measure
from tracker.api.common import BadInput
from tracker.models import EmailPref, GscPageDay, OppAction
from tracker.notify import mail
from tracker.notify.render import fmt_day, footer, render

from .models import CONTRIBUTOR, Task, TaskPref

PER = 50
DAY = 24 * 3600
MAILS_A_DAY = 30
REASON = "the email for new tasks"
OPEN = (Task.TODO, Task.DOING)
SOURCES = ("opportunity", "link", "change")


def gone():
    return BadInput("Task not found.", code="not_found", status=404)


def bad(message, field):
    return BadInput(message, extra={"field": field})


def _text(data, key, longest, label):
    value = data[key]
    if value is None:
        return ""
    if not isinstance(value, str):
        raise bad(f"{label} must be text.", key)
    value = value.strip()
    if len(value) > longest:
        raise bad(f"{label} can have {longest:,} characters at most.", key)
    return value


def _day(data, key):
    value = data[key]
    if value in (None, ""):
        return None
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise bad("Send the date as YYYY-MM-DD.", key) from None
    if not 2000 <= day.year <= 2100:
        raise bad("Pick a date closer to today.", key)
    return day


def _page(site, value):
    if not value:
        return ""
    if value.startswith("/") and not value.startswith("//"):
        own = [site.page_host, *sorted(profiles.page_hosts(site), key=len)]
        tries = [f"{way}://{host}{value}" for way in ("https", "http") for host in own]
        known = set(GscPageDay.objects.filter(site=site, page__in=tries).values_list("page", flat=True).distinct())
        return next((t for t in tries if t in known), tries[0])
    if not action.own_page(site, value):
        raise bad(f"Use a page of {site.label}, for example /pricing/.", "page")
    return value


def _person(user, site, value):
    if value is None:
        return None
    found = next((p for p in people_for(user, site) if type(value) is int and p.pk == value), None)
    if found is None:
        raise bad("Pick someone who works on this site.", "person")
    return found


def clean(user, site, data):
    out = {}
    if "title" in data:
        out["title"] = _text(data, "title", 200, "The title")
        if not out["title"]:
            raise bad("Give the task a title.", "title")
    if "note" in data:
        out["note"] = _text(data, "note", 2000, "The note")
    if "page" in data:
        out["page"] = _page(site, _text(data, "page", 2000, "The page"))
    if "query" in data:
        out["query"] = _text(data, "query", 500, "The keyword")
    if "due" in data:
        out["due"] = _day(data, "due")
    if "done_on" in data:
        out["done_on"] = _day(data, "done_on")
        if out["done_on"] and out["done_on"] > timezone.localdate():
            raise bad("The finish date cannot be in the future.", "done_on")
    if "state" in data:
        if data["state"] not in (*OPEN, Task.DONE):
            raise bad("State must be todo, doing or done.", "state")
        out["state"] = data["state"]
    if "person" in data:
        out["person"] = _person(user, site, data["person"])
    return out


def _source(site, data):
    given = [k for k in SOURCES if data.get(k) is not None]
    if not given:
        return {}
    if len(given) > 1:
        raise BadInput("A task comes from one place only.")
    kind, value = given[0], data[given[0]]
    if kind == "opportunity":
        value = value if isinstance(value, dict) else {}
        what, key = value.get("kind"), value.get("key")
        if what not in ACTION_KINDS or not isinstance(key, str) or not key.strip() or len(key) > action.MAX_KEY:
            raise bad("Send the kind and key of the opportunity.", kind)
        on_page = plan.on_page(what, key)
        about = plan.page_key(key) if on_page else key
        if on_page and not action.own_page(site, about):
            raise bad(f"This is not a page of {site.label}.", kind)
        return {"source": kind, "opp_kind": what, "opp_key": key, "key_hash": OppAction.hash_key(key),
                "page": about if on_page else "", "query": "" if on_page else about,
                "title": f"{action.LABELS[what]}: {url_path(about) if on_page else about}"[:200]}
    if type(value) is not int:
        raise bad("Send the id as a number.", kind)
    if kind == "link":
        row = LinkTarget.objects.filter(pk=value, competitor__site=site, competitor__is_own_site=True).first()
        if row is None:
            raise BadInput("Link not found.", code="not_found", status=404)
        seen = row.links_in.filter(removed_at=None).order_by("place", "page__url").values_list("page__url", flat=True)
        return {"source": kind, "ref": row.pk, "page": seen.first() or "", "link": row.url,
                "title": f"Fix the link to {url_path(row.url) if row.internal else row.url}"[:200]}
    row = Change.objects.filter(pk=value, competitor__site=site).select_related("page", "competitor").first()
    if row is None:
        raise BadInput("Change not found.", code="not_found", status=404)
    own = row.competitor.is_own_site
    return {"source": kind, "ref": row.pk, "page": row.page.url if own else "", "link": row.page.url,
            "title": f"Look at the change on {url_path(row.page.url) if own else row.page.url}"[:200]}


def _taken(site, source):
    rows = Task.objects.filter(site=site, source=source["source"])
    if source["source"] == "opportunity":
        return rows.filter(opp_kind=source["opp_kind"], key_hash=source["key_hash"]).first()
    return rows.filter(ref=source["ref"], state__in=OPEN).first()


# one finished mark, in opportunities
def _mark(task, user, state, done_on, note):
    mine = OppAction.objects.filter(site=task.site, kind=task.opp_kind, key_hash=task.key_hash)
    if state != Task.DONE:
        for row in mine:
            row.delete()
        return
    try:
        action.set_status(task.site, user, task.opp_kind, task.opp_key, "done", note, done_on and done_on.isoformat())
    except ValueError as e:
        raise BadInput(str(e)) from None


def _save(task, user, values):
    before = task.state
    if before not in OPEN and values.get("state") in OPEN and "person" not in values:
        values["person"] = _still(task)
    for key, value in values.items():
        setattr(task, key, value)
    if task.state != Task.DONE:
        task.done_on = None
    elif before != Task.DONE or not task.done_on:
        task.done_on = values.get("done_on") or timezone.localdate()
    task.save()
    if task.source == "opportunity" and Task.DONE in (before, task.state) and {"state", "done_on", "note"} & set(values):
        _mark(task, user, task.state, task.done_on, task.note)
        task.refresh_from_db()


@transaction.atomic
def create(request, site, data):
    user, source = request.user, _source(site, data)
    values = {**source, **clean(user, site, data)}
    if not values.get("title"):
        raise bad("Give the task a title.", "title")
    if source:
        old = _taken(site, source)
        if old is None and source["source"] == "opportunity" and OppAction.objects.filter(
                site=site, kind=source["opp_kind"], key_hash=source["key_hash"]).exists():
            raise BadInput("This is finished or skipped already. Move it back to do first.", code="finished", status=409)
        if old is not None:
            raise _exists(old)
    task = Task(site=site, made_by=user)
    try:
        with transaction.atomic():
            _save(task, user, values)
    except IntegrityError:
        raise _exists() from None
    return task, _tell(request, task)


def _exists(old=None):
    return BadInput("This is a task already.", code="exists", status=409, extra={"id": old and old.pk})


@transaction.atomic
def change(request, task, data):
    values = clean(request.user, task.site, data)
    if not values:
        raise BadInput("Send something to change.")
    if task.source and {"page", "query"} & set(values):
        raise bad("This task keeps the page it came from.", "page")
    if values.get("done_on") and values.get("state", task.state) != Task.DONE:
        raise bad("Only a finished task has a finish date.", "done_on")
    before = task.person_id
    _save(task, request.user, values)
    return _tell(request, task) if task.person_id != before else ""


# "" for nobody to tell
def _tell(request, task):
    person, user = task.person, request.user
    if person is None or person.pk == user.pk or task.state == Task.DONE:
        return ""
    if not wants(person):
        return "off"
    base = setup_status.base_url(request)
    if not base or not mail.configured() or not person.email or too_many("task-mail", person.pk, MAILS_A_DAY, DAY):
        return "not_sent"
    ctx = {"by": name_for(person, user), "title": task.title, "note": task.note, "domain": task.site.label,
           "about": url_path(task.page) if task.page else task.query, "due": fmt_day(task.due, year=True),
           "url": f"{base}{reverse('dash:tasks', args=[task.site.domain])}?task={task.pk}", **footer(base)}
    ctx.update(subject=f"A task for you on {task.site.label}", reason=REASON)
    msg = render("task", ctx)
    transaction.on_commit(lambda: mail.send([person.email], ctx["subject"], msg["text"], msg["html"]))
    return "sent"


def wanted(user):
    row = TaskPref.objects.filter(user=user).first()
    return row is None or row.tasks


def save_wanted(user, value):
    TaskPref.objects.update_or_create(user=user, defaults={"tasks": value})


def wants(user):
    pref = EmailPref.objects.filter(user=user).first() or EmailPref(user=user)
    return pref.mode == "all" or pref.mode != "none" and wanted(user)


# tasks of someone who left
def let_go(user, sites, states=tuple(s for s, _ in Task.STATES)):
    Task.objects.filter(person=user, site__in=sites, state__in=states).update(person=None)


def _still(task):
    return task.person if task.person and can_contribute(task.person, task.site) else None


@receiver(post_save, sender=OppAction, dispatch_uid="tasks_follow_opportunities")
def _follow(instance, **kwargs):
    done = instance.status == "done"
    values = {"state": Task.DONE if done else Task.SKIPPED, "done_on": instance.done_on if done else None}
    if instance.note:
        values["note"] = instance.note
    _of(instance).update(**values)


@receiver(post_delete, sender=OppAction, dispatch_uid="tasks_follow_reopened")
def _reopen(instance, **kwargs):
    for task in _of(instance).filter(state__in=(Task.DONE, Task.SKIPPED)).select_related("person", "site"):
        Task.objects.filter(pk=task.pk).update(state=Task.TODO, done_on=None, person=_still(task))


def _of(row):
    return Task.objects.filter(site=row.site_id, source="opportunity", opp_kind=row.kind, key_hash=row.key_hash)


# rows the results code can read
def _stand_in(task):
    row = OppAction(site_id=task.site_id, kind="decay" if task.page else "striking", key=task.page or task.query,
                    status="done", done_on=task.done_on)
    row.id = -task.pk
    return row


def results(rows):
    found, by_site = {}, defaultdict(list)
    for row in rows:
        if isinstance(row, OppAction):
            by_site[row.site].append((row, row))
        elif row.page or row.query:
            by_site[row.site].append((row, _stand_in(row)))
    for site, pairs in by_site.items():
        for (row, _), item in zip(pairs, measure(site, [r for _, r in pairs])):
            found[key_of(row)] = {k: item[k] for k in ("state", "days", "ready", "range", "compare", "before", "after",
                                                       "change", "series", "filter")}
    return found


def key_of(row):
    return ("opp" if isinstance(row, OppAction) else "task", row.pk)


def _about(url):
    return {"key": url, "label": url_path(url)} if url else None


def person_json(viewer, person):
    return person and {"id": person.pk, "name": name_for(viewer, person), "you": person.pk == viewer.pk}


def task_json(viewer, task, result=None):
    opp = {"kind": task.opp_kind, "key": task.opp_key} if task.source == "opportunity" else None
    late = bool(task.due and task.state in OPEN and task.due < timezone.localdate())
    return {
        "id": task.pk, "action": None, "domain": task.site.domain, "title": task.title, "note": task.note,
        "page": _about(task.page), "query": task.query or None, "link": task.link or None, "state": task.state,
        "due": task.due and task.due.isoformat(), "late": late, "person": person_json(viewer, task.person),
        "source": task.source or None, "opportunity": opp, "ref": task.ref,
        "made_by": name_for(viewer, task.made_by), "created": task.created.isoformat(),
        "done_on": task.done_on and task.done_on.isoformat(), "result": result,
    }


# finished in Opportunities, never given out
def action_json(viewer, row, result=None):
    on_page = plan.on_page(row.kind, row.key)
    about = plan.page_key(row.key) if on_page else row.key
    return {
        "id": None, "action": row.pk, "domain": row.site.domain, "note": row.note,
        "title": f"{action.LABELS[row.kind]}: {url_path(about) if on_page else about}",
        "page": _about(about) if on_page else None, "query": None if on_page else about, "link": None,
        "state": Task.DONE, "due": None, "late": False, "person": person_json(viewer, row.user),
        "source": "opportunity", "opportunity": {"kind": row.kind, "key": row.key}, "ref": None,
        "made_by": None, "created": row.created.isoformat(), "done_on": row.done_on.isoformat(), "result": result,
    }


def _hits(row, words):
    text = f"{row.title} {row.note} {row.page} {row.query} {row.site.domain}" if isinstance(row, Task) \
        else f"{row.key} {row.note} {row.site.domain}"
    return all(w in text.lower() for w in words)


def listing(user, sites, show="open", person="", q="", page=1, per=PER):
    sites = list(sites)
    rows = Task.objects.filter(site__in=sites).select_related("site", "person", "made_by")
    today, words = timezone.localdate(), q.lower().split()
    still = rows.filter(state__in=OPEN)
    counts = {"open": still.count(), "mine": still.filter(person=user).count(),
              "late": still.filter(due__lt=today).count(), "nobody": still.filter(person=None).count()}
    taken = {(t.site_id, t.opp_kind, t.key_hash) for t in rows.filter(source="opportunity").only(
        "site_id", "opp_kind", "key_hash").select_related(None)}
    alone = [a for a in OppAction.objects.filter(site__in=sites, status="done").select_related("site", "user")
             if (a.site_id, a.kind, a.key_hash) not in taken]
    finished = rows.filter(state=Task.DONE)
    counts["done"] = finished.count() + len(alone)
    pick = {"me": Q(person=user), "none": Q(person=None)}.get(person, Q(person=int(person)) if person.isdigit() else Q())
    if show == "done":
        who = {"me": user.pk, "none": None}.get(person, int(person) if person.isdigit() else "")
        found = list(finished.filter(pick)) + [a for a in alone if who == "" or a.user_id == who]
        found.sort(key=lambda r: (r.done_on, r.updated), reverse=True)
    else:
        late = Q(due__lt=today) if show == "late" else Q()
        found = list(still.filter(pick, late).order_by(F("due").asc(nulls_last=True), "-created"))
    found = [r for r in found if not words or _hits(r, words)]
    pages = max(1, -(-len(found) // per))
    page = min(max(1, page), pages)
    chunk = found[(page - 1) * per:page * per]
    brought = results(chunk) if show == "done" else {}
    items = [(action_json if isinstance(r, OppAction) else task_json)(user, r, brought.get(key_of(r))) for r in chunk]
    return {"counts": counts, "items": items, "pagination": {"page": page, "per": per, "pages": pages, "total": len(found)}}


def workable(user, sites):
    roles = roles_on(user, sites)
    return {s.domain for s in sites if s.pk in roles and RANK[roles[s.pk]] >= RANK[CONTRIBUTOR]}


# one to do list, ideas carry their task
def join(user, sites, ideas):
    may = workable(user, sites)
    rows = Task.objects.filter(site__in=sites, state__in=OPEN).select_related("site", "person", "made_by").order_by(
        F("due").asc(nulls_last=True), "-created")
    given = {(t.site_id, t.opp_kind, t.opp_key): t for t in rows if t.source == "opportunity"}
    ids = {s.domain: s.pk for s in sites}
    out = []
    for idea in ideas:
        site = ids[idea["domain"]]
        task = given.pop((site, idea["kind"], idea["key"]), None)
        out.append({**idea, "task": task and task_json(user, task), "can": idea["domain"] in may})
    # added by hand, or not in the plan any more
    left = {t.pk for t in given.values()}
    own = [{"domain": t.site.domain, "kind": None, "key": None, "status": "todo", "impact": None, "score": None,
            "task": task_json(user, t), "can": t.site.domain in may}
           for t in rows if t.source != "opportunity" or t.pk in left]
    return own + out


def given_json(user, site):
    rows = Task.objects.filter(site=site, source="opportunity", state__in=OPEN).select_related("person")
    return [{"id": t.pk, "kind": t.opp_kind, "key": t.opp_key, "person": person_json(user, t.person),
             "due": t.due and t.due.isoformat()} for t in rows]


def example(user, base, site=None):
    domain = site.domain if site else "example.com"
    on = site.label if site else domain
    ctx = {"by": "Someone in your team", "title": "Rewrite the title of /pricing/", "note": "Put the price in it.",
           "domain": on, "about": "/pricing/", "due": fmt_day(timezone.localdate(), year=True), "preview": True,
           "url": f"{base}{reverse('dash:tasks', args=[domain]) if site else reverse('dash:tasks_all')}", **footer(base)}
    ctx.update(subject=f"A task for you on {on}", reason=REASON)
    return render("task", ctx)


def people_json(user, site):
    return [person_json(user, p) for p in people_for(user, site)] if can_access(user, site) else []

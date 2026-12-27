import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from accounts.ratelimit import too_many
from tracker import profiles
from tracker.api.common import BadInput
from tracker.connections import service

from . import asks, keys, money, providers, saved
from .models import DataJob, DataKey
from .providers.base import Ask, ToolError

log = logging.getLogger(__name__)
STALE = timedelta(minutes=20)
UNSTARTED = timedelta(minutes=2)
WAITS = (2, 10, 30)
OPEN_JOBS = 5
STARTS = ((60, 600), (400, 86400))
NOT_READ_IN_A_ROW = 3
sleep = time.sleep


def nice(cls, amount):
    if amount is None:
        return None
    if cls.unit.kind == "money":
        return f"${amount:,.2f}" if amount >= 1 or not amount else f"${amount:.4f}".rstrip("0")
    amount = round(amount, 1)
    amount = int(amount) if amount == int(amount) else amount
    return f"{amount:,} {cls.unit.one if amount == 1 else cls.unit.many}"


def price(cls, job, calls):
    return sum(money.micro(cls.cost(job, a)) for a in calls)


# what is not saved yet
def missing(cls, owner, site, job, asked, again=False):
    if again:
        return asks.split(cls, job, asked)
    if "keywords" in asked:
        probe = Ask(**{k: v for k, v in asked.items() if k not in ("keywords", "parts")}, keywords=tuple(asked["keywords"]))
        have = saved.numbers(owner, site, cls.slug, probe) if job == "volume" else saved.recent(owner, site, cls.slug, probe)
        words = [w for w in asked["keywords"] if w not in have]
        return asks.split(cls, job, {**asked, "keywords": words}) if words else []
    return [a for a in asks.split(cls, job, asked) if not saved.answer(owner, site, cls.slug, job, a)]


def _count(calls):
    return sum(len(a.keywords) or 1 for a in calls)


def quote(user, site, job, asked, again=False):
    owner = keys.holder(user, site)
    key = keys.need(owner, job)
    cls = providers.offered()[key.tool]
    if job == "backlinks" and not any(p in cls.parts for p in asked["parts"]):
        raise keys.blocked("not_offered", f"{cls.name} does not give this.")
    calls = missing(cls, owner, site, job, asked, again)
    amount, left = price(cls, job, calls), money.left(key)
    out = {"tool": cls.slug, "name": cls.name, "unit": cls.unit.kind, "cost": money.plain(amount), "uses": nice(cls, money.plain(amount)),
           "ask": _count(calls), "saved": _count(asks.split(cls, job, asked)) - _count(calls),
           "left": money.plain(left), "left_text": nice(cls, money.plain(left)), "enough": left is None or amount <= left,
           "note": cls.notes.get(job, "")}
    return out, key, cls, calls, amount


def may_start(user, site):
    if not keys.may_spend(user, site):
        raise BadInput("Only people who can change this site can use its keys.", code="not_allowed", status=403)
    if site.platform:
        raise BadInput(profiles.WEBSITES_ONLY, code="websites_only", status=409)
    if not site.active:
        raise BadInput("This site is switched off.", code="off", status=409)


def start(user, site, job, asked, again=False, seen=None):
    may_start(user, site)
    if any([too_many(f"data-job-{s}", user.pk, n, s) for n, s in STARTS]):
        raise BadInput("You have asked for a lot. Wait a few minutes, then try again.", code="too_many", status=429)
    out, key, cls, calls, amount = quote(user, site, job, asked, again)
    if not calls:
        return None, out
    if seen is None or money.micro(seen) < amount:
        # they agree to the price first
        raise keys.blocked("price", f"This will use about {out['uses']} of your {cls.name} account.", quote=out)
    row = create(key, cls, user, site, job, asked, calls, amount, again=again)
    launch(row)
    return row, out


def create(key, cls, by, site, job, asked, calls, amount, again=False, planned=False):
    if DataJob.objects.filter(user=key.user, state__in=DataJob.OPEN).count() >= OPEN_JOBS:
        raise keys.blocked("busy", "A few jobs are still running. Wait for them to finish.")
    now, ask = timezone.now(), {**asked, **({"again": True} if again else {})}
    values = {"site": site, "job": job, "ask_hash": saved.digest([cls.slug, ask])}
    try:
        with transaction.atomic():
            row = DataJob.objects.create(
                **values, user=key.user, by=by, tool=cls.slug, ask=ask, planned=planned, total=_count(calls),
                month=money.this_month(), estimate=amount, held=amount, created=now, beat=now)
            money.hold(key.user_id, cls.slug, row.month, amount)
    except IntegrityError:
        row = DataJob.objects.filter(**values, state__in=DataJob.OPEN).first()
        if row is None:
            raise keys.blocked("busy", "This was just asked. Try again in a moment.") from None
        return row
    except money.LimitReached:
        raise keys.blocked("limit", limit_text(cls, key, amount)) from None
    return row


def limit_text(cls, key, amount):
    return (f"This needs about {nice(cls, money.plain(amount))} and {nice(cls, money.plain(money.left(key)))} is left of your "
            f"monthly limit for {cls.name}. Raise the limit under Data keys, or ask for less.")


def launch(row):
    try:
        service.spawn(["data_jobs", "--job", str(row.pk)])
    except OSError:
        log.exception("could not start data_jobs")
        money.close(row, DataJob.FAILED, "failed", "This could not be started. Try again.")


def _try(tool, job, ask):
    # free refusals only are repeated
    for wait in (*WAITS, None):
        try:
            return tool.run(job, ask), None
        except ToolError as e:
            if wait is None or e.charged != 0 or e.code not in ("too_many", "down"):
                return None, e
        sleep(wait)


def _keep(row, cls, ask, data):
    if row.job == "volume":
        return saved.keep_numbers(row.site, row.user, cls, ask, data)
    if row.job == "positions":
        return saved.keep_positions(row.site, row.user, cls, ask, data)
    saved.keep(row.site, row.user, cls, row.job, ask, data)
    return 1


class Runner:
    def __init__(self, row, key, tool):
        self.row, self.key, self.tool = row, key, tool
        self.job, self.bad, self.error = row.job, 0, None

    def _ready(self, wave):
        out = []
        for ask in wave:
            est = money.micro(self.tool.cost(self.job, ask))
            try:
                money.charge(self.row, est)
            except money.LimitReached:
                self.error = ("limit", f"Your monthly limit for {self.tool.name} is reached. Raise it under Data keys.")
                break
            out.append((ask, est))
        return out

    def _took(self, ask, est, answer, error):
        if error is not None:
            if error.charged is not None:
                money.settle(self.row, est, money.micro(error.charged))
            self.bad += 1
            # one odd word stops nothing
            if error.code != "refused" or len(ask.keywords) != 1 or self.bad >= NOT_READ_IN_A_ROW:
                self.error = self.error or (error.code, str(error))
            keys.mark(self.key, error)
            return
        if answer.cost is not None:
            money.settle(self.row, est, money.micro(answer.cost, up=False))
        self.bad = 0
        _keep(self.row, type(self.tool), ask, answer.data)
        DataJob.objects.filter(pk=self.row.pk).update(done=self.row.done + (len(ask.keywords) or 1))
        self.row.done += len(ask.keywords) or 1

    def go(self, calls):
        size = max(1, self.tool.together)
        with ThreadPoolExecutor(size) as pool:
            for i in range(0, len(calls), size):
                if not DataJob.objects.filter(pk=self.row.pk, stop=False, state=DataJob.RUNNING).update(beat=timezone.now()):
                    return DataJob.STOPPED
                if not DataKey.objects.filter(pk=self.key.pk, secret=self.key.secret).exists():
                    self.error = ("no_data_key", "The key was changed or removed, so this stopped.")
                    return DataJob.FAILED
                ready = self._ready(calls[i:i + size])
                # threads never touch the database
                got = [_try(self.tool, self.job, ready[0][0])] if len(ready) == 1 else list(
                    pool.map(lambda r: _try(self.tool, self.job, r[0]), ready))
                for (ask, est), (answer, error) in zip(ready, got, strict=True):
                    self._took(ask, est, answer, error)
                if self.error:
                    return DataJob.FAILED
        if self.row.done:
            keys.mark(self.key)
        return DataJob.DONE


def run(pk):
    if not DataJob.objects.filter(pk=pk, state=DataJob.WAITING).update(state=DataJob.RUNNING, beat=timezone.now()):
        return None
    row = DataJob.objects.select_related("site", "user").get(pk=pk)
    state, error = DataJob.FAILED, ("failed", "This stopped halfway. Try again.")
    try:
        key = keys.of(row.user).get(row.tool)
        if key is None:
            error = ("no_data_key", "The key was removed before this could run.")
            return row
        tool = keys.connect(key)
        asked = {k: v for k, v in row.ask.items() if k != "again"}
        runner = Runner(row, key, tool)
        # another job may have asked it
        state = runner.go(missing(type(tool), row.user, row.site, row.job, asked, row.ask.get("again", False)))
        error = runner.error or ("", "")
    except ToolError as e:
        error = (e.code, str(e))
        keys.mark(key, e)
    except Exception:  # noqa: BLE001
        log.exception("data job %s failed", pk)
    finally:
        money.close(row, state, *error)
    return row


def stop(row):
    if row.state == DataJob.WAITING:
        money.close(row, DataJob.STOPPED, among=(DataJob.WAITING,))
    DataJob.objects.filter(pk=row.pk, state__in=DataJob.OPEN).update(stop=True)


def sweep():
    # held units of dead jobs
    now = timezone.now()
    for row in DataJob.objects.filter(state=DataJob.RUNNING, beat__lt=now - STALE):
        money.close(row, DataJob.FAILED, "failed", "This stopped halfway. Try again.")
    DataJob.objects.filter(Q(finished__lt=now - timedelta(days=400))).delete()


def waiting():
    since = timezone.now() - UNSTARTED
    return list(DataJob.objects.filter(state=DataJob.WAITING, created__lt=since).values_list("pk", flat=True))


def as_json(row):
    cls = providers.tools().get(row.tool)
    return {"id": row.pk, "job": row.job, "state": row.state, "done": row.done, "total": row.total,
            "tool": cls.name if cls else row.tool, "used": nice(cls, money.plain(row.used)) if cls else None,
            "error": {"code": row.error_code, "message": row.error} if row.error else None,
            "created": row.created.isoformat(), "finished": row.finished.isoformat() if row.finished else None}

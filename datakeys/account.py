from django.utils import timezone

from tracker.access import is_admin

from . import jobs, keys, money, providers
from .models import DataChoice, DataJob, DataKey
from .providers.base import JOBS, ToolError

LOG = 30


def _iso(at):
    return at.isoformat() if at else None


# free tools: calls today
def _today(cls, row):
    try:
        tool = keys.connect(row)
    except ToolError:
        return {}
    used = min(tool.used_today(), cls.day)
    return {"linked": tool.linked, "today": used, "today_text": f"{used:,} of {cls.day:,} {cls.unit.many}"}


def _key(cls, row):
    used, held = money.total(row.user_id, row.tool)
    left = (row.balance or {}).get("left")
    return {"hint": row.hint, "added": _iso(row.added), "limit": money.plain(row.limit), "used": money.plain(used),
            "used_text": jobs.nice(cls, money.plain(used)), "limit_text": jobs.nice(cls, money.plain(row.limit)),
            "held_text": jobs.nice(cls, money.plain(held)) if held else "",
            "ok": _iso(row.last_ok), "error": row.last_error,
            "left_text": jobs.nice(cls, left), "resets": (row.balance or {}).get("resets") or "", "left_at": _iso(row.balance_at),
            **(_today(cls, row) if cls.day else {})}


def _tool(cls, row):
    return {"slug": cls.slug, "name": cls.name, "site": cls.website, "help": cls.help_url, "brings": cls.brings, "plan": cls.plan,
            "jobs": [j for j in cls.jobs() if j != "balance"], "money": cls.unit.kind == "money", "unit": cls.unit.many,
            "limit": cls.limit, "day": cls.day, "check": cls.free_check, "says_left": cls.can("balance"),
            "last_choice": list(cls.last_choice),
            "fields": [{"name": f.name, "label": f.label, "secret": f.secret, "hint": f.hint} for f in cls.fields],
            "terms": {"note": cls.terms.note, "days": cls.terms.keep_days, "share": cls.terms.share, "link": cls.terms.source},
            "key": _key(cls, row) if row else None}


def _log(user):
    rows = DataJob.objects.filter(user=user).select_related("site")[:LOG]
    free = {slug for slug, cls in providers.tools().items() if cls.day}
    return [{**jobs.as_json(r), **({"used": "Free"} if r.tool in free else {}), "what": JOBS.get(r.job, r.job),
             "site": r.site.domain, "planned": r.planned} for r in rows]


def page(user):
    known, mine = providers.offered(), {k.tool: k for k in DataKey.objects.filter(user=user)}
    picked = dict(DataChoice.objects.filter(user=user).values_list("job", "tool"))
    choices = []
    for job, label in JOBS.items():
        able = keys.able(user, job) if job != "balance" else []
        if able:
            now = keys.chosen(user, job)
            choices.append({"job": job, "label": label, "tool": now.tool, "picked": picked.get(job) == now.tool,
                            "tools": [{"slug": k.tool, "name": known[k.tool].name, "note": known[k.tool].notes.get(job, "")}
                                      for k in able]})
    waiting = [{"name": c.name, "note": c.terms.note, "slug": c.slug} for c in providers.tools().values()
               if not providers.agreed(c)] if is_admin(user) else []
    return {"ok": True, "month": timezone.now().strftime("%B"), "jobs": {j: t for j, t in JOBS.items() if j != "balance"},
            "tools": [_tool(cls, mine.get(slug)) for slug, cls in known.items()], "choices": choices, "waiting": waiting,
            "log": _log(user)}

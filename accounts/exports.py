import csv
import io
import json
import logging
import re
import secrets
import zipfile
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.serializers.json import DjangoJSONEncoder
from django.utils import timezone

from competitors.models import Change, CheckRun, LinkTarget, MonitoredPage, PageLink
from datakeys import keys as data_keys
from reports import personal as report_data
from reports.models import ReportDelivery, ReportHold, ReportSchedule
from teams import address, tasks
from teams.models import Member, Task, Team, TeamSite, label_of
from tracker.access import sites_for
from tracker.api.views import FORMULA
from hooks.models import Channel, Delivery
from tracker.connections import service
from tracker.history import store
from tracker.models import (
    AlertEvent, AlertSetting, ApiKey, EmailPref, IndexInspection, McpCall, Portfolio, SavedFilter, Site, SiteMigration,
    UserSitePref,
)
from tracker.notify import page_alerts
from uptime import mails as site_checks

from .models import DataExport

log = logging.getLogger(__name__)
User = get_user_model()
KEEP = timedelta(days=7)
STUCK = timedelta(hours=3)
# no secrets, no other people
HIDE = {"secret", "token_hash", "key_hash", "password", "site"}
# server logs, or listed in account.json
SKIP = {"tracker.SyncRun", "tracker.ApiKey", "tracker.Portfolio", "tracker.SiteMigration", "tracker.UserSitePref",
        "teams.TeamSite", "reports.ReportDesign"}
DEEPER = ((IndexInspection, "page__site"), (MonitoredPage, "competitor__site"), (CheckRun, "competitor__site"),
          (Change, "competitor__site"), (LinkTarget, "competitor__site"), (PageLink, "page__competitor__site"),
          (ReportDelivery, "schedule__site"), (ReportHold, "schedule__site"),
          (ReportSchedule.readers.through, "reportschedule__site"))
SITE_FIELDS = ("name", "domain", "platform", "gsc_property", "bing_site_url", "ga4_property", "brand_regex", "brand_keywords",
               "brand_summary", "tracking_window", "active", "created")


def tables():
    for rel in Site._meta.related_objects:
        if rel.related_model._meta.label not in SKIP and not rel.many_to_many:
            yield rel.related_model, rel.field.name
    yield from DEEPER


def columns(model):
    # rows in files have no id
    hide = {*HIDE, "id"} if model in store.models() else HIDE
    return [f for f in model._meta.concrete_fields
            if f.name not in hide and not (f.is_relation and f.related_model is User)]


# rows from the files or the database
def rows_of(model, **where):
    if model in store.models():
        table = store.TABLES[model._meta.db_table]
        return model.objects.filter(**where).order_by(table.day, *table.keys)
    return model._base_manager.filter(**where).order_by("pk")


def _cell(value):
    if isinstance(value, (dict, list)):
        value = json.dumps(value, cls=DjangoJSONEncoder, ensure_ascii=False)
    if isinstance(value, str) and value.startswith(FORMULA):
        # spreadsheets run these
        return "'" + value
    return "" if value is None else value


def _slug(model):
    return re.sub(r"(?<!^)(?=[A-Z])", "_", model.__name__).lower()


def _write_table(zf, folder, model, qs):
    cols = columns(model)
    rows = qs.values_list(*[c.attname for c in cols]).iterator(chunk_size=5000)
    first = next(rows, None)
    if first is None:
        return
    with zf.open(f"{folder}/{_slug(model)}.csv", "w") as raw, io.TextIOWrapper(raw, "utf-8", newline="") as text:
        out = csv.writer(text)
        out.writerow([c.attname for c in cols])
        out.writerow([_cell(v) for v in first])
        out.writerows([_cell(v) for v in row] for row in rows)


def _json(zf, name, data):
    zf.writestr(name, json.dumps(data, cls=DjangoJSONEncoder, ensure_ascii=False, indent=2))


def _plain(qs, *names):
    return list(qs.values(*names))


def _place(row):
    return {"role": row.role, "all_sites": row.all_sites, "since": row.created,
            "sites": sorted(row.sites.values_list("domain", flat=True))}


def team_json(user):
    team = Team.objects.filter(owner=user).first()
    return {
        "team": team and {
            "name": team.name, "created": team.created,
            "people": [{"email": label_of(m.user), **_place(m)} for m in team.members.select_related("user")],
            "invites": [{"email": i.email, "expires": i.expires, **_place(i)} for i in team.invites.all()]},
        "teams_joined": [{"team": str(m.team), **_place(m)}
                         for m in Member.objects.filter(user=user).select_related("team__owner")],
        "tasks_given_to_me": _plain(Task.objects.filter(person=user, site__in=sites_for(user)), "site__domain", "title", "note", "page", "query",
                                    "state", "due", "done_on"),
        "sites_added_to_teams": _plain(TeamSite.objects.filter(added_by=user), "site__domain", "created"),
    }


def account_json(user):
    return {
        "email": user.email, "joined": user.date_joined, "last_login": user.last_login,
        "google_accounts": _plain(user.google_connections, "client_email", "scopes", "created", "last_ok"),
        "bing_connections": _plain(user.bing_connections, "name", "kind", "created", "last_ok"),
        "clarity": _plain(user.clarity_connections, "site__domain", "project_id", "created"),
        "api_keys": _plain(ApiKey.objects.filter(user=user), "name", "prefix", "level", "via", "app_name", "app_host",
                           "created", "last_used", "revoked"),
        "ai_answer_keys": _plain(user.answer_keys, "company", "added", "last_ok"),
        "api_calls": _plain(McpCall.objects.filter(user=user), "created", "tool", "args", "status"),
        "data_keys": data_keys.export(user),
        "email_settings": _plain(EmailPref.objects.filter(user=user), "mode", *EmailPref.KINDS),
        "page_change_emails": page_alerts.wanted(user), "task_emails": tasks.wanted(user),
        "site_check_emails": site_checks.wanted(user),
        "email_confirmed": not address.waiting(user),
        "saved_filters": _plain(SavedFilter.objects.filter(user=user), "name", "site__domain", "params", "created"),
        "portfolios": [{"name": p.name, "color": p.color, "created": p.created,
                        "sites": sorted(p.sites.values_list("domain", flat=True))}
                       for p in Portfolio.objects.filter(owner=user)],
        "migrations": _plain(SiteMigration.objects.filter(owner=user), "name", "from_site__domain", "to_site__domain",
                             "created"),
        "site_choices": _plain(UserSitePref.objects.filter(user=user), "site__domain", "favourite", "hidden"),
        **team_json(user),
        "alerts": _plain(AlertSetting.objects.filter(user=user), "site__domain", "enabled", "drop_pct", "min_clicks"),
        "alert_channels": [{"name": c.name, "kind": c.kind, "address": c.hint, "alerts": c.alerts,
                            "sites": sorted(c.sites.values_list("domain", flat=True)) if c.limited else "all",
                            "paused": c.paused, "created": c.created, "last_ok": c.last_ok}
                           for c in Channel.objects.filter(user=user)],
        "alert_deliveries": _plain(Delivery.objects.filter(channel__user=user), "channel__name", "alert", "title",
                                   "state", "status", "note", "created", "done_at"),
        "alerts_sent": _plain(AlertEvent.objects.filter(user=user), "site__domain", "kind", "label", "fired_at"),
        **report_data.rows(user),
    }


def path_of(row):
    return settings.EXPORT_DIR / row.file


def build(row):
    from .removal import own_sites

    user = row.user
    settings.EXPORT_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = f"{secrets.token_urlsafe(24)}.zip"
    path = settings.EXPORT_DIR / name
    try:
        with open(path, "xb") as raw, zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as zf:
            path.chmod(0o600)
            _json(zf, "account.json", account_json(user))
            for name0, data in report_data.files(user):
                zf.writestr(name0, data)
            for site in own_sites(user):
                folder = f"sites/{site.file_name}" + (f"-{site.pk}" if site.platform else "")
                _json(zf, f"{folder}/site.json", {f: getattr(site, f) for f in SITE_FIELDS})
                for model, where in tables():
                    qs = rows_of(model, **{where: site})
                    if any(f.name == "user" and not f.null for f in model._meta.concrete_fields):
                        qs = qs.filter(user=user)
                    _write_table(zf, folder, model, qs)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return name, path.stat().st_size


def run(user):
    row = DataExport.objects.select_related("user").filter(user=user, state="working").first()
    if row is None:
        return
    done = DataExport.objects.filter(pk=row.pk, created=row.created)
    try:
        name, size = build(row)
    except Exception:  # noqa: BLE001
        log.exception("export failed for user %s", user.pk)
        done.update(state="failed", finished=timezone.now())
        return
    if not done.update(state="ready", file=name, size=size, finished=timezone.now()):
        (settings.EXPORT_DIR / name).unlink(missing_ok=True)


def start(user):
    delete_file(user)
    DataExport.objects.update_or_create(user=user, defaults={
        "state": "working", "file": "", "size": 0, "created": timezone.now(), "finished": None})
    try:
        service.spawn(["account_export", "--user", str(user.pk)])
    except OSError:
        log.exception("could not start account_export")
        DataExport.objects.filter(user=user).update(state="failed", finished=timezone.now())


def current(user):
    row = DataExport.objects.filter(user=user).first()
    if row is None:
        return None
    if row.state == "working" and row.created < timezone.now() - STUCK:
        row.state = "failed"
        row.save(update_fields=["state"])
    if row.state == "ready" and (row.finished < timezone.now() - KEEP or not path_of(row).is_file()):
        delete_file(user)
        return None
    return row


def delete_file(user):
    for row in DataExport.objects.filter(user=user):
        if row.file:
            path_of(row).unlink(missing_ok=True)
        row.delete()


def prune():
    for row in DataExport.objects.filter(finished__lt=timezone.now() - KEEP).select_related("user"):
        delete_file(row.user)

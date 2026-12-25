from functools import wraps

from django.contrib.auth import get_user_model

from ..access import sites_for
from ..api import overview as ov_api
from ..api.common import BadInput
from ..clarity import api as clarity
from ..connections import actions as conns
from ..models import ApiKey, GscSiteDay, Keyword, Note, Portfolio, SiteMigration, SyncRun
from ..site_settings import save_site
from ..users import actions as users
from . import api as keys_api
from . import jobs
from .tools import A, B, DOMAIN, E, I, S, T, ToolError, _site, call

User = get_user_model()
KINDS = ("google", "bing")
KIND = E("Which kind of connection.", KINDS)
PASSWORD_NOTE = "Shown once. Give it to the user."


def guarded(fn):
    @wraps(fn)
    def wrap(request, a):
        try:
            return fn(request, a)
        except BadInput as e:
            raise ToolError(str(e)) from None

    return wrap


def _user(name):
    user = users.find(name)
    if user is None:
        raise ToolError(f"User not found: {name}. Call list_users for usernames.")
    return user


@guarded
def list_users(request, a):
    return {"users": [{**users.user_json(r["u"]), "last_login": r["u"].last_login,
                       "date_joined": r["u"].date_joined, "shared_portfolios": r["shared"]}
                      for r in users.rows()]}


@guarded
def create_user(request, a):
    user, password = users.create_user(request.user, a["username"], None, a["admin"])
    return {"user": users.user_json(user), "password": password, "note": PASSWORD_NOTE}


@guarded
def reset_user_password(request, a):
    user = _user(a["username"])
    _, password = users.reset_password(request.user, user)
    return {"user": users.user_json(user), "password": password, "note": PASSWORD_NOTE}


def _change(action):
    @guarded
    def run(request, a):
        user = _user(a["username"])
        msg = users.change_access(request.user, user, action)
        user.refresh_from_db()
        return {"user": users.user_json(user), "message": msg}

    return run


def _set_active(request, a):
    return _change("reactivate" if a["active"] else "deactivate")(request, a)


def _set_admin(request, a):
    return _change("promote" if a["admin"] else "demote")(request, a)


@guarded
def would_deactivate(request, a):
    if a["active"]:
        return None
    user = _user(a["username"])
    users.check_change(request.user, user, "deactivate")
    return f"Would deactivate {user.username}. They can't log in until reactivated."


@guarded
def would_demote(request, a):
    if a["admin"]:
        return None
    user = _user(a["username"])
    users.check_change(request.user, user, "demote")
    return (f"Would remove admin rights from {user.username}. Their Full admin keys stop working, and the shares on "
            "portfolios they own are removed.")


@guarded
def share_portfolio(request, a):
    names = list(dict.fromkeys(a["usernames"]))
    found = {u.username: u for u in (_user(n) for n in names)}
    ids = [u.pk for u in found.values()]
    item = call(request, ov_api.portfolio, "PATCH", data={"shared_with": ids}, pk=a["portfolio_id"])["item"]
    shared = sorted(User.objects.filter(pk__in=item["shared_with"]).values_list("username", flat=True))
    return {"portfolio": {"id": item["id"], "name": item["name"], "owner": item["owner"], "shared_with": shared}}


def list_connections(request, a):
    return {"connections": conns.rows(request.user)}


def _conn_json(conn, kind):
    return {"id": conn.pk, "kind": kind, "name": conn.name, "created": conn.created,
            **({"client_email": conn.client_email} if kind == "google" else {})}


@guarded
def add_google_bot(request, a):
    conn = conns.save_google(request.user, a["key_json"], a.get("name", ""))
    return {"connection": _conn_json(conn, "google"),
            "note": "Give this bot Viewer access to your sites in Search Console."}


@guarded
def add_bing_key(request, a):
    return {"connection": _conn_json(conns.save_bing(request.user, a["api_key"], a.get("name", "")), "bing")}


def connect_clarity(request, a):
    site = _site(request, a["domain"])
    return call(request, clarity.connection_view, "POST", data={"project_id": a["project_id"], "token": a["token"]},
                domain=site.domain)


def _find_conn(request, a):
    conn = conns.find_conn(a["kind"], request.user, a["id"])
    if conn is None:
        raise ToolError(f"Connection not found: {a['kind']} {a['id']}. Call list_connections for ids.")
    return conn


def test_connection(request, a):
    _find_conn(request, a)
    ok, message = conns.test(a["kind"], request.user, a["id"])
    return {"ok": ok, "message": message}


def would_delete_connection(request, a):
    conn = _find_conn(request, a)
    label = conn.client_email if a["kind"] == "google" else str(conn)
    n = conn.sites.count()
    if a["kind"] == "google" and conn.kind == conn.OAUTH:
        return (f"Would disconnect the Google account {label} and end our access at Google. {n} "
                f"site{' uses' if n == 1 else 's use'} it. They keep their stored data and stop updating until the "
                "account is connected again.")
    cleared = "Bing site is" if a["kind"] == "bing" else "Search Console and GA4 properties are"
    source = "Bing" if a["kind"] == "bing" else "Google"
    if n:
        # pre_delete signal clears properties
        uses = (f"{n} site{' uses' if n == 1 else 's use'} it. They keep the data already stored, but their "
                f"{cleared} cleared, so they stop syncing from {source} until it is set again. Users who see "
                f"them only through it lose access.")
    else:
        uses = "No sites use it."
    what = "sign-in" if conn.kind == "oauth" else "key"
    return f"Would delete the {a['kind']} connection {label}. {uses} The saved {what} is deleted for good."


def delete_connection(request, a):
    _find_conn(request, a)
    conns.delete(a["kind"], request.user, a["id"])
    return {"deleted": True, "kind": a["kind"], "id": a["id"]}


def find_my_sites(request, a):
    result = conns.find(request.user)
    return {**result, "backfill_started": bool(result["created"])}


@guarded
def attach_server_sites(request, a):
    return conns.attach(request.user)


def rename_site(request, a):
    site = _site(request, a["domain"])
    if not " ".join(a["name"].split()):
        raise ToolError("Give the site a name.")
    save_site(request.user, site, {"name": a["name"]})
    return {"site": {"domain": site.domain, "name": site.name}}


SITE_FIELDS = ("name", "gsc_property", "bing_site_url", "ga4_property", "active")


def update_site(request, a):
    site = _site(request, a["domain"])
    data = {k: a[k] for k in SITE_FIELDS if k in a}
    if not data:
        raise ToolError("Send at least one of: " + ", ".join(SITE_FIELDS) + ".")
    if "name" in data and not " ".join(data["name"].split()):
        raise ToolError("Give the site a name.")
    save_site(request.user, site, data)
    return {"site": {"domain": site.domain, "name": site.name, "gsc_property": site.gsc_property,
                     "bing_site_url": site.bing_site_url, "ga4_property": site.ga4_property,
                     "active": site.active}}


def would_switch_off(request, a):
    if a.get("active") is not False:
        return None
    site = _site(request, a["domain"])
    return f"Would switch off {site.domain}. Syncs skip it until it is switched on again."


def _count(n, one, many=None):
    return f"{n} {one if n == 1 else (many or one + 's')}"


def would_delete_site(request, a):
    site = _site(request, a["domain"])
    days = GscSiteDay.objects.filter(site=site).count()
    ports = Portfolio.objects.filter(sites=site).count()
    moves = SiteMigration.objects.filter(from_site=site).count() + SiteMigration.objects.filter(to_site=site).count()
    extra = []
    if ports:
        extra.append(f"It is taken out of {_count(ports, 'portfolio')}.")
    if moves:
        extra.append(f"{_count(moves, 'site migration')} using it {'is' if moves == 1 else 'are'} deleted.")
    return (f"Would delete {site.domain} and everything stored for it: {_count(days, 'day')} of Search Console "
            f"data, Bing and GA4 data, index checks, {_count(Keyword.objects.filter(site=site).count(), 'keyword')}, "
            f"{_count(Note.objects.filter(site=site).count(), 'note')}, groups, clusters, competitors, alerts, share "
            f"links and sync history. {' '.join(extra)} This cannot be undone.").replace("  ", " ")


def delete_site(request, a):
    site = _site(request, a["domain"])
    clash = jobs.busy([site], jobs.SOURCES)
    if clash:
        raise ToolError(f"{site.domain} is syncing. Wait for it to finish. Call list_sync_runs to follow it.")
    if not jobs.start_delete(site):
        raise ToolError(f"{site.domain} is already being deleted.")
    return {"deleting": site.domain, "note": "Switched off now and deleting in the background. It is gone from "
                                             "get_sites when done."}


def _plan(request, a):
    named = list(dict.fromkeys(a.get("domains") or []))
    if named:
        sites = [_site(request, d) for d in named]
        off = [s.domain for s in sites if not s.active]
        if off:
            raise ToolError(f"Switched off: {', '.join(off)}. Use update_site with active true first.")
    else:
        sites = list(sites_for(request.user).filter(active=True))
        if not sites:
            raise ToolError("There are no active sites to sync.")
    sources = list(dict.fromkeys(a.get("sources") or []))
    try:
        datasets = jobs.parse_sets(a.get("datasets") or [])
    except ValueError as e:
        raise ToolError(str(e)) from None
    return sites, named, sources, datasets


def would_backfill(request, a):
    if not a.get("backfill"):
        return None
    sites, _, sources, _ = _plan(request, a)
    return (f"Would start a full backfill for {len(sites)} site{'s' if len(sites) != 1 else ''} "
            f"({', '.join(sources) or 'gsc, bing, ga4'}). It pulls everything the APIs still keep, "
            "can take a long time and uses API quota.")


def start_sync(request, a):
    sites, named, sources, datasets = _plan(request, a)
    clash = jobs.busy(sites, sources or jobs.SOURCES)
    if clash:
        raise ToolError("Already syncing: " + ", ".join(f"{d} ({s})" for d, s in clash)
                        + ". Wait for it to finish. Call list_sync_runs to follow it.")
    if not jobs.start_sync(named, sources, a["backfill"], datasets):
        raise ToolError("A sync started from MCP is still running. Wait for it to finish. "
                        "Call list_sync_runs to follow it.")
    return {"started": True, "sites": [s.domain for s in sites], "sources": sources or list(jobs.SOURCES),
            "backfill": a["backfill"], "datasets": datasets or "all",
            "note": "Running in the background. Call list_sync_runs to follow it."}


def list_sync_runs(request, a):
    if a.get("domain"):
        runs = SyncRun.objects.filter(site=_site(request, a["domain"]))
    else:
        runs = SyncRun.objects.filter(site__in=sites_for(request.user))
    if a.get("source"):
        runs = runs.filter(source=a["source"])
    rows = runs.select_related("site")[:a["limit"]]
    return {"runs": [{"id": r.pk, "domain": r.site.domain, "source": r.source, "dataset": r.dataset or "core",
                      "started": r.started, "finished": r.finished, "running": r.finished is None,
                      "start_date": r.start_date, "end_date": r.end_date, "rows": r.rows, "ok": r.ok,
                      "error": r.error[:300]} for r in rows]}


def run_job(request, a):
    if a.get("domain"):
        raise ToolError(f"{a['job']} runs for every site and takes no domain.")
    if not jobs.start_job(a["job"]):
        raise ToolError(f"{a['job']} is already running. Wait for it to finish.")
    return {"started": True, "job": a["job"], "does": jobs.JOBS[a["job"]],
            "note": "Running in the background."}


def list_api_keys(request, a):
    return {"keys": call(request, keys_api.keys)["items"]}


def create_api_key(request, a):
    body = call(request, keys_api.keys, "POST", data={"name": a["name"], "level": a["level"]})
    return {"key": body["key"], "item": body["item"], "note": "Shown once. Copy it now."}


def update_api_key(request, a):
    data = {k: a[k] for k in ("name", "level") if k in a}
    if not data:
        raise ToolError("Send a name or level.")
    return {"item": call(request, keys_api.key, "PATCH", data=data, pk=a["id"])["item"]}


def _api_key(request, pk):
    key = ApiKey.objects.filter(user=request.user, pk=pk).first()
    if key is None:
        raise ToolError(f"API key not found: {pk}. Call list_api_keys for ids.")
    return key


def would_revoke(request, a):
    key = _api_key(request, a["id"])
    if key.revoked:
        raise ToolError("That key is already revoked.")
    own = getattr(request, "api_key", None)
    text = f"Would revoke {key.name} ({key.prefix}...). Apps using it stop working right away."
    if own is not None and own.pk == key.pk:
        text += " This is the key making this call, so this app loses access."
    return text


def revoke_api_key(request, a):
    return {"item": call(request, keys_api.key, "DELETE", pk=a["id"])["item"]}


USERNAME = S("Username, as shown by list_users.")
CONN_ID = I("Connection id from list_connections.")
KEY_ID = I("API key id from list_api_keys.")
LEVELS = E("Key level: read, change or full.", keys_api.LEVELS)
SOURCES = E("Data source.", jobs.SOURCES)

TOOLS = {
    "list_users": T("List the users: username, admin, superuser, active, last login, and the portfolios shared "
                    "with each. No passwords.", {}, list_users, required=(), level="full"),
    "create_user": T("Add a user. The server makes the password and returns it once. Give it to the user.",
                     {"username": S("New username."), "admin": B("Make them an admin.", False)},
                     create_user, required=("username",), level="full"),
    "reset_user_password": T("Make a new password for a user. It is returned once.", {"username": USERNAME},
                             reset_user_password, required=("username",), level="full"),
    "set_user_active": T("Switch a user on or off. A deactivated user can't log in.",
                         {"username": USERNAME, "active": B("true to reactivate, false to deactivate.")},
                         _set_active, required=("username", "active"), level="full", confirm=would_deactivate),
    "set_user_admin": T("Make a user an admin or a normal user. Demoting also removes the shares on portfolios "
                        "they own.", {"username": USERNAME, "admin": B("true to promote, false to demote.")},
                        _set_admin, required=("username", "admin"), level="full", confirm=would_demote),
    "share_portfolio": T("Set which users a portfolio is shared with, so they can see its sites. Replaces the "
                         "current list; send an empty list to stop sharing.",
                         {"portfolio_id": I("Portfolio id from get_portfolios."),
                          "usernames": A("Usernames to share with.")},
                         share_portfolio, required=("portfolio_id", "usernames"), level="full"),
    "list_connections": T("List your Google bot and Bing key connections: id, name, client email, last OK, "
                          "last error and the sites using each. Never the secret.", {}, list_connections,
                          required=(), level="full"),
    "add_google_bot": T("Save a Google service account key so Rank by Data can read your sites. Replaces the bot "
                        "you already have.", {"key_json": S("The service account key file contents."),
                                              "name": S("A label, up to 80 characters.")},
                        add_google_bot, required=("key_json",), level="full", secret=("key_json",)),
    "add_bing_key": T("Save a Bing Webmaster API key. Replaces the key you already have.",
                      {"api_key": S("The Bing API key."), "name": S("A label, up to 80 characters.")},
                      add_bing_key, required=("api_key",), level="full", secret=("api_key",)),
    "connect_clarity": T("Connect one site to its Microsoft Clarity project. Checks the token first, then replaces "
                         "the one the site already has.",
                         {"domain": DOMAIN, "project_id": S("Clarity project ID, or the address of the project."),
                          "token": S("API token from Settings, Data export in Clarity.")},
                         connect_clarity, required=("domain", "project_id", "token"), level="full", secret=("token",)),
    "test_connection": T("Check that a saved Google bot or Bing key still works.", {"kind": KIND, "id": CONN_ID},
                         test_connection, required=("kind", "id"), level="full"),
    "delete_connection": T("Delete a saved Google bot or Bing key.", {"kind": KIND, "id": CONN_ID},
                           delete_connection, required=("kind", "id"), level="full", destructive=True,
                           confirm=would_delete_connection),
    "find_my_sites": T("Add the sites your Google bot and Bing key can see, then start their backfill.", {},
                       find_my_sites, required=(), level="full"),
    "attach_server_sites": T("Attach your connections to sites that use the server's own key.", {},
                             attach_server_sites, required=(), level="full"),
    "rename_site": T("Change a site's display name.", {"domain": DOMAIN, "name": S("New name, up to 120 characters.")},
                     rename_site, required=("domain", "name"), level="change"),
    "update_site": T("Change a site's name, Search Console property, Bing site URL, GA4 property or whether it is "
                     "active.", {"domain": DOMAIN, "name": S("Display name."),
                                 "gsc_property": S("Search Console property, like sc-domain:example.com."),
                                 "bing_site_url": S("Bing site URL."), "ga4_property": S("GA4 property, like "
                                                                                          "properties/123."),
                                 "active": B("false switches the site off.")},
                     update_site, level="full", confirm=would_switch_off),
    "delete_site": T("Delete a site and everything stored for it. Runs in the background. Cannot be undone.",
                     {"domain": DOMAIN}, delete_site, level="full", destructive=True, confirm=would_delete_site),
    "start_sync": T("Start a data sync in the background and return at once. Leave domains out for all active "
                    "sites. Refuses a site and source that is still syncing.",
                    {"domains": A("Sites to sync."), "sources": A("Sources: gsc, bing, ga4 or clarity.", SOURCES),
                     "backfill": B("Pull everything the APIs still keep.", False),
                     "datasets": A("Search Console datasets, like core or query_page.")},
                    start_sync, required=(), level="full", confirm=would_backfill),
    "list_sync_runs": T("Recent sync runs, newest first, with rows, result and error.",
                        {"domain": DOMAIN, "source": SOURCES, "limit": I("Runs to return.", 20, 1, 200)},
                        list_sync_runs, required=()),
    "run_job": T("Start one background job: " + ", ".join(jobs.JOBS) + ". Returns at once.",
                 {"job": E("Job name.", tuple(jobs.JOBS)), "domain": S("Not used by any job yet.")},
                 run_job, required=("job",), level="full"),
    "list_api_keys": T("List your API keys: name, prefix, level, last used, revoked. Never the key itself.", {},
                       list_api_keys, required=(), level="full"),
    "create_api_key": T("Make an API key. The key is returned once.",
                        {"name": S("Name, up to 80 characters."), "level": LEVELS},
                        create_api_key, required=("name", "level"), level="full"),
    "update_api_key": T("Rename an API key or change its level.", {"id": KEY_ID, "name": S("New name."),
                                                                 "level": LEVELS},
                        update_api_key, required=("id",), level="full"),
    "revoke_api_key": T("Revoke an API key for good.", {"id": KEY_ID}, revoke_api_key, required=("id",),
                        level="full", destructive=True, confirm=would_revoke),
}

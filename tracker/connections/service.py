import fcntl
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from urllib.parse import urlparse

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.utils import timezone
from google.auth.exceptions import GoogleAuthError, TransportError

from tracker import profiles
from tracker.access import is_admin
from tracker.history import store
from tracker.models import BingConnection, GoogleConnection, Site
from tracker.sources import bing, creds, ga4, gsc
from tracker.sync import counted

from .oauth import ANALYTICS

MAX_KEY_BYTES = 20000
KEEP_KEYS = ("type", "project_id", "private_key_id", "private_key", "client_email", "client_id")


class BadKey(ValueError):
    pass


def host(value):
    if value.startswith("sc-domain:"):
        value = value.split(":", 1)[1]
    elif "://" in value:
        value = urlparse(value).hostname or ""
    return value.lower().removeprefix("www.").strip("/")


def parse_service_account(raw):
    if len(raw) > MAX_KEY_BYTES:
        raise BadKey("That file is too big to be a service account key.")
    try:
        info = json.loads(raw)
    except ValueError:
        raise BadKey("That is not valid JSON. Use the key file you downloaded from Google Cloud.") from None
    if not isinstance(info, dict) or info.get("type") != "service_account":
        raise BadKey("This is not a service account key. It should say type: service_account.")
    if not all(isinstance(info.get(k), str) and info.get(k) for k in ("client_email", "private_key")):
        raise BadKey("The key is missing client_email or private_key.")
    if info.get("token_uri", creds.TOKEN_URI) != creds.TOKEN_URI:
        raise BadKey("This key points at an unsupported sign-in address.")
    info = {k: info[k] for k in KEEP_KEYS if isinstance(info.get(k), str)}
    info["token_uri"] = creds.TOKEN_URI
    from google.oauth2 import service_account
    try:
        service_account.Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/webmasters.readonly"])
    except (ValueError, GoogleAuthError, KeyError):
        raise BadKey("The private key in this file cannot be read.") from None
    return info


def explain(exc):
    if isinstance(exc, creds.ReconnectNeeded):
        return creds.RECONNECT
    if isinstance(exc, creds.BingReconnectNeeded):
        return creds.BING_RECONNECT
    if isinstance(exc, TransportError):
        return "Could not reach Google. Try again in a minute."
    if isinstance(exc, GoogleAuthError):
        return "Google refused the sign-in."
    if isinstance(exc, RuntimeError):
        text = str(exc)
        if text.startswith(("401", "403")):
            return "Access was refused."
        if text.startswith("Could not reach"):
            return text.split(" (")[0].rstrip(".") + ". Try again in a minute."
        if text.startswith(("Bing did not accept", "Bing sent", "Connecting Bing")):
            return text[:120]
        if "InvalidApiKey" in text:
            return "Bing did not accept this key."
    if isinstance(exc, (OSError, ValueError)):
        return "Could not use this key."
    return "The check failed."


def mark(conn, error=""):
    _mark(type(conn).objects.filter(pk=conn.pk), error)


def _mark(rows, error):
    stamp = {"last_error": error[:300]}
    if not error:
        stamp["last_ok"] = timezone.now()
    rows.update(**stamp)


def record_runs(site, source, runs):
    if source == "clarity":
        return
    # it may be disconnected by now
    model, pk = (BingConnection, site.bing_conn_id) if source == "bing" else (GoogleConnection, site.google_conn_id)
    runs = counted(runs)
    if pk is None or not runs:
        return
    bad = next((r for r in runs if not r.ok), None)
    error = "" if bad is None else " ".join(bad.error.split())[:200] or "Sync failed."
    rows = model.objects.filter(pk=pk)
    # or connected again
    _mark(rows.filter(needs_reconnect=True) if error in (creds.RECONNECT, creds.BING_RECONNECT) else rows, error)


def _count(n, one, many):
    return f"{n} {one if n == 1 else many}"


def test_google(conn):
    who = "account" if conn.kind == GoogleConnection.OAUTH else "bot"
    with creds.use_connections(google=conn.pk):
        try:
            gsc_n = len(gsc.list_properties())
        except Exception as exc:  # noqa: BLE001
            msg = explain(exc)
            mark(conn, msg)
            return False, msg
        found = f"Works. This {who} can see {_count(gsc_n, 'Search Console property', 'Search Console properties')}"
        try:
            ga_n = len(ga4.list_properties()) if conn.has_scope(ANALYTICS) else 0
        except Exception:  # noqa: BLE001
            mark(conn)
            return True, f"{found}. Analytics did not answer."
    mark(conn)
    return True, f"{found} and {_count(ga_n, 'Analytics property', 'Analytics properties')}."


def test_bing(conn):
    try:
        with creds.use_connections(bing=conn.pk):
            n = len(bing.list_sites())
    except Exception as exc:  # noqa: BLE001
        msg = explain(exc)
        mark(conn, msg)
        return False, msg
    mark(conn)
    return True, f"Works. This {'account' if conn.kind == conn.OAUTH else 'key'} can see {_count(n, 'Bing site', 'Bing sites')}."


def by_host(urls):
    # whole site before a folder
    best = sorted(urls, key=lambda u: (len(urlparse(u).path.strip("/")), not u.startswith("https:")), reverse=True)
    return {host(u): u for u in best}


def unsaved_bing_sites(token=None, key=None):
    try:
        with creds.use_unsaved_bing(token, key):
            return bing.list_sites(), ""
    except Exception as exc:  # noqa: BLE001
        return None, explain(exc)


def names(domains, most=3):
    domains = sorted(domains)
    rest = len(domains) - most
    shown = domains if rest <= 0 else [*domains[:most], f"{rest} more"]
    return shown[0] if len(shown) == 1 else f"{', '.join(shown[:-1])} and {shown[-1]}"


# websites first, then social profiles
def by_domain(found):
    props, social = {}, [p for p in found if isinstance(p, profiles.Profile)]
    for p in found:
        h = "" if isinstance(p, profiles.Profile) else host(p)
        if h and (h not in props or p.startswith("sc-domain:")):
            props[h] = p
    return {**props, **profiles.keyed(social)}


def scan(google_id=None, bing_id=None, analytics=True):
    props, bing_sites, ga4_props, errors = {}, {}, {}, []
    if google_id is not None:
        with creds.use_connections(google=google_id):
            try:
                props = by_domain(gsc.list_properties())
            except Exception as exc:  # noqa: BLE001
                errors.append("Search Console: " + explain(exc))
            try:
                for prop, _name in ga4.list_properties() if analytics else ():
                    for uri in ga4.default_stream_hosts(prop):
                        ga4_props.setdefault(host(uri), prop)
            except Exception as exc:  # noqa: BLE001
                errors.append("Analytics: " + explain(exc))
    if bing_id is not None:
        with creds.use_connections(bing=bing_id):
            try:
                bing_sites = by_host(bing.list_sites())
            except Exception as exc:  # noqa: BLE001
                errors.append("Bing: " + explain(exc))
    return props, bing_sites, ga4_props, errors


# None is our own key
def properties(conn):
    out = {"search_console": [], "analytics": [], "errors": []}
    with creds.use_connections(google=conn.pk if conn else None):
        try:
            found = gsc.list_properties()
            social = profiles.keyed(p for p in found if isinstance(p, profiles.Profile))
            for p in sorted((p for p in found if not isinstance(p, profiles.Profile)),
                            key=lambda p: (host(p), not p.startswith("sc-domain:"))):
                whole = p.startswith("sc-domain:")
                out["search_console"].append({"id": p, "name": p.split(":", 1)[1] if whole else p, "domain": host(p),
                                              "type": "domain" if whole else "address"})
            for domain, p in sorted(social.items(), key=lambda x: x[1].name.lower()):
                out["search_console"].append({"id": str(p), "name": p.name, "domain": domain, "type": "profile"})
        except Exception as exc:  # noqa: BLE001
            out["errors"].append("Search Console: " + explain(exc))
        try:
            if conn is None or conn.has_scope(ANALYTICS):
                out["analytics"] = sorted(ga4.named_properties(),
                                          key=lambda p: (p["account"].lower(), p["name"].lower()))
        except Exception as exc:  # noqa: BLE001
            out["errors"].append("Analytics: " + explain(exc))
    return out


def _data_of(site, prefix):
    # rows of the old property
    return [model.objects.filter(site=site) for model in store.models() if model.__name__.startswith(prefix)]


def use_properties(site, conn, google=None, analytics=None):
    if site.platform:
        # Analytics reads websites
        analytics = None
    change, stale = {} if (conn and conn.pk) == site.google_conn_id else {"google_conn": conn}, []
    if google is not None and google != site.gsc_property:
        change["gsc_property"] = google
        stale += _data_of(site, ("Gsc", "Ai"))
    if analytics is not None and analytics != site.ga4_property:
        change["ga4_property"] = analytics
        stale += _data_of(site, "Ga4")
    if not change:
        return False
    fetch = change.get("gsc_property") or change.get("ga4_property")
    if fetch:
        change["backfill_pending"] = True
    with transaction.atomic():
        for rows in stale:
            # files have no rollback
            transaction.on_commit(rows.delete) if store.on() else rows.delete()
        Site.objects.filter(pk=site.pk).update(**change)
        if fetch:
            transaction.on_commit(lambda: start_backfill([site.domain]))
    return True


# Google accounts pick sites instead
def user_connections(user):
    return (GoogleConnection.objects.filter(owner=user, kind=GoogleConnection.KEY).first(),
            BingConnection.objects.filter(owner=user).exclude(secret="").first())


def owner_ids(site):
    return {c.owner_id for c in (site.google_conn, site.bing_conn) if c is not None}


def is_theirs(user, site):
    owners = owner_ids(site)
    return owners == {user.pk} if owners else is_admin(user)


def find_sites(user, bing_urls=None):
    g, b = user_connections(user)
    out = {"created": [], "tracked": [], "linked": [], "trashed": [], "taken": [], "errors": [], "unmatched": []}
    if g is None and b is None:
        out["errors"].append("Add a Google bot or a Bing key first.")
        return out
    props, bing_sites, ga4_props, out["errors"] = scan(g and g.pk, b.pk if b and bing_urls is None else None)
    seen = set(props) | set(bing_sites)
    if bing_urls is not None:
        # Google sites are picked separately
        bing_sites = by_host(bing_urls)
        seen = set(bing_sites)
    domains = {d for d in seen if d}
    with transaction.atomic():
        existing = {s.domain: s for s in Site.all_objects.select_related("google_conn", "bing_conn")
                    .filter(domain__in=domains)}
        for domain in sorted(domains, key=profiles.last):
            site = existing.get(domain)
            if site is not None:
                if not is_theirs(user, site) and user.pk not in owner_ids(site):
                    out["taken"].append(domain)
                if site.trashed_at:
                    out["trashed"].append(domain)
                elif (b and domain in bing_sites and not site.bing_site_url and site.bing_conn_id in (None, b.pk)
                      and is_theirs(user, site)):
                    Site.objects.filter(pk=site.pk).update(bing_conn=b, bing_site_url=bing_sites[domain])
                    out["linked"].append(domain)
                else:
                    out["tracked"].append(domain)
                continue
            has_google = domain in props or domain in ga4_props
            try:
                with transaction.atomic():
                    Site.objects.create(
                        domain=domain, **profiles.fields(domain, props.get(domain)),
                        gsc_property=str(props.get(domain, "")), bing_site_url=bing_sites.get(domain, ""),
                        ga4_property=ga4_props.get(domain, ""),
                        google_conn=g if has_google else None, bing_conn=b if domain in bing_sites else None,
                        backfill_pending=True,
                    )
            except IntegrityError:
                # someone added it first
                out["taken"].append(domain)
            else:
                out["created"].append(domain)
    out["unmatched"] = sorted(set(ga4_props) - domains)
    return out


def attach_server_sites(user):
    g, b = user_connections(user)
    props, bing_sites, ga4_props, errors = scan(g and g.pk, b and b.pk)
    done = []
    loose = Q(google_conn__isnull=True) | Q(bing_conn__isnull=True)
    for site in Site.objects.select_related("google_conn", "bing_conn").filter(loose):
        # another account's site
        if owner_ids(site) - {user.pk}:
            continue
        change = {}
        if g and site.google_conn_id is None and (site.domain in props or site.domain in ga4_props):
            change["google_conn"] = g
        if b and site.bing_conn_id is None and site.domain in bing_sites:
            change["bing_conn"] = b
            change["bing_site_url"] = bing_sites[site.domain]
        if change:
            Site.objects.filter(pk=site.pk).update(**change)
            done.append(site.domain)
    return {"attached": sorted(done), "errors": errors}


NEW, LINK, ADD_ANALYTICS, ADDED, TAKEN, REMOVED = "new", "link", "analytics", "added", "taken", "removed"
PICKABLE = (NEW, LINK, ADD_ANALYTICS)


def pick_state(user, conn, site, has_analytics):
    if site is None:
        return NEW
    if not is_theirs(user, site):
        # shared or mixed ownership
        return ADDED if user.pk in owner_ids(site) and not site.trashed_at else TAKEN
    if site.trashed_at:
        return REMOVED
    if site.google_conn is None or not site.google_conn.live:
        return LINK
    if site.google_conn_id == conn.pk and has_analytics and not site.ga4_property:
        return ADD_ANALYTICS
    return ADDED


def _site(domain):
    return Site.all_objects.select_related("google_conn", "bing_conn").filter(domain=domain).first()


def pick_rows(user, conn, props, ga4_props):
    known = {s.domain: s for s in Site.all_objects.select_related("google_conn", "bing_conn")
             .filter(domain__in=[d for d in props if d])}
    rows = []
    for domain in sorted((d for d in props if d), key=profiles.last):
        site, prop = known.get(domain), props[domain]
        state = pick_state(user, conn, site, domain in ga4_props)
        rows.append({"domain": domain, "analytics": domain in ga4_props, "state": state,
                     "pickable": state in PICKABLE, **profiles.about(prop)})
    return rows


def add_picked(user, conn, domains, props, ga4_props):
    out = {"added": [], "linked": [], "analytics": [], "refused": []}
    for domain in sorted(set(domains) & {d for d in props if d}):
        site = _site(domain)
        state = pick_state(user, conn, site, domain in ga4_props)
        google = {"google_conn": conn, "gsc_property": str(props[domain]), "ga4_property": ga4_props.get(domain, ""),
                  "backfill_pending": True}
        if state == NEW:
            try:
                with transaction.atomic():
                    Site.objects.create(domain=domain, **profiles.fields(domain, props[domain]), **google)
            except IntegrityError:
                # someone added it first
                out["refused"].append(domain)
            else:
                out["added"].append(domain)
        elif state == LINK:
            Site.objects.filter(pk=site.pk).update(**google)
            out["linked"].append(domain)
        elif state == ADD_ANALYTICS:
            Site.objects.filter(pk=site.pk).update(ga4_property=ga4_props[domain])
            out["analytics"].append(domain)
        elif state != ADDED:
            out["refused"].append(domain)
    return out


def lock_path(name):
    return os.path.join(tempfile.gettempdir(), f"rank-by-data-{name}.lock")


def lock(name):
    # children inherit it until exit
    fd = os.open(lock_path(name), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def locked(name):
    try:
        fd = os.open(lock_path(name), os.O_RDWR)
    except FileNotFoundError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except OSError:
        return True
    finally:
        os.close(fd)
    return False


def db_tag():
    name = str(connection.settings_dict["NAME"])
    if "mode=memory" in name:
        # no other process sees it
        name += f"-{os.getpid()}"
    return hashlib.sha256(name.encode()).hexdigest()[:8]


def site_lock(kind, name):
    return f"{kind}-site-{db_tag()}-{hashlib.sha256(str(name).encode()).hexdigest()[:16]}"


# held while waiting and running
def source_lock(site, source):
    return f"sync-{db_tag()}-{site.pk}-{source}"


def _first_lock(site):
    return lock(f"first-sync-{db_tag()}-{site.pk}")


def first_running(site):
    fd = _first_lock(site)
    if fd is None:
        return True
    os.close(fd)
    return False


# one job, never a site twice
def _start(sites, take, *args):
    held = {}
    try:
        for site in sites:
            fd = take(site)
            if fd is not None:
                held[site.domain] = fd
        if held:
            spawn(["sync", *args, *[arg for d in held for arg in ("--site", d)]], keep_fds=held.values())
    finally:
        for fd in held.values():
            os.close(fd)
    return sorted(held)


def start_backfill(domains):
    mine = Site.objects.filter(domain__in=domains, backfill_pending=True, active=True)
    started = _start(mine, _first_lock, "--pending")
    # Bing does not wait for Google
    both = mine.filter(domain__in=started).exclude(bing_site_url="").exclude(gsc_property="")
    start_bing(list(both.values_list("domain", flat=True)))
    return started


def _start_source(source, domains):
    return _start(Site.objects.filter(domain__in=domains), lambda site: lock(source_lock(site, source)), "--source", source)


def start_analytics(domains):
    return _start_source("ga4", domains)


def start_bing(domains):
    return _start_source("bing", domains)


# a site may have moved to https or www
def move_bing_addresses(conn, urls):
    best, moved = by_host(urls), []
    for site in Site.objects.filter(bing_conn=conn).exclude(bing_site_url="").exclude(bing_site_url__in=urls):
        url = best.get(host(site.bing_site_url))
        if url:
            Site.objects.filter(pk=site.pk).update(bing_site_url=url)
            moved.append(site.domain)
    return moved


# waiting costs little memory, no database
def in_turn(cmd, *lines):
    turn = str(settings.BASE_DIR / "tracker" / "connections" / "turn.py")
    lines = [x for kind, places in lines for x in (lock_path(f"turn-{kind}-{db_tag()}"), str(places))]
    return [sys.executable, "-I", "-S", turn, *lines, "--", *cmd]


def spawn(args, keep_fds=()):
    cmd = [sys.executable, str(settings.BASE_DIR / "manage.py"), *args]
    if args[0] == "sync":
        cmd = in_turn(cmd, ("first" if "--pending" in args else "own", settings.IMPORTS_AT_ONCE))
    else:
        # own kind first, then all kinds
        cmd = in_turn(cmd, (args[0], settings.JOBS_AT_ONCE), ("all", settings.JOBS_IN_ALL))
    subprocess.Popen(cmd, cwd=str(settings.BASE_DIR), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True,
                     pass_fds=tuple(keep_fds))


def server_bot_email():
    try:
        with open(settings.GOOGLE_KEY_FILE) as f:
            email = json.load(f).get("client_email")
    except (OSError, ValueError, AttributeError):
        return ""
    return email if isinstance(email, str) else ""

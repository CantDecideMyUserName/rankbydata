import json

from django.contrib.auth import get_user_model
from django.db import transaction
from django.views.decorators.debug import sensitive_variables

from teams import actions as teams
from tracker.access import is_admin
from tracker.api.common import BadInput
from tracker.crypto import CryptoError, decrypt, encrypt
from tracker.models import BingConnection, GoogleConnection, Site
from tracker.sources import creds

from . import oauth, service

MODELS = {"google": GoogleConnection, "bing": BingConnection}
NOT_FOUND = "Connection not found."


def find_conn(kind, user, pk):
    model = MODELS.get(kind)
    return model.objects.filter(pk=pk, owner=user).first() if model and isinstance(pk, int) else None


def get_conn(kind, user, pk):
    conn = find_conn(kind, user, pk)
    if conn is None:
        raise BadInput(NOT_FOUND, code="not_found", status=404)
    return conn


def shown_error(user, conn):
    return conn.last_error if is_admin(user) else creds.public_error(conn.last_error)


def rows(user):
    out = []
    for kind, model in MODELS.items():
        for c in model.objects.filter(owner=user):
            if kind == "bing" and not c.secret:
                continue
            row = {"id": c.pk, "kind": kind, "type": c.kind, "needs_reconnect": not c.live, "name": c.name, "created": c.created, "last_ok": c.last_ok,
                   "last_error": shown_error(user, c), "sites": sorted(c.sites.values_list("domain", flat=True))}
            if kind == "google":
                row["client_email"] = c.client_email
            out.append(row)
    return out


def save_google(user, raw, name=""):
    if not is_admin(user):
        raise BadInput(NOT_FOUND, code="not_found", status=404)
    if not raw.strip():
        raise BadInput("Choose the key file or paste its contents.")
    try:
        info = service.parse_service_account(raw)
    except service.BadKey as e:
        raise BadInput(str(e)) from None
    conn = (GoogleConnection.objects.filter(owner=user, kind=GoogleConnection.KEY).first()
            or GoogleConnection(owner=user))
    conn.client_email = info["client_email"][:254]
    conn.secret = encrypt(json.dumps(info))
    conn.last_error = ""
    if name:
        conn.name = name[:80]
    conn.save()
    creds.forget(conn.pk)
    return conn


class BingRefused(BadInput):
    pass


def bing_of(user):
    return BingConnection.objects.filter(owner=user).exclude(secret="").first()


def _bing_key(key):
    key = key.strip()
    if not key:
        raise BadInput("Enter your Bing API key.")
    if len(key) > 200 or any(c.isspace() for c in key):
        raise BadInput("That does not look like a Bing API key.")
    return key


# checked first, a working connection stays
@sensitive_variables()
def _check_bing(old, token=None, key=None):
    urls, said = service.unsaved_bing_sites(token, key)
    if urls is None:
        kept = f" Your earlier {'key' if old.kind == BingConnection.KEY else 'connection'} is still in use." if old and old.live else ""
        raise BingRefused(said + kept)
    seen = service.by_host(urls)
    mine = {s.domain: s.bing_site_url for s in Site.objects.filter(bing_conn=old).exclude(bing_site_url="")} if old else {}
    lost = [d for d, url in mine.items() if d not in seen and service.host(url) not in seen]
    if lost and len(lost) == len(mine):
        raise BingRefused(f"This Bing {'account' if token else 'key'} can't see {service.names(lost)}, so nothing was "
                          "changed. To switch accounts, disconnect Bing first.")
    return urls, lost


@sensitive_variables()
def save_bing(user, key, name=""):
    key, old = _bing_key(key), bing_of(user)
    if old:
        _check_bing(old, key=key)
    return _save_bing(user, key, BingConnection.KEY, name)


@sensitive_variables()
def connect_bing(user, key="", refresh="", access=""):
    key, old = key if refresh else _bing_key(key), bing_of(user)
    urls, lost = _check_bing(old, access, None) if refresh else _check_bing(old, None, key)
    conn = _save_bing(user, refresh or key, BingConnection.OAUTH if refresh else BingConnection.KEY)
    service.mark(conn)
    again = set(service.move_bing_addresses(conn, urls))
    if old and (old.last_error or not old.live):
        again |= set(Site.objects.filter(bing_conn=conn, active=True).exclude(bing_site_url="")
                     .values_list("domain", flat=True))
    found = find(user, urls)
    again -= {*lost, *found["linked"], *found["created"]}
    if again:
        service.start_bing(sorted(again))
    notes = list(found["errors"])
    if lost:
        notes.append(f"This {'account' if refresh else 'key'} can't see {service.names(lost)}. "
                     f"{'Its' if len(lost) == 1 else 'Their'} Bing numbers will stop updating.")
    if found["taken"]:
        one = len(found["taken"]) == 1
        notes.append(f"{service.names(found['taken'])} {'was' if one else 'were'} not added, because someone else "
                     f"already added {'it' if one else 'them'}.")
    if not urls:
        notes.append("Bing has no verified sites for you yet. Verify one in Bing Webmaster Tools, then connect again.")
    return {"connection": conn, "sites": len(urls), "added": found["created"], "linked": found["linked"], "notes": notes}


@sensitive_variables()
def _save_bing(user, secret, kind, name=""):
    with transaction.atomic():
        # two tabs, one connection
        get_user_model().objects.select_for_update().get(pk=user.pk)
        conn = BingConnection.objects.filter(owner=user).first() or BingConnection(owner=user)
        conn.secret, conn.kind = encrypt(secret), kind
        conn.last_error, conn.needs_reconnect = "", False
        if name:
            conn.name = name[:80]
        conn.save()
    creds.forget_bing(conn.pk)
    return conn


def test(kind, user, pk):
    conn = get_conn(kind, user, pk)
    if not conn.live:
        return False, creds.RECONNECT if kind == "google" else creds.BING_RECONNECT
    try:
        decrypt(conn.secret)
    except CryptoError as e:
        return False, str(e)
    return (service.test_google if kind == "google" else service.test_bing)(conn)


def delete(kind, user, pk):
    conn = get_conn(kind, user, pk)
    if kind == "google" and conn.kind == GoogleConnection.OAUTH:
        return disconnect(conn)
    (creds.forget if kind == "google" else creds.forget_bing)(conn.pk)
    if kind == "bing" and Site.all_objects.filter(bing_conn=conn, google_conn__isnull=True).exists():
        # keeps their sites theirs
        Site.all_objects.filter(bing_conn=conn).update(bing_site_url="")
        conn.secret, conn.last_error, conn.needs_reconnect = "", "", False
        conn.save()
        return True
    conn.delete()
    return True


def disconnect(conn):
    creds.forget(conn.pk)
    token = oauth.token_of(conn)
    ended = oauth.revoke_token(token) if token else not conn.secret
    conn.secret = ""
    if Site.all_objects.filter(google_conn=conn).exists():
        # keeps their sites theirs
        conn.scopes, conn.last_error, conn.needs_reconnect = "", "", True
        conn.save()
    else:
        conn.delete()
    return ended


def google_sites(user, pk):
    conn = get_conn("google", user, pk)
    if not conn.live:
        raise BadInput(creds.RECONNECT)
    analytics = conn.has_scope(oauth.ANALYTICS)
    props, _, ga4_props, errors = service.scan(conn.pk, analytics=analytics)
    conn.refresh_from_db()
    if not conn.live:
        raise BadInput(creds.RECONNECT)
    return conn, props, ga4_props, errors


def google_properties(user, pk):
    conn = get_conn("google", user, pk)
    if not conn.live:
        raise BadInput(creds.RECONNECT, code="reconnect", status=409)
    out = service.properties(conn)
    conn.refresh_from_db()
    if not conn.live:
        raise BadInput(creds.RECONNECT, code="reconnect", status=409)
    return conn, out


def set_properties(user, site, pk, google, analytics):
    conn, found = google_properties(user, pk)
    search = {p["id"]: p for p in found["search_console"]}
    known = {p["id"] for p in found["analytics"]}
    if conn.pk != site.google_conn_id:
        # the new account must see both
        google = site.gsc_property if google is None else google
        analytics = site.ga4_property if analytics is None else analytics
    same = conn.pk == site.google_conn_id
    if google is not None and not (same and google == site.gsc_property):
        if google not in search:
            raise BadInput("Pick a Search Console property from the list.")
        if search[google]["domain"] != site.domain:
            raise BadInput(f"That property is not for {site.domain}.")
    if analytics and not (same and analytics == site.ga4_property) and analytics not in known:
        raise BadInput("Pick an Analytics property from the list.")
    return service.use_properties(site, conn, google, analytics)


def add_google_sites(user, conn, domains, props, ga4_props, team=None):
    # the owner holds team sites
    team = None if team is None else teams.team_to_add(user, team)
    with transaction.atomic():
        out = service.add_picked(user, conn, domains, props, ga4_props)
        for site in Site.objects.filter(domain__in=out["added"]) if team else ():
            teams.share_site(user, site, team)
    if not any(out.values()):
        raise BadInput("Tick at least one site.")
    if out["added"] or out["linked"]:
        service.start_backfill(out["added"] + out["linked"])
    if out["analytics"]:
        service.start_analytics(out["analytics"])
    return out


def find(user, bing_urls=None):
    result = service.find_sites(user, bing_urls)
    if not user.is_superuser:
        result.pop("trashed", None)
    if result["created"]:
        service.start_backfill(result["created"])
    if result["linked"]:
        service.start_bing(result["linked"])
    return result


def attach(user):
    if not is_admin(user):
        raise BadInput(NOT_FOUND, code="not_found", status=404)
    return service.attach_server_sites(user)

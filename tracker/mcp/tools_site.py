from ..ai import api as ai_api
from ..analytics.opps.common import ACTION_KINDS
from ..api import crud, indexing, opps_action, tracking
from ..api import overview as ov
from ..notify import api as notify
from ..registry import SOURCES
from ..share import api as share
from .tools import A, B, DOMAIN, E, I, NOTE_FIELDS, S, T, ToolError, _note_body, _note_out, _site, call

TOOLS = {}
MAX_NOTES = 100
MAX_URLS = 20
ACTION_STATUSES = ("done", "dismissed")
MODES = ("all", "custom", "none")
ALERT_FLAGS = {"enabled": B("Turn drop alerts on or off for this site."),
               "site_clicks": B("Alert when whole-site clicks drop."),
               "priority_groups": B("Alert when a priority content group drops."),
               "priority_clusters": B("Alert when a priority topic cluster drops."),
               "tracked_keywords": B("Alert when tracked keywords drop.")}
ALERT_LIMITS = {"drop_pct": I("Drop that fires an alert, 5 to 95 (percent)."),
                "min_clicks": I("Smallest click count worth an alert, 1 to 100000."),
                "position_drop": I("Position drop that fires an alert, 1 to 50."),
                "min_impressions": I("Impressions a keyword needs the week before, 1 to 1000000.")}
PICKS = {"anyOf": [{"type": "boolean"}, {"type": "array", "items": {"type": "integer"}}]}


def _given(a, keys):
    return {k: a[k] for k in keys if k in a}


def _some(data):
    if not data:
        raise ToolError("Send at least one field to change.")
    return data


def _notes(request, a):
    site = _site(request, a["domain"])
    items = []
    for n in a["notes"]:
        if isinstance(n, dict):
            extra = sorted(set(n) - set(NOTE_FIELDS))
            if extra:
                raise ToolError(f"Unknown note field {extra[0]}.")
            n = _note_body(n)
        items.append(n)
    body = call(request, tracking.notes_batch, "POST", data={"items": items}, domain=site.domain)
    return {"notes": [_note_out(i) for i in body["items"]]}


def _reorder(kind):
    def fn(request, a):
        site = _site(request, a["domain"])
        call(request, crud.rule_order, "POST", data={"ids": a["ids"]}, domain=site.domain, kind=kind)
        return {"reordered": True}

    return fn


def update_brand(request, a):
    site = _site(request, a["domain"])
    data = _some(_given(a, ("brand_keywords", "brand_regex")))
    return call(request, crud.brand, "PUT", data=data, domain=site.domain)


def _filter_scope(request, a):
    return {"site": _site(request, a["domain"]).domain} if a.get("domain") else {}


def create_saved_filter(request, a):
    data = {"name": a["name"], "filters": a["filters"], **_filter_scope(request, a), **_given(a, ("source",))}
    return {"item": call(request, crud.saved_filters, "POST", data=data)["item"]}


def update_saved_filter(request, a):
    data = _given(a, ("name", "filters", "source"))
    if a.get("all_sites") and a.get("domain"):
        raise ToolError("Send domain or all_sites, not both.")
    data.update(_filter_scope(request, a))
    if a.get("all_sites"):
        data["site"] = None
    _some(data)
    return {"item": call(request, crud.saved_filter, "PATCH", data=data, pk=a["id"])["item"]}


def delete_saved_filter(request, a):
    call(request, crud.saved_filter, "DELETE", pk=a["id"])
    return {"deleted": True}


def update_tracking_settings(request, a):
    site = _site(request, a["domain"])
    return call(request, tracking.settings_view, "PUT", data={"window_days": a["window_days"]}, domain=site.domain)


def inspect_urls(request, a):
    site = _site(request, a["domain"])
    if not a["urls"]:
        raise ToolError("Send at least one url.")
    if len(a["urls"]) > MAX_URLS:
        raise ToolError(f"Send {MAX_URLS} urls or fewer.")
    results, errors = [], []
    for url in a["urls"]:
        try:
            results.append({"url": url, "row": call(request, indexing.inspect_now, "POST", data={"url": url},
                                                    domain=site.domain)["row"]})
        except ToolError as e:
            errors.append(str(e))
            results.append({"url": url, "error": str(e)})
    if len(errors) == len(results):
        raise ToolError(errors[0])
    return {"results": results}


def update_indexing_settings(request, a):
    site = _site(request, a["domain"])
    data = _some(_given(a, ("enabled", "daily_limit", "max_pages")))
    return call(request, indexing.settings_view, "PUT", data=data, domain=site.domain)


def add_sitemap(request, a):
    site = _site(request, a["domain"])
    return call(request, indexing.sitemaps, "POST", data={"urls": a["urls"]}, domain=site.domain)


def update_sitemap(request, a):
    site = _site(request, a["domain"])
    return call(request, indexing.sitemap, "PATCH", data={"selected": a["selected"]}, domain=site.domain, pk=a["id"])


def delete_sitemap(request, a):
    site = _site(request, a["domain"])
    return call(request, indexing.sitemap, "DELETE", domain=site.domain, pk=a["id"])


def validate_sitemap(request, a):
    site = _site(request, a["domain"])
    return call(request, indexing.validate, "POST", data={"urls": a["urls"]}, domain=site.domain)


def refresh_sitemaps(request, a):
    site = _site(request, a["domain"])
    return call(request, indexing.refresh, "POST", domain=site.domain)


def add_action_item(request, a):
    site = _site(request, a["domain"])
    data = {"kind": a["kind"], "key": a["key"], "status": a["status"], **_given(a, ("note",))}
    return {"item": call(request, opps_action.items, "POST", data=data, domain=site.domain)["item"]}


def update_action_item(request, a):
    site = _site(request, a["domain"])
    data = _some(_given(a, ("status", "note")))
    return {"item": call(request, opps_action.item, "PATCH", data=data, domain=site.domain, pk=a["id"])["item"]}


def delete_action_item(request, a):
    site = _site(request, a["domain"])
    call(request, opps_action.item, "DELETE", domain=site.domain, pk=a["id"])
    return {"deleted": True}


def update_alert_settings(request, a):
    site = _site(request, a["domain"])
    data = _some(_given(a, (*ALERT_FLAGS, *ALERT_LIMITS)))
    return call(request, notify.alert_settings, "PUT", data=data, domain=site.domain)


def run_alert_check(request, a):
    site = _site(request, a["domain"])
    return call(request, notify.alert_check, "POST", domain=site.domain)


def update_email_prefs(request, a):
    data = _some(_given(a, ("mode", "weekly_indexing", "drop_alerts", "page_changes", "site_checks", "tasks", "email")))
    out = call(request, notify.email_prefs, "PUT", data=data)
    out.pop("users", None)
    return out


def send_test_email(request, a):
    return call(request, notify.email_test, "POST")


def create_share_link(request, a):
    site = _site(request, a["domain"])
    return call(request, share.link, "POST", data=_given(a, ("params",)), domain=site.domain)


def delete_share_link(request, a):
    site = _site(request, a["domain"])
    return call(request, share.link, "DELETE", domain=site.domain)


def apply_ai_run(request, a):
    site = _site(request, a["domain"])
    picks = _given(a, ("brand", "regex", "summary", "clusters", "groups"))
    body = call(request, ai_api.apply, "POST", data=picks, domain=site.domain, pk=a["run_id"])
    run = body["run"]
    return {"applied": body["applied"], "run": {k: run.get(k) for k in ("id", "kind", "status", "applied")}}


def run_quick_setup(request, a):
    site = _site(request, a["domain"])
    return call(request, ai_api.quick_setup, "POST", domain=site.domain)


def set_up_all_sites(request, a):
    if a["action"] == "ai":
        if not a.get("domains"):
            raise ToolError("Send domains to set up with AI.")
        return call(request, ai_api.setup_ai, "POST", data={"domains": a["domains"]})
    if not a.get("sites"):
        raise ToolError("Send sites with the picks to apply.")
    return call(request, ai_api.setup_apply, "POST", data={"sites": a["sites"]})


def update_portfolio(request, a):
    data = _some(_given(a, ("name", "color", "shared")))
    return {"item": call(request, ov.portfolio, "PATCH", data=data, pk=a["portfolio_id"])["item"]}


def update_migration(request, a):
    data = _given(a, ("name", "shared"))
    data.update({k: a[v] for k, v in (("from", "from_domain"), ("to", "to_domain")) if v in a})
    _some(data)
    return {"item": call(request, ov.migration, "PATCH", data=data, pk=a["migration_id"])["item"]}


def set_site_preferences(request, a):
    site = _site(request, a["domain"])
    data = _some(_given(a, ("favourite", "hidden")))
    return call(request, ov.prefs, "PUT", data=data, domain=site.domain)


NOTE_ITEM = {"type": "object", "properties": NOTE_FIELDS, "required": ["date", "title"]}
FILTER_LIST = A("Filters to save, for example query:contains:trail or page:contains:/blog/. At least one.")
SOURCE = E("Which tab the filters are for.", SOURCES)
URLS = A("Full sitemap addresses on the site's domain.")
IDS = A("Ids in the order you want, first one on top. Ids left out keep their order after these.",
        {"type": "integer"})

TOOLS.update({
    "create_notes": T(
        f"Add up to {MAX_NOTES} notes to the site's chart in one call. Each note takes the same fields as "
        "create_note. All are added or none.",
        {"domain": DOMAIN, "notes": A("Notes to add.", NOTE_ITEM)}, _notes, required=("domain", "notes"), write=True),
    "reorder_sections": T("Set the order of a site's sections.", {"domain": DOMAIN, "ids": IDS},
                          _reorder("groups"), required=("domain", "ids"), write=True),
    "reorder_topics": T("Set the order of a site's topics.", {"domain": DOMAIN, "ids": IDS},
                        _reorder("clusters"), required=("domain", "ids"), write=True),
    "update_brand": T(
        "Change a site's branded keywords and brand pattern (a regular expression). Send only what changes.",
        {"domain": DOMAIN, "brand_keywords": A("Branded keywords. Replaces the list."),
         "brand_regex": S("Brand pattern, a regular expression up to 300 characters. Empty text clears it.")},
        update_brand, write=True),
    "create_saved_filter": T(
        "Save a set of filters under a name. Leave domain out to make it available on every site.",
        {"name": S("Name, up to 80 characters."), "filters": FILTER_LIST, "source": SOURCE,
         "domain": S("Site domain to save it for. Leave out for all sites.")},
        create_saved_filter, required=("name", "filters"), write=True),
    "update_saved_filter": T(
        "Change a saved filter. Send only the fields to change.",
        {"id": I("Saved filter id."), "name": S("New name, up to 80 characters."), "filters": FILTER_LIST,
         "source": SOURCE, "domain": S("Site domain to save it for."),
         "all_sites": B("Make it available on every site instead.")},
        update_saved_filter, required=("id",), write=True),
    "delete_saved_filter": T("Delete a saved filter.", {"id": I("Saved filter id.")}, delete_saved_filter,
                             required=("id",), write=True, destructive=True),
    "update_tracking_settings": T(
        "Set how many days before and after a change the site's tracking compares.",
        {"domain": DOMAIN, "window_days": I("Days: 7, 14, 28, 42, 56 or 90.")}, update_tracking_settings,
        required=("domain", "window_days"), write=True),
    "inspect_urls": T(
        f"Check up to {MAX_URLS} tracked pages with Google URL Inspection now. Uses today's check quota. Index "
        "checks must be on for the site.",
        {"domain": DOMAIN, "urls": A("Full URLs of tracked pages.")}, inspect_urls, required=("domain", "urls"),
        write=True),
    "update_indexing_settings": T(
        "Change a site's index check settings. Send only what changes.",
        {"domain": DOMAIN, "enabled": B("Turn index checks on or off. Needs Google connected."),
         "daily_limit": I("Google checks a day, 1 to 2,000."), "max_pages": I("Pages to track, 1 to 5,000.")},
        update_indexing_settings, write=True),
    "add_sitemap": T("Add sitemaps to a site's index checks. Each one is fetched and checked first; if any fails "
                     "none are added.", {"domain": DOMAIN, "urls": URLS}, add_sitemap,
                     required=("domain", "urls"), write=True),
    "update_sitemap": T("Tick or untick a sitemap for index checks.",
                        {"domain": DOMAIN, "id": I("Sitemap id from list_sitemaps."),
                         "selected": B("Use this sitemap.")},
                        update_sitemap, required=("domain", "id", "selected"), write=True),
    "delete_sitemap": T("Remove a sitemap you added. Found sitemaps cannot be removed, only unticked.",
                        {"domain": DOMAIN, "id": I("Sitemap id from list_sitemaps.")}, delete_sitemap,
                        required=("domain", "id"), write=True, destructive=True),
    "validate_sitemap": T("Fetch sitemap addresses and say whether each is a working sitemap. Saves nothing.",
                          {"domain": DOMAIN, "urls": URLS}, validate_sitemap, required=("domain", "urls"),
                          write=True),
    "refresh_sitemaps": T("Re-read the site's selected sitemaps now and update the tracked pages.",
                          {"domain": DOMAIN}, refresh_sitemaps, write=True),
    "add_action_item": T(
        "Mark an Opportunities item as done or dismissed, with an optional note. Marking it again updates it.",
        {"domain": DOMAIN, "kind": E("Report the item came from.", ACTION_KINDS),
         "key": S("The key of the task, as the action plan gives it."),
         "status": E("done or dismissed.", ACTION_STATUSES), "note": S("Note, up to 2,000 characters.")},
        add_action_item, required=("domain", "kind", "key", "status"), write=True),
    "update_action_item": T("Change the status or note of an action item. Send only what changes.",
                            {"domain": DOMAIN, "id": I("Action item id."),
                             "status": E("done or dismissed.", ACTION_STATUSES),
                             "note": S("Note, up to 2,000 characters.")},
                            update_action_item, required=("domain", "id"), write=True),
    "delete_action_item": T("Delete an action item so the opportunity shows as open again.",
                            {"domain": DOMAIN, "id": I("Action item id.")}, delete_action_item,
                            required=("domain", "id"), write=True, destructive=True),
    "update_alert_settings": T(
        "Change your drop alert settings for a site. Send only what changes.",
        {"domain": DOMAIN, **ALERT_FLAGS, **ALERT_LIMITS}, update_alert_settings, write=True),
    "run_alert_check": T("Check a site for drops now using your alert settings. Alerts must be on.",
                         {"domain": DOMAIN}, run_alert_check, write=True),
    "update_email_prefs": T(
        "Change which emails you get and your email address. Send only what changes.",
        {"mode": E("all, custom or none.", MODES), "weekly_indexing": B("Weekly indexing report."),
         "drop_alerts": B("Drop alert emails."), "page_changes": B("Page change emails."),
         "site_checks": B("Emails when a watched site is down or back, or its certificate or domain runs out."),
         "tasks": B("Email when someone gives you a task."),
         "email": S("Your email address.")},
        update_email_prefs, required=(), write=True),
    "send_test_email": T("Send a test email to your own address. The server needs mail set up.", {},
                         send_test_email, required=(), write=True),
    "create_share_link": T(
        "Make a read-only public link to a site's report. It replaces any link the site already has.",
        {"domain": DOMAIN, "params": S("Report state as a query string, for example range=28d. Optional.")},
        create_share_link, write=True),
    "delete_share_link": T("Turn off a site's public link.", {"domain": DOMAIN}, delete_share_link, write=True,
                           destructive=True),
    "apply_ai_run": T(
        "Apply a finished AI or quick setup run to the site. Pick what to keep: true for all, false for none, or "
        "a list of suggestion numbers (counting from 0).",
        {"domain": DOMAIN, "run_id": I("Run id from run_quick_setup or list_ai_runs."),
         "brand": {**PICKS, "description": "Branded keywords to add."},
         "regex": B("Add the suggested brand pattern."), "summary": B("Save the brand summary."),
         "clusters": {**PICKS, "description": "Topic clusters to create."},
         "groups": {**PICKS, "description": "Content groups to create."}},
        apply_ai_run, required=("domain", "run_id"), write=True),
    "run_quick_setup": T(
        "Group with AI: build suggested branded keywords, topic clusters and content groups from the site's own "
        "data, without calling an AI service. Returns a run to review, then use apply_ai_run.",
        {"domain": DOMAIN}, run_quick_setup, write=True),
    "set_up_all_sites": T(
        "Set up many sites at once. action ai starts AI setup for domains; action apply adds chosen suggestions "
        "to sites.",
        {"action": E("ai or apply.", ("ai", "apply")), "domains": A("Sites to set up, for action ai."),
         "sites": {"type": "object", "description": "For action apply: domain to {brand, clusters, groups}, each "
                   "a list of suggestion names to add."}},
        set_up_all_sites, required=("action",), write=True),
    "update_portfolio": T(
        "Rename a portfolio, change its colour, or set whether others see it. Only the owner can. Sharing with "
        "users is share_portfolio.",
        {"portfolio_id": I("Portfolio id."), "name": S("Name, up to 60 characters."),
         "color": S("Colour like #3b6fe8."), "shared": B("Visible to other admins.")},
        update_portfolio, required=("portfolio_id",), write=True),
    "update_migration": T(
        "Change a site migration: name, the old or new site, or whether others see it. Only the owner can.",
        {"migration_id": I("Migration id."), "name": S("Name, up to 60 characters."),
         "from_domain": S("Old site."), "to_domain": S("New site."), "shared": B("Visible to other admins.")},
        update_migration, required=("migration_id",), write=True),
    "set_site_preferences": T(
        "Set your own preferences for a site: favourite, or hidden from your lists.",
        {"domain": DOMAIN, "favourite": B("Mark as a favourite."), "hidden": B("Hide from your site lists.")},
        set_site_preferences, write=True),
})

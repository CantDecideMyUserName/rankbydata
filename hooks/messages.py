from datetime import timedelta
from urllib.parse import urlencode

from django.urls import reverse

from tracker import setup_status
from tracker.notify import alerts, page_alerts, weekly
from tracker.notify.render import fmt_day, fmt_int, plural
from uptime import mails as site_mails

from .models import Channel

MAX_SITES = 10
MAX_LINES = 8
# what one webhook carries
MAX_ROWS = 100
OPEN = "Open in Rank by Data"


def address(name, domain=None, **query):
    base = setup_status.base_url()
    if not base:
        return ""
    path = reverse(f"dash:{name}", args=[domain] if domain else [])
    return base + path + (f"?{urlencode(query, safe=':')}" if query else "")


def _social(site):
    return {"platform": site.platform} if site.platform else {}


def _by_site(rows, key):
    out = {}
    for row in rows:
        out.setdefault(key(row), []).append(row)
    return out


def _board(ev):
    base = setup_status.base_url()
    query = alerts.board_path(ev).partition("?")[2]
    return f"{base}{reverse('dash:performance', args=[ev.site.domain])}?{query}" if base else ""


def _drop_text(ev):
    before, after, pct = fmt_int(ev.before), fmt_int(ev.after), f"{abs(round(ev.change_pct or 0))}%"
    if ev.metric == "position":
        return f"position {ev.before:.1f} to {ev.after:.1f}"
    if ev.metric == "impressions":
        return f"no impressions this week, {before} the week before"
    return f"clicks {before} to {after}, down {pct}"


def _drop_label(ev):
    return {"site": "Whole site", "group": f"{ev.label} section", "cluster": f"{ev.label} topic"}.get(ev.kind, ev.label)


def _window(ev):
    start, end = ev.window_start, ev.window_end
    before = start - timedelta(days=alerts.WEEK), start - timedelta(days=1)
    return {"start": start.isoformat(), "end": end.isoformat(), "previous_start": before[0].isoformat(),
            "previous_end": before[1].isoformat()}


def _drops_when(ev):
    start, end = ev.window_start, ev.window_end
    return (f"{fmt_day(start)} to {fmt_day(end)}, against {fmt_day(start - timedelta(days=alerts.WEEK))} "
            f"to {fmt_day(start - timedelta(days=1))}")


def drops(events):
    sites = []
    for site, evs in _by_site(alerts._sort(events), lambda e: e.site).items():
        sites.append({"domain": site.domain, "link": address("alerts", site.domain), "when": _drops_when(evs[0]),
                      **({"name": site.label} if site.platform else {}),
                      "lines": [{"label": _drop_label(e), "text": _drop_text(e), "link": _board(e)}
                                for e in evs[:MAX_LINES]], "count": len(evs)})
    link = sites[0]["link"] if len(sites) == 1 else address("alerts_all")
    return {"title": alerts.subject_for(events), "link": link, "sites": sites}


def _amount(ev, value):
    return value if ev.metric == "position" or value is None else round(value)


def drops_data(site, events):
    evs = alerts._sort(events)
    rows = [{"on": e.kind, "label": e.label, "metric": e.metric, "before": _amount(e, e.before),
             "after": _amount(e, e.after),
             "change_pct": e.change_pct, "text": alerts.sentence(e), "link": _board(e)} for e in evs[:MAX_ROWS]]
    return {"title": alerts.subject_for(evs), "link": address("alerts", site.domain),
            "data": {"site": {"domain": site.domain, "name": site.name, **_social(site)}, "window": _window(evs[0]),
                     "total": len(evs), "drops": rows}}


def _page_rows(setting, alert):
    changes, alone, _, why, _ = page_alerts.still(setting, alert)
    alone.sort(key=lambda x: (-len(x[1]), x[0].url))
    d, rows = alert.site.domain, []
    if why:
        rows.append({"label": d, "url": f"https://{d}/", "text": why, "severity": "critical", "pages": 0,
                     "broken_links": 0, "competitor": "", "link": address("competitors", d)})
    for e in page_alerts.entries(changes):
        c = e["change"]
        label = page_alerts.together(c, e["pages"]) if e["pages"] > 1 else page_alerts._name(c)
        rows.append({"label": label if alert.own else f"{c.competitor.domain}{label if label[:1] == '/' else ' ' + label}",
                     "url": c.page.url, "text": page_alerts.sentence(c), "severity": c.severity,
                     "pages": e["pages"], "broken_links": e["broken"] if alert.own else 0,
                     "competitor": "" if alert.own else c.competitor.domain,
                     "link": address("competitors", d, change=c.pk)})
    broken = [{**page_alerts._link_row(t, on), "url": t.url, "severity": "", "pages": 1, "broken_links": 1,
               "competitor": "", "link": address("links", d)} for t, on in alone[:MAX_ROWS]]
    return rows, broken, len(alone)


def pages(setting, alert):
    rows, broken, links = _page_rows(setting, alert)
    if not rows and not broken:
        return None
    lines = [{"label": r["label"], "link": r["link"],
              "text": r["text"] + (f", {plural(r['broken_links'], 'broken link')}" if r["broken_links"] else "")}
             for r in rows]
    lines += [{"label": r["label"], "link": r["link"], "text": f"broken link, {r['text'][:1].lower()}{r['text'][1:]}"}
              for r in broken]
    d = alert.site.domain
    when = alert.run.finished if alert.run and alert.run.finished else alert.created
    site = {"domain": d, "link": address("alerts", d), "when": f"Checked {fmt_day(when, year=True)}",
            "lines": lines[:MAX_LINES], "count": len(rows) + links}
    return {"title": alert.title, "link": address("competitors" if rows else "links", d), "sites": [site]}


def pages_data(setting, alert):
    rows, broken, links = _page_rows(setting, alert)
    if not rows and not broken:
        return None
    keep = ("url", "text", "severity", "pages", "broken_links", "competitor", "link")
    when = alert.run.finished if alert.run and alert.run.finished else alert.created
    return {"title": alert.title, "link": address("alerts", alert.site.domain),
            "data": {"site": {"domain": alert.site.domain, "name": alert.site.name}, "checked": when.isoformat(),
                     "total": len(rows), "changes": [{k: r[k] for k in keep} for r in rows[:MAX_ROWS]],
                     "broken_links_total": links,
                     "broken_links": [{"url": r["url"], "text": r["text"], "link": r["link"]} for r in broken]}}


def _index_lines(d):
    change = d.get("indexed_change") or 0
    link = address("indexing", d["domain"])
    if d.get("total"):
        state = f"{fmt_int(d['indexed'])} of {fmt_int(d['total'])} pages, {d['index_pct']}%"
        state += f", {change:+,} this week" if change else ", no change this week"
    else:
        state = "no page checked yet"
    lines = [{"label": "Indexed", "text": state, "link": link}]
    for kind, title in weekly.SECTIONS:
        items, total = d.get(kind) or [], d.get(f"{kind}_total") or 0
        if total:
            first = page_alerts._short(page_alerts._path(items[0]["url"]), 90) if items else ""
            more = f" and {fmt_int(total - 1)} more" if total > 1 and first else ""
            lines.append({"label": title, "text": f"{plural(total, 'page')}: {first}{more}", "link": link})
    return lines


def week(digests):
    sites = [{"domain": d["domain"], "link": address("indexing", d["domain"]), "when": "", "lines": (lines := _index_lines(d)),
              "count": len(lines)} for d in digests]
    link = sites[0]["link"] if len(sites) == 1 else address("sites")
    return {"title": weekly.subject_for(digests), "link": link, "sites": sites}


def week_data(d, start, end):
    lists = {}
    for kind, _ in weekly.SECTIONS:
        lists[kind] = [{k: v for k, v in item.items() if k != "label"} for item in d.get(kind) or []]
        lists[f"{kind}_total"] = d.get(f"{kind}_total") or 0
    return {"title": weekly.subject_for([d]), "link": address("indexing", d["domain"]),
            "data": {"site": {"domain": d["domain"], "name": d.get("name") or d["domain"]},
                     "week": {"start": start.isoformat(), "end": end.isoformat()}, "indexed": d.get("indexed"),
                     "checked": d.get("total"), "indexed_pct": d.get("index_pct"),
                     "indexed_change": d.get("indexed_change"), **lists}}


def site_check(event, part, now):
    d = event.site.domain
    link, when, text = address("alerts", d), "", f"last day {fmt_day(event.expires, year=True)}"
    if event.kind == event.DOWN:
        text = f"answers again, {site_mails.lasted(event.start, event.end)} after the first bad check" if part == "end" else event.reason
        when = f"{'Answered again' if part == 'end' else 'First bad check'} at {site_mails.clock(event.end or event.start)}"
    site = {"domain": d, "link": link, "when": when, "lines": [{"label": d, "text": text, "link": link}], "count": 1}
    return {"title": site_mails.title(event, part, now), "link": link, "sites": [site]}


def site_check_data(event, part, now):
    iso = lambda at: at.isoformat() if at else None  # noqa: E731
    kind = {event.CERT: "certificate", event.DOMAIN: "domain"}.get(event.kind) or ("back" if part == "end" else "down")
    return {"title": site_mails.title(event, part, now), "link": address("alerts", event.site.domain),
            "data": {"site": {"domain": event.site.domain, "name": event.site.name}, "what": kind, "reason": event.reason,
                     "first_bad_check": iso(event.start) if event.kind == event.DOWN else None, "answered_again": iso(event.end),
                     "runs_out": iso(event.expires)}}


def test(channel, domain=""):
    link = address("account_channels")
    title = "Test from Rank by Data"
    if channel.kind == Channel.WEBHOOK:
        return {"title": title, "link": link, "data": {"site": {"domain": domain, "name": domain} if domain else None}}
    labels = dict(Channel.ALERTS)
    gets = ", ".join(labels[a] for a, _ in Channel.ALERTS if a in channel.alerts)
    lines = [{"label": "This address works", "text": f"{gets} will arrive here", "link": link}]
    return {"title": title, "link": link, "sites": [{"domain": "", "link": "", "when": "", "lines": lines, "count": 1}]}

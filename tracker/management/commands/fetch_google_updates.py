import json
import logging
import re
from datetime import date, datetime, timezone
from pathlib import Path

import requests
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, transaction

from tracker.models import GoogleUpdate

FEED = "https://status.search.google.com/incidents.json"
BASE = "https://status.search.google.com/"
AGENT = "RankByData/1.0"
TIMEOUT = 20
SEED = Path(__file__).resolve().parents[2] / "data" / "google_updates.json"
FIELDS = ("name", "kind", "start", "end", "url", "description")
_LINK = re.compile(r"\s*<https?://[^>\s]*>")
MONTHS = ("january february march april may june july august september october november december").split()
_DATE = re.compile(rf"\bon ({'|'.join(MONTHS)}) (\d{{1,2}}), (\d{{4}})", re.I)
_AHEAD = re.compile(r"\bpre-?announc|\bin advance\b|\bupcoming\b|\b(?:scheduled|planned|due|set) (?:to|for)\b|"
                    r"\bwill (?:now )?(?:be releas|be launch|be roll|releas|launch|start|begin|roll)|"
                    r"\bto be released\b|\bnext (?:week|month|year)\b|\bin the coming\b", re.I)
_BEGAN = re.compile(r"^\W*(?:today,? )?(?:we(?:'ve| have)? )?(?:just |now )?"
                    r"(?:released|launched|started|began|begun|rolled out)\b|"
                    r"\b(?:has|have) (?:now )?(?:begun|started|launched|been released)\b|\bwas released\b|"
                    r"\brollout (?:started|began)\b", re.I)
_NOW = re.compile(r"^\W*(?:today,? )?(?:we(?:'re| are) )?(?:now )?(?:releasing|launching|starting|rolling out)\b|"
                  r"\b(?:is|are) (?:now )?(?:rolling out|live|under ?way)\b", re.I)
_OFF = re.compile(r"\b(?:cancell?ed|postponed|delayed|on hold|called off|withdrawn)\b|\bdecided not to\b|"
                  r"\bwill not be\b|\bwon't\b|\bno longer\b", re.I)
_DONE = re.compile(r"\brollout (?:was|is|has been) complete", re.I)
log = logging.getLogger(__name__)


def classify(name):
    low = name.lower()
    if "core update" in low:
        return "core"
    if "spam update" in low:
        return "spam"
    return "other"


def utc_day(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(_text(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).date()
    except (ValueError, OverflowError):
        return None


def _text(value):
    return value if isinstance(value, str) else ""


def clean_text(text):
    return " ".join(_LINK.sub("", _text(text)).split())


def _posts(inc):
    # oldest first
    rows = inc.get("updates")
    rows = rows if isinstance(rows, list) and rows else [inc.get("most_recent_update")]
    rows = [r for r in rows if isinstance(r, dict)]
    return sorted(rows, key=lambda r: _text(r.get("when")))


def _began(text):
    return not _OFF.search(text) and bool(_BEGAN.search(text) or (_NOW.search(text) and not _AHEAD.search(text)))


def _ahead(text):
    return bool(_AHEAD.search(text) or _OFF.search(text)) and not _began(text) and not _DONE.search(text)


def _said_day(text, lo, hi):
    m = _DATE.search(text)
    if not m:
        return None
    try:
        d = date(int(m[3]), MONTHS.index(m[1].lower()) + 1, int(m[2]))
    except ValueError:
        return None
    return d if lo <= d <= hi else None


def started_on(inc, today=None):
    begin = utc_day(inc.get("begin"))
    today = today or datetime.now(timezone.utc).date()
    if begin is None or begin > today:
        return None
    posts = [(_text(p.get("text")).replace("\u2019", "'"), utc_day(p.get("when")), _text(p.get("status")))
             for p in _posts(inc)]
    if not any(_ahead(t) for t, _, _ in posts):
        return begin
    # begin is the notice's date
    later = [(t, max(w or begin, begin)) for t, w, s in posts
             if not _ahead(t) and s != "AVAILABLE" and not _DONE.search(t)]
    for text, when in later:
        if _began(text):
            return _said_day(text, begin, when) or when
    if any(_OFF.search(t) for t, _, _ in posts) and not any(_DONE.search(t) for t, _, _ in posts):
        return None
    if inc.get("end") or any(s == "AVAILABLE" or _DONE.search(t) for t, _, s in posts):
        return later[0][1] if later else begin
    return None


def _ranking(data):
    for inc in data if isinstance(data, list) else []:
        if not isinstance(inc, dict) or inc.get("service_name") != "Ranking":
            continue
        ext = inc.get("id")
        ext = str(ext).strip() if isinstance(ext, (str, int)) and not isinstance(ext, bool) else ""
        if ext and utc_day(inc.get("begin")) is not None:
            yield ext[:64], inc


def not_started(data):
    return [ext for ext, inc in _ranking(data) if started_on(inc) is None]


def parse_feed(data):
    out = []
    for ext, inc in _ranking(data):
        name = " ".join(_text(inc.get("external_desc")).split())[:200]
        start = started_on(inc)
        if not name or start is None:
            continue
        uri = (_text(inc.get("uri")) or f"incidents/{ext}").lstrip("/")
        recent = inc.get("most_recent_update") or {}
        out.append({
            "external_id": ext, "name": name, "kind": classify(name), "start": start,
            "end": utc_day(inc.get("end")), "url": (BASE + uri)[:300],
            "description": clean_text(recent.get("text") if isinstance(recent, dict) else ""),
        })
    return out


def fetch_feed():
    r = requests.get(FEED, headers={"User-Agent": AGENT, "Accept": "application/json"}, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def _row(item):
    row = {k: item.get(k) for k in ("external_id", *FIELDS)}
    for k in ("start", "end"):
        if isinstance(row[k], str):
            row[k] = date.fromisoformat(row[k])
    row["description"] = row["description"] or ""
    row["url"] = row["url"] or ""
    return row


def upsert(rows, overwrite=True):
    new = updated = 0
    rows = [_row(r) for r in rows]
    have = {u.external_id: u for u in GoogleUpdate.objects.filter(external_id__in=[r["external_id"] for r in rows])}
    with transaction.atomic():
        for r in rows:
            obj = have.get(r["external_id"])
            if obj is None:
                have[r["external_id"]] = GoogleUpdate.objects.create(**r)
                new += 1
                continue
            changed = [f for f in FIELDS if getattr(obj, f) != r[f]]
            if overwrite and changed:
                for f in changed:
                    setattr(obj, f, r[f])
                obj.save()
                updated += 1
    return new, updated


def load_seed(path=SEED):
    with open(path, encoding="utf-8") as fh:
        return upsert(json.load(fh), overwrite=False)


def run(seed=False):
    new = updated = 0
    if seed or not GoogleUpdate.objects.exists():
        new += load_seed()[0]
    try:
        feed = fetch_feed()
        n, u = upsert(parse_feed(feed))
        # stored before Google released them
        GoogleUpdate.objects.filter(external_id__in=not_started(feed)).delete()
    except (requests.RequestException, ValueError, TypeError, DatabaseError) as e:
        raise CommandError(f"Google status feed failed: {e}") from e
    return new + n, updated + u


def fetch_safely(write=print):
    # never fails the daily sync
    try:
        new, updated = run()
    except Exception as e:  # noqa: BLE001
        log.warning("google updates failed: %s", e)
        write(f"google updates: failed ({e})")
        return False
    write(f"google updates: {new} new, {updated} updated")
    return True


class Command(BaseCommand):
    help = "Pull Google Search ranking updates from the Search Status Dashboard."

    def add_arguments(self, parser):
        parser.add_argument("--seed", action="store_true", help="Load tracker/data/google_updates.json first.")

    def handle(self, *args, **opts):
        new, updated = run(seed=opts["seed"])
        self.stdout.write(f"google updates: {new} new, {updated} updated")

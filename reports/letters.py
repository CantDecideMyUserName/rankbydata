from email.message import MIMEPart
from email.utils import formataddr, parseaddr

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.core.validators import validate_email
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.functional import cached_property

from tracker import setup_status
from tracker.notify import mail
from tracker.share import links

from . import content, design, files, logo
from . import words as W
from .common import LINKS
from .content import LABELS, label

LOGO, TOP, BARS, TALL = "logo", 5, 31, 64
LISTS = ("queries", "pages")
INK2 = "#3F434B"


def address():
    return parseaddr(settings.REPORTS_FROM_EMAIL or settings.DEFAULT_FROM_EMAIL or "reports@localhost")[1]


def _answer_to(user):
    try:
        validate_email(user.email or "")
    except Exception:  # noqa: BLE001
        return []
    return [user.email]


def _bars(chart):
    now = [v or 0 for v in chart["series"]["cur"]["clicks"]]
    size = -(-len(now) // BARS) or 1
    # whole groups, newest kept
    now = now[len(now) % size:]
    sums = [sum(now[i:i + size]) for i in range(0, len(now), size)]
    most = max([*sums, 1])
    return [max(1, round(TALL * v / most)) for v in sums]


class Letter:
    def __init__(self, link, subject="", message="", attach=True):
        self.link, self.site, self.message, self.attach = link, link.site, message, attach
        self.look = design.look_for(link.site)
        self.report = content.build(link)
        # anyone can rename their site
        name = self.site.domain if LINKS.search(self.site.name) and not self.site.platform else self.site.name
        self.subject = subject or f"{name}: search results, {W.span(self.report.range, True)}"

    @classmethod
    def of(cls, schedule, link, note=""):
        message = "\n\n".join(m for m in (note, schedule.message) if m)
        return cls(link, schedule.subject, message, schedule.attach)

    @property
    def sender(self):
        return formataddr((self.look.name if self.look.on else design.OURS, address()))

    @cached_property
    def paper(self):
        from . import pdf

        return files.name_of(self.site, self.report.range, "pdf", self.report.kind), pdf.make(self.report, self.look)

    @cached_property
    def picture(self):
        return self.look.logo() if self.look.on else None

    def _delta(self, metric, now, was):
        said, sign = W.delta(metric, now, was) if self.report.had else ("", 0)
        return {"said": said, "color": self.look.shades["--p"] if sign > 0 else INK2 if sign < 0 else "#70757F"}

    def _numbers(self):
        now, was = self.report.totals["cur"], self.report.totals.get("prev") or {}
        return [{"label": LABELS[m], "value": W.value(m, now.get(m)), **self._delta(m, now.get(m), was.get(m))}
                for m in self.report.shown]

    def _lists(self):
        out = []
        for part in self.report.parts:
            if part.key in LISTS:
                out.append({"title": f"Top {part.title.lower()}", "rows": [
                    {"name": label(r), "clicks": W.num(r["cur"].get("clicks")),
                     **self._delta("clicks", r["cur"].get("clicks"), (r.get("prev") or {}).get("clicks"))}
                    for r in part.rows[:TOP]]})
        return out

    def words(self, open_url, stop_url, test=False, src=f"cid:{LOGO}"):
        report, shades = self.report, self.look.shades
        ctx = {
            "subject": self.subject, "message": self.message, "test": test, "site": self.site, "look": self.look,
            "maker": self.look.name if self.look.on else design.OURS, "logo": src if self.look.logo_w else "",
            "dates": W.span(report.range, True), "before": W.span(report.compare) if report.had else "",
            "through": W.day(report.through), "numbers": self._numbers() if report.has_data else [],
            "bars": _bars(report.chart) if report.has_data and report.chart else [], "tall": TALL,
            "first": W.day(report.range["start"]), "last": W.day(report.range["end"]), "lists": self._lists(),
            "open_url": open_url, "stop_url": stop_url, "attach": self.attach, "main": shades["--p"],
            "soft": shades["--p200"], "button": shades["--b"], "on_button": shades["--on"],
        }
        return {"text": render_to_string("reports/email.txt", ctx).strip() + "\n",
                "html": render_to_string("reports/email.html", ctx)}

    def preview(self):
        # the page cannot open cid pictures
        picture = logo.as_url(self.picture) if self.picture else ""
        said = self.words("#", "#", src=picture)
        return {"subject": self.subject, "from": self.look.name if self.look.on else design.OURS, "html": said["html"]}

    def message_for(self, email, open_url, stop_url="", test=False, connection=None):
        said = self.words(open_url, stop_url, test)
        headers = {"Auto-Submitted": "auto-generated"}
        if stop_url:
            headers |= {"List-Unsubscribe": f"<{stop_url}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}
        msg = EmailMultiAlternatives(("Test: " if test else "") + self.subject, said["text"], self.sender, [email],
                                     connection=connection, headers=headers, reply_to=_answer_to(self.link.created_by))
        msg.attach_alternative(said["html"], "text/html")
        if self.picture:
            part = MIMEPart()
            part.set_content(self.picture, maintype="image", subtype="png", disposition="inline", cid=f"<{LOGO}>",
                             filename="logo.png")
            msg.attach(part)
        if self.attach:
            msg.attach(*self.paper, files.KINDS["pdf"])
        return msg

    def send(self, email, token, stop="", test=False, connection=None):
        if connection is None and not mail.configured():
            return {"sent": False, "note": "not_configured"}
        stop_url = setup_status.base_url() + reverse("rt:share_stop", args=[stop]) if stop else ""
        msg = self.message_for(email, links.url_for(token, ""), stop_url, test, connection)
        try:
            n = msg.send()
        except Exception as e:  # noqa: BLE001
            # class name only, messages can hold credentials
            return {"sent": False, "note": f"failed: {type(e).__name__}"}
        return {"sent": bool(n), "note": "" if n else "failed: nothing sent"}

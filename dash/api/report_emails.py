from django.http import JsonResponse
from django.urls import path

from accounts.ratelimit import too_many
from reports import holds, letters, schedules
from reports.common import READ_ONLY, edit_site
from reports.models import ReportSchedule
from tracker import setup_status
from tracker.access import can_edit
from tracker.api.common import BadInput, api, body, error, get_site
from tracker.models import ShareLink
from tracker.share import options


def _form(request, emails=True):
    data = body(request)
    try:
        return schedules.clean(data), schedules.clean_emails(data.get("emails", [])) if emails else []
    except ValueError as e:
        raise BadInput(str(e)) from None


def _one(request, site, pk):
    row = schedules.of_site(site).filter(pk=pk).first()
    if row is None:
        raise BadInput("Report not found.", code="not_found", status=404)
    if not can_edit(request.user, site):
        raise BadInput(READ_ONLY, code="read_only", status=403)
    return row


def _answer(row, status=200):
    return JsonResponse({"ok": True, "report": schedules.as_json(row, True)}, status=status)


def _need(emails):
    if not emails:
        raise BadInput("Add the email of at least one person.")


def _reach(form, user):
    if form["ask"] and not user.email:
        raise BadInput("Add an email address to your account first, so you can be asked.")


def _letter(request, site):
    form, _ = _form(request, emails=False)
    link = ShareLink(site=site, params=form["params"], created_by=request.user, prefix="draft")
    return letters.Letter(link, form["subject"], form["message"], form["attach"])


@api(("GET", "POST"))
def report_list(request, domain):
    if request.method == "GET":
        site = get_site(request.user, domain)
        edit = can_edit(request.user, site)
        return JsonResponse({
            "ok": True, "reports": [schedules.as_json(r, edit) for r in schedules.of_site(site)], "edit": edit,
            "sections": options.ready(site), "setup": setup_status.share(request.user),
            "mail": setup_status.email(request.user), "me": request.user.email, "days": schedules.DAYS,
            "ranges": schedules.RANGES, "compares": schedules.COMPARES, "whole": schedules.WHOLE})
    site = edit_site(request.user, domain)
    setup = setup_status.share(request.user)
    if not setup["ready"]:
        return error(503, "not_configured", setup["title"], setup=setup)
    form, emails = _form(request)
    _need(emails)
    _reach(form, request.user)
    if schedules.of_site(site).count() >= schedules.SCHEDULES_MOST:
        raise BadInput(f"Up to {schedules.SCHEDULES_MOST} reports for each site.")
    return _answer(schedules.save(ReportSchedule(site=site, created_by=request.user), form, emails), 201)


@api(("PATCH", "DELETE"))
def one_report(request, domain, pk):
    row = _one(request, get_site(request.user, domain), pk)
    if request.method == "DELETE":
        schedules.drop(row)
        return JsonResponse({"ok": True})
    form, emails = _form(request)
    _need(emails)
    _reach(form, row.created_by)
    return _answer(schedules.save(row, form, emails))


def may_send(request, row):
    for setup in (setup_status.share(request.user), setup_status.email(request.user)):
        if not setup["ready"]:
            raise BadInput(setup["title"], code="not_configured", status=503, extra={"setup": setup})
    if not row.on:
        raise BadInput("Turn this report on first.")
    if not row.readers.filter(stopped_at=None).exists():
        raise BadInput("Everyone on this report stopped the emails.")


@api(("POST",))
def answer(request, domain, pk):
    # look, send or skip
    row = _one(request, get_site(request.user, domain), pk)
    data, hold = body(request), holds.waiting(row)
    if hold is None or data.get("period") != hold.period.isoformat():
        raise BadInput("This report is not waiting any more.", code="answered", status=409)
    try:
        note = schedules.clean_note(data)
    except ValueError as e:
        raise BadInput(str(e)) from None
    do = data.get("do")
    if do == "look":
        link = schedules.link_of(row, holds.dates_of(hold))
        return JsonResponse({"ok": True, **letters.Letter.of(row, link, note).preview()})
    if do not in ("send", "skip"):
        raise BadInput("Pick send or skip.")
    if do == "send":
        may_send(request, row)
    if not schedules.answer(hold, do == "send", note):
        raise BadInput("This report is not waiting any more.", code="answered", status=409)
    return _answer(row)


@api(("POST",))
def preview(request, domain):
    return JsonResponse({"ok": True, **_letter(request, get_site(request.user, domain)).preview()})


@api(("POST",))
def test(request, domain):
    # only ever to the person asking
    site = edit_site(request.user, domain)
    for setup in (setup_status.share(request.user), setup_status.email(request.user)):
        if not setup["ready"]:
            return error(503, "not_configured", setup["title"], setup=setup)
    if not request.user.email:
        raise BadInput("Add your email address to your account first.")
    if too_many("report-test", request.user.pk, 10, 3600):
        raise BadInput("Up to 10 tests an hour. Try again later.", code="rate_limited", status=429)
    if schedules.full(site):
        raise BadInput("Today's limit for report emails is reached. Try again tomorrow.", code="rate_limited", status=429)
    letter = _letter(request, site)
    sent = letter.send(request.user.email, schedules.test_token(request.user, site, letter.link.params), test=True)
    if not sent["sent"]:
        return error(502, "not_sent", "The email could not be sent. Try again in a few minutes.")
    schedules.count(site)
    return JsonResponse({"ok": True, "to": request.user.email})


urlpatterns = [
    path("s/<str:domain>/report-emails/", report_list, name="report_emails"),
    path("s/<str:domain>/report-emails/preview/", preview, name="report_email_preview"),
    path("s/<str:domain>/report-emails/test/", test, name="report_email_test"),
    path("s/<str:domain>/report-emails/<int:pk>/", one_report, name="report_email"),
    path("s/<str:domain>/report-emails/<int:pk>/answer/", answer, name="report_email_answer"),
]

from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from . import design, schedules
from .models import ReportReader


# the secret in the link is the proof
@csrf_exempt
@require_http_methods(["GET", "HEAD", "POST"])
def stop(request, token):
    from tracker.share.api import protect
    from tracker.share.views import _gone

    reader = schedules.reader_of(token)
    if reader is None:
        return _gone(request)
    if request.method == "POST":
        # mail apps post here too
        reader.stopped_at = None if request.POST.get("again") else reader.stopped_at or timezone.now()
        ReportReader.objects.filter(pk=reader.pk).update(stopped_at=reader.stopped_at)
    look = design.look_for(reader.site)
    resp = render(request, "dash/report_stop.html", {
        "reader": reader, "site": reader.site, "client": look, "done": request.method == "POST",
        "picture": design.logo.as_url(look.logo()) if look.logo_w else ""})
    resp["Cache-Control"] = "private, no-store"
    return protect(resp, framed=False)

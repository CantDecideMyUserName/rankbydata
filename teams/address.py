from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from accounts.ratelimit import too_many
from tracker import setup_status
from tracker.access import is_admin
from tracker.notify import mail
from tracker.notify.render import render

from .models import TypedEmail, email_of

SALT = "teams.address"
DAYS = 7
DAY = 86400
A_DAY = 5
LATER = "Use the link sent to you earlier."
OLD = "This link has expired or belongs to another login. Save your email address again to get a new one."


# set by staff counts as confirmed
def changed(request, user):
    TypedEmail.objects.filter(user=user).delete()
    if user.email and not is_admin(request.user):
        user.typed_email = TypedEmail.objects.create(user=user, email=user.email)
        ask(request, user)


def waiting(user):
    return bool(user.email) and not email_of(user)


def ask(request, user):
    base = setup_status.base_url(request)
    if not base or not mail.configured() or too_many("own-address", user.pk, A_DAY, DAY) \
            or too_many("own-address-to", user.email.lower(), A_DAY, DAY):
        return False
    token = signing.dumps([user.pk, user.email], salt=SALT)
    ctx = {"subject": "Confirm your email address", "email": user.email, "name": user.get_username(), "days": DAYS,
           "url": f"{base}{reverse('accounts:confirm_address')}?t={token}"}
    msg = render("confirm_address", ctx)
    return bool(mail.send([user.email], ctx["subject"], msg["text"], msg["html"])["sent"])


@never_cache
@login_required
@require_GET
def confirm(request):
    try:
        pk, email = signing.loads(request.GET.get("t", "")[:1000], salt=SALT, max_age=DAYS * DAY)
    except (signing.BadSignature, ValueError):
        pk, email = None, None
    if pk != request.user.pk or email != request.user.email:
        messages.error(request, OLD)
    else:
        TypedEmail.objects.filter(user=request.user).delete()
        messages.success(request, "Your email is confirmed.")
    return redirect("dash:account_emails")

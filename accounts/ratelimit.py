import hashlib
import ipaddress
import random
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from .models import RateCounter


def client_ip(request):
    if settings.TRUST_PROXY == "cloudflare":
        ip = request.headers.get("CF-Connecting-IP", "").strip()
        if ip:
            return ip
    if settings.TRUST_PROXY in ("cloudflare", "nginx"):
        # our proxy appends the last hop
        forwarded = request.headers.get("X-Forwarded-For", "")
        if forwarded:
            return forwarded.split(",")[-1].strip()
    return request.META.get("REMOTE_ADDR", "")


def network(ip):
    # one IPv6 user holds a /64
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if addr.version == 4:
        return str(addr)
    if addr.ipv4_mapped:
        return str(addr.ipv4_mapped)
    return str(ipaddress.ip_network(f"{addr}/64", strict=False))


def _key(scope, ident, seconds, now):
    return hashlib.sha256(f"{scope}:{ident}:{int(now.timestamp() // seconds)}".encode()).hexdigest()


def used(scope, ident, seconds):
    rows = RateCounter.objects.filter(key=_key(scope, ident, seconds, timezone.now()))
    return rows.values_list("count", flat=True).first() or 0


def too_many(scope, ident, limit, seconds):
    now = timezone.now()
    key = _key(scope, ident, seconds, now)
    rows = RateCounter.objects.filter(key=key)
    if not rows.update(count=F("count") + 1):
        try:
            with transaction.atomic():
                RateCounter.objects.create(key=key, count=1, expires=now + timedelta(seconds=seconds))
        except IntegrityError:
            rows.update(count=F("count") + 1)
    if random.random() < 0.01:
        RateCounter.objects.filter(expires__lt=now).delete()
    return rows.values_list("count", flat=True).get() > limit


def limited(request, scope, limit, seconds):
    return too_many(scope, network(client_ip(request)), limit, seconds)

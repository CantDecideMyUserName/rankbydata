from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse

from teams import rules

from . import access
from .models import Site


class SiteAccessMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        domain = view_kwargs.get("domain")
        user = getattr(request, "user", None)
        if request.path_info.startswith("/share/"):
            return None
        if domain is None or not user or not user.is_authenticated or access.is_admin(user):
            return None
        # PostgreSQL refuses a NUL
        site = None if "\x00" in domain else Site.objects.filter(domain=domain).first()
        role = access.role_on(user, site) if site is not None else None
        api = request.path_info.startswith("/api/")
        if role is None:
            if api:
                return _refuse(404, "not_found", "Site not found.")
            raise Http404("Site not found.")
        if access.RANK[role] < access.RANK[rules.for_address(request.resolver_match.route, request.method)]:
            if api:
                return _refuse(403, "forbidden", rules.TOO_LOW)
            raise PermissionDenied(rules.TOO_LOW)
        return None


def _refuse(status, code, message):
    return JsonResponse({"ok": False, "error": {"code": code, "message": message}}, status=status)

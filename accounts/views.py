from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.shortcuts import redirect, render

from . import services
from .forms import LoginForm
from .ratelimit import limited, too_many

HOUR = 3600
TOO_MANY = "Too many tries. Wait a while, then try again."


def page(request, name, ctx=None, status=200):
    return render(request, f"accounts/{name}.html", ctx, status=status)


class LoginView(auth_views.LoginView):
    template_name = "rt/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def get_default_redirect_url(self):
        return services.next_url(self.request)

    def post(self, request, *args, **kwargs):
        name = request.POST.get("username", "").strip().lower()[:254]
        if limited(request, "login", 20, 600) or too_many("login-name", name, 30, 600):
            messages.error(request, TOO_MANY)
            return redirect(request.get_full_path())
        return super().post(request, *args, **kwargs)

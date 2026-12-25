from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm


class LoginForm(AuthenticationForm):
    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "Wrong username or password.",
        "inactive": "Wrong username or password.",
    }

    def clean_username(self):
        name, users = self.cleaned_data["username"], get_user_model().objects
        if users.filter(username=name).exists():
            return name
        same = list(users.filter(username__iexact=name).values_list("username", flat=True)[:2])
        return same[0] if len(same) == 1 else name

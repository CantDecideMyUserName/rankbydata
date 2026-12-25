from django.contrib.auth import get_user_model
from django.core.cache import cache

PASSWORD = "kettle-Grain-42x"


class LoginMixin:
    def setUp(self):
        super().setUp()
        cache.clear()

    def log_in(self, email, password=PASSWORD, client=None, **extra):
        return (client or self.client).post("/login/", {"username": email, "password": password, **extra})

    def log_in_as(self, email="walker@example.com", client=None, password=PASSWORD):
        if not get_user_model().objects.filter(username=email).exists():
            get_user_model().objects.create_user(email, email, password)
        self.log_in(email, client=client)

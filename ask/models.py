from django.conf import settings
from django.db import models


class AiKey(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ai_key")
    provider = models.CharField(max_length=20)
    model = models.CharField(max_length=100)
    secret = models.TextField(help_text="Encrypted key, never sent to the browser")
    hint = models.CharField(max_length=8, blank=True, help_text="Last characters of the key")
    added = models.DateTimeField()
    last_ok = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)

    def __str__(self):
        return self.provider


class AiUse(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ai_use")
    free_used = models.PositiveIntegerField(default=0, help_text="Questions answered on the server key")
    agreed_at = models.DateTimeField(null=True, blank=True, help_text="Consent to send data to agreed_to")
    agreed_to = models.CharField(max_length=120, blank=True)

    def __str__(self):
        return str(self.free_used)


class AskSlot(models.Model):
    number = models.PositiveSmallIntegerField(unique=True)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    expires = models.DateTimeField()
    counted = models.BooleanField(default=False, help_text="Took one free question")
    holder = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.CASCADE, related_name="+")

    def __str__(self):
        return str(self.number)

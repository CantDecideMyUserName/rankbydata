import json
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.contrib.auth import get_user_model
from django.test import TestCase
from google.auth.exceptions import RefreshError

from tracker import sync
from tracker.crypto import decrypt, encrypt
from tracker.models import GoogleConnection, Site
from tracker.sources import creds

U = get_user_model()
PW = "pw-test-123-long"
EVIL = "http://127.0.0.1:9/internal-admin"


def _pem():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


def _info(**extra):
    return {"type": "service_account", "client_email": "x@y.iam.gserviceaccount.com", "private_key": _pem(), **extra}


class ServiceAccountUpload(TestCase):
    def setUp(self):
        self.bob = U.objects.create_user("bob", password=PW, is_staff=True)
        self.client.force_login(self.bob)

    def save(self, info):
        return self.client.post("/api/account/google-key/", {"key": json.dumps(info)}, content_type="application/json")

    def test_custom_token_uri_rejected(self):
        self.save(_info(token_uri=EVIL))
        self.assertFalse(GoogleConnection.objects.filter(owner=self.bob).exists())

    def test_only_needed_fields_kept(self):
        self.save(_info(token_uri=creds.TOKEN_URI, auth_provider_x509_cert_url="https://evil.example/", extra="x"))
        stored = json.loads(decrypt(GoogleConnection.objects.get(owner=self.bob).secret))
        self.assertEqual(stored["token_uri"], creds.TOKEN_URI)
        self.assertNotIn("extra", stored)
        self.assertNotIn("auth_provider_x509_cert_url", stored)

    def test_old_stored_key_cannot_redirect_sign_in(self):
        conn = GoogleConnection.objects.create(owner=self.bob, client_email="x@y.iam.gserviceaccount.com",
                                               secret=encrypt(json.dumps(_info(token_uri=EVIL))))
        seen = []

        def fake_refresh(self_, request):
            seen.append(self_._token_uri)
            self_.token = "t"

        with mock.patch("google.oauth2.service_account.Credentials.refresh", fake_refresh), \
                creds.use_connections(google=conn.pk):
            creds.google_token(["https://www.googleapis.com/auth/webmasters.readonly"])
        self.assertEqual(seen, [creds.TOKEN_URI])


class SyncErrorText(TestCase):
    def test_sign_in_error_body_not_stored(self):
        site = Site.objects.create(domain="s.com", name="s", gsc_property="sc-domain:s.com")
        boom = RefreshError("No access token in response.", {"internal": "INTERNAL-SECRET-777"})
        with mock.patch("tracker.sources.gsc.fetch", side_effect=boom):
            run = sync.sync_gsc(site, log=lambda *_: None)
        self.assertFalse(run.ok)
        self.assertNotIn("INTERNAL-SECRET-777", run.error)

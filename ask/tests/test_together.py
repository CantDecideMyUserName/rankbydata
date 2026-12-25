import threading

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TransactionTestCase, override_settings

from accounts.models import RateCounter
from ask import free, limits
from ask.models import AiUse, AskSlot
from tracker.ai import setup
from tracker.api.common import BadInput
from tracker.models import AiSetupRun, GoogleConnection, GscQueryDay, Site

from .base import SERVER


@override_settings(ASK_FREE_QUESTIONS=1, ASK_MAX_RUNNING=8)
class TogetherTests(TransactionTestCase):
    def test_eight_at_once_take_one(self):
        user = get_user_model().objects.create_user("me")
        gate, out = threading.Barrier(8), []

        def go():
            try:
                gate.wait()
                limits.take_slot(user, counted=True)
                out.append("yes")
            except BadInput as e:
                out.append(e.code)
            except Exception as e:
                out.append(type(e).__name__)
            finally:
                connection.close()

        limits.SLOT_WAIT, before = 0, limits.SLOT_WAIT
        self.addCleanup(setattr, limits, "SLOT_WAIT", before)
        threads = [threading.Thread(target=go) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        if connection.vendor == "sqlite":
            # test copy lives in memory
            out = [x for x in out if x != "OperationalError"]
        self.assertEqual(out.count("yes"), 1, out)
        self.assertLessEqual(set(out), {"yes", "ask_running"})
        self.assertEqual((AiUse.objects.get().free_used, AskSlot.objects.count()), (1, 1))


@override_settings(**SERVER, AI_SETUP_DAILY=3)
class SetupTogetherTests(TransactionTestCase):
    def test_eight_sites_at_once_take_three(self):
        user = get_user_model().objects.create_user("me")
        conn = GoogleConnection.objects.create(owner=user, client_email="bot@me.example", secret="x")
        free.agree(user)
        sites = [Site.objects.create(name=str(n), domain=f"s{n}.example", google_conn=conn,
                                     gsc_property=f"sc-domain:s{n}.example") for n in range(8)]
        for site in sites:
            GscQueryDay.objects.create(site=site, date="2026-12-01", query="q", clicks=1, impressions=1, position=1)
        gate, out = threading.Barrier(8), []

        def go(site):
            try:
                gate.wait()
                setup.start(site, user, "full", launch=False)
                out.append("yes")
            except BadInput as e:
                out.append(e.code)
            except Exception as e:
                out.append(type(e).__name__)
            finally:
                connection.close()

        threads = [threading.Thread(target=go, args=(site,)) for site in sites]
        [t.start() for t in threads]
        [t.join() for t in threads]
        if connection.vendor == "sqlite":
            # test copy lives in memory
            out = [x for x in out if x != "OperationalError"]
        self.assertLessEqual(set(out), {"yes", "too_many"})
        self.assertLessEqual(out.count("yes"), 3)
        for site in sites:
            try:
                setup.start(site, user, "full", launch=False)
            except BadInput:
                pass
        self.assertEqual((AiSetupRun.objects.count(), RateCounter.objects.get().count), (3, 3))

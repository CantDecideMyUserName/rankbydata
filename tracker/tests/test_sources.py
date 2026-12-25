from datetime import date
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.http import QueryDict
from django.test import TestCase, override_settings
from django.urls import include, path, reverse

from tracker.analytics import context, filters, state
from tracker.analytics.bing import filters as bing_filters
from tracker.api import views
from tracker.models import SavedFilter, Site

from .test_api import DOMAIN, fake_engine

urlpatterns = [
    path("", include("tracker.urls")),
    path("s/<str:domain>/competitors/", include("competitors.urls")),
    path("x/s/<str:domain>/bing/", include((views.source_urls("bing", {k: views.PARAMS[k] for k in (
        "meta", "chart", "queries", "pages")}, views.ENGINE_FN), "xbing"))),
]


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.site = Site.objects.create(name="Trail", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}",
                                        bing_site_url=f"https://{DOMAIN}/")
        self.user = User.objects.create_user("tester", password="pw-test-123", is_staff=True)
        self.client.force_login(self.user)


@override_settings(ROOT_URLCONF=__name__)
class SourceApiTests(Base):
    def setUp(self):
        super().setUp()
        self.eng = fake_engine()
        patcher = mock.patch("tracker.api.engine.load", return_value=self.eng)
        self.load = patcher.start()
        self.addCleanup(patcher.stop)

    def url(self, name, *args):
        return reverse(f"xbing:{name}", args=(DOMAIN, *args))

    def test_sections_use_source_engine(self):
        for name in ("meta", "chart", "queries", "pages"):
            resp = self.client.get(self.url(name), {"range": "7d"})
            self.assertEqual(resp.status_code, 200, name)
        self.assertTrue(all(c.args == ("bing",) for c in self.load.call_args_list))

    def test_expand_and_export(self):
        self.assertEqual(self.client.get(self.url("expand", "queries")).status_code, 200)
        resp = self.client.get(self.url("export", "queries"))
        self.assertIn(f"{DOMAIN}-bing-queries-", resp["Content-Disposition"])

    def test_ignored_filter_warning_survives_cache(self):
        self.eng.state.parse_state = lambda qd: SimpleNamespace(
            warnings=("Filter ignored on Bing: Country",) if qd.get("f") else ())
        self.eng.state.state_to_query = lambda st: ""
        self.eng.sections.meta = lambda ctx: {"query": "", "chips": [], "state": {},
                                              "warnings": list(ctx.state.warnings)}
        self.eng.context.build_context = lambda site, st, user=None: SimpleNamespace(state=st)
        plain = self.client.get(self.url("meta")).json()
        ignored = self.client.get(self.url("meta"), {"f": "country:include:gbr"}).json()
        self.assertEqual(plain["warnings"], [])
        self.assertEqual(ignored["warnings"], ["Filter ignored on Bing: Country"])

    def test_cache_names_are_per_source(self):
        self.assertEqual(views.cache_name("google", "meta"), "meta")
        self.assertEqual(views.cache_name("bing", "meta"), "bing:meta")


class HookTests(TestCase):
    def test_parse_state_options(self):
        qd = QueryDict("m=sessions,clicks&type=image")
        st = state.parse_state(qd, metrics=("sessions", "users"), default_metrics=("sessions",), search_types=("web",))
        self.assertEqual(st.metrics, ("sessions",))
        self.assertEqual(st.search_type, "web")
        self.assertEqual(state.state_to_query(st, default_metrics=("sessions",)), "")
        self.assertEqual(state.state_to_query(state.parse_state(QueryDict(""))), "")

    def test_build_context_hooks(self):
        site = Site.objects.create(name="X", domain="x.test")
        compiled = mock.Mock(warnings=[])
        ctx = context.build_context(site, state.ViewState(range_id="7d"), bounds=lambda s, st: (None, date(2026, 11, 13)),
                                    compile=lambda *a: compiled)
        self.assertEqual((ctx.range.start, ctx.range.end), (date(2026, 11, 7), date(2026, 11, 13)))
        self.assertIs(ctx.filters, compiled)


class SavedAcrossTabsTests(Base):
    def test_other_tab_conditions_warn(self):
        sf = SavedFilter.objects.create(user=self.user, site=None, name="GA4 mix",
                                        params="f=page%3Acontains%3A%2F&f=source%3Acontains%3Abing"
                                               "&f=country%3Ainclude%3AGB")
        saved = [state.parse_filter(f"saved:{sf.id}")]
        out = filters.compile_filters(self.site, saved, self.user)
        self.assertIn("Filter ignored on Google: Source / medium contains bing", out.warnings)
        self.assertIn("Filter ignored on Google: Country is United Kingdom", out.warnings)
        out = bing_filters.compile_filters(self.site, saved, self.user)
        self.assertIn("Filter ignored on Bing: Source / medium contains bing", out.warnings)
        self.assertIn("Filter ignored on Bing: Country is United Kingdom", out.warnings)

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from google.auth.exceptions import GoogleAuthError

from tracker.access import owned_sites
from tracker.connections import service
from tracker.connections.service import host  # noqa: F401
from tracker.models import Site
from tracker.sources import bing, ga4, gsc  # noqa: F401


class Command(BaseCommand):
    help = "Create or update sites from GSC, Bing and GA4 access, matched by domain."

    def add_arguments(self, parser):
        parser.add_argument("--user", help="Use this user's connections. Only new domains are added.")

    def handle(self, *args, **opts):
        if opts["user"]:
            return self.for_user(opts["user"])
        props, bing_sites, ga4_props, _errors = self.server_scan()
        skip = set(Site.all_objects.filter(trashed_at__isnull=False).values_list("domain", flat=True))
        skip |= set(owned_sites().values_list("domain", flat=True))
        for domain in sorted((set(props) | set(bing_sites)) - skip):
            site, created = Site.objects.get_or_create(
                domain=domain,
                defaults={"name": domain, "brand_regex": domain.split(".")[0]},
            )
            site.gsc_property = props.get(domain, site.gsc_property)
            site.bing_site_url = bing_sites.get(domain, site.bing_site_url)
            site.ga4_property = ga4_props.get(domain, site.ga4_property)
            site.save()
            flags = " ".join(n for n, v in [("G", site.gsc_property), ("B", site.bing_site_url),
                                            ("GA4", site.ga4_property)] if v)
            self.stdout.write(f"{'new ' if created else '    '}{domain:45} {flags}")
        unmatched = sorted(set(ga4_props) - set(props) - set(bing_sites))
        if unmatched:
            self.stdout.write("GA4 streams with no GSC or Bing site: " + ", ".join(unmatched))

    def with_key(self, name, read):
        try:
            return read()
        except FileNotFoundError:
            self.stdout.write(f"{name}: no key file on this server, left out.")
        except (RuntimeError, GoogleAuthError, ValueError) as e:
            raise CommandError(f"{name}: {service.explain(e)}") from None

    def server_scan(self):
        google = self.with_key("Google", gsc.list_properties)
        bing_urls = self.with_key("Bing", bing.list_sites)
        if google is None and bing_urls is None:
            raise CommandError("There is no Google or Bing key. Set GOOGLE_KEY_FILE or BING_KEY_FILE in .env, "
                               "or connect your accounts in the app under Account, Connections.")
        props = {}
        for p in google or []:
            h = service.host(p)
            if h not in props or p.startswith("sc-domain:"):
                props[h] = p
        bing_sites = {service.host(u): u for u in bing_urls or []}
        ga4_props = {}
        if google is None:
            return props, bing_sites, ga4_props, []
        try:
            for prop, _name in ga4.list_properties():
                for uri in ga4.default_stream_hosts(prop):
                    ga4_props.setdefault(service.host(uri), prop)
        except RuntimeError as e:
            self.stdout.write(f"Analytics: {service.explain(e)}")
        return props, bing_sites, ga4_props, []

    def for_user(self, username):
        user = get_user_model().objects.filter(username=username).first()
        if user is None:
            raise CommandError(f"No user {username}.")
        result = service.find_sites(user)
        for domain in result["created"]:
            self.stdout.write(f"new {domain}")
        for domain in result["tracked"]:
            self.stdout.write(f"already tracked; ask an admin to share it: {domain}")
        for error in result["errors"]:
            self.stdout.write(error)
        if result["created"]:
            self.stdout.write("Run manage.py sync --pending to pull their history.")

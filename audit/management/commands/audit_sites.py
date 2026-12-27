import subprocess
import sys

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from audit.run import audit_site, due
from competitors import jobs
from competitors.models import Competitor, normalize_domain

# for one site
SECONDS = 600


class Command(BaseCommand):
    help = "Look for problems in the stored pages of watched sites."

    def add_arguments(self, parser):
        parser.add_argument("--site", help="tracker site domain")
        parser.add_argument("--competitor", type=int, help="competitor id")

    def handle(self, *args, **opts):
        rows = Competitor.objects.select_related("site").filter(is_own_site=True, site__platform="")
        if opts["competitor"] or opts["site"]:
            rows = rows.filter(pk=opts["competitor"]) if opts["competitor"] else rows.filter(
                site__domain=normalize_domain(opts["site"]))
            if not rows:
                raise CommandError("This site is not watched.")
            jobs.limit_self(SECONDS)
            failed = sum(not self.look(own) for own in rows)
        else:
            # stops with the daily sync
            rows = [own for own in rows.filter(active=True, site__active=True) if due(own)]
            failed = sum(not self.look_apart(own) for own in rows)
        if failed:
            raise CommandError(f"{failed} audits failed.")

    def look(self, own):
        try:
            audit = audit_site(own.site, own)
        except Exception as e:  # noqa: BLE001
            self.stderr.write(f"{own.domain}: failed ({type(e).__name__}: {str(e)[:200]})")
            return False
        self.stdout.write(f"{own.domain}: " + ("no pages read yet" if audit is None else
                                               f"{audit.pages} pages, {audit.site.audit_problems.filter(fixed=None).count()} problems"))
        return True

    # one bad site ends alone
    def look_apart(self, own):
        cmd = [sys.executable, str(settings.BASE_DIR / "manage.py"), "audit_sites", "--competitor", str(own.pk)]
        try:
            code = subprocess.run(cmd, cwd=settings.BASE_DIR, stdin=subprocess.DEVNULL, timeout=SECONDS + 60).returncode
        except subprocess.TimeoutExpired:
            code = "none, stopped"
        if code:
            self.stderr.write(f"{own.domain}: ended with code {code}")
        return not code

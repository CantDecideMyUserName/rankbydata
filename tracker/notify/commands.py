from datetime import date

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from ..models import Site
from . import alerts, mail, page_alerts, weekly


def _day(value, flag):
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise CommandError(f"{flag} must be a date like 2026-11-13.") from None


class CheckAlerts(BaseCommand):
    help = "Check drop alerts for every site, then email what fired and page changes not sent yet."

    def add_arguments(self, parser):
        parser.add_argument("--site", help="One domain only")
        parser.add_argument("--through", help="Last day of the week to check (YYYY-MM-DD)")
        parser.add_argument("--no-email", action="store_true", help="Record alerts, send nothing")
        parser.add_argument("--preview", action="store_true", help="Print emails here, mark nothing as sent")

    def handle(self, *args, **options):
        site = None
        if options["site"]:
            site = Site.objects.filter(domain=options["site"]).first()
            if site is None:
                raise CommandError(f"Unknown site {options['site']}.")
        through = _day(options["through"], "--through")
        connection = mail.preview_connection(self.stdout) if options["preview"] else None
        result = alerts.run(site=site, through=through, send_email=not options["no_email"], connection=connection)
        if not result["checked"] and not result["lines"]:
            self.stdout.write("No site has drop alerts on.")
        for line in result["lines"]:
            self.stdout.write(line)
        pages = page_alerts.run(site=site, send_email=not options["no_email"], connection=connection)
        for line in pages["lines"]:
            self.stdout.write(line)
        if pages["mailing"] and not result["checked"] and not (connection or mail.configured()):
            self.stdout.write(mail.NOT_CONFIGURED)


class SendWeeklyIndexing(BaseCommand):
    help = "Send the weekly indexing email (Mondays)."

    def add_arguments(self, parser):
        parser.add_argument("--user", help="One username only")
        parser.add_argument("--today", help="Pretend today is this date (YYYY-MM-DD)")
        parser.add_argument("--force", action="store_true", help="Send again this week")
        parser.add_argument("--preview", action="store_true", help="Print emails here, mark nothing as sent")

    def handle(self, *args, **options):
        user = None
        if options["user"]:
            user = get_user_model().objects.filter(username=options["user"]).first()
            if user is None:
                raise CommandError(f"Unknown user {options['user']}.")
        today = _day(options["today"], "--today")
        connection = mail.preview_connection(self.stdout) if options["preview"] else None
        result = weekly.run(today=today, user=user, force=options["force"], connection=connection)
        for line in result["lines"]:
            self.stdout.write(line)

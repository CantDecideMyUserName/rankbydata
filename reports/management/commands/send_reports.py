from datetime import datetime, time, timezone as tz

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from reports import schedules
from tracker.models import Site
from tracker.notify import mail
from tracker.notify.commands import _day


class Command(BaseCommand):
    help = "Send the client reports that are due. Safe to run every hour."

    def add_arguments(self, parser):
        parser.add_argument("--site", help="One domain only")
        parser.add_argument("--today", help="Pretend today is this date (YYYY-MM-DD), only with --preview")
        parser.add_argument("--preview", action="store_true", help="Print emails here, mark nothing as sent")

    def handle(self, *args, **options):
        site = None
        if options["site"]:
            site = Site.objects.filter(domain=options["site"]).first()
            if site is None:
                raise CommandError(f"Unknown site {options['site']}.")
        if options["today"] and not options["preview"]:
            raise CommandError("Use --today with --preview.")
        day = _day(options["today"], "--today")
        now = datetime.combine(day, time(12), tz.utc) if day else None
        if options["preview"]:
            with transaction.atomic():
                lines = schedules.run(site, now, mail.preview_connection(self.stdout))
                # nothing is kept
                transaction.set_rollback(True)
        else:
            lines = schedules.run(site)
        for line in lines:
            self.stdout.write(line)

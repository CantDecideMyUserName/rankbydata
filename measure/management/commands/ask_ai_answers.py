from django.core.management.base import BaseCommand, CommandError

from competitors.models import normalize_domain
from measure import answers
from measure.models import AnswerSite
from tracker.models import Site


class Command(BaseCommand):
    help = "Asks AI assistants each site's questions, on the owner's own keys, and stores the answers."

    def add_arguments(self, parser):
        parser.add_argument("--site", help="only this domain")
        parser.add_argument("--now", action="store_true", help="also questions that are not due yet")
        parser.add_argument("--question", type=int, help="only the question with this number")
        parser.add_argument("--read-again", action="store_true", help="look for the site's names in the stored answers")
        parser.add_argument("--read-tone", action="store_true", help="ask nothing, only read the tone of new answers")

    def handle(self, *args, **opts):
        if not opts["site"]:
            self.stdout.write(f"{answers.run(self.stdout.write)} sites")
            return
        site = Site.websites.filter(domain=normalize_domain(opts["site"]), active=True).first()
        if site is None:
            raise CommandError("There is no such site, or it is switched off.")
        if opts["read_again"]:
            state = AnswerSite.objects.select_related("site").filter(site=site).first()
            self.stdout.write(f"{site.domain}: {answers.reread(state) if state else 0} answers changed")
            return
        done = answers.check(site, forced=opts["now"], prompt=opts["question"], asking=not opts["read_tone"])
        self.stdout.write("Another run is busy." if done is None else f"{site.domain}: {done} answers")

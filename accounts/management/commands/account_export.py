from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from accounts import exports


class Command(BaseCommand):
    help = "Make the data download a user asked for."

    def add_arguments(self, parser):
        parser.add_argument("--user", type=int, required=True)

    def handle(self, *args, **opts):
        user = get_user_model().objects.filter(pk=opts["user"]).first()
        if user is None:
            raise CommandError("No such user.")
        exports.run(user)

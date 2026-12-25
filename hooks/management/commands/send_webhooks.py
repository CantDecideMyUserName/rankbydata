from django.core.management.base import BaseCommand

from hooks import sender


class Command(BaseCommand):
    help = "Send waiting alerts to Slack, Teams, Discord, Telegram and webhooks."

    def handle(self, *args, **options):
        sent = sender.run()
        self.stdout.write("Another run is still sending." if sent is None else f"Sent {sent}.")

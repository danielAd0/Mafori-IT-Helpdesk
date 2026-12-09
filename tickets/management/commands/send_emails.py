from django.core.management.base import BaseCommand

from tickets.emailing import is_configured, send_waiting


class Command(BaseCommand):
    help = "Send the emails waiting in the outbox , and retry the ones that failed."

    def handle(self, *args, **options):
        if not is_configured():
            self.stdout.write(self.style.WARNING("Set RESEND_API_KEY and EMAIL_FROM_ADDRESS first."))
            return
        sent = send_waiting()
        self.stdout.write(f"Sent {sent} email(s).")

"""
Delete sign-ups older than a day (owner: Dan).

    python manage.py purge_pending_signups

They hold a password hash and personal details, so they shouldn't hang around (POPIA).
Runs on every deploy from build.sh; safe to run as often as you like.
"""

from django.core.management.base import BaseCommand

from accounts.models import PendingSignup


class Command(BaseCommand):
    help = "Delete pending sign-ups older than a day."

    def handle(self, *args, **options):
        count = PendingSignup.objects.purge_old()
        self.stdout.write(f"Old pending sign-ups deleted: {count}")

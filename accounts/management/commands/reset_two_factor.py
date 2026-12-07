"""
Last-resort two-factor reset, for when no other admin can do it (owner: Dan).

    python manage.py reset_two_factor someone@maforigroup.co.za
    python manage.py reset_two_factor someone@maforigroup.co.za --yes   # skip the question

Removes the person's authenticator app and backup codes. If they're an admin, they're
sent to the setup page at their next login. Normally another admin uses the
"Reset two-factor login" action in the admin panel instead.
"""

import logging

from django.core.management.base import BaseCommand, CommandError

from accounts.models import User

logger = logging.getLogger("accounts.admin")


class Command(BaseCommand):
    help = "Remove someone's two-factor devices and backup codes (lost phone, no other admin)."

    def add_arguments(self, parser):
        parser.add_argument("email")
        parser.add_argument("--yes", action="store_true", help="Don't ask for confirmation.")

    def handle(self, *args, email, yes=False, **options):
        person = User.objects.filter(email__iexact=email.strip()).first()
        if person is None:
            raise CommandError(f"No user with the email {email}.")
        if not yes:
            answer = input(f"Remove two-factor login for {person.email}? Type yes to continue: ")
            if answer.strip().lower() != "yes":
                self.stdout.write("Nothing changed.")
                return
        removed = person.reset_two_factor()
        if removed:
            logger.warning("Two-factor login reset for user id %s from the command line", person.pk)
            self.stdout.write(f"Two-factor login reset for {person.email}. They'll set it up again at next login.")
        else:
            self.stdout.write(f"{person.email} didn't have two-factor login set up. Nothing changed.")

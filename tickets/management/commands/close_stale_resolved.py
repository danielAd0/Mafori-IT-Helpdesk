"""
Close resolved tickets that nobody reopened (owner: Dan).

    python manage.py close_stale_resolved             # uses AUTO_CLOSE_AFTER_DAYS (default 5)
    python manage.py close_stale_resolved --days 7
    python manage.py close_stale_resolved --dry-run   # only list what would close

Each ticket closes in its own transaction, with a history row RESOLVED -> CLOSED whose
"changed by" is empty, meaning the system did it. Safe to run as often as you like.
"""

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from tickets.models import Ticket, TicketHistory


class Command(BaseCommand):
    help = "Close resolved tickets that weren't reopened within a few days."

    def add_arguments(self, parser):
        parser.add_argument(
            "--days", type=int, default=None, help="Days after resolving (default: AUTO_CLOSE_AFTER_DAYS)."
        )
        parser.add_argument("--dry-run", action="store_true", help="Only list the tickets, change nothing.")

    def handle(self, *args, days=None, dry_run=False, **options):
        days = days if days is not None else getattr(settings, "AUTO_CLOSE_AFTER_DAYS", 5)
        due = list(Ticket.objects.stale_resolved(days).values_list("pk", flat=True))
        if dry_run:
            for pk in due:
                self.stdout.write(f"Would close MAF-{pk:06d}")
            self.stdout.write(f"{len(due)} ticket(s) would be closed (resolved more than {days} days ago).")
            return

        closed = 0
        for pk in due:
            with transaction.atomic():
                # Lock and re-check: someone may have reopened it a moment ago
                ticket = Ticket.objects.select_for_update().filter(pk=pk, status=Ticket.Status.RESOLVED).first()
                if ticket is None:
                    continue
                now = timezone.now()
                ticket.status = Ticket.Status.CLOSED
                ticket.closed_at = now
                ticket.save(update_fields=["status", "closed_at", "updated_at"])
                TicketHistory.objects.create(
                    ticket=ticket,
                    changed_by=None,
                    field=TicketHistory.Field.STATUS,
                    old_value=Ticket.Status.RESOLVED,
                    new_value=Ticket.Status.CLOSED,
                )
                closed += 1
        self.stdout.write(f"Closed {closed} ticket(s) resolved more than {days} days ago.")

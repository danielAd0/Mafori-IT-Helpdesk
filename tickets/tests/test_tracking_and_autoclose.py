from datetime import timedelta
from io import StringIO

from django.contrib.admin.sites import site
from django.core.management import call_command
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from tickets.models import Category, Ticket, TicketHistory


class TrackingTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user("staff@maforigroup.co.za", "x")
        cls.agent = User.objects.create_user("agent@maforigroup.co.za", "x", role=User.Role.AGENT)
        cls.admin = User.objects.create_user("admin@maforigroup.co.za", "x", role=User.Role.ADMIN)
        cls.category = Category.objects.create(name="Network")

    def ticket(self, priority="MEDIUM", **extra):
        return Ticket.objects.create(
            subject="Wi-Fi down",
            description="d",
            category=self.category,
            requester=self.staff,
            priority=priority,
            **extra,
        )

    def age(self, ticket, **ago):
        """Pretend the ticket was logged some time ago (and its due time with it)."""
        created = timezone.now() - timedelta(**ago)
        Ticket.objects.filter(pk=ticket.pk).update(
            created_at=created, due_at=created + Ticket.RESOLVE_WITHIN[ticket.priority]
        )
        ticket.refresh_from_db()
        return ticket


class DueTimeTests(TrackingTestCase):
    def test_new_tickets_get_a_due_time_from_their_priority(self):
        for priority, wait in Ticket.RESOLVE_WITHIN.items():
            ticket = self.ticket(priority=priority)
            self.assertAlmostEqual(ticket.due_at, ticket.created_at + wait, delta=timedelta(seconds=2))

    def test_changing_the_priority_moves_the_due_time(self):
        ticket = Ticket.objects.get(pk=self.ticket(priority="LOW").pk)
        ticket.priority = "CRITICAL"
        ticket.save(update_fields=["priority", "updated_at"])
        ticket.refresh_from_db()
        self.assertAlmostEqual(ticket.due_at, ticket.created_at + timedelta(hours=4), delta=timedelta(seconds=2))

    def test_other_saves_leave_the_due_time_alone(self):
        ticket = Ticket.objects.get(pk=self.ticket().pk)
        Ticket.objects.filter(pk=ticket.pk).update(due_at=timezone.now() + timedelta(days=30))
        ticket = Ticket.objects.get(pk=ticket.pk)
        kept = ticket.due_at
        ticket.status = "IN_PROGRESS"
        ticket.save(update_fields=["status", "updated_at"])
        ticket.refresh_from_db()
        self.assertEqual(ticket.due_at, kept)


class OverdueTests(TrackingTestCase):
    def test_overdue_and_due_soon(self):
        late = self.age(self.ticket(priority="CRITICAL"), hours=5)
        soon = self.age(self.ticket(priority="CRITICAL"), hours=3)
        fine = self.ticket(priority="LOW")
        self.assertEqual(list(Ticket.objects.overdue()), [late])
        self.assertEqual(list(Ticket.objects.due_soon(hours=2)), [soon])
        self.assertTrue(late.is_overdue)
        self.assertFalse(soon.is_overdue)
        self.assertFalse(fine.is_overdue)

    def test_on_hold_resolved_and_closed_tickets_are_never_overdue(self):
        for status in ("ON_HOLD", "RESOLVED", "CLOSED"):
            ticket = self.age(self.ticket(priority="CRITICAL", status=status), days=2)
            self.assertFalse(ticket.is_overdue, status)
        self.assertFalse(Ticket.objects.overdue().exists())

    def test_overdue_combines_with_visible_to(self):
        self.age(self.ticket(priority="CRITICAL"), hours=5)
        other = User.objects.create_user("other@maforigroup.co.za", "x")
        self.assertEqual(Ticket.objects.visible_to(self.staff).overdue().count(), 1)
        self.assertEqual(Ticket.objects.visible_to(other).overdue().count(), 0)


class FirstResponseTests(TrackingTestCase):
    def test_only_the_first_response_counts(self):
        ticket = self.ticket()
        self.assertIsNone(ticket.first_response_at)
        self.assertTrue(ticket.record_first_response())
        first = ticket.first_response_at
        self.assertFalse(ticket.record_first_response(when=timezone.now() + timedelta(hours=1)))
        ticket.refresh_from_db()
        self.assertEqual(ticket.first_response_at, first)


@override_settings(AUTO_CLOSE_AFTER_DAYS=5)
class AutoCloseTests(TrackingTestCase):
    def resolved(self, days_ago):
        ticket = self.ticket(status="RESOLVED")
        Ticket.objects.filter(pk=ticket.pk).update(resolved_at=timezone.now() - timedelta(days=days_ago))
        return ticket

    def run_command(self, *args):
        out = StringIO()
        call_command("close_stale_resolved", *args, stdout=out)
        return out.getvalue()

    def test_closes_only_tickets_resolved_long_enough_ago(self):
        old = self.resolved(days_ago=6)
        recent = self.resolved(days_ago=2)
        in_progress = self.ticket(status="IN_PROGRESS")
        output = self.run_command()
        self.assertIn("Closed 1 ticket", output)
        old.refresh_from_db()
        recent.refresh_from_db()
        in_progress.refresh_from_db()
        self.assertEqual(old.status, "CLOSED")
        self.assertIsNotNone(old.closed_at)
        self.assertEqual(recent.status, "RESOLVED")
        self.assertEqual(in_progress.status, "IN_PROGRESS")

    def test_writes_a_system_history_row(self):
        old = self.resolved(days_ago=6)
        self.run_command()
        row = TicketHistory.objects.get(ticket=old)
        self.assertIsNone(row.changed_by)
        self.assertEqual((row.field, row.old_value, row.new_value), ("STATUS", "RESOLVED", "CLOSED"))

    def test_dry_run_changes_nothing(self):
        old = self.resolved(days_ago=6)
        output = self.run_command("--dry-run")
        self.assertIn(old.reference, output)
        old.refresh_from_db()
        self.assertEqual(old.status, "RESOLVED")
        self.assertFalse(TicketHistory.objects.exists())

    def test_days_option_and_running_twice(self):
        self.resolved(days_ago=3)
        self.assertIn("Closed 1", self.run_command("--days", "2"))
        self.assertIn("Closed 0", self.run_command("--days", "2"))


class AdminTests(TrackingTestCase):
    def test_ticket_admin_shows_due_and_overdue_filter(self):
        self.age(self.ticket(priority="CRITICAL"), hours=5)
        self.client.force_login(self.admin)
        url = reverse("admin:tickets_ticket_changelist")
        response = self.client.get(url, {"due": "overdue"})
        self.assertContains(response, "Wi-Fi down")
        self.assertNotContains(self.client.get(url, {"due": "soon"}), "Wi-Fi down")

    def test_history_admin_shows_system_rows(self):
        ticket = self.ticket()
        TicketHistory.objects.create(
            ticket=ticket, changed_by=None, field="STATUS", old_value="RESOLVED", new_value="CLOSED"
        )
        request = RequestFactory().get("/admin/")
        request.user = self.admin
        self.assertEqual(site._registry[TicketHistory].who(TicketHistory.objects.get()), "System")

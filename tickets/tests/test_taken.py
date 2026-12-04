"""Taking a ticket: agents can assign themselves, "Take it", and the "taken" emails."""

from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from tickets.managers import EmailNotificationQuerySet
from tickets.models import Category, EmailNotification, Ticket
from tickets.services import WorkflowError, assign_ticket, take_ticket

Status = Ticket.Status
Kind = EmailNotification.Kind


class TakenTestCase(TestCase):
    def setUp(self):
        category = Category.objects.create(name="Printers")
        self.requester = User.objects.create_user("emp@maforigroup.co.za", "Pass-word-2026", first_name="Emma")
        self.agent = User.objects.create_user(
            "agent@maforigroup.co.za", "Pass-word-2026", role=User.Role.AGENT, first_name="Ann", last_name="Agent"
        )
        self.other_agent = User.objects.create_user(
            "other@maforigroup.co.za", "Pass-word-2026", role=User.Role.AGENT, first_name="Olga"
        )
        self.admin = User.objects.create_user(
            "admin@maforigroup.co.za", "Pass-word-2026", role=User.Role.ADMIN, first_name="Adam"
        )
        self.ticket = Ticket.objects.create(
            subject="Printer jammed", description="Paper stuck", category=category, requester=self.requester
        )

    def taken_recipients(self):
        return {row.to_email for row in EmailNotification.objects.filter(kind=Kind.TAKEN)}


class SelfAssignTests(TakenTestCase):
    def test_an_agent_can_assign_a_ticket_to_themselves(self):
        assign_ticket(self.ticket, self.agent, self.agent)
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.assigned_to, self.agent)
        self.assertEqual(self.ticket.status, Status.ASSIGNED)

    def test_an_agent_can_still_assign_to_someone_else(self):
        assign_ticket(self.ticket, self.agent, self.other_agent)
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.assigned_to, self.other_agent)

    def test_an_employee_still_cannot_assign(self):
        with self.assertRaises(PermissionDenied):
            assign_ticket(self.ticket, self.requester, self.agent)


class TakeTicketTests(TakenTestCase):
    def test_taking_an_unassigned_ticket_assigns_it_to_you(self):
        take_ticket(self.ticket, self.agent)
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.assigned_to, self.agent)
        self.assertEqual(self.ticket.status, Status.ASSIGNED)

    def test_taking_your_own_ticket_changes_nothing(self):
        take_ticket(self.ticket, self.agent)
        count = EmailNotification.objects.count()
        take_ticket(self.ticket, self.agent)
        self.assertEqual(EmailNotification.objects.count(), count)

    def test_a_ticket_someone_else_has_cannot_be_taken(self):
        assign_ticket(self.ticket, self.admin, self.other_agent)
        with self.assertRaises(WorkflowError) as caught:
            take_ticket(self.ticket, self.agent)
        self.assertIn("already assigned", str(caught.exception))
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.assigned_to, self.other_agent)

    def test_an_employee_cannot_take_a_ticket(self):
        with self.assertRaises(PermissionDenied):
            take_ticket(self.ticket, self.requester)


class TakenEmailTests(TakenTestCase):
    def test_assigning_tells_the_requester_and_never_emails_the_agent_as_taken(self):
        assign_ticket(self.ticket, self.admin, self.agent)
        recipients = self.taken_recipients()
        self.assertIn(self.requester.email, recipients)
        self.assertNotIn(self.agent.email, recipients)

    def test_the_rest_of_it_is_told_too(self):
        assign_ticket(self.ticket, self.admin, self.agent)
        self.assertIn(self.other_agent.email, self.taken_recipients())

    def test_taking_it_yourself_tells_the_requester_and_the_rest_of_it_but_not_you(self):
        take_ticket(self.ticket, self.agent)
        recipients = self.taken_recipients()
        self.assertIn(self.requester.email, recipients)
        self.assertIn(self.other_agent.email, recipients)
        self.assertNotIn(self.agent.email, recipients)

    def test_the_email_names_the_agent_and_says_will_attend_to_the_requester(self):
        from tickets.emailing import build_body

        assign_ticket(self.ticket, self.admin, self.agent)
        to_requester = EmailNotification.objects.get(kind=Kind.TAKEN, to_email=self.requester.email)
        to_team = EmailNotification.objects.get(kind=Kind.TAKEN, to_email=self.other_agent.email)
        requester_text = build_body(to_requester)
        team_text = build_body(to_team)
        # The requester gets the "working on your ticket" version, the rest of IT the "handling" one
        self.assertIn("Ann Agent from IT is now working on your ticket", requester_text)
        self.assertNotIn("nobody else needs to pick it up", requester_text)
        self.assertIn(f"Ann Agent is handling {self.ticket.reference}, so nobody else needs to pick it up", team_text)
        self.assertNotIn("working on your ticket", team_text)

    def test_a_failure_while_queueing_never_stops_the_assignment(self):
        with patch.object(EmailNotificationQuerySet, "queue_taken", side_effect=RuntimeError("boom")):
            with self.assertLogs("tickets.emailing", "ERROR"):
                assign_ticket(self.ticket, self.admin, self.agent)
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.assigned_to, self.agent)


class TakeButtonTests(TakenTestCase):
    def post(self, user, **extra):
        self.client.force_login(user)
        return self.client.post(reverse("tickets:ticket_take", args=[self.ticket.pk]), extra)

    def test_an_agent_takes_the_ticket_and_goes_back_to_it(self):
        response = self.post(self.agent)
        self.assertRedirects(response, reverse("tickets:ticket_detail", args=[self.ticket.pk]))
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.assigned_to, self.agent)

    def test_next_sends_the_agent_back_to_the_dashboard(self):
        response = self.post(self.agent, next=reverse("tickets:dashboard"))
        self.assertRedirects(response, reverse("tickets:dashboard"))

    def test_an_employee_is_refused(self):
        self.assertEqual(self.post(self.requester).status_code, 403)
        self.ticket.refresh_from_db()
        self.assertIsNone(self.ticket.assigned_to)

    def test_it_only_accepts_post(self):
        self.client.force_login(self.agent)
        response = self.client.get(reverse("tickets:ticket_take", args=[self.ticket.pk]))
        self.assertEqual(response.status_code, 405)

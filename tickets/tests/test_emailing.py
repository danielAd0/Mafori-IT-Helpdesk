"""Tests for sending the helpdesk emails. Resend is always mocked: nothing real is ever sent."""

import io
import json
import os
import urllib.error
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from tickets.emailing import EmailError, build_body, notify_assigned, notify_new_ticket, send_email, send_waiting
from tickets.models import Category, EmailNotification, Ticket
from tickets.services import assign_ticket

CONFIGURED = {
    "RESEND_API_KEY": "test-key",
    "EMAIL_FROM_ADDRESS": "helpdesk@example.com",
    "SITE_URL": "https://helpdesk.example.com",
}
Status = EmailNotification.Status


class EmailTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user("staff@maforigroup.co.za", "x")
        cls.agent = User.objects.create_user("agent@maforigroup.co.za", "x", role=User.Role.AGENT)
        cls.admin = User.objects.create_user("admin@maforigroup.co.za", "x", role=User.Role.ADMIN)
        cls.quiet_agent = User.objects.create_user(
            "quiet@maforigroup.co.za", "x", role=User.Role.AGENT, notify_new_tickets=False, notify_assigned=False
        )
        cls.category = Category.objects.create(name="Printers")

    def ticket(self, subject="Printer jammed"):
        return Ticket.objects.create(
            subject=subject, description="Paper stuck", category=self.category, requester=self.staff
        )

    def queue_new(self, ticket=None):
        ticket = ticket or self.ticket()
        EmailNotification.objects.queue_new_ticket(ticket)  # one row each for the agent and the admin
        return ticket

    def count(self, status):
        return EmailNotification.objects.filter(status=status).count()


@patch.dict(os.environ, CONFIGURED)
class BuildBodyTests(EmailTestCase):
    def test_new_ticket_email_has_the_ticket_details_and_a_link(self):
        ticket = self.queue_new(self.ticket(subject="Printer & scanner"))
        note = EmailNotification.objects.select_related("ticket", "recipient").get(recipient=self.agent)
        body = build_body(note)
        self.assertIn(ticket.reference, body)
        self.assertIn("Printer & scanner", body)
        self.assertNotIn("&amp;", body)  # plain text, so nothing is HTML-escaped
        self.assertIn("Printers", body)
        link = "https://helpdesk.example.com" + reverse("tickets:ticket_detail", args=[ticket.pk])
        self.assertIn(link, body)

    def test_no_link_when_the_site_address_isnt_set(self):
        self.queue_new()
        os.environ.pop("SITE_URL")
        note = EmailNotification.objects.select_related("ticket", "recipient").get(recipient=self.agent)
        self.assertNotIn("Open it here", build_body(note))

    def test_assigned_email_says_so(self):
        ticket = self.ticket()
        EmailNotification.objects.queue_assigned(ticket, agent=self.agent, by=self.admin)
        note = EmailNotification.objects.select_related("ticket", "recipient").get(recipient=self.agent)
        body = build_body(note)
        self.assertIn("assigned to you", body)
        self.assertIn(ticket.reference, body)


@patch.dict(os.environ, CONFIGURED)
class SendEmailTests(EmailTestCase):
    def test_posts_the_email_to_resend(self):
        with patch("tickets.emailing.urllib.request.urlopen") as urlopen:
            send_email("agent@maforigroup.co.za", "Hello", "Body text")
        request = urlopen.call_args[0][0]
        self.assertEqual(request.full_url, "https://api.resend.com/emails")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
        self.assertEqual(request.get_header("Content-type"), "application/json")
        payload = json.loads(request.data)
        self.assertEqual(payload["from"], "Mafori IT Helpdesk <helpdesk@example.com>")
        self.assertEqual(payload["to"], ["agent@maforigroup.co.za"])
        self.assertEqual(payload["subject"], "Hello")
        self.assertEqual(payload["text"], "Body text")

    def test_the_request_says_who_is_calling(self):
        with patch("tickets.emailing.urllib.request.urlopen") as urlopen:
            send_email("agent@maforigroup.co.za", "Hello", "Body")
        request = urlopen.call_args[0][0]
        self.assertTrue(request.get_header("User-agent"))  # Resend refuses requests without one

    def test_the_sender_name_can_be_changed_and_is_quoted_when_needed(self):
        with patch.dict(os.environ, {"EMAIL_FROM_NAME": "Helpdesk, Mafori"}):
            with patch("tickets.emailing.urllib.request.urlopen") as urlopen:
                send_email("agent@maforigroup.co.za", "Hello", "Body")
        payload = json.loads(urlopen.call_args[0][0].data)
        self.assertEqual(payload["from"], '"Helpdesk, Mafori" <helpdesk@example.com>')

    def test_a_refused_email_becomes_an_email_error(self):
        refused = urllib.error.HTTPError("https://x", 401, "Unauthorized", {}, io.BytesIO(b"API key is invalid"))
        with patch("tickets.emailing.urllib.request.urlopen", side_effect=refused):
            with self.assertRaisesMessage(EmailError, "Resend refused the email (HTTP 401)"):
                send_email("agent@maforigroup.co.za", "Hello", "Body")

    def test_a_network_problem_becomes_an_email_error(self):
        with patch("tickets.emailing.urllib.request.urlopen", side_effect=urllib.error.URLError("no route")):
            with self.assertRaisesMessage(EmailError, "Couldn't reach Resend"):
                send_email("agent@maforigroup.co.za", "Hello", "Body")


@patch.dict(os.environ, CONFIGURED)
class SendWaitingTests(EmailTestCase):
    def test_sends_each_waiting_email_and_marks_it_sent(self):
        self.queue_new()
        with patch("tickets.emailing.send_email") as fake:
            sent = send_waiting()
        self.assertEqual(sent, 2)
        self.assertEqual(fake.call_count, 2)
        sent_to = {call.args[0] for call in fake.call_args_list}
        self.assertEqual(sent_to, {"agent@maforigroup.co.za", "admin@maforigroup.co.za"})
        self.assertEqual(self.count(Status.SENT), 2)
        self.assertEqual(EmailNotification.objects.filter(sent_at__isnull=False).count(), 2)

    def test_a_failure_is_recorded_and_the_others_still_go(self):
        self.queue_new()
        with patch("tickets.emailing.send_email", side_effect=[EmailError("boom"), None]):
            sent = send_waiting()
        self.assertEqual(sent, 1)
        failed = EmailNotification.objects.get(status=Status.FAILED)
        self.assertEqual(failed.attempts, 1)
        self.assertIn("boom", failed.last_error)
        self.assertEqual(self.count(Status.SENT), 1)

    def test_a_failed_email_is_tried_again_next_time(self):
        self.queue_new()
        with patch("tickets.emailing.send_email", side_effect=EmailError("down")):
            send_waiting()
        self.assertEqual(self.count(Status.FAILED), 2)
        with patch("tickets.emailing.send_email"):
            sent = send_waiting()
        self.assertEqual(sent, 2)
        self.assertEqual(self.count(Status.SENT), 2)

    def test_gives_up_after_five_attempts(self):
        self.queue_new()
        EmailNotification.objects.update(status=Status.FAILED, attempts=5)
        with patch("tickets.emailing.send_email") as fake:
            sent = send_waiting()
        self.assertEqual(sent, 0)
        fake.assert_not_called()

    def test_already_sent_emails_are_never_sent_again(self):
        self.queue_new()
        with patch("tickets.emailing.send_email") as fake:
            send_waiting()
            send_waiting()
        self.assertEqual(fake.call_count, 2)


class NotConfiguredTests(EmailTestCase):
    def test_nothing_is_sent_without_a_key_and_the_emails_keep_waiting(self):
        self.queue_new()
        with patch.dict(os.environ, CONFIGURED):
            os.environ.pop("RESEND_API_KEY")
            with patch("tickets.emailing.send_email") as fake, self.assertLogs("tickets.emailing", "WARNING"):
                sent = send_waiting()
        self.assertEqual(sent, 0)
        fake.assert_not_called()
        self.assertEqual(self.count(Status.PENDING), 2)

    def test_an_old_brevo_key_alone_does_not_count_as_set_up(self):
        self.queue_new()
        with patch.dict(os.environ, {"BREVO_API_KEY": "old", "EMAIL_FROM_ADDRESS": "helpdesk@example.com"}):
            os.environ.pop("RESEND_API_KEY", None)
            with patch("tickets.emailing.send_email") as fake, self.assertLogs("tickets.emailing", "WARNING"):
                sent = send_waiting()
        self.assertEqual(sent, 0)
        fake.assert_not_called()


class NotifyTests(EmailTestCase):
    def test_new_ticket_queues_emails_and_sends_after_commit(self):
        ticket = self.ticket()
        with patch("tickets.emailing._start_background_send") as start:
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                notify_new_ticket(ticket)
        self.assertEqual(len(callbacks), 1)
        start.assert_called_once()
        self.assertEqual(EmailNotification.objects.filter(ticket=ticket).count(), 2)

    def test_a_queueing_problem_never_breaks_logging_a_ticket(self):
        ticket = self.ticket()
        with patch.object(EmailNotification.objects, "queue_new_ticket", side_effect=RuntimeError("db hiccup")):
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                with self.assertLogs("tickets.emailing", "ERROR"):
                    notify_new_ticket(ticket)  # must not raise
        self.assertEqual(len(callbacks), 0)

    def test_assigning_a_ticket_emails_the_agent_after_commit(self):
        ticket = self.ticket()
        with patch("tickets.emailing._start_background_send") as start:
            with self.captureOnCommitCallbacks(execute=True):
                assign_ticket(ticket, self.admin, self.agent)
        start.assert_called()  # the assigned email, and now the "taken" emails too
        note = EmailNotification.objects.get(ticket=ticket, kind=EmailNotification.Kind.ASSIGNED)
        self.assertEqual(note.to_email, "agent@maforigroup.co.za")

    def test_no_email_when_the_agent_turned_assigned_emails_off(self):
        ticket = self.ticket()
        with patch("tickets.emailing._start_background_send"):
            assign_ticket(ticket, self.admin, self.quiet_agent)
        self.assertFalse(EmailNotification.objects.filter(ticket=ticket, kind=EmailNotification.Kind.ASSIGNED).exists())

    def test_notify_assigned_skips_someone_assigning_it_to_themselves(self):
        ticket = self.ticket()
        with patch("tickets.emailing._start_background_send"):
            notify_assigned(ticket, self.admin, self.admin)
        self.assertFalse(EmailNotification.objects.filter(ticket=ticket).exists())

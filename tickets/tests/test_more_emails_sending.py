"""The resolved and new-reply emails: when they are queued, what they say, and what they never do."""

import os
from unittest.mock import patch

from django.test import TestCase

from accounts.models import User
from tickets import emailing
from tickets.emailing import EmailError, build_body, send_waiting
from tickets.managers import EmailNotificationQuerySet
from tickets.models import Category, EmailNotification, Ticket
from tickets.services import add_comment, change_status

Status = Ticket.Status
Kind = EmailNotification.Kind

CONFIGURED = {
    "BREVO_API_KEY": "test-key",
    "EMAIL_FROM_ADDRESS": "helpdesk@example.com",
    "SITE_URL": "https://site.test",
}


class MoreEmailsTestCase(TestCase):
    def setUp(self):
        category = Category.objects.create(name="Printers")
        self.requester = User.objects.create_user("emp@maforigroup.co.za", "Pass-word-2026", first_name="Emma")
        self.agent = User.objects.create_user(
            "agent@maforigroup.co.za", "Pass-word-2026", role=User.Role.AGENT, first_name="Ann", last_name="Agent"
        )
        self.other_agent = User.objects.create_user(
            "other@maforigroup.co.za", "Pass-word-2026", role=User.Role.AGENT, first_name="Olga"
        )
        self.ticket = Ticket.objects.create(
            subject="Printer jammed", description="Paper stuck", category=category, requester=self.requester
        )
        Ticket.objects.filter(pk=self.ticket.pk).update(status=Status.IN_PROGRESS, assigned_to=self.agent)
        self.ticket.refresh_from_db()

    def rows(self, kind):
        return list(EmailNotification.objects.filter(kind=kind))


class TemplatesTests(TestCase):
    def test_every_kind_has_a_template(self):
        for kind in Kind.values:
            self.assertIn(kind, emailing.TEMPLATES)


class ResolvedEmailTests(MoreEmailsTestCase):
    def test_resolving_queues_one_email_to_the_requester(self):
        change_status(self.ticket, self.agent, Status.RESOLVED, "Cleared the jam.")
        rows = self.rows(Kind.RESOLVED)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].to_email, self.requester.email)
        self.assertIn(self.ticket.reference, rows[0].subject)

    def test_other_status_changes_queue_nothing(self):
        change_status(self.ticket, self.agent, Status.ON_HOLD)
        self.assertEqual(EmailNotification.objects.count(), 0)

    def test_a_requester_who_opted_out_gets_nothing(self):
        User.objects.filter(pk=self.requester.pk).update(notify_own_tickets=False)
        change_status(self.ticket, self.agent, Status.RESOLVED, "Done.")
        self.assertEqual(self.rows(Kind.RESOLVED), [])

    def test_a_failure_while_queueing_never_stops_the_ticket_being_resolved(self):
        with patch.object(EmailNotificationQuerySet, "queue_resolved", side_effect=RuntimeError("boom")):
            with self.assertLogs("tickets.emailing", "ERROR"):
                change_status(self.ticket, self.agent, Status.RESOLVED, "Done.")
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, Status.RESOLVED)

    def test_sending_starts_only_after_the_change_is_committed(self):
        with patch("tickets.emailing._start_background_send") as start:
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                change_status(self.ticket, self.agent, Status.RESOLVED, "Done.")
        self.assertEqual(len(callbacks), 1)
        start.assert_called_once()

    @patch.dict(os.environ, CONFIGURED)
    def test_the_email_has_the_note_and_the_link(self):
        change_status(self.ticket, self.agent, Status.RESOLVED, "Cleared the jam.")
        body = build_body(self.rows(Kind.RESOLVED)[0])
        self.assertIn("Cleared the jam.", body)
        self.assertIn("Reopen", body)
        self.assertIn(f"https://site.test/tickets/{self.ticket.pk}/", body)
        self.assertIn("Hi Emma", body)


class CommentEmailTests(MoreEmailsTestCase):
    def test_a_reply_from_the_requester_goes_to_the_agent_only(self):
        comment = add_comment(self.ticket, self.requester, "Still jammed")
        rows = self.rows(Kind.COMMENT)
        self.assertEqual([row.to_email for row in rows], [self.agent.email])
        self.assertEqual(rows[0].comment, comment)

    def test_a_reply_from_the_agent_goes_to_the_requester_only(self):
        add_comment(self.ticket, self.agent, "Try now")
        self.assertEqual([row.to_email for row in self.rows(Kind.COMMENT)], [self.requester.email])

    def test_internal_notes_never_queue_anything(self):
        add_comment(self.ticket, self.agent, "Secret: replace the roller", is_internal=True)
        self.assertEqual(EmailNotification.objects.count(), 0)

    def test_a_reply_on_an_unassigned_ticket_from_the_requester_queues_nothing(self):
        Ticket.objects.filter(pk=self.ticket.pk).update(assigned_to=None, status=Status.OPEN)
        add_comment(self.ticket, self.requester, "Anyone there?")
        self.assertEqual(EmailNotification.objects.count(), 0)

    def test_a_failure_while_queueing_never_stops_the_comment(self):
        with patch.object(EmailNotificationQuerySet, "queue_comment", side_effect=RuntimeError("boom")):
            with self.assertLogs("tickets.emailing", "ERROR"):
                comment = add_comment(self.ticket, self.agent, "Try now")
        self.assertTrue(self.ticket.comments.filter(pk=comment.pk).exists())

    @patch.dict(os.environ, CONFIGURED)
    def test_the_email_quotes_the_reply_and_says_who_wrote_it(self):
        add_comment(self.ticket, self.agent, "Please restart the printer")
        body = build_body(self.rows(Kind.COMMENT)[0])
        self.assertIn("Please restart the printer", body)
        self.assertIn("Ann Agent wrote", body)
        self.assertIn(f"https://site.test/tickets/{self.ticket.pk}/", body)

    def test_an_internal_note_is_refused_even_if_a_row_points_at_it(self):
        note = add_comment(self.ticket, self.agent, "Secret", is_internal=True)
        row = EmailNotification.objects.create(
            kind=Kind.COMMENT,
            ticket=self.ticket,
            comment=note,
            recipient=self.requester,
            to_email=self.requester.email,
            subject="x",
        )
        with self.assertRaises(EmailError):
            build_body(row)

    @patch.dict(os.environ, CONFIGURED)
    def test_send_waiting_sends_the_reply_and_marks_it_sent(self):
        add_comment(self.ticket, self.agent, "Try now")
        with patch("tickets.emailing.send_email") as send:
            sent = send_waiting()
        self.assertEqual(sent, 1)
        to_email, subject, body = send.call_args.args
        self.assertEqual(to_email, self.requester.email)
        self.assertIn("Try now", body)
        self.assertEqual(self.rows(Kind.COMMENT)[0].status, EmailNotification.Status.SENT)

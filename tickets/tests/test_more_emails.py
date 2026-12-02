from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from tickets.models import Category, EmailNotification, Ticket, TicketComment


class MoreEmailsTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user("staff@maforigroup.co.za", "x")
        cls.agent = User.objects.create_user("agent@maforigroup.co.za", "x", role=User.Role.AGENT)
        cls.other_agent = User.objects.create_user("agent2@maforigroup.co.za", "x", role=User.Role.AGENT)
        cls.category = Category.objects.create(name="Printers")

    def ticket(self, assigned=True):
        return Ticket.objects.create(
            subject="Printer jammed",
            description="Paper stuck",
            category=self.category,
            requester=self.staff,
            assigned_to=self.agent if assigned else None,
        )

    def comment(self, ticket, author, internal=False):
        return TicketComment.objects.create(ticket=ticket, author=author, body="Any update?", is_internal=internal)

    def emails(self):
        return sorted(EmailNotification.objects.values_list("to_email", flat=True))


class OwnTicketSettingTests(MoreEmailsTestCase):
    def test_on_by_default_for_everyone(self):
        self.assertTrue(self.staff.notify_own_tickets)
        self.assertTrue(self.staff.wants_own_ticket_emails())

    def test_off_when_opted_out_or_switched_off(self):
        self.staff.notify_own_tickets = False
        self.assertFalse(self.staff.wants_own_ticket_emails())
        gone = User.objects.create_user("gone@maforigroup.co.za", "x", is_active=False)
        self.assertFalse(gone.wants_own_ticket_emails())

    def test_setting_shows_on_the_user_page(self):
        admin = User.objects.create_user("admin@maforigroup.co.za", "x", role=User.Role.ADMIN)
        self.client.force_login(admin)
        response = self.client.get(reverse("admin:accounts_user_change", args=[self.staff.pk]))
        self.assertContains(response, "Email me about tickets I logged")


class QueueResolvedTests(MoreEmailsTestCase):
    def test_emails_the_requester(self):
        ticket = self.ticket()
        note = EmailNotification.objects.queue_resolved(ticket, by=self.agent)
        self.assertEqual(note.kind, EmailNotification.Kind.RESOLVED)
        self.assertEqual(note.to_email, "staff@maforigroup.co.za")
        self.assertIn(ticket.reference, note.subject)

    def test_not_when_they_opted_out_or_resolved_it_themselves(self):
        ticket = self.ticket()
        self.assertIsNone(EmailNotification.objects.queue_resolved(ticket, by=self.staff))
        self.staff.notify_own_tickets = False
        self.staff.save()
        ticket.refresh_from_db()
        self.assertIsNone(EmailNotification.objects.queue_resolved(ticket, by=self.agent))
        self.assertFalse(EmailNotification.objects.exists())

    def test_resolving_again_after_a_reopen_emails_again(self):
        ticket = self.ticket()
        EmailNotification.objects.queue_resolved(ticket, by=self.agent)
        EmailNotification.objects.queue_resolved(ticket, by=self.agent)
        self.assertEqual(EmailNotification.objects.filter(kind="RESOLVED").count(), 2)


class QueueCommentTests(MoreEmailsTestCase):
    def test_agent_reply_emails_the_requester(self):
        ticket = self.ticket()
        rows = EmailNotification.objects.queue_comment(self.comment(ticket, self.agent))
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.emails(), ["staff@maforigroup.co.za"])
        note = EmailNotification.objects.get()
        self.assertEqual(note.kind, EmailNotification.Kind.COMMENT)
        self.assertEqual(note.comment.body, "Any update?")

    def test_requester_reply_emails_the_assigned_agent(self):
        ticket = self.ticket()
        EmailNotification.objects.queue_comment(self.comment(ticket, self.staff))
        self.assertEqual(self.emails(), ["agent@maforigroup.co.za"])

    def test_requester_reply_on_an_unassigned_ticket_emails_nobody(self):
        ticket = self.ticket(assigned=False)
        self.assertEqual(EmailNotification.objects.queue_comment(self.comment(ticket, self.staff)), [])

    def test_another_agents_reply_emails_both_sides(self):
        ticket = self.ticket()
        EmailNotification.objects.queue_comment(self.comment(ticket, self.other_agent))
        self.assertEqual(self.emails(), ["agent@maforigroup.co.za", "staff@maforigroup.co.za"])

    def test_internal_notes_never_send_anything(self):
        ticket = self.ticket()
        self.assertEqual(
            EmailNotification.objects.queue_comment(self.comment(ticket, self.other_agent, internal=True)), []
        )
        self.assertFalse(EmailNotification.objects.exists())

    def test_opt_outs_are_respected(self):
        ticket = self.ticket()
        self.staff.notify_own_tickets = False
        self.staff.save()
        self.agent.notify_assigned = False
        self.agent.save()
        ticket.refresh_from_db()
        self.assertEqual(EmailNotification.objects.queue_comment(self.comment(ticket, self.other_agent)), [])

    def test_agent_who_logged_their_own_ticket_gets_one_email_not_two(self):
        ticket = Ticket.objects.create(
            subject="My laptop", description="d", category=self.category, requester=self.agent, assigned_to=self.agent
        )
        EmailNotification.objects.queue_comment(self.comment(ticket, self.other_agent))
        self.assertEqual(self.emails(), ["agent@maforigroup.co.za"])

    def test_to_send_includes_the_comment_without_extra_queries(self):
        ticket = self.ticket()
        EmailNotification.objects.queue_comment(self.comment(ticket, self.agent))
        with self.assertNumQueries(1):
            notes = list(EmailNotification.objects.to_send())
            self.assertEqual(notes[0].comment.author.email, "agent@maforigroup.co.za")

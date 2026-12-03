from django.test import TestCase

from accounts.models import User
from tickets.models import Category, EmailNotification, Ticket


class QueueTakenTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user("staff@maforigroup.co.za", "x")
        cls.jack = User.objects.create_user(
            "jack@maforigroup.co.za", "x", role=User.Role.AGENT, first_name="Jack", last_name="M"
        )
        cls.agent2 = User.objects.create_user("agent2@maforigroup.co.za", "x", role=User.Role.AGENT)
        cls.admin = User.objects.create_user("admin@maforigroup.co.za", "x", role=User.Role.ADMIN)
        cls.quiet = User.objects.create_user(
            "quiet@maforigroup.co.za", "x", role=User.Role.AGENT, notify_new_tickets=False
        )
        cls.gone = User.objects.create_user("gone@maforigroup.co.za", "x", role=User.Role.AGENT, is_active=False)
        cls.category = Category.objects.create(name="Printers")

    def ticket(self, requester=None):
        return Ticket.objects.create(
            subject="Printer jammed", description="d", category=self.category, requester=requester or self.staff
        )

    def emails(self):
        return sorted(EmailNotification.objects.values_list("to_email", flat=True))

    def test_admin_assigns_requester_and_rest_of_team_are_told(self):
        ticket = self.ticket()
        rows = EmailNotification.objects.queue_taken(ticket, agent=self.jack, by=self.admin)
        self.assertEqual(len(rows), 2)
        # not Jack (gets "assigned to you"), not the admin who assigned it, not the opted-out or switched-off agents
        self.assertEqual(self.emails(), ["agent2@maforigroup.co.za", "staff@maforigroup.co.za"])
        note = EmailNotification.objects.first()
        self.assertEqual(note.kind, EmailNotification.Kind.TAKEN)
        self.assertIn("Jack M is handling", note.subject)
        self.assertIn(ticket.reference, note.subject)

    def test_agent_takes_it_themselves(self):
        ticket = self.ticket()
        EmailNotification.objects.queue_taken(ticket, agent=self.jack, by=self.jack)
        self.assertEqual(
            self.emails(), ["admin@maforigroup.co.za", "agent2@maforigroup.co.za", "staff@maforigroup.co.za"]
        )

    def test_requester_who_opted_out_only_skips_their_own_email(self):
        self.staff.notify_own_tickets = False
        self.staff.save()
        ticket = self.ticket()
        EmailNotification.objects.queue_taken(ticket, agent=self.jack, by=self.admin)
        self.assertEqual(self.emails(), ["agent2@maforigroup.co.za"])

    def test_it_person_who_logged_it_gets_one_email(self):
        ticket = self.ticket(requester=self.agent2)
        EmailNotification.objects.queue_taken(ticket, agent=self.jack, by=self.admin)
        self.assertEqual(self.emails(), ["agent2@maforigroup.co.za"])

    def test_agent_who_logged_it_and_takes_it_gets_nothing(self):
        ticket = self.ticket(requester=self.jack)
        EmailNotification.objects.queue_taken(ticket, agent=self.jack, by=self.jack)
        self.assertNotIn("jack@maforigroup.co.za", self.emails())

    def test_no_agent_queues_nothing(self):
        self.assertEqual(EmailNotification.objects.queue_taken(self.ticket(), agent=None, by=self.admin), [])
        self.assertFalse(EmailNotification.objects.exists())

    def test_reassigning_tells_everyone_again(self):
        ticket = self.ticket()
        EmailNotification.objects.queue_taken(ticket, agent=self.jack, by=self.admin)
        EmailNotification.objects.queue_taken(ticket, agent=self.agent2, by=self.admin)
        self.assertEqual(EmailNotification.objects.filter(kind="TAKEN").count(), 4)

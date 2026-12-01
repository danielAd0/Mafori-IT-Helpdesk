from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, TestCase

from accounts.models import User
from tickets.context import it_queue_badge
from tickets.models import Category, Ticket
from tickets.services import assign_ticket


class ItQueueBadgeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.employee = User.objects.create_user("staff@maforigroup.co.za", "x")
        cls.agent = User.objects.create_user("agent@maforigroup.co.za", "x", role=User.Role.AGENT)
        cls.admin = User.objects.create_user("admin@maforigroup.co.za", "x", role=User.Role.ADMIN)
        cls.category = Category.objects.create(name="Printers")

    def ticket(self):
        return Ticket.objects.create(
            subject="Printer jammed", description="Paper stuck", category=self.category, requester=self.employee
        )

    def context_for(self, user):
        request = RequestFactory().get("/")
        request.user = user
        return it_queue_badge(request)

    def test_counts_tickets_nobody_has_picked_up(self):
        self.ticket()
        self.ticket()
        taken = self.ticket()
        assign_ticket(taken, self.admin, self.agent)
        self.assertEqual(self.context_for(self.agent), {"unassigned_count": 2})
        self.assertEqual(self.context_for(self.admin), {"unassigned_count": 2})

    def test_zero_when_the_queue_is_clear(self):
        self.assertEqual(self.context_for(self.agent), {"unassigned_count": 0})

    def test_employees_get_nothing(self):
        self.ticket()
        self.assertEqual(self.context_for(self.employee), {})

    def test_logged_out_visitors_get_nothing(self):
        self.assertEqual(self.context_for(AnonymousUser()), {})

    def test_an_unsaved_user_costs_no_database_query(self):
        unsaved = User(email="new@maforigroup.co.za", role=User.Role.AGENT)
        with self.assertNumQueries(0):
            self.assertEqual(self.context_for(unsaved), {})

    def test_the_processor_is_switched_on_in_settings(self):
        processors = settings.TEMPLATES[0]["OPTIONS"]["context_processors"]
        self.assertIn("tickets.context.it_queue_badge", processors)

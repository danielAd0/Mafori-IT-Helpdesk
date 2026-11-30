"""An IT agent can't assign a ticket to themselves; an admin can."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from tickets.models import Category, Ticket
from tickets.services import WorkflowError, assign_ticket

Status = Ticket.Status


def make_user(email, role="EMPLOYEE"):
    return get_user_model().objects.create_user(email=email, password="Tr1cky-Horse-Battery!", role=role)


class SelfAssignTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = make_user("alice@maforigroup.co.za")
        cls.agent = make_user("agent@maforigroup.co.za", "AGENT")
        cls.other_agent = make_user("agent2@maforigroup.co.za", "AGENT")
        cls.admin = make_user("boss@maforigroup.co.za", "ADMIN")
        cls.category = Category.objects.create(name="Laptop")

    def make_ticket(self, requester):
        return Ticket.objects.create(
            subject="Laptop slow", description="It crawls.", category=self.category, requester=requester
        )


class ServiceTests(SelfAssignTestCase):
    def test_an_agent_cannot_assign_a_ticket_to_themselves(self):
        ticket = self.make_ticket(self.alice)
        with self.assertRaises(WorkflowError):
            assign_ticket(ticket, self.agent, self.agent)
        ticket.refresh_from_db()
        self.assertIsNone(ticket.assigned_to)
        self.assertEqual(ticket.status, Status.OPEN)
        self.assertEqual(ticket.history.count(), 0)

    def test_an_agent_cannot_assign_themselves_a_ticket_they_logged(self):
        ticket = self.make_ticket(self.agent)
        with self.assertRaises(WorkflowError):
            assign_ticket(ticket, self.agent, self.agent)
        self.assertIsNone(Ticket.objects.get(pk=ticket.pk).assigned_to)

    def test_an_agent_can_assign_a_ticket_to_another_agent(self):
        ticket = self.make_ticket(self.alice)
        assign_ticket(ticket, self.agent, self.other_agent)
        ticket.refresh_from_db()
        self.assertEqual(ticket.assigned_to, self.other_agent)
        self.assertEqual(ticket.status, Status.ASSIGNED)

    def test_an_admin_can_assign_a_ticket_to_an_agent(self):
        ticket = self.make_ticket(self.alice)
        assign_ticket(ticket, self.admin, self.agent)
        self.assertEqual(Ticket.objects.get(pk=ticket.pk).assigned_to, self.agent)

    def test_an_admin_can_assign_a_ticket_to_themselves(self):
        ticket = self.make_ticket(self.alice)
        assign_ticket(ticket, self.admin, self.admin)
        ticket.refresh_from_db()
        self.assertEqual(ticket.assigned_to, self.admin)
        self.assertEqual(ticket.status, Status.ASSIGNED)


class ButtonTests(SelfAssignTestCase):
    def setUp(self):
        self.ticket = self.make_ticket(self.alice)
        self.assign_url = reverse("tickets:ticket_assign", args=[self.ticket.pk])
        self.detail_url = reverse("tickets:ticket_detail", args=[self.ticket.pk])

    def test_the_assign_button_refuses_an_agent_assigning_themselves(self):
        self.client.force_login(self.agent)
        response = self.client.post(self.assign_url, {"agent": self.agent.pk}, follow=True)
        self.assertContains(response, "can&#x27;t assign tickets to themselves")
        self.assertIsNone(Ticket.objects.get(pk=self.ticket.pk).assigned_to)

    def test_the_assign_list_leaves_out_the_agents_own_name(self):
        self.client.force_login(self.agent)
        response = self.client.get(self.detail_url)
        self.assertNotContains(response, ">agent@maforigroup.co.za</option>")
        self.assertContains(response, ">agent2@maforigroup.co.za</option>")

    def test_the_assign_list_lets_an_admin_pick_themselves(self):
        self.client.force_login(self.admin)
        response = self.client.get(self.detail_url)
        self.assertContains(response, ">boss@maforigroup.co.za</option>")

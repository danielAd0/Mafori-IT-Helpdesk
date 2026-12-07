"""The queue's agent filter: show=agent-<pk>, and the agent_options the menu is built from."""

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from tickets.models import Category, Ticket


class QueueAgentFilterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user("viewer@maforigroup.co.za", "x", role=User.Role.AGENT, first_name="Vusi")
        cls.sipho = User.objects.create_user("sipho@maforigroup.co.za", "x", role=User.Role.AGENT, first_name="Sipho")
        cls.anele = User.objects.create_user("anele@maforigroup.co.za", "x", role=User.Role.ADMIN, first_name="Anele")
        cls.gone = User.objects.create_user("gone@maforigroup.co.za", "x", role=User.Role.AGENT, first_name="Bheki")
        User.objects.filter(pk=cls.gone.pk).update(is_active=False)
        cls.employee = User.objects.create_user("emp@maforigroup.co.za", "x", first_name="Lerato")
        cls.category = Category.objects.create(name="Network")

        cls.mine = cls.ticket(assigned_to=cls.viewer)
        cls.sipho_ticket = cls.ticket(assigned_to=cls.sipho)
        cls.anele_ticket = cls.ticket(assigned_to=cls.anele)
        cls.nobody_ticket = cls.ticket()

    @classmethod
    def ticket(cls, **extra):
        return Ticket.objects.create(
            subject="Wi-Fi down", description="d", category=cls.category, requester=cls.employee, **extra
        )

    def queue(self, show=None, user=None):
        self.client.force_login(user or self.viewer)
        url = reverse("tickets:queue")
        return self.client.get(url, {"show": show} if show is not None else {})

    def shown(self, response):
        return {ticket.pk for ticket in response.context["tickets"]}


class AgentOptionsTests(QueueAgentFilterTests):
    def test_the_menu_lists_the_other_active_it_people_ordered_by_name(self):
        response = self.queue()
        self.assertEqual(
            response.context["agent_options"],
            [
                {"value": f"agent-{self.anele.pk}", "label": "Anele"},
                {"value": f"agent-{self.sipho.pk}", "label": "Sipho"},
            ],
        )

    def test_the_person_viewing_is_not_in_their_own_menu(self):
        values = [option["value"] for option in self.queue().context["agent_options"]]
        self.assertNotIn(f"agent-{self.viewer.pk}", values)

    def test_deactivated_people_and_employees_are_not_offered(self):
        values = [option["value"] for option in self.queue().context["agent_options"]]
        self.assertNotIn(f"agent-{self.gone.pk}", values)
        self.assertNotIn(f"agent-{self.employee.pk}", values)

    def test_a_person_with_no_name_shows_their_email(self):
        nameless = User.objects.create_user("nameless@maforigroup.co.za", "x", role=User.Role.AGENT)
        labels = [option["label"] for option in self.queue().context["agent_options"]]
        self.assertIn(nameless.email, labels)

    def test_with_nobody_else_the_menu_has_no_options(self):
        alone = User.objects.create_user("alone@maforigroup.co.za", "x", role=User.Role.AGENT)
        User.objects.exclude(pk=alone.pk).update(is_active=False)
        self.assertEqual(self.queue(user=alone).context["agent_options"], [])

    def test_the_page_shows_the_options(self):
        response = self.queue()
        self.assertContains(response, f"agent-{self.sipho.pk}")
        self.assertContains(response, f"agent-{self.anele.pk}")


class AgentFilterTests(QueueAgentFilterTests):
    def test_one_agents_tickets_only(self):
        response = self.queue(f"agent-{self.sipho.pk}")
        self.assertEqual(self.shown(response), {self.sipho_ticket.pk})
        self.assertEqual(response.context["show"], f"agent-{self.sipho.pk}")

    def test_an_admin_can_be_chosen_too(self):
        response = self.queue(f"agent-{self.anele.pk}")
        self.assertEqual(self.shown(response), {self.anele_ticket.pk})

    def test_the_other_filters_still_work(self):
        response = self.queue("mine")
        self.assertEqual(self.shown(response), {self.mine.pk})
        response = self.queue("unassigned")
        self.assertEqual(self.shown(response), {self.nobody_ticket.pk})
        everyone = {self.mine.pk, self.sipho_ticket.pk, self.anele_ticket.pk, self.nobody_ticket.pk}
        self.assertEqual(self.shown(self.queue()), everyone)

    def test_values_that_are_not_offered_are_ignored(self):
        everyone = {self.mine.pk, self.sipho_ticket.pk, self.anele_ticket.pk, self.nobody_ticket.pk}
        for bad in (
            "agent-999999",
            f"agent-{self.gone.pk}",  # deactivated
            f"agent-{self.employee.pk}",  # not IT staff
            f"agent-{self.viewer.pk}",  # their own number: that is "mine"
            "agent-abc",
            "agent-",
            "agent--1",
            "AGENT-1",
            "everyone",
        ):
            with self.subTest(show=bad):
                response = self.queue(bad)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context["show"], "")
                self.assertEqual(self.shown(response), everyone)

    def test_employees_still_cannot_open_the_queue(self):
        response = self.queue(f"agent-{self.sipho.pk}", user=self.employee)
        self.assertNotEqual(response.status_code, 200)

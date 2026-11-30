"""Re-categorising a ticket (Milestone 5): the service, the button and the history row."""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import reverse

from tickets.models import Category, Ticket, TicketHistory
from tickets.services import WorkflowError, assign_ticket, change_category, change_status

Status = Ticket.Status


def make_user(email, role="EMPLOYEE"):
    return get_user_model().objects.create_user(email=email, password="Tr1cky-Horse-Battery!", role=role)


class CategoryTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = make_user("alice@maforigroup.co.za")
        cls.agent = make_user("agent@maforigroup.co.za", "AGENT")
        cls.admin = make_user("boss@maforigroup.co.za", "ADMIN")
        cls.laptop = Category.objects.create(name="Laptop")
        cls.printer = Category.objects.create(name="Printer")
        cls.retired = Category.objects.create(name="Old fax", is_active=False)

    def setUp(self):
        self.ticket = Ticket.objects.create(
            subject="Prints blank pages",
            description="Every page is empty.",
            category=self.laptop,
            requester=self.alice,
        )

    def url(self):
        return reverse("tickets:ticket_category", args=[self.ticket.pk])

    def reload(self):
        self.ticket.refresh_from_db()
        return self.ticket


class ChangeCategoryServiceTests(CategoryTestCase):
    def test_an_agent_can_change_the_category_and_it_is_recorded(self):
        change_category(self.ticket, self.agent, self.printer)
        self.assertEqual(self.reload().category, self.printer)
        row = self.ticket.history.get(field=TicketHistory.Field.CATEGORY)
        self.assertEqual(row.old_value, "Laptop")
        self.assertEqual(row.new_value, "Printer")
        self.assertEqual(row.changed_by, self.agent)

    def test_choosing_the_same_category_changes_nothing_and_writes_no_history(self):
        change_category(self.ticket, self.agent, self.laptop)
        self.assertEqual(self.ticket.history.count(), 0)

    def test_a_retired_category_is_refused(self):
        with self.assertRaises(WorkflowError):
            change_category(self.ticket, self.agent, self.retired)
        self.assertEqual(self.reload().category, self.laptop)

    def test_no_category_is_refused(self):
        with self.assertRaises(WorkflowError):
            change_category(self.ticket, self.agent, None)

    def test_an_employee_cannot_change_the_category(self):
        with self.assertRaises(PermissionDenied):
            change_category(self.ticket, self.alice, self.printer)
        self.assertEqual(self.reload().category, self.laptop)

    def test_a_closed_ticket_cannot_be_re_categorised(self):
        assign_ticket(self.ticket, self.admin, self.agent)
        change_status(self.ticket, self.agent, Status.IN_PROGRESS)
        change_status(self.ticket, self.agent, Status.RESOLVED, "Fixed")
        change_status(self.ticket, self.agent, Status.CLOSED)
        with self.assertRaises(WorkflowError):
            change_category(self.ticket, self.agent, self.printer)
        self.assertEqual(self.reload().category, self.laptop)


class CategoryButtonTests(CategoryTestCase):
    def test_an_agent_can_use_the_button(self):
        self.client.force_login(self.agent)
        response = self.client.post(self.url(), {"category": self.printer.pk}, follow=True)
        self.assertRedirects(response, reverse("tickets:ticket_detail", args=[self.ticket.pk]))
        self.assertContains(response, "Category changed to Printer")
        self.assertEqual(self.reload().category, self.printer)

    def test_a_retired_or_unknown_category_shows_an_error(self):
        self.client.force_login(self.agent)
        for value in (self.retired.pk, 99999, ""):
            response = self.client.post(self.url(), {"category": value}, follow=True)
            self.assertContains(response, "Choose a category")
        self.assertEqual(self.reload().category, self.laptop)

    def test_an_employee_gets_a_403_even_on_their_own_ticket(self):
        self.client.force_login(self.alice)
        self.assertEqual(self.client.post(self.url(), {"category": self.printer.pk}).status_code, 403)
        self.assertEqual(self.reload().category, self.laptop)

    def test_the_button_only_accepts_post(self):
        self.client.force_login(self.agent)
        self.assertEqual(self.client.get(self.url()).status_code, 405)

    def test_anonymous_users_are_sent_to_login(self):
        response = self.client.post(self.url(), {"category": self.printer.pk})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith(reverse("accounts:login")))

    def test_it_staff_see_the_category_menu_and_employees_do_not(self):
        detail = reverse("tickets:ticket_detail", args=[self.ticket.pk])
        self.client.force_login(self.agent)
        self.assertContains(self.client.get(detail), "Change category")
        self.client.force_login(self.alice)
        self.assertNotContains(self.client.get(detail), "Change category")

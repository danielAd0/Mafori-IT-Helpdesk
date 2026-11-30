"""Milestone 5: the buttons on the ticket page (assign, status, priority, comment, reopen)."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from tickets.models import Category, Ticket
from tickets.services import assign_ticket, change_status, next_statuses

Status = Ticket.Status
ACTIONS = ["ticket_assign", "ticket_status", "ticket_priority", "ticket_comment", "ticket_reopen"]


def make_user(email, role="EMPLOYEE"):
    return get_user_model().objects.create_user(email=email, password="Tr1cky-Horse-Battery!", role=role)


class ActionTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = make_user("alice@maforigroup.co.za")
        cls.bob = make_user("bob@maforigroup.co.za")
        cls.agent = make_user("agent@maforigroup.co.za", "AGENT")
        cls.admin = make_user("boss@maforigroup.co.za", "ADMIN")
        cls.other_agent = make_user("agent2@maforigroup.co.za", "AGENT")
        cls.category = Category.objects.create(name="Laptop")

    def setUp(self):
        self.ticket = Ticket.objects.create(
            subject="Laptop slow",
            description="It crawls.",
            category=self.category,
            requester=self.alice,
        )

    def url(self, action):
        return reverse(f"tickets:{action}", args=[self.ticket.pk])

    def detail(self):
        return reverse("tickets:ticket_detail", args=[self.ticket.pk])

    def resolve(self):
        assign_ticket(self.ticket, self.admin, self.agent)
        change_status(self.ticket, self.agent, Status.IN_PROGRESS)
        change_status(self.ticket, self.agent, Status.RESOLVED, "Replaced the battery")

    def close(self):
        self.resolve()
        change_status(self.ticket, self.agent, Status.CLOSED)

    def reload(self):
        self.ticket.refresh_from_db()
        return self.ticket


class AccessTests(ActionTestCase):
    def test_anonymous_users_are_sent_to_login(self):
        for action in ACTIONS:
            response = self.client.post(self.url(action), {})
            self.assertEqual(response.status_code, 302, action)
            self.assertTrue(response["Location"].startswith(reverse("accounts:login")), action)

    def test_employees_cannot_use_the_it_buttons_even_on_their_own_ticket(self):
        self.client.force_login(self.alice)
        posts = {
            "ticket_assign": {"agent": self.agent.pk},
            "ticket_status": {"status": "IN_PROGRESS"},
            "ticket_priority": {"priority": "CRITICAL"},
        }
        for action, data in posts.items():
            self.assertEqual(self.client.post(self.url(action), data).status_code, 403, action)
        ticket = self.reload()
        self.assertEqual(ticket.status, Status.OPEN)
        self.assertEqual(ticket.priority, "MEDIUM")
        self.assertIsNone(ticket.assigned_to)

    def test_every_button_only_accepts_post(self):
        self.client.force_login(self.agent)
        for action in ACTIONS:
            self.assertEqual(self.client.get(self.url(action)).status_code, 405, action)

    def test_someone_elses_ticket_is_a_404_for_comment_and_reopen(self):
        self.client.force_login(self.bob)
        self.assertEqual(self.client.post(self.url("ticket_comment"), {"body": "Me too"}).status_code, 404)
        self.assertEqual(self.client.post(self.url("ticket_reopen")).status_code, 404)


class AssignButtonTests(ActionTestCase):
    def test_an_agent_can_assign_a_ticket(self):
        self.client.force_login(self.agent)
        response = self.client.post(self.url("ticket_assign"), {"agent": self.other_agent.pk}, follow=True)
        self.assertRedirects(response, self.detail())
        self.assertContains(response, "Assigned to")
        ticket = self.reload()
        self.assertEqual(ticket.assigned_to, self.other_agent)
        self.assertEqual(ticket.status, Status.ASSIGNED)

    def test_an_employee_cannot_be_chosen_as_the_assignee(self):
        self.client.force_login(self.agent)
        response = self.client.post(self.url("ticket_assign"), {"agent": self.bob.pk}, follow=True)
        self.assertContains(response, "Choose an agent")
        self.assertIsNone(self.reload().assigned_to)


class StatusButtonTests(ActionTestCase):
    def setUp(self):
        super().setUp()
        assign_ticket(self.ticket, self.admin, self.agent)
        self.client.force_login(self.agent)

    def test_the_full_flow_through_the_buttons(self):
        self.client.post(self.url("ticket_status"), {"status": "IN_PROGRESS"})
        response = self.client.post(
            self.url("ticket_status"),
            {"status": "RESOLVED", "resolution_note": "Replaced the battery"},
            follow=True,
        )
        ticket = self.reload()
        self.assertEqual(ticket.status, Status.RESOLVED)
        self.assertEqual(ticket.resolution_note, "Replaced the battery")
        self.assertContains(response, "Replaced the battery")

    def test_resolving_without_a_note_shows_an_error_and_changes_nothing(self):
        self.client.post(self.url("ticket_status"), {"status": "IN_PROGRESS"})
        response = self.client.post(self.url("ticket_status"), {"status": "RESOLVED"}, follow=True)
        self.assertContains(response, "Add a resolution note")
        self.assertEqual(self.reload().status, Status.IN_PROGRESS)

    def test_a_step_that_is_not_allowed_shows_an_error(self):
        response = self.client.post(self.url("ticket_status"), {"status": "CLOSED"}, follow=True)
        self.assertContains(response, "can&#x27;t move to closed")
        self.assertEqual(self.reload().status, Status.ASSIGNED)

    def test_an_unknown_status_is_refused(self):
        response = self.client.post(self.url("ticket_status"), {"status": "NOPE"}, follow=True)
        self.assertContains(response, "Choose a status")
        self.assertEqual(self.reload().status, Status.ASSIGNED)

    def test_the_menu_only_offers_the_next_steps(self):
        self.assertEqual(next_statuses(self.reload()), [("IN_PROGRESS", "In progress")])


class PriorityButtonTests(ActionTestCase):
    def test_an_agent_can_change_the_priority(self):
        self.client.force_login(self.agent)
        response = self.client.post(self.url("ticket_priority"), {"priority": "CRITICAL"}, follow=True)
        self.assertContains(response, "Priority changed to critical")
        self.assertEqual(self.reload().priority, "CRITICAL")

    def test_an_unknown_priority_is_refused(self):
        self.client.force_login(self.agent)
        response = self.client.post(self.url("ticket_priority"), {"priority": "URGENT"}, follow=True)
        self.assertContains(response, "Choose a priority")
        self.assertEqual(self.reload().priority, "MEDIUM")


class CommentButtonTests(ActionTestCase):
    def test_an_employee_can_comment_on_their_own_ticket(self):
        self.client.force_login(self.alice)
        response = self.client.post(self.url("ticket_comment"), {"body": "Still slow today"}, follow=True)
        self.assertContains(response, "Comment added")
        self.assertContains(response, "Still slow today")
        self.assertFalse(self.ticket.comments.get().is_internal)

    def test_an_employee_cannot_post_an_internal_note(self):
        self.client.force_login(self.alice)
        response = self.client.post(self.url("ticket_comment"), {"body": "secret", "is_internal": "on"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.ticket.comments.count(), 0)

    def test_an_internal_note_is_shown_to_it_but_never_to_the_requester(self):
        self.client.force_login(self.agent)
        self.client.post(self.url("ticket_comment"), {"body": "Disk is failing", "is_internal": "on"})
        self.assertTrue(self.ticket.comments.get().is_internal)
        self.assertContains(self.client.get(self.detail()), "Disk is failing")
        self.client.force_login(self.alice)
        self.assertNotContains(self.client.get(self.detail()), "Disk is failing")

    def test_an_empty_comment_shows_an_error(self):
        self.client.force_login(self.alice)
        response = self.client.post(self.url("ticket_comment"), {"body": "   "}, follow=True)
        self.assertContains(response, "Write a comment first")
        self.assertEqual(self.ticket.comments.count(), 0)


class ReopenButtonTests(ActionTestCase):
    def test_the_requester_can_reopen_a_resolved_ticket(self):
        self.resolve()
        self.client.force_login(self.alice)
        response = self.client.post(self.url("ticket_reopen"), follow=True)
        self.assertContains(response, "Ticket reopened")
        self.assertEqual(self.reload().status, Status.IN_PROGRESS)

    def test_it_staff_who_did_not_log_the_ticket_cannot_reopen_it(self):
        self.resolve()
        self.client.force_login(self.agent)
        self.assertEqual(self.client.post(self.url("ticket_reopen")).status_code, 403)
        self.assertEqual(self.reload().status, Status.RESOLVED)

    def test_an_open_ticket_cannot_be_reopened(self):
        self.client.force_login(self.alice)
        response = self.client.post(self.url("ticket_reopen"), follow=True)
        self.assertContains(response, "Only a resolved ticket can be reopened")


class DetailPageTests(ActionTestCase):
    def test_it_staff_see_the_action_panel(self):
        self.client.force_login(self.agent)
        response = self.client.get(self.detail())
        self.assertContains(response, "IT actions")
        self.assertContains(response, "Internal note")

    def test_an_employee_sees_neither_the_panel_nor_the_internal_box(self):
        self.client.force_login(self.alice)
        response = self.client.get(self.detail())
        self.assertNotContains(response, "IT actions")
        self.assertNotContains(response, "Internal note")
        self.assertContains(response, 'name="body"')

    def test_a_closed_ticket_has_no_forms(self):
        self.close()
        self.client.force_login(self.agent)
        response = self.client.get(self.detail())
        self.assertNotContains(response, "IT actions")
        self.assertNotContains(response, 'name="body"')

    def test_the_reopen_button_shows_only_to_the_requester_of_a_resolved_ticket(self):
        self.client.force_login(self.alice)
        self.assertNotContains(self.client.get(self.detail()), "Reopen this ticket")
        self.resolve()
        self.assertContains(self.client.get(self.detail()), "Reopen this ticket")
        self.client.force_login(self.agent)
        self.assertNotContains(self.client.get(self.detail()), "Reopen this ticket")

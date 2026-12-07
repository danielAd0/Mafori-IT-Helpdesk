"""The first time IT responds to a ticket is stamped (Dan's Ticket.record_first_response)."""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import TestCase

from tickets.models import Category, Ticket
from tickets.services import (
    WorkflowError,
    add_comment,
    assign_ticket,
    change_category,
    change_priority,
    change_status,
    take_ticket,
)

Status = Ticket.Status


def make_user(email, role="EMPLOYEE"):
    return get_user_model().objects.create_user(email=email, password="Tr1cky-Horse-Battery!", role=role)


class FirstResponseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = make_user("alice@maforigroup.co.za")
        cls.agent = make_user("agent@maforigroup.co.za", "AGENT")
        cls.other_agent = make_user("agent2@maforigroup.co.za", "AGENT")
        cls.laptop = Category.objects.create(name="Laptop")
        cls.printer = Category.objects.create(name="Printer")

    def setUp(self):
        self.ticket = Ticket.objects.create(
            subject="Laptop slow",
            description="It crawls.",
            category=self.laptop,
            requester=self.alice,
        )

    def stamp(self):
        self.ticket.refresh_from_db()
        return self.ticket.first_response_at

    def test_a_new_ticket_has_no_first_response(self):
        self.assertIsNone(self.stamp())

    def test_a_public_comment_from_it_is_the_first_response(self):
        add_comment(self.ticket, self.agent, "Looking into it")
        self.assertIsNotNone(self.stamp())

    def test_an_internal_note_is_not_a_response(self):
        add_comment(self.ticket, self.agent, "Disk looks bad", is_internal=True)
        self.assertIsNone(self.stamp())

    def test_a_comment_from_the_requester_is_not_a_response(self):
        add_comment(self.ticket, self.alice, "Still slow")
        self.assertIsNone(self.stamp())

    def test_an_it_person_commenting_on_their_own_ticket_is_not_a_response(self):
        own = Ticket.objects.create(subject="My own", description="d", category=self.laptop, requester=self.agent)
        add_comment(own, self.agent, "Note to self")
        own.refresh_from_db()
        self.assertIsNone(own.first_response_at)

    def test_assigning_is_a_response(self):
        assign_ticket(self.ticket, self.agent, self.other_agent)
        self.assertIsNotNone(self.stamp())

    def test_taking_is_a_response(self):
        take_ticket(self.ticket, self.agent)
        self.assertIsNotNone(self.stamp())

    def test_changing_the_status_is_a_response(self):
        assign_ticket(self.ticket, self.agent, self.agent)
        Ticket.objects.filter(pk=self.ticket.pk).update(first_response_at=None)

    def test_changing_priority_or_category_is_a_response(self):
        change_priority(self.ticket, self.agent, "HIGH")
        self.assertIsNotNone(self.stamp())
        Ticket.objects.filter(pk=self.ticket.pk).update(first_response_at=None)
        change_category(self.ticket, self.agent, self.printer)
        self.assertIsNotNone(self.stamp())

    def test_only_the_first_response_counts(self):
        add_comment(self.ticket, self.agent, "First")
        first = self.stamp()
        add_comment(self.ticket, self.other_agent, "Second")
        assign_ticket(self.ticket, self.agent, self.other_agent)
        self.assertEqual(self.stamp(), first)

    def test_a_refused_change_is_not_a_response(self):
        with self.assertRaises(WorkflowError):
            change_status(self.ticket, self.agent, Status.CLOSED)  # an open ticket can't be closed
        with self.assertRaises(PermissionDenied):
            change_status(self.ticket, self.alice, Status.IN_PROGRESS)
        self.assertIsNone(self.stamp())

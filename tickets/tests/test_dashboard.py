"""Tests for the dashboard and for the buttons' "next" redirect."""

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from tickets.models import Category, Ticket

Status, Priority = Ticket.Status, Ticket.Priority


class DashboardTestCase(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name="Printers")
        self.employee = User.objects.create_user("emp@maforigroup.co.za", "Pass-word-2026", first_name="Emma")
        self.agent = User.objects.create_user(
            "agent@maforigroup.co.za", "Pass-word-2026", role=User.Role.AGENT, first_name="Ann"
        )
        self.other_agent = User.objects.create_user(
            "other@maforigroup.co.za", "Pass-word-2026", role=User.Role.AGENT, first_name="Olga"
        )
        self.admin = User.objects.create_user(
            "admin@maforigroup.co.za", "Pass-word-2026", role=User.Role.ADMIN, first_name="Adam"
        )

    def ticket(self, subject="Printer jammed", status=Status.OPEN, priority=Priority.MEDIUM, agent=None, **extra):
        ticket = Ticket.objects.create(
            subject=subject,
            description="Paper stuck",
            category=self.category,
            requester=self.employee,
        )
        Ticket.objects.filter(pk=ticket.pk).update(status=status, priority=priority, assigned_to=agent, **extra)
        ticket.refresh_from_db()
        return ticket


class DashboardTests(DashboardTestCase):
    def get(self, user):
        self.client.force_login(user)
        return self.client.get(reverse("tickets:dashboard"))

    def test_it_needs_a_login(self):
        response = self.client.get(reverse("tickets:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)

    def test_an_employee_gets_the_simple_page_with_no_it_numbers(self):
        self.ticket(agent=self.agent)
        response = self.get(self.employee)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("my_tickets", response.context)
        self.assertNotIn("my_open_count", response.context)

    def test_an_agent_gets_the_counts(self):
        self.ticket("Unassigned medium")
        self.ticket("Unassigned critical", priority=Priority.CRITICAL)
        self.ticket("Mine, not started", status=Status.ASSIGNED, agent=self.agent)
        self.ticket("Mine, in progress", status=Status.IN_PROGRESS, priority=Priority.HIGH, agent=self.agent)
        self.ticket("Someone else's", status=Status.ASSIGNED, agent=self.other_agent)
        self.ticket("Mine, done today", status=Status.RESOLVED, agent=self.agent, resolved_at=timezone.now())
        self.ticket("Closed and unassigned", status=Status.CLOSED)

        response = self.get(self.agent)
        self.assertEqual(response.status_code, 200)
        context = response.context
        self.assertEqual(context["unassigned_count"], 2)
        self.assertEqual(context["my_open_count"], 2)
        self.assertEqual(context["my_assigned_count"], 1)
        self.assertEqual(context["my_in_progress_count"], 1)
        self.assertEqual(context["urgent_count"], 2)
        self.assertEqual(context["resolved_today_count"], 1)

    def test_a_ticket_resolved_yesterday_is_not_counted_as_today(self):
        yesterday = timezone.now() - timezone.timedelta(days=1, hours=1)
        self.ticket("Old", status=Status.RESOLVED, agent=self.agent, resolved_at=yesterday)
        self.assertEqual(self.get(self.agent).context["resolved_today_count"], 0)

    def test_the_lists_are_most_urgent_first_and_only_the_right_tickets(self):
        self.ticket("Mine, medium", status=Status.ASSIGNED, agent=self.agent)
        self.ticket("Mine, high", status=Status.IN_PROGRESS, priority=Priority.HIGH, agent=self.agent)
        self.ticket("Someone else's", status=Status.ASSIGNED, agent=self.other_agent)
        self.ticket("Mine, resolved", status=Status.RESOLVED, agent=self.agent)
        self.ticket("Unassigned low", priority=Priority.LOW)
        self.ticket("Unassigned critical", priority=Priority.CRITICAL)

        context = self.get(self.agent).context
        self.assertEqual([t.subject for t in context["my_tickets"]], ["Mine, high", "Mine, medium"])
        self.assertEqual([t.subject for t in context["unassigned_tickets"]], ["Unassigned critical", "Unassigned low"])

    def test_the_lists_are_cut_to_ten_and_five(self):
        for number in range(12):
            self.ticket(f"Mine {number}", status=Status.ASSIGNED, agent=self.agent)
        for number in range(7):
            self.ticket(f"Open {number}")
        context = self.get(self.agent).context
        self.assertEqual(len(context["my_tickets"]), 10)
        self.assertEqual(len(context["unassigned_tickets"]), 5)
        self.assertEqual(context["my_open_count"], 12)
        self.assertEqual(context["unassigned_count"], 7)

    def test_an_admin_also_gets_the_it_dashboard(self):
        self.ticket("Open")
        self.assertEqual(self.get(self.admin).context["unassigned_count"], 1)


class NextRedirectTests(DashboardTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self.target = self.ticket("To assign")
        self.dashboard_url = reverse("tickets:dashboard")
        self.detail_url = reverse("tickets:ticket_detail", args=[self.target.pk])

    def assign(self, **extra):
        data = {"agent": self.agent.pk, **extra}
        return self.client.post(reverse("tickets:ticket_assign", args=[self.target.pk]), data)

    def test_without_next_the_button_goes_back_to_the_ticket(self):
        self.assertRedirects(self.assign(), self.detail_url)

    def test_with_next_it_goes_back_to_that_page(self):
        response = self.assign(next=self.dashboard_url)
        self.assertRedirects(response, self.dashboard_url)
        self.target.refresh_from_db()
        self.assertEqual(self.target.assigned_to, self.agent)

    def test_a_next_on_another_site_is_ignored(self):
        for bad in ("https://evil.example/", "//evil.example/", "javascript:alert(1)"):
            self.assertRedirects(self.assign(next=bad), self.detail_url, msg_prefix=bad)
            self.target.refresh_from_db()

    def test_next_is_also_used_when_the_form_is_wrong(self):
        response = self.client.post(
            reverse("tickets:ticket_assign", args=[self.target.pk]),
            {"agent": "", "next": self.dashboard_url},
        )
        self.assertRedirects(response, self.dashboard_url)

    def test_next_works_on_the_priority_button_too(self):
        response = self.client.post(
            reverse("tickets:ticket_priority", args=[self.target.pk]),
            {"priority": Priority.HIGH, "next": self.dashboard_url},
        )
        self.assertRedirects(response, self.dashboard_url)

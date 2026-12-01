from django.contrib.admin.sites import site
from django.test import RequestFactory, TestCase
from django.urls import reverse

from accounts.models import User
from tickets.models import Category, EmailNotification, Ticket


class NotifyTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user("staff@maforigroup.co.za", "x")
        cls.agent = User.objects.create_user("agent@maforigroup.co.za", "x", role=User.Role.AGENT)
        cls.admin = User.objects.create_user("admin@maforigroup.co.za", "x", role=User.Role.ADMIN)
        cls.quiet_agent = User.objects.create_user(
            "quiet@maforigroup.co.za", "x", role=User.Role.AGENT, notify_new_tickets=False, notify_assigned=False
        )
        cls.gone_agent = User.objects.create_user("gone@maforigroup.co.za", "x", role=User.Role.AGENT, is_active=False)
        cls.category = Category.objects.create(name="Printers")

    def ticket(self, requester=None):
        return Ticket.objects.create(
            subject="Printer jammed",
            description="Paper stuck",
            category=self.category,
            requester=requester or self.staff,
        )


class NotifySettingsTests(NotifyTestCase):
    def test_settings_are_on_by_default(self):
        self.assertTrue(self.agent.notify_new_tickets)
        self.assertTrue(self.agent.notify_assigned)

    def test_new_ticket_recipients_are_active_it_staff_who_opted_in(self):
        emails = set(User.objects.new_ticket_recipients().values_list("email", flat=True))
        self.assertEqual(emails, {"agent@maforigroup.co.za", "admin@maforigroup.co.za"})

    def test_only_it_staff_want_assigned_emails(self):
        self.assertTrue(self.agent.wants_assigned_email())
        self.assertFalse(self.quiet_agent.wants_assigned_email())
        self.assertFalse(self.gone_agent.wants_assigned_email())
        self.assertFalse(self.staff.wants_assigned_email())


class QueueNewTicketTests(NotifyTestCase):
    def test_one_email_per_opted_in_it_person(self):
        ticket = self.ticket()
        EmailNotification.objects.queue_new_ticket(ticket)
        notes = EmailNotification.objects.filter(ticket=ticket)
        self.assertEqual(
            set(notes.values_list("to_email", flat=True)), {"agent@maforigroup.co.za", "admin@maforigroup.co.za"}
        )
        note = notes.first()
        self.assertEqual(note.kind, EmailNotification.Kind.NEW_TICKET)
        self.assertEqual(note.status, EmailNotification.Status.PENDING)
        self.assertIn(ticket.reference, note.subject)

    def test_whoever_logged_it_is_left_out(self):
        ticket = self.ticket(requester=self.agent)
        EmailNotification.objects.queue_new_ticket(ticket)
        self.assertEqual(
            list(EmailNotification.objects.filter(ticket=ticket).values_list("to_email", flat=True)),
            ["admin@maforigroup.co.za"],
        )

    def test_calling_twice_sends_no_second_copy(self):
        ticket = self.ticket()
        EmailNotification.objects.queue_new_ticket(ticket)
        EmailNotification.objects.queue_new_ticket(ticket)
        self.assertEqual(EmailNotification.objects.filter(ticket=ticket).count(), 2)

    def test_long_subjects_are_cut_to_fit(self):
        ticket = Ticket.objects.create(subject="x" * 150, description="d", category=self.category, requester=self.staff)
        EmailNotification.objects.queue_new_ticket(ticket)
        self.assertLessEqual(len(EmailNotification.objects.filter(ticket=ticket).first().subject), 200)


class QueueAssignedTests(NotifyTestCase):
    def test_email_to_the_new_agent(self):
        ticket = self.ticket()
        note = EmailNotification.objects.queue_assigned(ticket, agent=self.agent, by=self.admin)
        self.assertEqual(note.to_email, "agent@maforigroup.co.za")
        self.assertEqual(note.kind, EmailNotification.Kind.ASSIGNED)

    def test_no_email_when_assigning_yourself_or_opted_out(self):
        ticket = self.ticket()
        self.assertIsNone(EmailNotification.objects.queue_assigned(ticket, agent=self.admin, by=self.admin))
        self.assertIsNone(EmailNotification.objects.queue_assigned(ticket, agent=self.quiet_agent, by=self.admin))
        self.assertIsNone(EmailNotification.objects.queue_assigned(ticket, agent=None, by=self.admin))
        self.assertFalse(EmailNotification.objects.exists())

    def test_reassigning_back_sends_again(self):
        ticket = self.ticket()
        EmailNotification.objects.queue_assigned(ticket, agent=self.agent, by=self.admin)
        EmailNotification.objects.queue_assigned(ticket, agent=self.agent, by=self.admin)
        self.assertEqual(EmailNotification.objects.filter(kind="ASSIGNED").count(), 2)


class OutboxTests(NotifyTestCase):
    def test_to_send_has_pending_and_retryable_failures_oldest_first(self):
        ticket = self.ticket()
        EmailNotification.objects.queue_new_ticket(ticket)
        first, second = EmailNotification.objects.order_by("id")
        second.mark_failed("timeout")
        self.assertEqual(list(EmailNotification.objects.to_send()), [first, second])

        first.mark_sent()
        for _ in range(4):
            second.mark_failed("timeout")
        self.assertEqual(second.attempts, 5)
        self.assertEqual(list(EmailNotification.objects.to_send()), [])

    def test_mark_sent_and_failed_record_what_happened(self):
        ticket = self.ticket()
        EmailNotification.objects.queue_new_ticket(ticket)
        note = EmailNotification.objects.first()
        note.mark_failed("x" * 3000)
        note.refresh_from_db()
        self.assertEqual(note.status, "FAILED")
        self.assertEqual(len(note.last_error), 2000)
        note.mark_sent()
        note.refresh_from_db()
        self.assertEqual((note.status, note.attempts, note.last_error), ("SENT", 2, ""))
        self.assertIsNotNone(note.sent_at)

    def test_recipient_can_change_email_without_rewriting_history(self):
        ticket = self.ticket()
        EmailNotification.objects.queue_assigned(ticket, agent=self.agent, by=self.admin)
        self.agent.email = "agent.new@maforigroup.co.za"
        self.agent.save()
        self.assertEqual(EmailNotification.objects.get().to_email, "agent@maforigroup.co.za")


class EmailNotificationAdminTests(NotifyTestCase):
    def test_read_only_with_a_try_again_action(self):
        request = RequestFactory().get("/admin/")
        request.user = self.admin
        model_admin = site._registry[EmailNotification]
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_delete_permission(request))
        self.assertIn("try_again", model_admin.get_actions(request))

    def test_try_again_resets_only_failed_ones(self):
        ticket = self.ticket()
        EmailNotification.objects.queue_new_ticket(ticket)
        failed, sent = EmailNotification.objects.order_by("id")
        failed.mark_failed("timeout")
        sent.mark_sent()
        self.client.force_login(self.admin)
        url = reverse("admin:tickets_emailnotification_changelist")
        self.client.post(url, {"action": "try_again", "_selected_action": [failed.pk, sent.pk]})
        failed.refresh_from_db()
        sent.refresh_from_db()
        self.assertEqual((failed.status, failed.attempts), ("PENDING", 0))
        self.assertEqual(sent.status, "SENT")

    def test_settings_show_on_the_user_page(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("admin:accounts_user_change", args=[self.agent.pk]))
        self.assertContains(response, "Email me about new tickets")
        self.assertContains(
            self.client.get(reverse("admin:tickets_emailnotification_changelist")), "Email notifications"
        )

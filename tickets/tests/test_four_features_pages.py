"""
Pages for Dan's four features (owner: Sifiso): overdue flags and tab, "System" in the
history, the files list, and the file inputs on the ticket and comment forms.

Parts that wait on Jack's views (the Overdue tab, the files list, the comment file box)
are tested by rendering the templates with the context his views will send.
"""

from datetime import timedelta
from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from tickets.models import Category, Ticket, TicketHistory


class PagesTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user("staff@maforigroup.co.za", "x", first_name="Lerato")
        cls.agent = User.objects.create_user("agent@maforigroup.co.za", "x", role=User.Role.AGENT, first_name="Sipho")
        cls.category = Category.objects.create(name="Network")

    def ticket(self, **extra):
        return Ticket.objects.create(
            subject="Wi-Fi down", description="d", category=self.category, requester=self.staff, **extra
        )

    def make_overdue(self, ticket):
        past = timezone.now() - timedelta(days=10)
        Ticket.objects.filter(pk=ticket.pk).update(created_at=past, due_at=past + timedelta(hours=4))
        ticket.refresh_from_db()
        return ticket

    def get(self, user, url):
        self.client.force_login(user)
        return self.client.get(url)

    def detail(self, ticket):
        return reverse("tickets:ticket_detail", args=[ticket.pk])


class SystemHistoryTests(PagesTestCase):
    def test_auto_close_shows_as_system(self):
        ticket = self.ticket()
        TicketHistory.objects.create(
            ticket=ticket, changed_by=None, field=TicketHistory.Field.STATUS, old_value="RESOLVED", new_value="CLOSED"
        )
        response = self.get(self.staff, self.detail(ticket))
        self.assertContains(response, '<span class="history__who history__who--system">System</span>', html=False)
        self.assertContains(response, "closed the ticket automatically")

    def test_people_still_show_by_name(self):
        ticket = self.ticket()
        TicketHistory.objects.create(
            ticket=ticket,
            changed_by=self.agent,
            field=TicketHistory.Field.STATUS,
            old_value="OPEN",
            new_value="ASSIGNED",
        )
        response = self.get(self.staff, self.detail(ticket))
        self.assertContains(response, '<span class="history__who">Sipho</span>', html=False)
        self.assertNotContains(response, "history__who--system")


class OverdueTests(PagesTestCase):
    def test_ticket_page_flag_and_due_time_for_it_staff(self):
        ticket = self.make_overdue(self.ticket())
        response = self.get(self.agent, self.detail(ticket))
        self.assertContains(response, "Due by")
        self.assertContains(response, 'class="flag-overdue"')

    def test_employees_see_no_due_time_or_flag(self):
        ticket = self.make_overdue(self.ticket())
        response = self.get(self.staff, self.detail(ticket))
        self.assertNotContains(response, "Due by")
        self.assertNotContains(response, "flag-overdue")

    def test_queue_flags_only_overdue_rows(self):
        self.make_overdue(self.ticket())
        self.ticket()  # due in three days
        response = self.get(self.agent, reverse("tickets:queue"))
        self.assertContains(response, 'class="flag-overdue"', count=1)

    def test_on_hold_is_not_flagged(self):
        ticket = self.make_overdue(self.ticket())
        Ticket.objects.filter(pk=ticket.pk).update(status="ON_HOLD")
        response = self.get(self.agent, reverse("tickets:queue"))
        self.assertNotContains(response, 'class="flag-overdue"')

    def test_the_overdue_tab_shows_the_count_from_the_view(self):
        self.make_overdue(self.ticket())
        response = self.get(self.agent, reverse("tickets:queue"))
        self.assertContains(response, "status-tabs__overdue")
        self.assertContains(response, 'Overdue <span class="count">1</span>')


class OverdueTabTemplateTests(SimpleTestCase):
    """The Overdue tab, with the context Jack's queue view will send."""

    def render(self, **extra):
        request = RequestFactory().get("/tickets/queue/?overdue=1")
        request.user = User(email="agent@maforigroup.co.za", first_name="Sipho", role=User.Role.AGENT)
        context = {
            "tickets": [],
            "status_tabs": [],
            "status": "",
            "priority": "HIGH",
            "show": "mine",
            "query": "",
            "priority_choices": [],
        }
        context.update(extra)
        return render_to_string("tickets/queue.html", context, request=request)

    def test_tab_keeps_the_other_filters(self):
        html = self.render(overdue_count=3)
        self.assertIn('href="?overdue=1&amp;priority=HIGH&amp;show=mine"', html)
        self.assertIn('Overdue <span class="count">3</span>', html)

    def test_selected_tab_and_filter_box(self):
        html = self.render(overdue_count=3, overdue=True)
        self.assertIn('aria-current="page">Overdue', html)
        self.assertNotIn('aria-current="page">Active', html)
        self.assertIn('<input type="hidden" name="overdue" value="1">', html)
        self.assertIn("past their due time", html)


class AttachmentPageTests(PagesTestCase):
    def file(self, name, comment=None):
        return SimpleNamespace(
            pk=5,
            original_name=name,
            size=2048,
            uploaded_by=self.staff,
            created_at=timezone.now(),
            comment_id=comment.pk if comment else None,
            comment=comment,
        )

    def render_detail(self, user, ticket, **extra):
        response = self.get(user, self.detail(ticket))
        # response.context is a list (one per template rendered); pull every value out of it
        context = {key: response.context[key] for key in response.context.keys()}
        context.update(extra)
        return render_to_string("tickets/ticket_detail.html", context, request=response.wsgi_request)

    def test_no_files_section_without_files(self):
        response = self.get(self.staff, self.detail(self.ticket()))
        self.assertNotContains(response, 'id="files-heading"')

    def test_files_list(self):
        ticket = self.ticket()
        note = SimpleNamespace(pk=9, is_internal=True)
        html = self.render_detail(
            self.agent, ticket, attachments=[self.file("<b>error</b>.log"), self.file("screen.png", comment=note)]
        )
        self.assertIn('id="files-heading"', html)
        self.assertIn('Files <span class="count">2</span>', html)
        self.assertIn("&lt;b&gt;error&lt;/b&gt;.log", html)  # names are escaped
        self.assertIn("2.0\xa0KB", html)
        self.assertIn("with the ticket", html)
        self.assertIn("internal note", html)

    def test_ticket_form_can_send_files(self):
        response = self.get(self.staff, reverse("tickets:ticket_create"))
        self.assertContains(response, 'enctype="multipart/form-data"')

    def comment_form(self, **extra):
        context = {"can_comment": True, "ticket": self.ticket(), "user": self.staff}
        context.update(extra)
        return render_to_string("tickets/partials/_comment_form.html", context)

    def test_comment_form_file_box_waits_for_the_view(self):
        html = self.comment_form()
        self.assertIn('enctype="multipart/form-data"', html)
        self.assertNotIn('type="file"', html)

    def test_comment_form_file_box(self):
        html = self.comment_form(attachment_accept=".png,.pdf")
        self.assertIn('name="attachments"', html)
        self.assertIn('accept=".png,.pdf"', html)
        self.assertIn("multiple", html)

"""
Smoke tests for the base layout (owner: Sifiso).

Renders templates/base.html for each kind of visitor without touching the
database, so the layout is checked even before Jack's pages exist.

    python manage.py test tickets.tests.test_templates
"""

from datetime import UTC, datetime
from types import SimpleNamespace

from django.contrib.auth.models import AnonymousUser
from django.template import TemplateDoesNotExist
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase

from accounts.forms import ChangePasswordForm, LoginForm, SignupForm, VerifyCodeForm
from accounts.lockout import INVALID_MESSAGE
from accounts.models import User


class BaseLayoutTests(SimpleTestCase):
    def render_for(self, user):
        request = RequestFactory().get("/")
        request.user = user
        return render_to_string("base.html", request=request)

    def make_user(self, role, first_name="Thandi"):
        # Not saved: rendering must not need the database
        return User(email="thandi@maforigroup.co.za", first_name=first_name, role=role)

    def test_logged_out_visitor_sees_no_menu(self):
        html = self.render_for(AnonymousUser())
        self.assertIn('img/mafori-logo.png" alt="Mafori"', html)
        self.assertIn("IT Helpdesk", html)
        self.assertIn('href="#main"', html)  # skip link for keyboard users
        self.assertNotIn('aria-label="Main"', html)

    def test_employee_sees_name_and_role_but_no_admin_link(self):
        html = self.render_for(self.make_user(User.Role.EMPLOYEE))
        self.assertIn("Thandi", html)
        self.assertIn("Employee", html)
        self.assertNotIn("/admin/", html)

    def test_admin_sees_admin_link(self):
        html = self.render_for(self.make_user(User.Role.ADMIN))
        self.assertIn('href="/admin/"', html)

    def test_user_text_is_escaped(self):
        html = self.render_for(self.make_user(User.Role.EMPLOYEE, first_name="<script>x</script>"))
        self.assertNotIn("<script>x</script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_stylesheet_is_linked(self):
        html = self.render_for(AnonymousUser())
        self.assertIn("css/mafori.css", html)

    def test_browser_tab_icon_is_linked(self):
        self.assertIn("img/favicon-32.png", self.render_for(AnonymousUser()))

    def test_signed_in_pages_use_the_sidebar(self):
        html = self.render_for(self.make_user(User.Role.EMPLOYEE))
        self.assertIn('class="sidebar"', html)
        self.assertIn('aria-controls="sidebar-menu"', html)
        self.assertIn("js/sidebar.js", html)
        self.assertIn('img/mafori-logo.png" alt="Mafori"', html)

    def test_sidebar_links_for_an_employee(self):
        html = self.render_for(self.make_user(User.Role.EMPLOYEE))
        self.assertIn("Dashboard</a>", html)
        self.assertIn("My tickets</a>", html)
        self.assertIn("Log a ticket</a>", html)
        self.assertNotIn("Admin panel", html)

    def test_sign_out_is_a_post_button_in_the_user_menu(self):
        html = self.render_for(self.make_user(User.Role.EMPLOYEE))
        self.assertIn('<details class="user-box">', html)
        self.assertIn('action="/accounts/logout/"', html)
        self.assertIn("csrfmiddlewaretoken", html)
        self.assertIn('href="/accounts/password/change/"', html)

    def test_signed_out_pages_have_no_sidebar(self):
        self.assertNotIn('class="sidebar"', self.render_for(AnonymousUser()))


class LoginPageTests(SimpleTestCase):
    """templates/accounts/login.html with Jack's LoginForm (no database needed)."""

    def render_login(self, error=None, data=None, signup_enabled=False):
        request = RequestFactory().get("/accounts/login/")
        request.user = AnonymousUser()
        form = LoginForm(data) if data is not None else LoginForm()
        context = {"form": form, "error": error, "next": "/tickets/", "signup_enabled": signup_enabled}
        return render_to_string("accounts/login.html", context, request=request)

    def test_fields_match_jacks_form(self):
        html = self.render_login()
        self.assertIn('name="email"', html)
        self.assertIn('name="password"', html)
        self.assertIn('autocomplete="username"', html)
        self.assertIn('autocomplete="current-password"', html)

    def test_posts_with_csrf_token(self):
        html = self.render_login()
        self.assertIn('method="post"', html)
        self.assertIn("csrfmiddlewaretoken", html)

    def test_keeps_next_page(self):
        self.assertIn('name="next" value="/tickets/"', self.render_login())

    def test_shows_the_views_error_message(self):
        self.assertIn(INVALID_MESSAGE, self.render_login(error=INVALID_MESSAGE))

    def test_shows_field_errors(self):
        html = self.render_login(data={"email": "not-an-email", "password": ""})
        self.assertIn('id="email-error"', html)
        self.assertIn('id="password-error"', html)

    def test_typed_email_is_kept_and_escaped(self):
        html = self.render_login(data={"email": '"><script>x</script>', "password": "x"})
        self.assertNotIn("<script>x</script>", html)

    def test_no_self_sign_up(self):
        # With SIGNUP_ENABLED off (the default), accounts are only created by an admin
        html = self.render_login()
        self.assertNotIn("sign up", html.lower())
        self.assertNotIn("/accounts/signup/", html)
        self.assertIn("Contact the IT team", html)

    def test_sign_up_link_when_switched_on(self):
        html = self.render_login(signup_enabled=True)
        self.assertIn('href="/accounts/signup/"', html)
        self.assertIn("Create an account", html)
        self.assertNotIn("No account yet", html)

    def test_show_password_button_is_hidden_without_javascript(self):
        html = self.render_login()
        self.assertIn('data-password-toggle="id_password"', html)
        self.assertIn("js/password-toggle.js", html)

    def test_shows_logo_with_alt_text(self):
        self.assertIn('img/mafori-logo.png" alt="Mafori"', self.render_login())


class ChangePasswordPageTests(SimpleTestCase):
    """templates/accounts/change_password.html with Jack's ChangePasswordForm."""

    def render_page(self, forced=False):
        user = User(email="thandi@maforigroup.co.za", first_name="Thandi", role=User.Role.EMPLOYEE)
        request = RequestFactory().get("/accounts/password/change/")
        request.user = user
        context = {"form": ChangePasswordForm(user), "forced": forced}
        return render_to_string("accounts/change_password.html", context, request=request)

    def test_fields_match_jacks_form(self):
        html = self.render_page()
        for name in ("old_password", "new_password1", "new_password2"):
            self.assertIn(f'name="{name}"', html)
        self.assertEqual(html.count('autocomplete="new-password"'), 2)

    def test_forced_change_explains_why(self):
        html = self.render_page(forced=True)
        self.assertIn("temporary password", html)
        self.assertNotIn("Back to the helpdesk", html)

    def test_normal_change_offers_a_way_back(self):
        self.assertIn("Back to the helpdesk", self.render_page())

    def test_shows_the_password_rules(self):
        self.assertIn('id="new-rules"', self.render_page())

    def test_sign_out_is_a_post_button(self):
        html = self.render_page(forced=True)
        self.assertIn('action="/accounts/logout/"', html)
        self.assertIn("csrfmiddlewaretoken", html)


class SignupPageTests(SimpleTestCase):
    """templates/accounts/signup.html and signup_verify.html with Jack's forms (no database needed)."""

    def render(self, template, context):
        request = RequestFactory().get("/accounts/signup/")
        request.user = AnonymousUser()
        return render_to_string(template, context, request=request)

    def render_signup(self, data=None):
        form = SignupForm(data) if data is not None else SignupForm()
        if data is not None:
            form.is_valid()
        return self.render("accounts/signup.html", {"form": form})

    def test_fields_match_jacks_form(self):
        html = self.render_signup()
        for name in ("first_name", "last_name", "email", "password1", "password2"):
            self.assertIn(f'name="{name}"', html)
        self.assertEqual(html.count('autocomplete="new-password"'), 2)
        self.assertIn("csrfmiddlewaretoken", html)
        self.assertIn('method="post"', html)

    def test_shows_the_password_rules(self):
        self.assertIn('id="password-rules"', self.render_signup())

    def test_errors_are_tied_to_their_fields(self):
        html = self.render_signup(
            {"first_name": "", "last_name": "Nkosi", "email": "thandi@gmail.com", "password1": "a", "password2": "b"}
        )
        self.assertIn('id="first-name-error"', html)
        self.assertIn('aria-describedby="first-name-error"', html)
        self.assertIn('id="email-error"', html)
        self.assertIn("work email address", html)
        self.assertIn('id="password2-error"', html)

    def test_typed_passwords_are_never_sent_back(self):
        html = self.render_signup(
            {"first_name": "T", "last_name": "N", "email": "t@gmail.com", "password1": "Secret-9x7", "password2": "x"}
        )
        self.assertNotIn("Secret-9x7", html)

    def test_typed_name_is_kept_and_escaped(self):
        html = self.render_signup(
            {"first_name": '"><script>x</script>', "last_name": "N", "email": "", "password1": ""}
        )
        self.assertNotIn("<script>x</script>", html)

    def test_verify_page(self):
        html = self.render(
            "accounts/signup_verify.html", {"form": VerifyCodeForm(), "email": "thandi@maforigroup.co.za"}
        )
        self.assertIn('name="code"', html)
        self.assertIn('autocomplete="one-time-code"', html)
        self.assertIn("thandi@maforigroup.co.za", html)
        self.assertIn("csrfmiddlewaretoken", html)
        self.assertIn('href="/accounts/signup/"', html)

    def test_verify_page_shows_the_code_error(self):
        form = VerifyCodeForm({"code": "12ab"})
        form.is_valid()
        html = self.render("accounts/signup_verify.html", {"form": form, "email": "t@maforigroup.co.za"})
        self.assertIn('id="code-error"', html)
        self.assertIn('aria-invalid="true"', html)


class EmployeeDashboardTests(SimpleTestCase):
    """templates/tickets/partials/_dashboard_employee.html, with and without Jack's counts."""

    def render(self, context):
        return render_to_string("tickets/partials/_dashboard_employee.html", context)

    def ticket(self, status, label):
        return SimpleNamespace(
            pk=7,
            reference="MAF-000007",
            subject="Printer jammed",
            category=SimpleNamespace(name="Hardware"),
            status=status,
            get_status_display=label,
            updated_at=datetime(2026, 12, 2, 9, 30, tzinfo=UTC),
        )

    def test_shortcuts_until_the_view_sends_counts(self):
        html = self.render({})
        self.assertIn("quick-card", html)
        self.assertNotIn("stat-card", html)

    def test_counts_and_latest_updates(self):
        counts = {"open": 3, "waiting": 1, "resolved": 1, "total": 9}
        html = self.render({"my_counts": counts, "recent_tickets": [self.ticket("RESOLVED", "Resolved")]})
        self.assertIn("stat-card", html)
        self.assertIn("1 waiting for IT to pick up", html)
        self.assertIn("MAF-000007", html)
        self.assertIn("#reopen-heading", html)  # a resolved ticket offers "Check fix"

    def test_no_tickets_yet(self):
        counts = {"open": 0, "waiting": 0, "resolved": 0, "total": 0}
        html = self.render({"my_counts": counts, "recent_tickets": []})
        self.assertIn("You haven't logged any tickets yet.", html)


class NewEmailTemplateTests(SimpleTestCase):
    """templates/emails/resolved.txt and comment.txt (plain text, so nothing is HTML-escaped)."""

    LINK = "https://example.test/tickets/7/"

    def setUp(self):
        self.ticket = SimpleNamespace(
            reference="MAF-000007",
            subject="Printer & scanner jammed",
            category=SimpleNamespace(name="Printers"),
            resolution_note="Cleared the paper tray.",
        )
        self.recipient = SimpleNamespace(first_name="Lerato")
        self.author = SimpleNamespace(get_full_name="Sipho Dlamini", email="sipho@maforigroup.co.za")

    def resolved(self, link=LINK):
        return render_to_string(
            "emails/resolved.txt", {"ticket": self.ticket, "recipient": self.recipient, "link": link}
        )

    def reply(self, body, link=LINK):
        comment = SimpleNamespace(author=self.author, body=body)
        context = {"ticket": self.ticket, "recipient": self.recipient, "comment": comment, "link": link}
        return render_to_string("emails/comment.txt", context)

    def test_resolved_email(self):
        text = self.resolved()
        self.assertTrue(text.startswith("Hi Lerato,"))
        self.assertIn("Printer & scanner jammed", text)  # not turned into &amp;
        self.assertIn("Category:  Printers", text)
        self.assertIn("What IT did:\nCleared the paper tray.", text)
        self.assertIn('press "Reopen this ticket"', text)  # the button's exact label
        self.assertIn(f"Open your ticket: {self.LINK}", text)
        self.assertNotIn("sign in to the Mafori IT Helpdesk", text)

    def test_resolved_email_without_a_link_or_note(self):
        self.ticket.resolution_note = ""
        text = self.resolved(link="")
        self.assertNotIn("What IT did", text)
        self.assertNotIn("Open your ticket", text)
        self.assertIn("go to My tickets", text)
        self.assertNotIn("\n\n\n", text)  # no gaps left by the missing parts

    def test_reply_email(self):
        text = self.reply("Can you try restarting it?")
        self.assertTrue(text.startswith("Hi Lerato,"))
        self.assertIn("Sipho Dlamini replied on MAF-000007: Printer & scanner jammed", text)
        self.assertIn("Can you try restarting it?", text)
        self.assertIn(f"Open the ticket: {self.LINK}", text)
        self.assertNotIn("shortened", text)

    def test_reply_email_without_a_link(self):
        text = self.reply("Thanks", link="")
        self.assertIn("sign in to the Mafori IT Helpdesk and open MAF-000007", text)
        self.assertNotIn("\n\n\n", text)

    def test_long_reply_is_cut_and_says_so(self):
        text = self.reply("x" * 1500)
        self.assertNotIn("x" * 1001, text)
        self.assertIn("This reply was shortened", text)

    def test_reply_falls_back_to_the_email_address(self):
        self.author.get_full_name = ""
        self.assertIn("sipho@maforigroup.co.za replied on MAF-000007", self.reply("Hi"))


class HomePageCleanupTests(SimpleTestCase):
    """The temporary home.html is gone; every "home" link goes to the dashboard."""

    def test_home_template_is_deleted(self):
        with self.assertRaises(TemplateDoesNotExist):
            render_to_string("home.html")

    def test_sidebar_dashboard_link(self):
        request = RequestFactory().get("/tickets/")
        request.user = User(email="thandi@maforigroup.co.za", first_name="Thandi", role=User.Role.EMPLOYEE)
        html = render_to_string("base.html", request=request)
        self.assertIn('href="/tickets/dashboard/"', html)


class QueueAgentFilterTests(SimpleTestCase):
    """The "Show" menu on templates/tickets/queue.html can pick one agent (agent_options from Jack's view)."""

    def render(self, **extra):
        request = RequestFactory().get("/tickets/queue/")
        request.user = User(email="agent@maforigroup.co.za", first_name="Sipho", role=User.Role.AGENT)
        context = {
            "tickets": [],
            "status_tabs": [],
            "status": "",
            "priority": "",
            "show": "",
            "query": "",
            "priority_choices": [],
        }
        context.update(extra)
        return render_to_string("tickets/queue.html", context, request=request)

    def test_no_agent_group_until_the_view_sends_options(self):
        self.assertNotIn('<optgroup label="Assigned to">', self.render())

    def test_lists_agents_and_keeps_the_choice(self):
        options = [
            {"value": "agent-4", "label": "Ayanda Khumalo"},
            {"value": "agent-9", "label": "Bongani Mokoena"},
        ]
        html = self.render(agent_options=options, show="agent-9")
        self.assertIn('<optgroup label="Assigned to">', html)
        self.assertIn('<option value="agent-4">Ayanda Khumalo</option>', html)
        self.assertIn('<option value="agent-9" selected>Bongani Mokoena</option>', html)

    def test_names_are_escaped(self):
        html = self.render(agent_options=[{"value": "agent-1", "label": "<b>Eve</b>"}])
        self.assertNotIn("<b>Eve</b>", html)


class TakeItButtonTests(SimpleTestCase):
    """The "Take it" button (POST to tickets:ticket_take) on the ticket page, dashboard and queue."""

    def setUp(self):
        self.me = User(pk=3, email="sipho@maforigroup.co.za", first_name="Sipho", role=User.Role.AGENT)
        self.other = User(pk=4, email="ayanda@maforigroup.co.za", first_name="Ayanda", role=User.Role.AGENT)

    def ticket(self, assigned_to=None, status="OPEN"):
        return SimpleNamespace(
            pk=7,
            reference="MAF-000007",
            subject="Printer jammed",
            category=SimpleNamespace(name="Printers"),
            category_id=1,
            requester=SimpleNamespace(get_full_name="Lerato Nkosi", email="lerato@maforigroup.co.za"),
            priority="HIGH",
            get_priority_display="High",
            status=status,
            get_status_display=status.title(),
            assigned_to=assigned_to,
            assigned_to_id=assigned_to.pk if assigned_to else None,
            created_at=datetime(2026, 12, 4, 8, 0, tzinfo=UTC),
        )

    def staff_actions(self, ticket):
        context = {
            "ticket": ticket,
            "user": self.me,
            "agents": [self.me, self.other],
            "next_statuses": [],
            "priority_choices": [],
            "categories": [],
        }
        return render_to_string("tickets/partials/_staff_actions.html", context)

    def test_ticket_page_offers_take_it_when_nobody_has_it(self):
        html = self.staff_actions(self.ticket())
        self.assertIn('action="/tickets/7/take/"', html)
        self.assertIn(">Take it</button>", html)

    def test_no_take_it_once_someone_has_it(self):
        self.assertNotIn("/tickets/7/take/", self.staff_actions(self.ticket(assigned_to=self.other)))
        self.assertNotIn("/tickets/7/take/", self.staff_actions(self.ticket(assigned_to=self.me)))

    def test_agents_can_pick_themselves_in_the_assign_list(self):
        html = self.staff_actions(self.ticket(assigned_to=self.other))
        self.assertIn('<option value="3">Sipho</option>', html)
        self.assertNotIn("Assign to me", html)

    def test_dashboard_unassigned_list(self):
        context = {
            "user": self.me,
            "request": SimpleNamespace(path="/tickets/dashboard/"),
            "unassigned_count": 1,
            "unassigned_tickets": [self.ticket()],
        }
        html = render_to_string("tickets/partials/_dashboard_agent.html", context)
        self.assertIn('action="/tickets/7/take/"', html)
        self.assertIn('name="next" value="/tickets/dashboard/"', html)
        self.assertNotIn("Claim", html)
        self.assertNotIn("Another agent or an admin assigns these", html)

    def queue(self, tickets):
        request = RequestFactory().get("/tickets/queue/?priority=HIGH")
        # Unsaved (no pk), so the sidebar badge doesn't try to count tickets in a database
        request.user = User(email="sipho@maforigroup.co.za", first_name="Sipho", role=User.Role.AGENT)
        context = {
            "tickets": tickets,
            "status_tabs": [],
            "status": "",
            "priority": "HIGH",
            "show": "",
            "query": "",
            "priority_choices": [],
        }
        return render_to_string("tickets/queue.html", context, request=request)

    def test_queue_row_take_it_keeps_the_filters(self):
        html = self.queue([self.ticket()])
        self.assertIn('action="/tickets/7/take/"', html)
        self.assertIn('name="next" value="/tickets/queue/?priority=HIGH"', html)

    def test_queue_no_take_it_on_taken_or_closed_tickets(self):
        self.assertNotIn("/tickets/7/take/", self.queue([self.ticket(assigned_to=self.other)]))
        self.assertNotIn("/tickets/7/take/", self.queue([self.ticket(status="CLOSED")]))


class TakenEmailTests(SimpleTestCase):
    """templates/emails/taken.txt: one version for the person who logged it, one for the rest of IT."""

    def setUp(self):
        self.requester = SimpleNamespace(first_name="Lerato", get_full_name="Lerato Nkosi", email="l@maforigroup.co.za")
        self.teammate = SimpleNamespace(first_name="Ayanda")
        self.ticket = SimpleNamespace(
            reference="MAF-000012",
            subject="Laptop & dock not charging",
            category=SimpleNamespace(name="Hardware"),
            get_priority_display="High",
            requester=self.requester,
        )
        self.agent = SimpleNamespace(get_full_name="Sipho Dlamini", email="sipho@maforigroup.co.za")

    def render(self, recipient, link="https://example.test/tickets/12/"):
        context = {"recipient": recipient, "ticket": self.ticket, "agent": self.agent, "link": link}
        return render_to_string("emails/taken.txt", context)

    def test_requester_version(self):
        text = self.render(self.requester)
        self.assertTrue(text.startswith("Hi Lerato,"))
        self.assertIn("Sipho Dlamini from IT is now working on your ticket.", text)
        self.assertIn("Laptop & dock not charging", text)  # not turned into &amp;
        self.assertIn("Open your ticket: https://example.test/tickets/12/", text)
        self.assertNotIn("nobody else needs to pick it up", text)
        self.assertNotIn("Logged by", text)

    def test_it_version(self):
        text = self.render(self.teammate)
        self.assertTrue(text.startswith("Hi Ayanda,"))
        self.assertIn("Sipho Dlamini is handling MAF-000012, so nobody else needs to pick it up.", text)
        self.assertIn("Priority:   High", text)
        self.assertIn("Logged by:  Lerato Nkosi", text)
        self.assertNotIn("working on your ticket", text)

    def test_without_a_link(self):
        self.assertIn("go to My tickets", self.render(self.requester, link=""))
        self.assertIn("in the IT queue", self.render(self.teammate, link=""))
        self.assertNotIn("\n\n\n", self.render(self.teammate, link=""))

    def test_agent_without_a_name(self):
        self.agent.get_full_name = ""
        self.assertIn("sipho@maforigroup.co.za is handling", self.render(self.teammate))

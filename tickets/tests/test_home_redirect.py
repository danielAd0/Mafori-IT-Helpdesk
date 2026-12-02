"""The dashboard is the home page: "/" and logging in both lead to it."""

from django.conf import settings
from django.test import TestCase
from django.urls import reverse

from accounts.models import User

PASSWORD = "Pass-word-2026"


class HomePageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("emp@maforigroup.co.za", PASSWORD, first_name="Emma")

    def test_the_setting_points_at_the_dashboard(self):
        self.assertEqual(settings.LOGIN_REDIRECT_URL, "tickets:dashboard")

    def test_the_root_address_goes_to_the_dashboard_when_logged_in(self):
        self.client.force_login(self.user)
        response = self.client.get("/")
        self.assertRedirects(response, reverse("tickets:dashboard"))

    def test_the_root_address_needs_a_login(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)

    def test_the_name_home_still_works(self):
        self.assertEqual(reverse("home"), "/")

    def test_logging_in_lands_on_the_dashboard(self):
        response = self.client.post(
            reverse("accounts:login"),
            {"email": "emp@maforigroup.co.za", "password": PASSWORD},
        )
        self.assertRedirects(response, reverse("tickets:dashboard"))

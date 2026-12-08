from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User

DOMAINS = ["maforigroup.co.za", "maforifinance.co.za", "maotolegal.co.za"]


@override_settings(STAFF_EMAIL_DOMAINS=DOMAINS)
class AdminAddUserDomainTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user("admin@maforigroup.co.za", "Admin-pass-2026", role=User.Role.ADMIN)

    def setUp(self):
        self.client.force_login(self.admin)

    def add(self, email):
        return self.client.post(
            reverse("admin:accounts_user_add"),
            {
                "email": email,
                "first_name": "Thandi",
                "last_name": "Nkosi",
                "role": "EMPLOYEE",
                "usable_password": "true",
                "password1": "Tr1cky-Pass-2026",
                "password2": "Tr1cky-Pass-2026",
            },
        )

    def test_each_company_domain_is_accepted(self):
        for i, domain in enumerate(DOMAINS):
            response = self.add(f"person{i}@{domain}")
            self.assertEqual(response.status_code, 302, response.content[:500])
        self.assertEqual(User.objects.filter(email__startswith="person").count(), len(DOMAINS))

    def test_capitals_in_the_domain_are_fine(self):
        self.assertEqual(self.add("Sam@MaforiFinance.CO.ZA").status_code, 302)

    def test_other_domains_are_refused(self):
        for email in ("thandi@gmail.com", "thandi@maforigroup.co.za.evil.com", "thandi@sub.maforigroup.co.za"):
            response = self.add(email)
            self.assertEqual(response.status_code, 200, email)
            self.assertContains(response, "Use a Mafori Group work email address")
        self.assertFalse(User.objects.filter(first_name="Thandi").exists())

    def edit(self, user, email):
        data = {
            "email": email,
            "first_name": "Old",
            "last_name": "Account",
            "role": user.role,
            "is_active": "on",
            "failed_logins": 0,
            "notify_new_tickets": "on",
            "notify_assigned": "on",
            "notify_own_tickets": "on",
        }
        return self.client.post(reverse("admin:accounts_user_change", args=[user.pk]), data)

    def test_old_account_on_another_domain_can_still_be_edited(self):
        old = User.objects.create_user("contractor@example.com", "x")
        response = self.edit(old, "contractor@example.com")
        self.assertEqual(response.status_code, 302)
        old.refresh_from_db()
        self.assertEqual(old.first_name, "Old")

    def test_changing_an_email_to_another_domain_is_refused(self):
        user = User.objects.create_user("staff@maforigroup.co.za", "x")
        response = self.edit(user, "staff@gmail.com")
        self.assertContains(response, "Use a Mafori Group work email address")
        user.refresh_from_db()
        self.assertEqual(user.email, "staff@maforigroup.co.za")


class DefaultDomainListTests(TestCase):
    def test_signup_uses_the_staff_list_by_default(self):
        from django.conf import settings

        for domain in (
            "maforifinance.co.za",
            "maforicreditrepair.co.za",
            "mcreditclinic.co.za",
            "maforiadvisory.co.za",
            "maotolegal.co.za",
        ):
            self.assertIn(domain, settings.STAFF_EMAIL_DOMAINS)
        self.assertNotIn("maforigroup.co.za", settings.STAFF_EMAIL_DOMAINS)
        self.assertEqual(settings.SIGNUP_ALLOWED_DOMAINS, settings.STAFF_EMAIL_DOMAINS)

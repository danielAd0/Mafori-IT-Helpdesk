from django.contrib.admin.sites import site
from django.test import RequestFactory, TestCase
from django.urls import reverse

from accounts.models import LoginEvent, User


class LoginEventModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("staff@maforigroup.co.za", "x")

    def test_records_a_successful_login(self):
        event = LoginEvent.objects.create(
            user=self.user, email="staff@maforigroup.co.za", ip_address="196.25.1.10", was_successful=True
        )
        self.assertEqual(event.user, self.user)
        self.assertIsNotNone(event.created_at)

    def test_unknown_email_is_recorded_without_a_user(self):
        event = LoginEvent.objects.create(email="nobody@example.com", ip_address="10.0.0.1", was_successful=False)
        self.assertIsNone(event.user)
        self.assertEqual(event.email, "nobody@example.com")

    def test_email_is_tidied_and_long_values_are_cut(self):
        event = LoginEvent.objects.create(
            email="  Staff@MaforiGroup.CO.ZA ", user_agent="x" * 400, was_successful=False
        )
        self.assertEqual(event.email, "staff@maforigroup.co.za")
        self.assertEqual(len(event.user_agent), 255)

        event = LoginEvent.objects.create(email="a" * 300, was_successful=False)
        self.assertEqual(len(event.email), 254)

    def test_ipv6_addresses_are_accepted(self):
        event = LoginEvent.objects.create(email="x@y.z", ip_address="2001:db8::1", was_successful=False)
        event.refresh_from_db()
        self.assertEqual(event.ip_address, "2001:db8::1")

    def test_cannot_be_edited(self):
        event = LoginEvent.objects.create(email="x@y.z", was_successful=False)
        event.was_successful = True
        with self.assertRaises(ValueError):
            event.save()

    def test_cannot_be_deleted(self):
        event = LoginEvent.objects.create(email="x@y.z", was_successful=False)
        with self.assertRaises(ValueError):
            event.delete()
        self.assertTrue(LoginEvent.objects.filter(pk=event.pk).exists())

    def test_newest_first(self):
        first = LoginEvent.objects.create(email="a@b.c", was_successful=False)
        second = LoginEvent.objects.create(email="a@b.c", was_successful=True)
        self.assertEqual(list(LoginEvent.objects.all()), [second, first])

    def test_rows_survive_if_the_user_is_deleted(self):
        user = User.objects.create_user("leaver@maforigroup.co.za", "x")
        event = LoginEvent.objects.create(user=user, email=user.email, was_successful=True)
        user.delete()
        event.refresh_from_db()
        self.assertIsNone(event.user)
        self.assertEqual(event.email, "leaver@maforigroup.co.za")


class LoginEventAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user("admin@maforigroup.co.za", "Admin-pass-2026", role=User.Role.ADMIN)
        LoginEvent.objects.create(email="intruder@example.com", ip_address="203.0.113.9", was_successful=False)

    def test_read_only(self):
        request = RequestFactory().get("/admin/")
        request.user = self.admin
        model_admin = site._registry[LoginEvent]
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_change_permission(request))
        self.assertFalse(model_admin.has_delete_permission(request))

    def test_admin_can_list_and_search(self):
        self.client.force_login(self.admin)
        url = reverse("admin:accounts_loginevent_changelist")
        self.assertContains(self.client.get(url), "intruder@example.com")
        self.assertContains(self.client.get(url, {"q": "203.0.113"}), "intruder@example.com")
        self.assertNotContains(self.client.get(url, {"q": "nobody-matches"}), "intruder@example.com")

    def test_employees_cannot_open_it(self):
        staff = User.objects.create_user("staff@maforigroup.co.za", "Staff-pass-2026")
        self.client.force_login(staff)
        response = self.client.get(reverse("admin:accounts_loginevent_changelist"))
        self.assertNotEqual(response.status_code, 200)

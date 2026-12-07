from io import StringIO
from unittest import mock

from django.contrib.admin.models import LogEntry
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django_otp.oath import totp
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import User
from accounts.two_factor import new_backup_codes


def add_two_factor(user):
    device = TOTPDevice.objects.create(user=user, name="Authenticator app", confirmed=True)
    new_backup_codes(user)
    return device


def current_code(device):
    return f"{totp(device.bin_key, step=device.step, t0=device.t0, digits=device.digits):06d}"


class ResetMethodTests(TestCase):
    def test_removes_app_and_backup_codes(self):
        admin = User.objects.create_user("admin@maforigroup.co.za", "x", role=User.Role.ADMIN)
        add_two_factor(admin)
        TOTPDevice.objects.create(user=admin, name="Half set up", confirmed=False)
        self.assertTrue(admin.has_two_factor)
        self.assertEqual(admin.reset_two_factor(), 3)
        self.assertFalse(admin.has_two_factor)
        self.assertFalse(StaticDevice.objects.filter(user=admin).exists())
        self.assertFalse(StaticToken.objects.filter(device__user=admin).exists())

    def test_leaves_other_people_alone(self):
        a = User.objects.create_user("a@maforigroup.co.za", "x", role=User.Role.ADMIN)
        b = User.objects.create_user("b@maforigroup.co.za", "x", role=User.Role.ADMIN)
        add_two_factor(a)
        add_two_factor(b)
        a.reset_two_factor()
        self.assertTrue(b.has_two_factor)

    def test_nothing_to_remove(self):
        agent = User.objects.create_user("agent@maforigroup.co.za", "x", role=User.Role.AGENT)
        self.assertEqual(agent.reset_two_factor(), 0)


@override_settings(TWO_FACTOR_ENFORCED=True)
class ResetAdminActionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user("admin@maforigroup.co.za", "Admin-pass-2026", role=User.Role.ADMIN)
        cls.lost_phone = User.objects.create_user("lost@maforigroup.co.za", "Lost-pass-2026", role=User.Role.ADMIN)

    def setUp(self):
        self.device = add_two_factor(self.admin)
        add_two_factor(self.lost_phone)
        # Log in fully: password, then a code
        self.client.post(reverse("accounts:login"), {"email": self.admin.email, "password": "Admin-pass-2026"})
        self.client.post(reverse("accounts:two_factor_verify"), {"code": current_code(self.device)})

    def run_action(self, *people):
        return self.client.post(
            reverse("admin:accounts_user_changelist"),
            {"action": "reset_two_factor", "_selected_action": [p.pk for p in people]},
            follow=True,
        )

    def test_another_admin_resets_someone(self):
        response = self.run_action(self.lost_phone)
        self.assertContains(response, "Two-factor login reset for lost@maforigroup.co.za")
        self.assertFalse(self.lost_phone.has_two_factor)
        self.assertTrue(LogEntry.objects.filter(object_id=str(self.lost_phone.pk)).exists())

    def test_you_cant_reset_yourself(self):
        response = self.run_action(self.admin, self.lost_phone)
        self.assertContains(response, "can&#x27;t reset your own")
        self.assertTrue(self.admin.has_two_factor)
        self.assertFalse(self.lost_phone.has_two_factor)

    def test_reset_admin_is_sent_to_setup_at_next_login(self):
        self.run_action(self.lost_phone)
        other = self.client_class()
        other.post(reverse("accounts:login"), {"email": self.lost_phone.email, "password": "Lost-pass-2026"})
        response = other.get(reverse("tickets:dashboard"))
        self.assertRedirects(response, reverse("accounts:two_factor_setup"), fetch_redirect_response=False)

    def test_reset_stops_an_already_verified_session(self):
        lost_client = self.client_class()
        lost_device = TOTPDevice.objects.get(user=self.lost_phone)
        lost_client.post(reverse("accounts:login"), {"email": self.lost_phone.email, "password": "Lost-pass-2026"})
        lost_client.post(reverse("accounts:two_factor_verify"), {"code": current_code(lost_device)})
        self.assertEqual(lost_client.get(reverse("tickets:dashboard")).status_code, 200)
        self.run_action(self.lost_phone)
        response = lost_client.get(reverse("tickets:dashboard"))
        self.assertRedirects(response, reverse("accounts:two_factor_setup"), fetch_redirect_response=False)


class ResetCommandTests(TestCase):
    def test_resets_with_yes(self):
        admin = User.objects.create_user("admin@maforigroup.co.za", "x", role=User.Role.ADMIN)
        add_two_factor(admin)
        out = StringIO()
        call_command("reset_two_factor", "Admin@MaforiGroup.co.za", "--yes", stdout=out)
        self.assertIn("reset for admin@maforigroup.co.za", out.getvalue())
        self.assertFalse(admin.has_two_factor)

    def test_asks_first_and_no_means_nothing_changes(self):
        admin = User.objects.create_user("admin@maforigroup.co.za", "x", role=User.Role.ADMIN)
        add_two_factor(admin)
        out = StringIO()
        with mock.patch("builtins.input", return_value="no"):
            call_command("reset_two_factor", "admin@maforigroup.co.za", stdout=out)
        self.assertIn("Nothing changed", out.getvalue())
        self.assertTrue(admin.has_two_factor)

    def test_unknown_email(self):
        with self.assertRaises(CommandError):
            call_command("reset_two_factor", "nobody@maforigroup.co.za", "--yes")


class DeviceAdminPagesTests(TestCase):
    def test_device_pages_are_gone_from_the_admin(self):
        from django.contrib.admin.sites import site

        self.assertFalse(site.is_registered(TOTPDevice))
        self.assertFalse(site.is_registered(StaticDevice))
        admin = User.objects.create_user("admin@maforigroup.co.za", "x", role=User.Role.ADMIN)
        self.client.force_login(admin)
        index = self.client.get(reverse("admin:index"))
        self.assertNotContains(index, "TOTP devices")
        self.assertNotContains(index, "Static devices")
        self.assertEqual(self.client.get("/admin/otp_totp/totpdevice/").status_code, 404)
        self.assertEqual(self.client.get("/admin/otp_static/staticdevice/").status_code, 404)

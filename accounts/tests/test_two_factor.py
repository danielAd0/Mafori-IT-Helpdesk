"""Two-factor login: who is stopped, the code page, the setup page and the backup codes."""

from urllib.parse import urlencode

from django.test import TestCase, override_settings
from django.urls import reverse
from django_otp.oath import totp
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import User
from accounts.two_factor import BACKUP_CODE_COUNT, manual_key, new_backup_codes, qr_svg

PASSWORD = "Tr1cky-Horse-Battery!"


def make_user(email, **extra):
    return User.objects.create_user(email, PASSWORD, **extra)


def add_device(user):
    return TOTPDevice.objects.create(user=user, name="Authenticator app", confirmed=True)


def current_code(device):
    number = totp(device.bin_key, step=device.step, t0=device.t0, digits=device.digits)
    return str(number).zfill(device.digits)


def wrong_code(device):
    return "000000" if current_code(device) != "000000" else "111111"


@override_settings(TWO_FACTOR_ENFORCED=True)
class TwoFactorTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user("admin@maforigroup.co.za", role=User.Role.ADMIN)
        cls.agent = make_user("agent@maforigroup.co.za", role=User.Role.AGENT)
        cls.employee = make_user("emp@maforigroup.co.za")

    def setUp(self):
        self.dashboard = reverse("tickets:dashboard")
        self.setup_url = reverse("accounts:two_factor_setup")
        self.verify_url = reverse("accounts:two_factor_verify")
        self.codes_url = reverse("accounts:two_factor_backup_codes")

    def verified_admin(self):
        """Log the admin in and get them past the code step. Returns their device."""
        device = add_device(self.admin)
        self.client.force_login(self.admin)
        response = self.client.post(self.verify_url, {"code": current_code(device)})
        self.assertEqual(response.status_code, 302)
        return device


class EnforcementTests(TwoFactorTestCase):
    def test_an_admin_without_a_device_is_sent_to_setup(self):
        self.client.force_login(self.admin)
        response = self.client.get(self.dashboard)
        self.assertRedirects(response, self.setup_url, fetch_redirect_response=False)

    def test_an_admin_without_a_device_can_still_open_setup_and_sign_out(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.setup_url).status_code, 200)
        response = self.client.post(reverse("accounts:logout"))
        self.assertNotEqual(response.url, self.setup_url)

    def test_someone_with_a_device_must_enter_a_code_first(self):
        add_device(self.agent)
        self.client.force_login(self.agent)
        response = self.client.get(self.dashboard)
        self.assertRedirects(
            response,
            f"{self.verify_url}?{urlencode({'next': self.dashboard})}",
            fetch_redirect_response=False,
        )

    def test_the_admin_site_is_blocked_too(self):
        self.client.force_login(self.admin)
        response = self.client.get("/admin/")
        self.assertRedirects(response, self.setup_url, fetch_redirect_response=False)

    def test_agents_and_employees_without_a_device_carry_on_as_normal(self):
        for person in (self.agent, self.employee):
            self.client.force_login(person)
            self.assertEqual(self.client.get(self.dashboard).status_code, 200, person.email)

    def test_after_the_code_step_the_pages_open(self):
        self.verified_admin()
        self.assertEqual(self.client.get(self.dashboard).status_code, 200)

    def test_a_temporary_password_is_changed_before_two_factor_starts(self):
        admin = make_user("temp@maforigroup.co.za", role=User.Role.ADMIN, must_change_password=True)
        self.client.force_login(admin)
        response = self.client.get(self.dashboard)
        self.assertRedirects(response, reverse("accounts:change_password"), fetch_redirect_response=False)

    @override_settings(TWO_FACTOR_ENFORCED=False)
    def test_the_switch_turns_enforcement_off(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.dashboard).status_code, 200)


class VerifyTests(TwoFactorTestCase):
    def test_the_right_code_signs_in_and_goes_to_next(self):
        device = add_device(self.admin)
        self.client.force_login(self.admin)
        response = self.client.post(self.verify_url, {"code": current_code(device), "next": self.dashboard})
        self.assertRedirects(response, self.dashboard, fetch_redirect_response=False)
        self.assertEqual(self.client.get(self.dashboard).status_code, 200)

    def test_a_next_on_another_site_is_ignored(self):
        device = add_device(self.admin)
        self.client.force_login(self.admin)
        response = self.client.post(self.verify_url, {"code": current_code(device), "next": "https://evil.example/"})
        self.assertRedirects(response, self.dashboard, fetch_redirect_response=False)

    def test_a_wrong_code_keeps_the_person_out(self):
        device = add_device(self.admin)
        self.client.force_login(self.admin)
        response = self.client.post(self.verify_url, {"code": wrong_code(device)})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "wrong or has already been used")
        self.assertEqual(self.client.get(self.dashboard).status_code, 302)

    def test_the_code_is_never_put_back_in_the_box(self):
        device = add_device(self.admin)
        self.client.force_login(self.admin)
        bad = wrong_code(device)
        response = self.client.post(self.verify_url, {"code": bad})
        self.assertNotContains(response, f'value="{bad}"')

    def test_a_badly_shaped_code_does_not_count_as_a_failed_try(self):
        device = add_device(self.admin)
        self.client.force_login(self.admin)
        response = self.client.post(self.verify_url, {"code": "hello"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("code", response.context["form"].errors)
        device.refresh_from_db()
        self.assertEqual(device.throttling_failure_count, 0)

    def test_too_many_wrong_codes_lock_even_the_right_one_out_for_a_while(self):
        device = add_device(self.admin)
        self.client.force_login(self.admin)
        for _ in range(5):
            self.client.post(self.verify_url, {"code": wrong_code(device)})
        response = self.client.post(self.verify_url, {"code": current_code(device)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get(self.dashboard).status_code, 302)

    def test_a_backup_code_works_once(self):
        add_device(self.admin)
        backup = StaticDevice.objects.create(user=self.admin, name="Backup codes")
        StaticToken.objects.create(device=backup, token="abcdefg2")
        self.client.force_login(self.admin)

        first = self.client.post(self.verify_url, {"code": "abcd-efg2"})  # dashes and spaces are ignored
        self.assertEqual(first.status_code, 302)
        self.assertEqual(self.client.get(self.dashboard).status_code, 200)

        self.client.logout()
        self.client.force_login(self.admin)
        second = self.client.post(self.verify_url, {"code": "abcdefg2"})
        self.assertEqual(second.status_code, 200)

    def test_someone_already_through_is_sent_on(self):
        self.verified_admin()
        response = self.client.get(self.verify_url)
        self.assertRedirects(response, self.dashboard, fetch_redirect_response=False)

    def test_someone_with_no_device_is_sent_on(self):
        self.client.force_login(self.agent)
        response = self.client.get(self.verify_url)
        self.assertRedirects(response, self.dashboard, fetch_redirect_response=False)

    def test_the_page_is_never_cached(self):
        add_device(self.admin)
        self.client.force_login(self.admin)
        self.assertIn("no-store", self.client.get(self.verify_url)["Cache-Control"])


class SetupTests(TwoFactorTestCase):
    def test_the_page_shows_a_qr_code_and_the_key(self):
        self.client.force_login(self.admin)
        response = self.client.get(self.setup_url)
        device = TOTPDevice.objects.get(user=self.admin, confirmed=False)
        self.assertContains(response, "<svg")
        self.assertContains(response, manual_key(device))
        self.assertTrue(response.context["required"])

    def test_the_same_device_is_used_until_it_is_confirmed(self):
        self.client.force_login(self.admin)
        self.client.get(self.setup_url)
        first = TOTPDevice.objects.get(user=self.admin, confirmed=False)
        self.client.get(self.setup_url)
        self.assertEqual(TOTPDevice.objects.filter(user=self.admin).count(), 1)
        self.assertEqual(TOTPDevice.objects.get(user=self.admin).key, first.key)

    def test_a_wrong_code_does_not_turn_it_on(self):
        self.client.force_login(self.admin)
        self.client.get(self.setup_url)
        device = TOTPDevice.objects.get(user=self.admin)
        response = self.client.post(self.setup_url, {"code": wrong_code(device)})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "didn&#x27;t match")
        device.refresh_from_db()
        self.assertFalse(device.confirmed)
        self.assertFalse(StaticToken.objects.exists())

    def test_the_right_code_turns_it_on_and_shows_ten_backup_codes_once(self):
        self.client.force_login(self.admin)
        self.client.get(self.setup_url)
        device = TOTPDevice.objects.get(user=self.admin)
        response = self.client.post(self.setup_url, {"code": current_code(device)})
        self.assertEqual(response.status_code, 200)
        codes = response.context["codes"]
        self.assertEqual(len(codes), BACKUP_CODE_COUNT)
        self.assertEqual(len(set(codes)), BACKUP_CODE_COUNT)
        self.assertEqual(StaticToken.objects.filter(device__user=self.admin).count(), BACKUP_CODE_COUNT)
        for code in codes:
            self.assertContains(response, code)
        self.assertIn("no-store", response["Cache-Control"])
        device.refresh_from_db()
        self.assertTrue(device.confirmed)
        self.assertEqual(self.client.get(self.dashboard).status_code, 200)  # signed in through the step

    def test_going_back_to_the_page_afterwards_shows_the_status_not_new_codes(self):
        self.client.force_login(self.admin)
        self.client.get(self.setup_url)
        device = TOTPDevice.objects.get(user=self.admin)
        self.client.post(self.setup_url, {"code": current_code(device)})
        before = set(StaticToken.objects.values_list("token", flat=True))
        response = self.client.get(self.setup_url)
        self.assertTemplateUsed(response, "accounts/two_factor_status.html")
        self.assertEqual(response.context["unused_backup_codes"], BACKUP_CODE_COUNT)
        self.assertEqual(set(StaticToken.objects.values_list("token", flat=True)), before)

    def test_an_agent_can_turn_it_on_but_is_not_forced(self):
        self.client.force_login(self.agent)
        response = self.client.get(self.setup_url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["required"])

    def test_someone_who_has_a_device_but_hasnt_entered_a_code_cannot_reconfigure(self):
        add_device(self.agent)
        self.client.force_login(self.agent)
        response = self.client.get(self.setup_url)
        self.assertRedirects(response, self.verify_url, fetch_redirect_response=False)


class BackupCodeTests(TwoFactorTestCase):
    def test_it_only_accepts_post(self):
        self.verified_admin()
        self.assertEqual(self.client.get(self.codes_url).status_code, 405)

    def test_a_new_set_replaces_the_old_one(self):
        self.verified_admin()
        old = new_backup_codes(self.admin)
        response = self.client.post(self.codes_url)
        new = response.context["codes"]
        self.assertEqual(len(new), BACKUP_CODE_COUNT)
        self.assertFalse(StaticToken.objects.filter(token__in=old).exists())
        self.assertEqual(StaticToken.objects.filter(device__user=self.admin).count(), BACKUP_CODE_COUNT)

    def test_it_needs_a_code_first(self):
        add_device(self.admin)
        self.client.force_login(self.admin)
        response = self.client.post(self.codes_url)
        self.assertRedirects(
            response,
            f"{self.verify_url}?{urlencode({'next': self.codes_url})}",
            fetch_redirect_response=False,
        )

    def test_it_needs_two_factor_to_be_on(self):
        self.client.force_login(self.agent)
        response = self.client.post(self.codes_url)
        self.assertRedirects(response, self.setup_url, fetch_redirect_response=False)

    def test_the_codes_are_never_logged(self):
        self.verified_admin()
        with self.assertLogs("accounts.views", "INFO") as logs:
            response = self.client.post(self.codes_url)
        written = "\n".join(logs.output)
        for code in response.context["codes"]:
            self.assertNotIn(code, written)


class HelperTests(TestCase):
    def test_new_backup_codes_are_ten_different_codes_of_eight_characters(self):
        user = make_user("helper@maforigroup.co.za")
        codes = new_backup_codes(user)
        self.assertEqual(len(codes), BACKUP_CODE_COUNT)
        self.assertEqual(len(set(codes)), BACKUP_CODE_COUNT)
        self.assertTrue(all(len(code) == 8 for code in codes))

    def test_the_qr_code_is_an_svg(self):
        self.assertIn("<svg", qr_svg("otpauth://totp/Test?secret=ABCDEFGH"))

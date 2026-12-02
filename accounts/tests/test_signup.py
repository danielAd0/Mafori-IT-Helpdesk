"""Tests for sign-up with an emailed code. The email service is mocked: nothing real is ever sent."""

import re
from unittest.mock import patch

from django.contrib.auth.hashers import make_password
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import PendingSignup, User
from accounts.signup import start_signup, verify_signup
from tickets.emailing import EmailError

EMAIL = "new@maforigroup.co.za"
PASSWORD = "Tr1cky-Pass-2026"


class MailTestCase(TestCase):
    def setUp(self):
        configured = patch("tickets.emailing.is_configured", return_value=True)
        configured.start()
        self.addCleanup(configured.stop)
        sender = patch("tickets.emailing.send_email")
        self.send = sender.start()
        self.addCleanup(sender.stop)
        # The real code sends in a background thread; the tests run it straight away.
        background = patch("accounts.signup._in_background", side_effect=lambda function, *args: function(*args))
        background.start()
        self.addCleanup(background.stop)

    def last_code(self):
        return re.search(r"\b(\d{6})\b", self.send.call_args.args[2]).group(1)

    def wrong_code(self):
        return "111111" if self.last_code() == "000000" else "000000"

    def signup(self, email=EMAIL, password=PASSWORD, ip="10.0.0.1"):
        start_signup(email=email, first_name="Thandi", last_name="Nkosi", password=password, ip_address=ip)


class StartSignupTests(MailTestCase):
    def test_saves_a_pending_row_makes_no_user_and_emails_a_code(self):
        self.signup()
        self.assertFalse(User.objects.filter(email=EMAIL).exists())
        row = PendingSignup.objects.get(email=EMAIL)
        self.assertEqual((row.first_name, row.last_name), ("Thandi", "Nkosi"))
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.args[0], EMAIL)
        self.assertEqual(len(self.last_code()), 6)

    def test_the_email_is_sent_in_the_background_not_during_the_request(self):
        with patch("accounts.signup._in_background") as background:
            self.signup()
        background.assert_called_once()
        self.send.assert_not_called()
        function, *args = background.call_args.args
        function(*args)
        self.send.assert_called_once()

    def test_the_address_is_lowercased(self):
        self.signup(email="New@MaforiGroup.co.za")
        self.assertTrue(PendingSignup.objects.filter(email=EMAIL).exists())

    def test_an_existing_account_gets_no_code_and_no_row(self):
        User.objects.create_user(EMAIL, "Old-pass-2026")
        self.signup()
        self.assertFalse(PendingSignup.objects.exists())
        self.send.assert_not_called()

    def test_an_existing_account_still_pays_for_hashing_the_password(self):
        User.objects.create_user(EMAIL, "Old-pass-2026")
        with patch("accounts.signup.make_password") as hashing:
            self.signup()
        hashing.assert_called_once_with(PASSWORD)

    def test_a_switched_off_account_gets_no_code_either(self):
        User.objects.create_user(EMAIL, "Old-pass-2026", is_active=False)
        self.signup(email="NEW@maforigroup.co.za")
        self.assertFalse(PendingSignup.objects.exists())
        self.send.assert_not_called()
        self.assertFalse(User.objects.get(email=EMAIL).is_active)

    def test_the_fourth_request_in_an_hour_sends_nothing(self):
        for _ in range(PendingSignup.MAX_PER_EMAIL_PER_HOUR + 1):
            self.signup()
        self.assertEqual(self.send.call_count, PendingSignup.MAX_PER_EMAIL_PER_HOUR)

    def test_hitting_the_limit_is_logged_without_the_address(self):
        for _ in range(PendingSignup.MAX_PER_EMAIL_PER_HOUR):
            self.signup()
        with self.assertLogs("accounts.signup", "INFO") as logs:
            self.signup()
        output = "\n".join(logs.output)
        self.assertIn("limit", output)
        self.assertNotIn(EMAIL, output)

    def test_an_email_service_failure_never_raises(self):
        self.send.side_effect = EmailError("down")
        self.signup()
        self.assertEqual(PendingSignup.objects.count(), 1)

    def test_no_email_service_set_up_never_raises_and_logs_no_code(self):
        with patch("tickets.emailing.is_configured", return_value=False):
            with self.assertLogs("accounts.signup", "ERROR") as logs:
                self.signup()
        self.send.assert_not_called()
        self.assertNotRegex("\n".join(logs.output), r"\b\d{6}\b")


class VerifySignupTests(MailTestCase):
    def test_the_right_code_makes_an_active_employee_who_can_log_in(self):
        self.signup()
        user = verify_signup(email=EMAIL, code=self.last_code())
        self.assertEqual(user.email, EMAIL)
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertEqual(user.role, User.Role.EMPLOYEE)
        self.assertFalse(user.must_change_password)
        self.assertTrue(user.check_password(PASSWORD))
        self.assertEqual((user.first_name, user.last_name), ("Thandi", "Nkosi"))

    def test_the_saved_password_hash_is_cleared_afterwards(self):
        self.signup()
        verify_signup(email=EMAIL, code=self.last_code())
        row = PendingSignup.objects.get(email=EMAIL)
        self.assertEqual(row.password_hash, "")
        self.assertIsNotNone(row.used_at)

    def test_spaces_in_the_code_and_capitals_in_the_email_are_fine(self):
        self.signup()
        code = self.last_code()
        user = verify_signup(email="New@MaforiGroup.co.za", code=f" {code[:3]} {code[3:]} ")
        self.assertIsNotNone(user)

    def test_a_wrong_code_makes_no_user(self):
        self.signup()
        self.assertIsNone(verify_signup(email=EMAIL, code=self.wrong_code()))
        self.assertFalse(User.objects.filter(email=EMAIL).exists())

    def test_a_code_works_only_once(self):
        self.signup()
        code = self.last_code()
        self.assertIsNotNone(verify_signup(email=EMAIL, code=code))
        self.assertIsNone(verify_signup(email=EMAIL, code=code))
        self.assertEqual(User.objects.filter(email=EMAIL).count(), 1)

    def test_five_wrong_tries_kill_the_code(self):
        self.signup()
        real = self.last_code()
        for _ in range(PendingSignup.MAX_ATTEMPTS):
            verify_signup(email=EMAIL, code=self.wrong_code())
        self.assertIsNone(verify_signup(email=EMAIL, code=real))
        self.assertFalse(User.objects.filter(email=EMAIL).exists())

    def test_a_code_does_not_work_for_another_address(self):
        self.signup()
        self.signup(email="other@maforigroup.co.za")
        code = self.last_code()
        self.assertIsNone(verify_signup(email=EMAIL, code=code))

    def test_an_unknown_address_just_fails(self):
        self.assertIsNone(verify_signup(email="nobody@maforigroup.co.za", code="123456"))

    def test_if_the_account_appears_meanwhile_nothing_is_changed_and_the_code_is_spent(self):
        self.signup()
        code = self.last_code()
        User.objects.create_user(EMAIL, "Admin-made-2026", first_name="Admin")
        self.assertIsNone(verify_signup(email=EMAIL, code=code))
        user = User.objects.get(email=EMAIL)
        self.assertEqual(user.first_name, "Admin")
        self.assertTrue(user.check_password("Admin-made-2026"))
        self.assertIsNone(verify_signup(email=EMAIL, code=code))

    def test_the_new_user_gets_the_password_hash_saved_in_the_row(self):
        self.signup()
        row = PendingSignup.objects.get(email=EMAIL)
        PendingSignup.objects.filter(pk=row.pk).update(password_hash=make_password("Replaced-2026"))
        user = verify_signup(email=EMAIL, code=self.last_code())
        self.assertTrue(user.check_password("Replaced-2026"))
        self.assertFalse(user.check_password(PASSWORD))


@override_settings(SIGNUP_ENABLED=True, SIGNUP_ALLOWED_DOMAINS=["maforigroup.co.za"])
class SignupViewTests(MailTestCase):
    def data(self, **changes):
        data = {
            "first_name": "Thandi",
            "last_name": "Nkosi",
            "email": EMAIL,
            "password1": PASSWORD,
            "password2": PASSWORD,
        }
        data.update(changes)
        return data

    def test_the_pages_are_pages_when_sign_up_is_on(self):
        self.assertEqual(self.client.get(reverse("accounts:signup")).status_code, 200)

    def test_a_good_form_goes_to_the_code_page_and_emails_a_code(self):
        response = self.client.post(reverse("accounts:signup"), self.data())
        self.assertRedirects(response, reverse("accounts:signup_verify"))
        self.assertTrue(PendingSignup.objects.filter(email=EMAIL).exists())
        self.send.assert_called_once()

    def test_the_next_step_is_the_same_for_an_existing_account(self):
        User.objects.create_user(EMAIL, "Old-pass-2026")
        response = self.client.post(reverse("accounts:signup"), self.data())
        self.assertRedirects(response, reverse("accounts:signup_verify"))
        self.send.assert_not_called()

    def test_another_domain_stays_on_the_form_and_saves_nothing(self):
        response = self.client.post(reverse("accounts:signup"), self.data(email="thandi@gmail.com"))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(PendingSignup.objects.exists())

    def test_the_code_page_without_a_sign_up_goes_back_to_the_form(self):
        response = self.client.get(reverse("accounts:signup_verify"))
        self.assertRedirects(response, reverse("accounts:signup"))

    def test_the_code_page_tells_people_to_check_spam(self):
        self.client.post(reverse("accounts:signup"), self.data())
        response = self.client.get(reverse("accounts:signup_verify"))
        self.assertContains(response, "spam folder")

    def test_the_right_code_logs_the_person_in(self):
        self.client.post(reverse("accounts:signup"), self.data())
        response = self.client.post(reverse("accounts:signup_verify"), {"code": self.last_code()})
        self.assertRedirects(response, reverse("tickets:dashboard"), fetch_redirect_response=False)
        user = User.objects.get(email=EMAIL)
        self.assertEqual(self.client.session["_auth_user_id"], str(user.pk))

    def test_a_wrong_code_shows_one_message_and_stays_logged_out(self):
        self.client.post(reverse("accounts:signup"), self.data())
        response = self.client.post(reverse("accounts:signup_verify"), {"code": self.wrong_code()})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "wrong or has expired")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_a_badly_typed_code_gets_a_format_message(self):
        self.client.post(reverse("accounts:signup"), self.data())
        response = self.client.post(reverse("accounts:signup_verify"), {"code": "12ab"})
        self.assertContains(response, "6-digit code")

    def test_a_logged_in_person_is_sent_home(self):
        User.objects.create_user("staff@maforigroup.co.za", "Old-pass-2026")
        self.client.login(username="staff@maforigroup.co.za", password="Old-pass-2026")
        self.assertEqual(self.client.get(reverse("accounts:signup")).status_code, 302)
        self.assertEqual(self.client.get(reverse("accounts:signup_verify")).status_code, 302)


@override_settings(SIGNUP_ENABLED=False)
class SignupSwitchedOffTests(TestCase):
    def test_both_pages_are_404(self):
        self.assertEqual(self.client.get(reverse("accounts:signup")).status_code, 404)
        self.assertEqual(self.client.post(reverse("accounts:signup"), {}).status_code, 404)
        self.assertEqual(self.client.get(reverse("accounts:signup_verify")).status_code, 404)

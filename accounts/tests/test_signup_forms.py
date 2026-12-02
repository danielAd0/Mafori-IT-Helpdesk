"""Tests for the sign-up and verify-code forms (no email service or sign-up table needed)."""

from django.test import TestCase, override_settings

from accounts.forms import SignupForm, VerifyCodeForm


@override_settings(SIGNUP_ALLOWED_DOMAINS=["maforigroup.co.za"])
class SignupFormTests(TestCase):
    def data(self, **changes):
        data = {
            "first_name": "Thandi",
            "last_name": "Nkosi",
            "email": "thandi@maforigroup.co.za",
            "password1": "Tr1cky-Pass-2026",
            "password2": "Tr1cky-Pass-2026",
        }
        data.update(changes)
        return data

    def test_a_good_form_is_valid_and_the_email_is_lowercased(self):
        form = SignupForm(self.data(email="Thandi@MaforiGroup.co.za"))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["email"], "thandi@maforigroup.co.za")

    def test_other_domains_are_refused(self):
        form = SignupForm(self.data(email="thandi@gmail.com"))
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)

    def test_a_lookalike_domain_is_refused(self):
        form = SignupForm(self.data(email="thandi@maforigroup.co.za.evil.com"))
        self.assertFalse(form.is_valid())

    @override_settings(SIGNUP_ALLOWED_DOMAINS=["maforigroup.co.za", "second.co.za"])
    def test_a_second_domain_in_the_setting_is_accepted(self):
        self.assertTrue(SignupForm(self.data(email="sam@second.co.za")).is_valid())

    def test_passwords_must_match(self):
        form = SignupForm(self.data(password2="Different-Pass-2026"))
        self.assertFalse(form.is_valid())
        self.assertIn("password2", form.errors)

    def test_a_weak_password_is_refused(self):
        form = SignupForm(self.data(password1="password123", password2="password123"))
        self.assertFalse(form.is_valid())
        self.assertIn("password1", form.errors)


class VerifyCodeFormTests(TestCase):
    def test_spaces_are_ignored(self):
        form = VerifyCodeForm({"code": " 123 456 "})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["code"], "123456")

    def test_a_badly_typed_code_is_refused(self):
        for bad in ("12345", "1234567", "abcdef", ""):
            self.assertFalse(VerifyCodeForm({"code": bad}).is_valid(), bad)

"""
The look of the two-factor pages (owner: Sifiso). Jack's test_two_factor.py covers how they work;
these check the templates with the context his views send, without a database.
"""

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.utils.safestring import mark_safe

from accounts.forms import SetupCodeForm, TwoFactorCodeForm
from accounts.models import User

QR = mark_safe('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0h1v1H0z"/></svg>')


class TwoFactorPageTests(SimpleTestCase):
    def render(self, template, context, role=User.Role.AGENT):
        request = RequestFactory().get("/accounts/two-factor/")
        # Unsaved (no pk), so the sidebar badge doesn't try to count tickets in a database
        request.user = User(email="sipho@maforigroup.co.za", first_name="Sipho", role=role)
        return render_to_string(f"accounts/{template}", context, request=request)

    def test_verify_page(self):
        html = self.render("two_factor_verify.html", {"form": TwoFactorCodeForm(), "next": "/tickets/"})
        self.assertIn('class="auth-code"', html)
        self.assertIn('autocomplete="one-time-code"', html)
        self.assertNotIn('inputmode="numeric"', html)  # backup codes have letters
        self.assertIn('aria-describedby="code-help"', html)
        self.assertIn("backup codes", html)
        self.assertIn('class="btn auth__secondary">Sign out', html)

    def test_verify_page_error(self):
        form = TwoFactorCodeForm({"code": ""})
        form.is_valid()
        html = self.render("two_factor_verify.html", {"form": form, "next": ""})
        self.assertIn('aria-describedby="code-help code-error"', html)
        self.assertIn('aria-invalid="true"', html)

    def test_setup_page(self):
        context = {"form": SetupCodeForm(), "qr_svg": QR, "manual_key": "ABCD EFGH", "required": False}
        html = self.render("two_factor_setup.html", context)
        self.assertIn('<div class="qr-code" role="img"', html)
        self.assertIn("<svg", html)  # shown as a picture, not as escaped text
        self.assertIn('<code class="qr-key">ABCD EFGH</code>', html)
        self.assertIn('class="setup-steps"', html)
        self.assertIn("Not now", html)
        self.assertNotIn('auth__secondary">Sign out', html)  # optional setup: "Not now" instead

    def test_setup_page_for_admins_has_no_skip(self):
        context = {"form": SetupCodeForm(), "qr_svg": QR, "manual_key": "ABCD", "required": True}
        html = self.render("two_factor_setup.html", context, role=User.Role.ADMIN)
        self.assertIn("Admin accounts must use two-factor login", html)
        self.assertNotIn("Not now", html)
        self.assertIn('class="btn auth__secondary">Sign out', html)

    def test_backup_codes_page(self):
        codes = [f"code{n:04d}" for n in range(10)]
        html = self.render("two_factor_backup_codes.html", {"codes": codes, "first_time": True})
        self.assertIn('<ul class="backup-codes" id="backup-codes"', html)
        for code in codes:
            self.assertIn(f"<li><code>{code}</code></li>", html)
        self.assertIn('data-copy-codes="backup-codes" hidden', html)  # only shown when JavaScript works
        self.assertIn("js/copy-codes.js", html)
        self.assertIn("They won't be shown again.", html)
        self.assertNotIn("old codes no longer work", html)

    def test_new_backup_codes_say_the_old_ones_stopped(self):
        html = self.render("two_factor_backup_codes.html", {"codes": ["a"], "first_time": False})
        self.assertIn("Your old codes no longer work.", html)

    def test_status_page(self):
        html = self.render("two_factor_status.html", {"unused_backup_codes": 8})
        self.assertIn('<span class="tf-status__number">8</span>', html)
        self.assertNotIn("tf-status__count--low", html)
        self.assertIn('class="btn auth__secondary">Make new backup codes', html)

    def test_status_page_warns_when_low(self):
        html = self.render("two_factor_status.html", {"unused_backup_codes": 2})
        self.assertIn("tf-status__count--low", html)
        self.assertIn("running low", html)
        self.assertIn('class="btn auth__submit">Make new backup codes', html)

    def test_status_page_with_none_left(self):
        html = self.render("two_factor_status.html", {"unused_backup_codes": 0})
        self.assertIn("You have none left", html)


class TwoFactorMenuLinkTests(SimpleTestCase):
    def menu(self, role):
        request = RequestFactory().get("/tickets/")
        request.user = User(email="someone@maforigroup.co.za", first_name="Someone", role=role)
        return render_to_string("base.html", request=request)

    def test_it_staff_get_the_link(self):
        for role in (User.Role.AGENT, User.Role.ADMIN):
            with self.subTest(role=role):
                self.assertIn('<a href="/accounts/two-factor/">Two-factor login</a>', self.menu(role))

    def test_employees_dont(self):
        self.assertNotIn("Two-factor login", self.menu(User.Role.EMPLOYEE))

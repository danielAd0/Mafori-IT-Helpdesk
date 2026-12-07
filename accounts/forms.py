import re

from django import forms
from django.conf import settings
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from .models import User


class LoginForm(forms.Form):
    email = forms.EmailField(
        max_length=254,
        widget=forms.EmailInput(attrs={"autofocus": True, "autocomplete": "username"}),
    )

    password = forms.CharField(
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )


class ChangePasswordForm(PasswordChangeForm):
    """Django's password change form, plus two rules from the plan:
    the new password must differ from the current (temporary) one, and
    saving clears must_change_password.

    Length (8+), common-password and similar-to-email checks come from
    AUTH_PASSWORD_VALIDATORS in the settings.
    """

    def clean_new_password1(self):
        password = self.cleaned_data.get("new_password1")
        if password and self.user.check_password(password):
            raise forms.ValidationError(
                "Your new password must be different from your current one.",
                code="password_unchanged",
            )
        return password

    def save(self, commit=True):
        self.user.must_change_password = False
        return super().save(commit=commit)


class SignupForm(forms.Form):
    """Self sign-up. Only work email addresses from SIGNUP_ALLOWED_DOMAINS are accepted."""

    first_name = forms.CharField(max_length=150, widget=forms.TextInput(attrs={"autocomplete": "given-name"}))
    last_name = forms.CharField(max_length=150, widget=forms.TextInput(attrs={"autocomplete": "family-name"}))
    email = forms.EmailField(
        label="Work email",
        max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "username"}),
    )
    password1 = forms.CharField(
        label="Password",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Confirm password",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def clean_first_name(self):
        return self.cleaned_data["first_name"].strip()

    def clean_last_name(self):
        return self.cleaned_data["last_name"].strip()

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if email.rpartition("@")[2] not in settings.SIGNUP_ALLOWED_DOMAINS:
            raise ValidationError("Use your Mafori Group work email address.", code="domain")
        return email

    def clean(self):
        data = super().clean()
        password1, password2 = data.get("password1"), data.get("password2")
        if password1 and password2 and password1 != password2:
            self.add_error("password2", "The two passwords don't match.")
        elif password1:
            candidate = User(
                email=data.get("email", ""),
                first_name=data.get("first_name", ""),
                last_name=data.get("last_name", ""),
            )
            try:
                validate_password(password1, candidate)
            except ValidationError as error:
                self.add_error("password1", error)
        return data


class VerifyCodeForm(forms.Form):
    """The 6-digit code. A badly typed code is rejected here, so it doesn't use up one of the 5 tries."""

    code = forms.CharField(
        label="6-digit code",
        max_length=12,
        widget=forms.TextInput(
            attrs={"autofocus": True, "autocomplete": "one-time-code", "inputmode": "numeric"},
        ),
    )

    def clean_code(self):
        code = "".join(self.cleaned_data["code"].split())  # "123 456" counts
        if len(code) != 6 or not code.isdigit():
            raise ValidationError("Enter the 6-digit code from your email.", code="format")
        return code


class TwoFactorCodeForm(forms.Form):
    """An authenticator code (6 digits) or a backup code (8 letters and digits).

    Spaces and dashes are ignored and letters are lower-cased. A code of the wrong shape is
    rejected here, so it never counts as a failed try against the throttling.
    """

    code = forms.CharField(
        label="Code",
        max_length=24,
        widget=forms.TextInput(
            attrs={"autofocus": True, "autocomplete": "one-time-code", "spellcheck": "false"},
        ),
    )

    def clean_code(self):
        code = "".join(ch for ch in self.cleaned_data["code"] if ch not in " -").lower()
        if re.fullmatch(r"\d{6}", code) or re.fullmatch(r"[a-z2-7]{8}", code):
            return code
        raise ValidationError(
            "Enter the 6-digit code from your authenticator app, or one of your backup codes.",
            code="format",
        )


class SetupCodeForm(forms.Form):
    """The first 6-digit code from the authenticator app, to prove it was set up properly."""

    code = forms.CharField(
        label="6-digit code",
        max_length=12,
        widget=forms.TextInput(
            attrs={"autofocus": True, "autocomplete": "one-time-code", "inputmode": "numeric"},
        ),
    )

    def clean_code(self):
        code = "".join(self.cleaned_data["code"].split())
        if len(code) != 6 or not code.isdigit():
            raise ValidationError("Enter the 6-digit code shown in your authenticator app.", code="format")
        return code

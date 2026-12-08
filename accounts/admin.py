"""
Admin panel for people (owner: Dan). ADMIN-role users only.

Creating a user here gives them a temporary password, and they must choose
their own at first login (must_change_password is switched on automatically).
"""

import logging

from django.conf import settings
from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.forms import AdminPasswordChangeForm, AdminUserCreationForm, UserChangeForm
from django.core.exceptions import ValidationError
from django_otp.plugins.otp_static.models import StaticDevice
from django_otp.plugins.otp_totp.models import TOTPDevice

from .models import Department, LoginEvent, PendingSignup, User

logger = logging.getLogger(__name__)


def check_staff_email(email):
    """Accounts must use a Mafori Group work address (settings.STAFF_EMAIL_DOMAINS)."""
    domain = (email or "").strip().lower().rpartition("@")[2]
    if domain not in settings.STAFF_EMAIL_DOMAINS:
        allowed = ", ".join(f"@{d}" for d in settings.STAFF_EMAIL_DOMAINS)
        raise ValidationError(f"Use a Mafori Group work email address ({allowed}).", code="domain")


class UserCreateForm(AdminUserCreationForm):
    class Meta(AdminUserCreationForm.Meta):
        model = User
        fields = ("email", "first_name", "last_name", "role", "department", "phone_ext")

    def clean_email(self):
        email = self.cleaned_data["email"]
        check_staff_email(email)
        return email


class UserEditForm(UserChangeForm):
    class Meta(UserChangeForm.Meta):
        model = User
        fields = "__all__"

    def clean_email(self):
        email = self.cleaned_data["email"]
        # Only check when the address changes, so older accounts can still be edited
        if "email" in self.changed_data:
            check_staff_email(email)
        return email


class PasswordResetByAdminForm(AdminPasswordChangeForm):
    """An admin setting someone's password: it's temporary, and it unlocks the account."""

    def save(self, commit=True):
        user = super().save(commit=False)
        user.must_change_password = True
        user.failed_logins = 0
        if commit:
            user.save()
        return user


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    form = UserEditForm
    add_form = UserCreateForm
    change_password_form = PasswordResetByAdminForm

    list_display = (
        "email",
        "first_name",
        "last_name",
        "role",
        "department",
        "is_active",
        "failed_logins",
        "last_login",
    )
    list_filter = ("role", "is_active", "department")
    search_fields = ("email", "first_name", "last_name")
    ordering = ("first_name", "last_name")

    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Person", {"fields": ("first_name", "last_name", "department", "phone_ext")}),
        ("Access", {"fields": ("role", "is_active", "must_change_password", "failed_logins")}),
        ("Emails", {"fields": ("notify_own_tickets", "notify_new_tickets", "notify_assigned")}),
        ("Dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "email",
                    "first_name",
                    "last_name",
                    "department",
                    "phone_ext",
                    "password1",
                    "password2",
                ),
                "description": "The password you set here is temporary. They'll be asked to change it when they first log in.",
            },
        ),
    )
    readonly_fields = ("last_login", "date_joined")
    actions = ["unlock_accounts", "reset_two_factor"]

    @admin.action(description="Unlock selected accounts (reset failed logins to 0)")
    def unlock_accounts(self, request, queryset):
        count = queryset.update(failed_logins=0)
        self.message_user(request, f"Unlocked {count} account(s).")

    @admin.action(description="Reset two-factor login (lost phone): they set it up again at next login")
    def reset_two_factor(self, request, queryset):
        # Not your own: you'd lose access mid-session, and it stops one admin quietly
        # removing their own protection. Another admin, or the reset_two_factor command, does that.
        others = queryset.exclude(pk=request.user.pk)
        if others.count() < queryset.count():
            self.message_user(
                request, "You can't reset your own two-factor login. Ask another admin.", level=messages.WARNING
            )
        names = []
        for person in others:
            if person.reset_two_factor():
                names.append(person.email)
                logger.warning("Two-factor login reset for user id %s by user id %s", person.pk, request.user.pk)
                self.log_change(request, person, "Reset two-factor login (devices and backup codes removed).")
        if names:
            self.message_user(
                request,
                f"Two-factor login reset for {', '.join(names)}. They'll set it up again at their next login.",
            )
        elif others.exists():
            self.message_user(request, "None of them had two-factor login set up.", level=messages.WARNING)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.must_change_password = True
        super().save_model(request, obj, form, change)

    def has_delete_permission(self, request, obj=None):
        # Never delete people: their tickets and history still point at them.
        # Untick "Active" insead when someone leaves.
        return False


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("name",)
    search_fields = ("name",)


@admin.register(LoginEvent)
class LoginEventAdmin(admin.ModelAdmin):
    """The login audit log: read-only. Nobody can add, edit or delete rows here."""

    list_display = ("created_at", "email", "was_successful", "ip_address", "user")
    list_filter = ("was_successful",)
    search_fields = ("email", "ip_address")
    date_hierarchy = "created_at"
    list_select_related = ("user",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PendingSignup)
class PendingSignupAdmin(admin.ModelAdmin):
    """
    Sign-ups waiting for their code, for "I never got my code" troubleshooting.
    Read-only; the password and code hashes are never shown. Deleting is allowed,
    to clear out spam sign-ups.
    """

    list_display = ("email", "first_name", "last_name", "created_at", "attempts", "status", "ip_address")
    search_fields = ("email", "ip_address")
    exclude = ("password_hash", "code_hash")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


# django-otp adds admin pages for its devices. Take them away: they show other people's
# backup codes and authenticator secrets, and let an admin add a device to someone else's
# account, which would get past that person's two-factor. Admins use "Reset two-factor
# login" on Users instead; people set up their own devices in the app.
for model in (TOTPDevice, StaticDevice):
    if admin.site.is_registered(model):
        admin.site.unregister(model)

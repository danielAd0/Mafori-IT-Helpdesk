"""
Admin panel for people (owner: Dan). ADMIN-role users only.

Creating a user here gives them a temporary password, and they must choose
their own at first login (must_change_password is switched on automatically).
"""

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.forms import AdminPasswordChangeForm, AdminUserCreationForm, UserChangeForm

from .models import Department, EmailVerificationCode, LoginEvent, User


class UserCreateForm(AdminUserCreationForm):
    class Meta(AdminUserCreationForm.Meta):
        model = User
        fields = ("email", "first_name", "last_name", "role", "department", "phone_ext")


class UserEditForm(UserChangeForm):
    class Meta(UserChangeForm.Meta):
        model = User
        fields = "__all__"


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
        ("Emails (IT staff only)", {"fields": ("notify_new_tickets", "notify_assigned")}),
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
    actions = ["unlock_accounts"]

    @admin.action(description="Unlock selected accounts (reset failed logins to 0)")
    def unlock_accounts(self, request, queryset):
        count = queryset.update(failed_logins=0)
        self.message_user(request, f"Unlocked {count} account(s).")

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


@admin.register(EmailVerificationCode)
class EmailVerificationCodeAdmin(admin.ModelAdmin):
    """Sign-up codes, for troubleshooting "I never got my code". Read-only; the codes themselves are never shown."""

    list_display = ("user", "created_at", "expires_at", "attempts", "status", "ip_address")
    search_fields = ("user__email", "ip_address")
    list_select_related = ("user",)
    exclude = ("code_hash",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

"""
Admin panel for tickets (owner: Dan). ADMIN-role users only.

Status, priority, category and assignee are read-only here on purpose: changes
made in the admin panel would skip the ticket history, so they're made through
the app's own pages, which record every change.
"""

from django.contrib import admin

from .models import (
    Category,
    EmailNotification,
    Location,
    Ticket,
    TicketAttachment,
    TicketComment,
    TicketHistory,
)


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "description", "is_active")
    list_editable = ("is_active",)
    search_fields = ("name",)

    def has_delete_permission(self, request, obj=None):
        # Old tickets keep their category. Untick "Active" to retire one.
        return False


@admin.register(Location)
class LocationAdmin(admin.ModelAdmin):
    list_display = ("name", "sort_order", "is_active")
    list_editable = ("sort_order", "is_active")
    search_fields = ("name",)

    def has_delete_permission(self, request, obj=None):
        # Old tickets keep their location. Untick "Active" to retire one.
        return False


class CommentInline(admin.TabularInline):
    model = TicketComment
    extra = 0
    fields = ("created_at", "author", "is_internal", "body")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class HistoryInline(admin.TabularInline):
    model = TicketHistory
    extra = 0
    fields = ("changed_at", "changed_by", "field", "old_value", "new_value")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class AttachmentInline(admin.TabularInline):
    model = TicketAttachment
    extra = 0
    fields = ("created_at", "original_name", "size", "uploaded_by", "comment")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class OverdueFilter(admin.SimpleListFilter):
    title = "due"
    parameter_name = "due"

    def lookups(self, request, model_admin):
        return [("overdue", "Overdue"), ("soon", "Due in the next 2 hours")]

    def queryset(self, request, queryset):
        if self.value() == "overdue":
            return queryset.overdue()
        if self.value() == "soon":
            return queryset.due_soon()
        return queryset


@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    list_display = (
        "reference",
        "subject",
        "status",
        "priority",
        "category",
        "requester",
        "assigned_to",
        "created_at",
        "due_at",
        "overdue",
    )
    list_filter = (OverdueFilter, "status", "priority", "category")
    search_fields = ("subject", "description", "requester__email", "requester__first_name", "requester__last_name")
    list_select_related = ("category", "requester", "assigned_to")
    readonly_fields = (
        "reference",
        "status",
        "priority",
        "category",
        "requester",
        "assigned_to",
        "created_at",
        "updated_at",
        "resolved_at",
        "closed_at",
        "due_at",
        "first_response_at",
    )
    inlines = [CommentInline, AttachmentInline, HistoryInline]

    @admin.display(description="Reference", ordering="id")
    def reference(self, obj):
        return obj.reference

    @admin.display(description="Overdue", boolean=True)
    def overdue(self, obj):
        return obj.is_overdue

    def has_add_permission(self, request):
        return False  # tickets are logged through the app

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(TicketHistory)
class TicketHistoryAdmin(admin.ModelAdmin):
    list_display = ("ticket", "field", "old_value", "new_value", "who", "changed_at")

    @admin.display(description="Changed by", ordering="changed_by")
    def who(self, obj):
        return obj.changed_by or "System"

    list_filter = ("field",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(EmailNotification)
class EmailNotificationAdmin(admin.ModelAdmin):
    """What the helpdesk emailed, to whom, and what failed. Read-only, apart from "Try again"."""

    list_display = ("created_at", "kind", "ticket", "to_email", "status", "attempts", "sent_at")
    list_filter = ("status", "kind")
    search_fields = ("to_email", "subject")
    date_hierarchy = "created_at"
    list_select_related = ("ticket",)
    readonly_fields = [f.name for f in EmailNotification._meta.fields]
    actions = ["try_again"]

    @admin.action(description="Try again (send the selected failed emails again)")
    def try_again(self, request, queryset):
        count = queryset.filter(status=EmailNotification.Status.FAILED).update(
            status=EmailNotification.Status.PENDING, attempts=0, last_error=""
        )
        self.message_user(request, f"{count} email(s) will be sent again.")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        # Viewing is allowed; the fields are all read-only
        return obj is None

    def has_delete_permission(self, request, obj=None):
        return False

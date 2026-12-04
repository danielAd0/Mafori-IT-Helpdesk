"""
Tickets and everything attached to them (owner: Dan).

Rules carried over from the design doc:
  - Users, categories and locations in use can't be deleted (PROTECT); deactivate them instead.
  - TicketHistory rows are written once and never edited or deleted.
  - Status, priority and history field values are checked by the database too,
    not just by the forms.
"""

import os
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from .managers import EmailNotificationQuerySet, TicketAttachmentQuerySet, TicketCommentQuerySet, TicketQuerySet


class Category(models.Model):
    name = models.CharField(max_length=60, unique=True)
    description = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "categories"

    def __str__(self):
        return self.name


class Location(models.Model):
    """Where the problem is: an office, floor or site. Managed by admins in the admin panel."""

    name = models.CharField(max_length=100, unique=True)
    is_active = models.BooleanField(default=True, help_text="Untick to stop it appearing in the ticket form.")
    sort_order = models.PositiveSmallIntegerField(
        default=0,
        help_text="Lower numbers come first in the dropdown. Equal numbers are sorted by name.",
    )

    class Meta:
        ordering = ["sort_order", "name"]

    def __str__(self):
        return self.name


class Ticket(models.Model):
    class Priority(models.TextChoices):
        LOW = "LOW", "Low"
        MEDIUM = "MEDIUM", "Medium"
        HIGH = "HIGH", "High"
        CRITICAL = "CRITICAL", "Critical"

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        ASSIGNED = "ASSIGNED", "Assigned"
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        ON_HOLD = "ON_HOLD", "On hold"
        RESOLVED = "RESOLVED", "Resolved"
        CLOSED = "CLOSED", "Closed"

    subject = models.CharField(max_length=150)
    description = models.TextField()
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="tickets")
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.MEDIUM)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="requested_tickets",
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_tickets",
    )
    asset_tag = models.CharField(max_length=50, blank=True, help_text="Laptop or printer number, if relevant")
    location = models.ForeignKey(
        Location,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="tickets",
        help_text="Office or floor",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    resolution_note = models.TextField(blank=True)
    # Response-time tracking (owner: Dan). due_at is set from the priority automatically;
    # first_response_at is stamped by record_first_response() the first time IT responds.
    due_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When this ticket should be resolved by. Set from the priority; moves if the priority changes.",
    )
    first_response_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When IT first replied or changed something on the ticket.",
    )

    # How long each priority gets before a ticket counts as overdue (calendar time, not office hours).
    # Change these here; existing open tickets pick up a new target the next time their priority changes.
    RESOLVE_WITHIN = {
        "CRITICAL": timedelta(hours=4),
        "HIGH": timedelta(days=1),
        "MEDIUM": timedelta(days=3),
        "LOW": timedelta(days=5),
    }

    objects = TicketQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["status", "priority"], name="ticket_queue_idx"),
            models.Index(fields=["assigned_to", "status"], name="ticket_agent_idx"),
            models.Index(fields=["requester", "-created_at"], name="ticket_requester_idx"),
            models.Index(fields=["status", "due_at"], name="ticket_due_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=["OPEN", "ASSIGNED", "IN_PROGRESS", "ON_HOLD", "RESOLVED", "CLOSED"]),
                name="ticket_status_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(priority__in=["LOW", "MEDIUM", "HIGH", "CRITICAL"]),
                name="ticket_priority_valid",
            ),
        ]

    def __str__(self):
        return f"{self.reference} {self.subject}"

    def save(self, *args, **kwargs):
        priority_changed = getattr(self, "_loaded_priority", None) not in (None, self.priority)
        if self.due_at is None or priority_changed:
            start = self.created_at or timezone.now()
            self.due_at = start + self.RESOLVE_WITHIN.get(self.priority, self.RESOLVE_WITHIN["MEDIUM"])
            update_fields = kwargs.get("update_fields")
            if update_fields is not None and "due_at" not in update_fields:
                kwargs["update_fields"] = [*update_fields, "due_at"]
        super().save(*args, **kwargs)
        self._loaded_priority = self.priority

    @property
    def reference(self):
        """What people see and quote: MAF-000042."""
        return f"MAF-{self.pk:06d}" if self.pk else ""

    @classmethod
    def from_db(cls, db, field_names, values):
        ticket = super().from_db(db, field_names, values)
        # Remember the priority as loaded, so save() can tell when it changes
        ticket._loaded_priority = ticket.__dict__.get("priority")
        return ticket

    @property
    def is_overdue(self):
        """Past its due time and still waiting on IT (not resolved, closed or on hold)."""
        return self.due_at is not None and self.status in TicketQuerySet.WAITING_ON_IT and self.due_at < timezone.now()

    def record_first_response(self, when=None):
        """
        Stamp the first time IT responded. Only the first call counts; later calls do nothing.
        Jack calls this when an IT person comments publicly or changes the ticket.
        """
        when = when or timezone.now()
        updated = Ticket.objects.filter(pk=self.pk, first_response_at__isnull=True).update(first_response_at=when)
        if updated:
            self.first_response_at = when
        return bool(updated)


class TicketComment(models.Model):
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="ticket_comments")
    body = models.TextField()
    is_internal = models.BooleanField(
        default=False,
        help_text="Internal notes are for IT only and are never shown to employees.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TicketCommentQuerySet.as_manager()

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["ticket", "created_at"], name="comment_ticket_idx")]

    def __str__(self):
        kind = "Internal note" if self.is_internal else "Comment"
        return f"{kind} on {self.ticket.reference} by {self.author}"


class TicketHistory(models.Model):
    """The audit trail: one row per change, written by the app, never edited or deleted."""

    class Field(models.TextChoices):
        STATUS = "STATUS", "Status"
        ASSIGNED_TO = "ASSIGNED_TO", "Assigned to"
        PRIORITY = "PRIORITY", "Priority"
        CATEGORY = "CATEGORY", "Category"

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="history")
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ticket_changes",
        help_text="Empty means the system did it (for example auto-closing a resolved ticket).",
    )
    field = models.CharField(max_length=12, choices=Field.choices)
    old_value = models.CharField(max_length=100, blank=True)
    new_value = models.CharField(max_length=100, blank=True)
    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["changed_at", "id"]
        verbose_name_plural = "ticket history"
        indexes = [models.Index(fields=["ticket", "changed_at"], name="history_ticket_idx")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(field__in=["STATUS", "ASSIGNED_TO", "PRIORITY", "CATEGORY"]),
                name="history_field_valid",
            ),
        ]

    def __str__(self):
        return f"{self.ticket.reference}: {self.field} {self.old_value} -> {self.new_value}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Ticket history can't be edited. Record a new change instead.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Ticket history can't be deleted.")


class EmailNotification(models.Model):
    """
    The email outbox (owner: Dan): one row per email the helpdesk should send.

    Jack's code adds rows (see EmailNotificationQuerySet in managers.py) and sends them
    through the email service, then calls mark_sent() or mark_failed(). Admins can see
    everything that went out, and what failed and why, under Tickets -> Email notifications.
    """

    class Kind(models.TextChoices):
        NEW_TICKET = "NEW_TICKET", "New ticket"
        ASSIGNED = "ASSIGNED", "Assigned to you"
        RESOLVED = "RESOLVED", "Your ticket was resolved"
        COMMENT = "COMMENT", "New reply"
        TAKEN = "TAKEN", "Ticket taken"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Waiting to send"
        SENT = "SENT", "Sent"
        FAILED = "FAILED", "Failed"

    kind = models.CharField(max_length=12, choices=Kind.choices)
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="email_notifications")
    comment = models.ForeignKey(
        TicketComment,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="email_notifications",
        help_text="Only for 'New reply' emails: the comment the email is about.",
    )
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="email_notifications",
    )
    to_email = models.EmailField(
        "sent to", help_text="Copied at the time, so the record stays true if the user's email changes."
    )
    subject = models.CharField(max_length=200)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    objects = EmailNotificationQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["status", "created_at"], name="email_outbox_idx")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(kind__in=["NEW_TICKET", "ASSIGNED", "RESOLVED", "COMMENT", "TAKEN"]),
                name="email_kind_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=["PENDING", "SENT", "FAILED"]), name="email_status_valid"
            ),
            # Nobody gets two "new ticket" emails for the same ticket, even if the code fires twice
            models.UniqueConstraint(
                fields=["ticket", "recipient", "kind"],
                condition=models.Q(kind="NEW_TICKET"),
                name="email_one_new_ticket_each",
            ),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} to {self.to_email} ({self.get_status_display()})"

    def mark_sent(self):
        self.status = self.Status.SENT
        self.attempts += 1
        self.sent_at = timezone.now()
        self.last_error = ""
        self.save(update_fields=["status", "attempts", "sent_at", "last_error"])

    def mark_failed(self, error):
        self.status = self.Status.FAILED
        self.attempts += 1
        self.last_error = str(error)[:2000]
        self.save(update_fields=["status", "attempts", "last_error"])


def attachment_path(instance, filename):
    """
    Where an attachment is saved: tickets/<ticket id>/<random name>.<ext>.
    The random name means nobody can guess another file's address, and two
    uploads called "screenshot.png" never overwrite each other.
    """
    ext = os.path.splitext(filename)[1].lower()
    return f"tickets/{instance.ticket_id}/{uuid.uuid4().hex}{ext}"


class TicketAttachment(models.Model):
    """
    A file on a ticket: a screenshot, an error log, a PDF (owner: Dan).

    Files are never served straight from storage: Jack's download view checks
    TicketAttachment.objects.visible_to(user) first, the same rule as tickets
    and comments. Attachments on internal notes are IT-only.
    """

    MAX_SIZE = 10 * 1024 * 1024  # 10 MB
    MAX_PER_TICKET = 20
    # Allowed types, and the first bytes a real file of that type starts with
    # (so a renamed .exe can't pass as a .png). None means "text, no fixed start".
    ALLOWED = {
        ".png": (b"\x89PNG\r\n\x1a\n",),
        ".jpg": (b"\xff\xd8\xff",),
        ".jpeg": (b"\xff\xd8\xff",),
        ".gif": (b"GIF87a", b"GIF89a"),
        ".webp": (b"RIFF",),
        ".pdf": (b"%PDF-",),
        ".docx": (b"PK\x03\x04",),
        ".xlsx": (b"PK\x03\x04",),
        ".txt": None,
        ".log": None,
        ".csv": None,
    }

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="attachments")
    comment = models.ForeignKey(
        TicketComment,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="attachments",
        help_text="Empty when the file was added with the ticket itself.",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="ticket_attachments"
    )
    file = models.FileField(upload_to=attachment_path, max_length=255)
    original_name = models.CharField(max_length=255, help_text="The file name as uploaded, for display only.")
    size = models.PositiveIntegerField(help_text="In bytes.")
    content_type = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TicketAttachmentQuerySet.as_manager()

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["ticket", "created_at"], name="attachment_ticket_idx")]

    def __str__(self):
        return f"{self.original_name} on {self.ticket.reference}"

    @classmethod
    def check_upload(cls, uploaded_file, ticket=None):
        """
        Raise ValidationError if this upload isn't allowed: too big, wrong type, a type
        that doesn't match its contents, or the ticket already has the maximum.
        Jack's form calls this before saving.
        """
        name = os.path.basename(uploaded_file.name or "")
        ext = os.path.splitext(name)[1].lower()
        if ext not in cls.ALLOWED:
            allowed = ", ".join(sorted(e.lstrip(".") for e in cls.ALLOWED))
            raise ValidationError(f"That file type isn't allowed. Allowed: {allowed}.", code="type")
        if uploaded_file.size > cls.MAX_SIZE:
            raise ValidationError("Files can be up to 10 MB.", code="size")
        if uploaded_file.size == 0:
            raise ValidationError("That file is empty.", code="empty")
        starts = cls.ALLOWED[ext]
        if starts is not None:
            uploaded_file.seek(0)
            head = uploaded_file.read(16)
            uploaded_file.seek(0)
            if not any(head.startswith(start) for start in starts):
                raise ValidationError(
                    "That file doesn't look like a real ." + ext.lstrip(".") + " file.", code="mismatch"
                )
        if ticket is not None and ticket.pk and cls.objects.filter(ticket=ticket).count() >= cls.MAX_PER_TICKET:
            raise ValidationError(f"A ticket can have up to {cls.MAX_PER_TICKET} files.", code="too_many")

    @classmethod
    def create_from_upload(cls, uploaded_file, ticket, uploaded_by, comment=None):
        """Check the upload, then save it. Returns the new attachment."""
        cls.check_upload(uploaded_file, ticket)
        return cls.objects.create(
            ticket=ticket,
            comment=comment,
            uploaded_by=uploaded_by,
            file=uploaded_file,
            original_name=os.path.basename(uploaded_file.name)[:255],
            size=uploaded_file.size,
            content_type=(getattr(uploaded_file, "content_type", "") or "")[:100],
        )

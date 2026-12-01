"""
People and logins (owner: Dan).

User is a custom user model that logs in with email instead of a username.
It has to exist before the very first migration, because Django can't swtich
to a custom user model later without rebuilding the database.
"""

from django.conf import settings
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models
from django.db.models.functions import Lower


class Department(models.Model):
    name = models.CharField(max_length=80, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class UserManager(BaseUserManager):
    """Creates users with email as the login, always stored in lowercase."""

    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("An email address is required")
        email = self.normalize_email(email).strip().lower()
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("role", User.Role.ADMIN)
        if extra_fields["role"] != User.Role.ADMIN:
            raise ValueError("A superuser must have the ADMIN role.")
        return self._create_user(email, password, **extra_fields)

    def new_ticket_recipients(self):
        """
        Who gets an email when a ticket is logged: active IT staff (agents and admins)
        who have "Email me about new tickets" ticked and a real email address.
        """
        return self.filter(
            is_active=True,
            role__in=[User.Role.AGENT, User.Role.ADMIN],
            notify_new_tickets=True,
        ).exclude(email="")

    def get_by_natural_key(self, email):
        # Login is case-insensitive: "Thandi@MaforiGroup.co.za" finds thandi@maforigroup.co.za
        return self.get(email__iexact=(email or "").strip())


class User(AbstractUser):
    class Role(models.TextChoices):
        EMPLOYEE = "EMPLOYEE", "Employee"
        AGENT = "AGENT", "IT Agent"
        ADMIN = "ADMIN", "Admin"

    # Email replaces the username completely
    username = None
    email = models.EmailField("email address", unique=True)

    role = models.CharField(max_length=10, choices=Role.choices, default=Role.EMPLOYEE)
    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="users",
    )
    phone_ext = models.CharField("phone extension", max_length=20, blank=True)
    must_change_password = models.BooleanField(
        default=False, help_text="If set, the user must choose a new password before using the app."
    )
    failed_logins = models.PositiveSmallIntegerField(
        default=0,
        help_text="Wrong passwords in a row. The login view locks the account at 5; set to 0 to unlock.",
    )
    # Email settings. Only used for IT staff (agents and admins); employees never get these.
    notify_new_tickets = models.BooleanField(
        "email me about new tickets",
        default=True,
        help_text="IT staff: get an email whenever anyone logs a ticket.",
    )
    notify_assigned = models.BooleanField(
        "email me when a ticket is assigned to me",
        default=True,
        help_text="IT staff: get an email when a ticket is assigned to you.",
    )

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["first_name", "last_name"]

    objects = UserManager()

    class Meta:
        ordering = ["first_name", "last_name"]
        constraints = [
            # Stops two accounts that differ only in letter case
            models.UniqueConstraint(Lower("email"), name="user_email_unique_ci"),
            models.CheckConstraint(
                condition=models.Q(role__in=["EMPLOYEE", "AGENT", "ADMIN"]),
                name="user_role_valid",
            ),
        ]

    def save(self, *args, **kwargs):
        self.email = (self.email or "").strip().lower()
        # The admin panel is for the ADMIN role only, and an ADMIN can manage
        # everything in it. Both flags follow the role, so nobody gets (or keeps)
        # admin access by accident, e.g. after being moved back to EMPLOYEE.
        is_admin = self.role == self.Role.ADMIN
        self.is_staff = is_admin
        self.is_superuser = is_admin
        super().save(*args, **kwargs)

    @property
    def is_it_staff(self):
        """Agents and admins: can see every ticket and work the queue."""
        return self.is_active and self.role in (self.Role.AGENT, self.Role.ADMIN)

    def wants_assigned_email(self):
        """True if this person should get an email when a ticket is assigned to them."""
        return self.is_it_staff and self.notify_assigned and bool(self.email)

    def __str__(self):
        return self.get_full_name() or self.email


class LoginEvent(models.Model):
    """
    One row per login attempt, successful or not (owner: Dan; Jack's signals write the rows).

    Write-once, like TicketHistory: a row can't be edited or deleted through the app or
    the admin, so the log can be trusted after a break-in attempt.

    user is empty when the typed email doesn't belong to anyone, so attempts on made-up
    accounts are still recorded. If a user is ever deleted (for example a POPIA erasure
    request), their rows stay but lose the link (SET_NULL); the typed email remains.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="login_events",
    )
    email = models.CharField(max_length=254, blank=True, help_text="As typed, stored lowercase.")
    ip_address = models.GenericIPAddressField(null=True, blank=True, verbose_name="IP address")
    user_agent = models.CharField(max_length=255, blank=True, help_text="Browser and device, cut to 255 characters.")
    was_successful = models.BooleanField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            # "all attempts on this account" and "everything from this address", newest first
            models.Index(fields=["email", "-created_at"], name="login_email_idx"),
            models.Index(fields=["ip_address", "-created_at"], name="login_ip_idx"),
        ]

    def __str__(self):
        result = "success" if self.was_successful else "failed"
        return f"{self.email or 'no email'} {result} at {self.created_at:%Y-%m-%d %H:%M}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError("Login events can't be edited. Record a new event instead.")
        # Typed values come from strangers, so keep them tidy and inside the column sizes
        self.email = (self.email or "").strip().lower()[:254]
        self.user_agent = (self.user_agent or "")[:255]
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Login events can't be deleted.")

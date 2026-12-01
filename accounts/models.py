"""
People and logins (owner: Dan).

User is a custom user model that logs in with email instead of a username.
It has to exist before the very first migration, because Django can't swtich
to a custom user model later without rebuilding the database.
"""

import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models, transaction
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac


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


class TooManyCodes(Exception):
    """Raised when someone asks for more sign-up codes than the limits allow."""


class EmailVerificationCodeQuerySet(models.QuerySet):
    """
    Helpers for sign-up codes (owner: Dan). Jack's sign-up service calls these:

        code_obj, code = EmailVerificationCode.objects.issue(user, ip_address=ip)  # email `code`
        if EmailVerificationCode.objects.check_code(user, typed_code): ...          # activate the user
    """

    def active(self):
        """Codes that can still be used: not used, not expired, tries left."""
        return self.filter(
            used_at__isnull=True,
            expires_at__gt=timezone.now(),
            attempts__lt=self.model.MAX_ATTEMPTS,
        )

    def sent_recently(self, user=None, ip_address=None):
        """Codes created in the last hour for this user and/or from this IP address."""
        qs = self.filter(created_at__gte=timezone.now() - timedelta(hours=1))
        if user is not None:
            qs = qs.filter(user=user)
        if ip_address is not None:
            qs = qs.filter(ip_address=ip_address)
        return qs

    def can_send(self, user, ip_address=None):
        """False if this user, or this IP address, has hit the hourly limit."""
        if self.sent_recently(user=user).count() >= self.model.MAX_SENDS_PER_USER_PER_HOUR:
            return False
        if ip_address and self.sent_recently(ip_address=ip_address).count() >= self.model.MAX_SENDS_PER_IP_PER_HOUR:
            return False
        return True

    @transaction.atomic
    def issue(self, user, ip_address=None):
        """
        Make a new 6-digit code for this user and return (row, plain_code).
        The plain code only exists in memory: email it, never store or log it.
        Any older unused code for the user stops working. Raises TooManyCodes
        when the hourly limits are reached.
        """
        # Lock the user's row so two quick "resend" clicks can't both slip past the limit
        type(user).objects.select_for_update().filter(pk=user.pk).first()
        if not self.can_send(user, ip_address):
            raise TooManyCodes("Too many codes requested. Please wait a while and try again.")
        now = timezone.now()
        self.filter(user=user, used_at__isnull=True, expires_at__gt=now).update(expires_at=now)
        plain = f"{secrets.randbelow(10**6):06d}"
        row = self.create(
            user=user,
            code_hash=self.model.hash_code(user, plain),
            expires_at=now + self.model.LIFETIME,
            ip_address=ip_address or None,
        )
        return row, plain

    @transaction.atomic
    def check_code(self, user, typed):
        """
        True if `typed` matches the user's current code. Every wrong try counts;
        after MAX_ATTEMPTS the code is dead and a new one must be requested.
        A code works once: a correct check marks it used.
        """
        row = self.active().select_for_update().filter(user=user).order_by("-created_at").first()
        if row is None:
            return False
        row.attempts += 1
        typed = "".join((typed or "").split())  # "123 456" and " 123456 " both count
        if constant_time_compare(row.code_hash, self.model.hash_code(user, typed)):
            row.used_at = timezone.now()
            row.save(update_fields=["attempts", "used_at"])
            return True
        row.save(update_fields=["attempts"])
        return False


class EmailVerificationCode(models.Model):
    """
    A 6-digit code emailed at sign-up to prove the person owns the address (owner: Dan).

    Only a keyed hash of the code is stored (HMAC with the site's secret key), so the
    table is useless to anyone who gets a copy of the database. Codes expire after
    10 minutes, allow 5 tries and work once.
    """

    LIFETIME = timedelta(minutes=10)
    MAX_ATTEMPTS = 5
    MAX_SENDS_PER_USER_PER_HOUR = 3
    MAX_SENDS_PER_IP_PER_HOUR = 10

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="verification_codes")
    code_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    used_at = models.DateTimeField(null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True, verbose_name="requested from IP")

    objects = EmailVerificationCodeQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "-created_at"], name="code_user_idx"),
            models.Index(fields=["ip_address", "-created_at"], name="code_ip_idx"),
        ]

    def __str__(self):
        return f"Code for {self.user} ({self.status})"

    @staticmethod
    def hash_code(user, plain):
        # Tied to the user, so the same 6 digits give a different hash for everyone
        return salted_hmac("accounts.EmailVerificationCode", f"{user.pk}:{plain}", algorithm="sha256").hexdigest()

    @property
    def status(self):
        if self.used_at:
            return "used"
        if self.attempts >= self.MAX_ATTEMPTS:
            return "too many tries"
        if self.expires_at <= timezone.now():
            return "expired"
        return "waiting"

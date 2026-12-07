"""
People and logins (owner: Dan).

User is a custom user model that logs in with email instead of a username.
It has to exist before the very first migration, because Django can't swtich
to a custom user model later without rebuilding the database.
"""

import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import connection, models, transaction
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
        "email me about tickets assigned to me",
        default=True,
        help_text="IT staff: get an email when a ticket is assigned to you, or someone replies on one.",
    )
    notify_own_tickets = models.BooleanField(
        "email me about tickets I logged",
        default=True,
        help_text="Everyone: get an email when a ticket you logged is resolved, or IT replies on it.",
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
        """True if this person should get emails about tickets assigned to them (IT staff only)."""
        return self.is_it_staff and self.notify_assigned and bool(self.email)

    @property
    def needs_two_factor(self):
        """Admins must use two-factor login: one admin account can see and change everything."""
        return self.is_active and self.role == self.Role.ADMIN

    @property
    def has_two_factor(self):
        """True once this person has set up an authenticator app (a confirmed device)."""
        from django_otp.plugins.otp_totp.models import TOTPDevice

        return TOTPDevice.objects.filter(user=self, confirmed=True).exists()

    def reset_two_factor(self):
        """
        Remove this person's authenticator app and backup codes (for a lost phone).
        Their current session stops counting as verified straight away, and an admin is
        sent back to setup at their next page. Returns how many devices were removed.
        """
        from django_otp.plugins.otp_static.models import StaticDevice
        from django_otp.plugins.otp_totp.models import TOTPDevice

        apps = TOTPDevice.objects.filter(user=self).count()
        backup = StaticDevice.objects.filter(user=self).count()
        TOTPDevice.objects.filter(user=self).delete()
        StaticDevice.objects.filter(user=self).delete()  # deletes their backup codes with it
        return apps + backup

    def wants_own_ticket_emails(self):
        """True if this person should get emails about tickets they logged (anyone active)."""
        return self.is_active and self.notify_own_tickets and bool(self.email)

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


class TooManySignups(Exception):
    """Raised when someone asks for more sign-up codes than the limits allow."""


class PendingSignupQuerySet(models.QuerySet):
    """
    Sign-ups waiting for their emailed code (owner: Dan). Jack's sign-up views call:

        row, code = PendingSignup.objects.issue(email, first, last, raw_password, ip_address=ip)  # email `code`
        row = PendingSignup.objects.check_code(email, typed_code)  # None, or the row: create the User from it

    No real User exists until the code checks out, so an account an admin switched off
    can never be switched back on through sign-up.
    """

    def open(self):
        """Rows whose code can still be used: not used, not expired, tries left."""
        return self.filter(
            used_at__isnull=True,
            expires_at__gt=timezone.now(),
            attempts__lt=self.model.MAX_ATTEMPTS,
        )

    def recent_for_email(self, email, minutes=60):
        """How many codes this email asked for in the last `minutes`."""
        since = timezone.now() - timedelta(minutes=minutes)
        return self.filter(email=self.model.normalize_email(email), created_at__gte=since).count()

    def recent_for_ip(self, ip_address, minutes=60):
        """How many codes this IP address asked for in the last `minutes` (0 if no IP)."""
        if not ip_address:
            return 0
        since = timezone.now() - timedelta(minutes=minutes)
        return self.filter(ip_address=ip_address, created_at__gte=since).count()

    def latest_open(self, email):
        """The newest row for this email whose code can still be used, or None."""
        return self.open().filter(email=self.model.normalize_email(email)).order_by("-created_at").first()

    def can_send(self, email, ip_address=None):
        """False if this email, or this IP address, has hit the hourly limit."""
        return (
            self.recent_for_email(email) < self.model.MAX_PER_EMAIL_PER_HOUR
            and self.recent_for_ip(ip_address) < self.model.MAX_PER_IP_PER_HOUR
        )

    @transaction.atomic
    def issue(self, email, first_name, last_name, raw_password, ip_address=None):
        """
        Save a sign-up and make its 6-digit code. Returns (row, plain_code).
        The plain code and password only exist in memory: email the code, never store or
        log either. Any older open code for this email stops working.
        Raises TooManySignups when the hourly limits are reached.
        """
        email = self.model.normalize_email(email)
        # One sign-up at a time per email, so two quick clicks can't both slip past the limit
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [f"signup:{email}"])
        if not self.can_send(email, ip_address):
            raise TooManySignups("Too many codes requested. Please wait a while and try again.")
        now = timezone.now()
        self.filter(email=email, used_at__isnull=True, expires_at__gt=now).update(expires_at=now)
        plain = f"{secrets.randbelow(10**6):06d}"
        row = self.create(
            email=email,
            first_name=(first_name or "").strip()[:150],
            last_name=(last_name or "").strip()[:150],
            password_hash=make_password(raw_password),
            code_hash=self.model.hash_code(email, plain),
            expires_at=now + self.model.LIFETIME,
            ip_address=ip_address or None,
        )
        return row, plain

    @transaction.atomic
    def check_code(self, email, typed):
        """
        If `typed` matches the newest open code for this email, mark it used and return
        the row (create the User from it, in the same transaction). Otherwise None.
        Every wrong try counts; after MAX_ATTEMPTS the code is dead.
        """
        email = self.model.normalize_email(email)
        row = self.open().select_for_update().filter(email=email).order_by("-created_at").first()
        if row is None:
            return None
        row.attempts += 1
        typed = "".join((typed or "").split())  # "123 456" and " 123456 " both count
        if constant_time_compare(row.code_hash, self.model.hash_code(email, typed)):
            row.used_at = timezone.now()
            row.save(update_fields=["attempts", "used_at"])
            return row
        row.save(update_fields=["attempts"])
        return None

    def purge_old(self):
        """Delete sign-ups older than KEEP_FOR (they hold a password hash and personal details). Returns the count."""
        deleted, _ = self.filter(created_at__lt=timezone.now() - self.model.KEEP_FOR).delete()
        return deleted


class PendingSignup(models.Model):
    """
    Someone who filled in the sign-up form and hasn't entered their emailed code yet (owner: Dan).

    Stores a hash of their password (Django's make_password) and a keyed hash of the code
    (HMAC with the site's secret key), never the plain values. Codes expire after 10 minutes,
    allow 5 tries and work once. Rows are deleted after a day (purge_old).
    """

    LIFETIME = timedelta(minutes=10)
    MAX_ATTEMPTS = 5
    MAX_PER_EMAIL_PER_HOUR = 3
    MAX_PER_IP_PER_HOUR = 10
    KEEP_FOR = timedelta(days=1)

    email = models.CharField(max_length=254, help_text="Stored lowercase. Not unique: a person can ask for a new code.")
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    password_hash = models.CharField(max_length=128)
    code_hash = models.CharField(max_length=64)
    ip_address = models.GenericIPAddressField(null=True, blank=True, verbose_name="requested from IP")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    used_at = models.DateTimeField(null=True, blank=True)

    objects = PendingSignupQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["email", "-created_at"], name="signup_email_idx"),
            models.Index(fields=["ip_address", "-created_at"], name="signup_ip_idx"),
        ]

    def __str__(self):
        return f"Sign-up for {self.email} ({self.status})"

    def save(self, *args, **kwargs):
        self.email = self.normalize_email(self.email)
        super().save(*args, **kwargs)

    @staticmethod
    def normalize_email(email):
        return (email or "").strip().lower()[:254]

    @staticmethod
    def hash_code(email, plain):
        # Tied to the email, so the same 6 digits give a different hash for everyone
        return salted_hmac("accounts.PendingSignup", f"{email}:{plain}", algorithm="sha256").hexdigest()

    @property
    def status(self):
        if self.used_at:
            return "used"
        if self.attempts >= self.MAX_ATTEMPTS:
            return "too many tries"
        if self.expires_at <= timezone.now():
            return "expired"
        return "waiting"

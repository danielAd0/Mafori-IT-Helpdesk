"""
Sign-up with an emailed code (owner: Jack).

How it works
  1. start_signup() saves the form in Dan's PendingSignup table and emails a 6-digit code.
     No real User exists yet.
  2. verify_signup() checks the code. Only when it is right is the User made, from the saved
     password hash.

Rules
  - The page gives the same answer whether or not the address already has an account, so it
    can't be used to find out who works here. That includes the time it takes: a new address
    pays for hashing the password, so an existing one does the same work and throws it away,
    and the email is sent in the background so the email service call never shows in the response time.
  - An address that already belongs to ANY account (active, admin-made or switched off) never
    gets a code and is never touched, so an account an admin switched off can't be
    switched back on through sign-up.
  - Codes go straight to the email service, never through the outbox: the outbox can't
    rebuild a hashed code, and a code that arrives an hour late is useless.
  - The code and the password are never logged. The one exception is a DEBUG-only line
    on a developer's machine that has no email service set up.
"""

import logging
import threading

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string

from .models import PendingSignup, TooManySignups, User

logger = logging.getLogger(__name__)


def _in_background(function, *args):
    """Run `function` on its own thread so the person doesn't wait for it (tests run it straight away)."""
    threading.Thread(target=function, args=args, daemon=True).start()


def _deliver(email, first_name, code):
    """Email the code. Runs in the background and touches no database. Problems are logged, never raised."""
    from tickets import emailing  # imported here so the email service settings are read at call time

    if not emailing.is_configured():
        if settings.DEBUG:
            logger.warning("DEV ONLY (DEBUG is on, no email service set up): the code for %s is %s", email, code)
        else:
            logger.error("Sign-up code for %s not sent: the email service isn't set up.", email)
        return
    minutes = int(PendingSignup.LIFETIME.total_seconds() // 60)
    body = render_to_string("emails/signup_code.txt", {"first_name": first_name, "code": code, "minutes": minutes})
    try:
        emailing.send_email(email, "Your Mafori IT Helpdesk sign-up code", body)
    except Exception as error:  # a background thread must never die with an unlogged error
        logger.warning("Sign-up code for %s not sent: %s", email, error)


def start_signup(*, email, first_name, last_name, password, ip_address=None):
    """Save the sign-up and email its code. Always returns None, whatever happened."""
    email = PendingSignup.normalize_email(email)
    if User.objects.filter(email__iexact=email).exists():
        make_password(password)  # same slow work a new address does, so the response time looks the same
        return  # a real account: no code, no change, no hint
    try:
        row, code = PendingSignup.objects.issue(email, first_name, last_name, password, ip_address=ip_address)
    except TooManySignups:
        # No address in the log. The page still looks the same to the person.
        logger.info("Sign-up code not issued: hourly limit reached (ip %s).", ip_address or "unknown")
        return
    _in_background(_deliver, row.email, row.first_name, code)


def verify_signup(*, email, code):
    """The new active user if the code is right, otherwise None (the same for every kind of failure)."""
    email = PendingSignup.normalize_email(email)
    with transaction.atomic():
        row = PendingSignup.objects.check_code(email, code)
        if row is None:
            return None
        try:
            with transaction.atomic():
                if User.objects.filter(email__iexact=row.email).exists():
                    return None  # someone made the account while the code was waiting
                user = User(
                    email=row.email,
                    first_name=row.first_name,
                    last_name=row.last_name,
                    role=User.Role.EMPLOYEE,
                    is_active=True,
                    password=row.password_hash,  # already hashed by Dan's issue()
                )
                user.save()
        except IntegrityError:
            return None
        row.password_hash = ""  # the hash now lives on the user; don't keep a second copy
        row.save(update_fields=["password_hash"])
        return user

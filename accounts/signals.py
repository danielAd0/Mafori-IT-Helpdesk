"""Record every login attempt in the login audit log (owner: Jack).

Django sends user_logged_in for every successful login (our page and /admin/) and
user_login_failed for every refused one, including attempts blocked by the lockout.
The login view itself needs no changes.
"""

import logging
import os

from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.dispatch import receiver

from .ip import client_ip
from .models import LoginEvent

logger = logging.getLogger(__name__)


def _log_headers_once_on_staging(request):
    """Temporary: set LOG_LOGIN_HEADERS=1 on Render to see which header carries the real IP."""
    if request is not None and os.environ.get("LOG_LOGIN_HEADERS") == "1":
        meta = request.META
        logger.warning(
            "login headers: remote_addr=%r x_forwarded_for=%r true_client_ip=%r",
            meta.get("REMOTE_ADDR"),
            meta.get("HTTP_X_FORWARDED_FOR"),
            meta.get("HTTP_TRUE_CLIENT_IP"),
        )


def _record(request, *, user, email, was_successful):
    _log_headers_once_on_staging(request)
    try:
        LoginEvent.objects.create(
            user=user,
            email=email,
            ip_address=client_ip(request),
            user_agent=request.META.get("HTTP_USER_AGENT", "") if request is not None else "",
            was_successful=was_successful,
        )
    except Exception:
        # A problem with the audit log must never stop someone from logging in.
        logger.exception("Could not record a login event")


@receiver(user_logged_in)
def record_successful_login(sender, request, user, **kwargs):
    _record(request, user=user, email=user.email, was_successful=True)


@receiver(user_login_failed)
def record_failed_login(sender, credentials, request=None, **kwargs):
    email = (credentials.get("username") or credentials.get("email") or "").strip().lower()
    user = get_user_model().objects.filter(email__iexact=email).first() if email else None
    _record(request, user=user, email=email, was_successful=False)

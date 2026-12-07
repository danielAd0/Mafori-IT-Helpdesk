"""Two-factor login: the middleware that enforces it, and small helpers for the pages (owner: Jack).

Dan's side: the tables (django-otp) and User.needs_two_factor / has_two_factor.
Admins must use it; everyone else may turn it on. Backup codes are one-time codes for
when someone loses their phone. They are never logged or emailed.
"""

import base64

import qrcode
import qrcode.image.svg
from django.conf import settings
from django.db import transaction
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.safestring import mark_safe
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken

BACKUP_CODE_COUNT = 10


class TwoFactorMiddleware:
    """Stop anyone who still has to do the two-factor step.

    - Has a device but hasn't entered a code yet: only the code page (and sign-out) opens.
    - Is an admin with no device yet: only the setup page (and sign-out) opens.
    - Is on a temporary password: password change comes first (ForcePasswordChangeMiddleware
      handles that), and two-factor starts once it is done.
    Everyone else carries on as normal. TWO_FACTOR_ENFORCED = False switches it off (tests only).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        target = self.where_to_send(request)
        if target:
            return redirect(target)
        return self.get_response(request)

    def where_to_send(self, request):
        if not getattr(settings, "TWO_FACTOR_ENFORCED", True):
            return None
        user = request.user
        if not user.is_authenticated or user.must_change_password:
            return None
        verify_url = reverse("accounts:two_factor_verify")
        setup_url = reverse("accounts:two_factor_setup")
        if request.path in (verify_url, setup_url, reverse("accounts:logout")):
            return None
        if user.is_verified():
            return None
        if user.has_two_factor:
            return f"{verify_url}?{urlencode({'next': request.get_full_path()})}"
        if user.needs_two_factor:
            return setup_url
        return None


def qr_svg(url):
    """The QR code for an authenticator-app address, as an inline SVG (no Pillow needed)."""
    image = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    # The SVG only contains drawing paths made from our own address, so it is safe to show as it is.
    return mark_safe(image.to_string(encoding="unicode"))


def manual_key(device):
    """The secret as letters and digits in groups of four, for typing into an app by hand."""
    key = base64.b32encode(device.bin_key).decode().rstrip("=")
    return " ".join(key[i : i + 4] for i in range(0, len(key), 4))


@transaction.atomic
def new_backup_codes(user):
    """Replace this person's backup codes with a fresh set and return them (shown once, never stored elsewhere)."""
    device = StaticDevice.objects.filter(user=user, name="Backup codes").first()
    device = device or StaticDevice.objects.create(user=user, name="Backup codes")
    device.token_set.all().delete()
    tokens = [StaticToken(device=device, token=StaticToken.random_token()) for _ in range(BACKUP_CODE_COUNT)]
    StaticToken.objects.bulk_create(tokens)
    return [token.token for token in tokens]

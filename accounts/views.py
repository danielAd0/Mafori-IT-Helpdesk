import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_not_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST
from django_otp import login as otp_login
from django_otp import match_token
from django_otp.plugins.otp_static.models import StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice

from .forms import ChangePasswordForm, LoginForm, SetupCodeForm, SignupForm, TwoFactorCodeForm, VerifyCodeForm
from .ip import client_ip
from .lockout import INVALID_MESSAGE
from .signup import start_signup, verify_signup
from .two_factor import manual_key, new_backup_codes, qr_svg

logger = logging.getLogger(__name__)

SIGNUP_EMAIL_SESSION_KEY = "signup_email"


def _safe_next(request):
    """Where to go after login: the page they asked for, if it is in this site."""
    target = request.POST.get("next") or request.GET.get("next") or ""
    if target and url_has_allowed_host_and_scheme(
        target,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return target
    return settings.LOGIN_REDIRECT_URL


@login_not_required
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters("password")
def login_view(request):
    if request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)

    error = None
    if request.method == "POST":
        form = LoginForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data["email"]
            user = authenticate(request, username=email, password=form.cleaned_data["password"])
            if user is not None:
                login(request, user)  # starts a new session key (blocks fixation)
                if user.must_change_password:
                    return redirect("accounts:change_password")
                return redirect(_safe_next(request))
            # One message for every failure: unknown email, wrong password or locked account.
            error = INVALID_MESSAGE
    else:
        form = LoginForm()

    return render(
        request,
        "accounts/login.html",
        {
            "form": form,
            "error": error,
            "next": request.POST.get("next") or request.GET.get("next", ""),
            "signup_enabled": settings.SIGNUP_ENABLED,
        },
    )


@require_POST  # logging out is a button (POST), never a link
def logout_view(request):
    logout(request)
    return redirect(settings.LOGOUT_REDIRECT_URL)


@sensitive_post_parameters("old_password", "new_password1", "new_password2")
def change_password_view(request):
    if request.method == "POST":
        form = ChangePasswordForm(request.user, request.POST)
        if form.is_valid():
            user = form.save()
            update_session_auth_hash(request, user)  # stay logged in
            messages.success(request, "Your password has been changed.")
            return redirect(settings.LOGIN_REDIRECT_URL)
    else:
        form = ChangePasswordForm(request.user)

    return render(
        request,
        "accounts/change_password.html",
        {"form": form, "forced": request.user.must_change_password},
    )


@login_not_required
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters("password1", "password2")
def signup_view(request):
    if not settings.SIGNUP_ENABLED:
        raise Http404
    if request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)

    if request.method == "POST":
        form = SignupForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            start_signup(
                email=data["email"],
                first_name=data["first_name"],
                last_name=data["last_name"],
                password=data["password1"],
                ip_address=client_ip(request),
            )
            # The same next step whether or not the address already has an account.
            request.session[SIGNUP_EMAIL_SESSION_KEY] = data["email"]
            return redirect("accounts:signup_verify")
    else:
        form = SignupForm()

    return render(request, "accounts/signup.html", {"form": form})


@login_not_required
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters("code")
def signup_verify_view(request):
    if not settings.SIGNUP_ENABLED:
        raise Http404
    if request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)

    email = request.session.get(SIGNUP_EMAIL_SESSION_KEY)
    if not email:
        return redirect("accounts:signup")

    if request.method == "POST":
        form = VerifyCodeForm(request.POST)
        if form.is_valid():
            user = verify_signup(email=email, code=form.cleaned_data["code"])
            if user is not None:
                login(request, user, backend="accounts.backends.LockoutBackend")
                request.session.pop(SIGNUP_EMAIL_SESSION_KEY, None)
                messages.success(request, "Your account is ready. Welcome to the Mafori IT Helpdesk.")
                return redirect(settings.LOGIN_REDIRECT_URL)
            # One message for every failure: wrong, expired, used up or no sign-up waiting.
            form.add_error("code", "That code is wrong or has expired. Check your email, or start again.")
    else:
        form = VerifyCodeForm()

    return render(request, "accounts/signup_verify.html", {"form": form, "email": email})


# ---------------------------------------------------------------------------
# Two-factor login. TwoFactorMiddleware (accounts/two_factor.py) sends people here
# when they still have to do the step; these views do it. Wrong codes are throttled
# by django-otp itself (the delay grows with each failure).
# ---------------------------------------------------------------------------


def _no_store(response):
    """Codes and secrets must never sit in a browser or proxy cache."""
    response["Cache-Control"] = "no-store"
    return response


@require_http_methods(["GET", "POST"])
@sensitive_post_parameters("code")
def two_factor_verify_view(request):
    """The code step after the password: an authenticator code or a backup code."""
    user = request.user
    if user.is_verified() or not user.has_two_factor:
        return redirect(_safe_next(request))

    if request.method == "POST":
        form = TwoFactorCodeForm(request.POST)
        if form.is_valid():
            device = match_token(user, form.cleaned_data["code"])
            if device is not None:
                otp_login(request, device)
                return redirect(_safe_next(request))
            logger.warning("Two-factor code refused for user id %s from %s", user.pk, client_ip(request))
            form.add_error(
                "code", "That code is wrong or has already been used. If this keeps happening, wait a minute."
            )
    else:
        form = TwoFactorCodeForm()

    context = {"form": form, "next": request.POST.get("next") or request.GET.get("next", "")}
    return _no_store(render(request, "accounts/two_factor_verify.html", context))


def _setup_device(user):
    """The authenticator device being set up. Reused until it is confirmed, so the QR code stays the same."""
    device = TOTPDevice.objects.filter(user=user, confirmed=False).first()
    return device or TOTPDevice.objects.create(user=user, name="Authenticator app", confirmed=False)


@require_http_methods(["GET", "POST"])
@sensitive_post_parameters("code")
def two_factor_setup_view(request):
    """Set up two-factor (QR code, then the first code), or show its status once it is on."""
    user = request.user
    if user.has_two_factor:
        if not user.is_verified():
            return redirect("accounts:two_factor_verify")
        unused = StaticToken.objects.filter(device__user=user).count()
        return _no_store(render(request, "accounts/two_factor_status.html", {"unused_backup_codes": unused}))

    device = _setup_device(user)
    if request.method == "POST":
        form = SetupCodeForm(request.POST)
        if form.is_valid():
            if device.verify_token(form.cleaned_data["code"]):
                device.confirmed = True
                device.save()
                otp_login(request, device)
                codes = new_backup_codes(user)
                logger.info("Two-factor login turned on for user id %s", user.pk)
                return _no_store(
                    render(request, "accounts/two_factor_backup_codes.html", {"codes": codes, "first_time": True})
                )
            form.add_error("code", "That code didn't match. Check the code in your app and try again.")
    else:
        form = SetupCodeForm()

    context = {
        "form": form,
        "qr_svg": qr_svg(device.config_url),
        "manual_key": manual_key(device),
        "required": user.needs_two_factor,
    }
    return _no_store(render(request, "accounts/two_factor_setup.html", context))


@require_POST
def two_factor_backup_codes_view(request):
    """Replace the backup codes with a new set (the old ones stop working). Only after a code was entered."""
    user = request.user
    if not user.has_two_factor:
        return redirect("accounts:two_factor_setup")
    if not user.is_verified():
        return redirect("accounts:two_factor_verify")
    codes = new_backup_codes(user)
    logger.info("Backup codes regenerated for user id %s", user.pk)  # the codes themselves are never logged
    return _no_store(render(request, "accounts/two_factor_backup_codes.html", {"codes": codes, "first_time": False}))

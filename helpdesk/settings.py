"""
Django settings for the Mafori IT Helpdesk.

Secrets and machine-specific values come from environment variables.
Locally they're read from a .env file in the repo root (never committed);
copy .env.example to .env and fill it in. On the live host they're set in
the host's dashboard.
"""

import os
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")


def env(name, default=None, required=False):
    value = os.environ.get(name, default)
    if required and not value:
        raise ImproperlyConfigured(f"{name} is not set. Copy .env.example to .env and fill it in.")
    return value


def env_bool(name, default=False):
    return env(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


# ---------------------------------------------------------------------------
# Core
# ---------------------------------------------------------------------------

SECRET_KEY = env("DJANGO_SECRET_KEY", required=True)

# Off unless .env says otherwise. Never True on the live site.
DEBUG = env_bool("DJANGO_DEBUG", False)

ALLOWED_HOSTS = [h.strip() for h in env("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]

# Render sets this to the site's address, e.g. mafori-helpdesk-staging.onrender.com
RENDER_EXTERNAL_HOSTNAME = env("RENDER_EXTERNAL_HOSTNAME")
if RENDER_EXTERNAL_HOSTNAME:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)

# Forms posted from these addresses pass the CSRF check (needed behind HTTPS)
CSRF_TRUSTED_ORIGINS = [f"https://{h}" for h in ALLOWED_HOSTS if h not in ("localhost", "127.0.0.1")]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Two-factor login (Dan: the tables; Jack: the login step). Authenticator-app codes,
    # plus one-time backup codes for when someone loses their phone.
    "django_otp",
    "django_otp.plugins.otp_totp",
    "django_otp.plugins.otp_static",
    # Our apps
    "accounts",
    "tickets",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Serves CSS and images on the live site; must come straight after SecurityMiddleware
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Adds request.user.is_verified(): True once the person has passed the two-factor step
    "django_otp.middleware.OTPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Jack (Milestone 1): everything needs a login, and anyone still on a
    # temporary password is sent to "change password". These must come after
    # AuthenticationMiddleware.
    "django.contrib.auth.middleware.LoginRequiredMiddleware",
    "accounts.middleware.ForcePasswordChangeMiddleware",
    # Jack: sends anyone who still has to do the two-factor step to the code page (or to
    # setup, for admins). Must come after OTPMiddleware and ForcePasswordChangeMiddleware.
    "accounts.two_factor.TwoFactorMiddleware",
    "accounts.middleware.NoCacheMiddleware",
]

ROOT_URLCONF = "helpdesk.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                # Jack: the unassigned-ticket count for the sidebar badge (IT staff only)
                "tickets.context.it_queue_badge",
            ],
        },
    },
]

WSGI_APPLICATION = "helpdesk.wsgi.application"

# ---------------------------------------------------------------------------
# Database (Dan) - PostgreSQL only
# ---------------------------------------------------------------------------

# On Render, DATABASE_URL is set automatically from the Render database.
# Locally there's no DATABASE_URL, so the DB_* values from .env are used.
DATABASE_URL = env("DATABASE_URL")
if DATABASE_URL:
    DATABASES = {"default": dj_database_url.parse(DATABASE_URL, conn_max_age=60, conn_health_checks=True)}
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": env("DB_NAME", "mafori_helpdesk"),
            "USER": env("DB_USER", "helpdesk_app"),
            "PASSWORD": env("DB_PASSWORD", required=True),
            "HOST": env("DB_HOST", "localhost"),
            "PORT": env("DB_PORT", "5432"),
            # Reuse connections for 60 seconds instead of opening one per request
            "CONN_MAX_AGE": 60,
            # Check a reused connection still works before using it
            "CONN_HEALTH_CHECKS": True,
        }
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Users and passwords
# ---------------------------------------------------------------------------

AUTH_USER_MODEL = "accounts.User"

# Jack: our own login check with the 5-failed-attempts lockout. It is the ONLY
# backend on purpose: if Django's ModelBackend were listed too, /admin/login/
# would have no lockout.
AUTHENTICATION_BACKENDS = ["accounts.backends.LockoutBackend"]

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "tickets:dashboard"  # the dashboard is the home page
LOGOUT_REDIRECT_URL = "accounts:login"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 8},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# ---------------------------------------------------------------------------
# Two-factor login (Jack)
# ---------------------------------------------------------------------------

# The name an authenticator app shows next to the 6-digit code.
OTP_TOTP_ISSUER = "Mafori IT Helpdesk"

# Admins must use two-factor login; everyone else may turn it on (accounts/two_factor.py).
# It is ON unless someone deliberately sets TWO_FACTOR_ENFORCED=False in the environment.
# The tests turn it off themselves through TEST_RUNNER (helpdesk/test_runner.py), which only
# Django's test command uses; the two-factor tests switch it back on with override_settings.
TWO_FACTOR_ENFORCED = env("TWO_FACTOR_ENFORCED", "true").strip().lower() not in ("0", "false", "no", "off")
TEST_RUNNER = "helpdesk.test_runner.TestRunner"

# ---------------------------------------------------------------------------
# Sessions (Jack)
# ---------------------------------------------------------------------------

# A session ends after 30 minutes without activity.
SESSION_COOKIE_AGE = 30 * 60
SESSION_SAVE_EVERY_REQUEST = True  # each request pushes the 30 minutes forward
SESSION_COOKIE_HTTPONLY = True  # JavaScript can't read the session cookie
# HTTPS-only cookies are switched on for the live site in the HTTPS block below.

# ---------------------------------------------------------------------------
# Sign-up with an emailed code (Jack)
# ---------------------------------------------------------------------------

# Off until Mafori agrees that staff may create their own accounts. While it is off the
# sign-up pages give a 404 and the login page shows no sign-up link.
SIGNUP_ENABLED = env_bool("SIGNUP_ENABLED", False)

# Mafori Group's staff email domains (Dan). Accounts can only use these: the admin's
# "add user" form checks it, and so does sign-up (below). Comma-separated in the environment.
STAFF_EMAIL_DOMAINS = [
    domain.strip().lower()
    for domain in env(
        "STAFF_EMAIL_DOMAINS",
        "maforifinance.co.za,maforicreditrepair.co.za,mcreditclinic.co.za,maforiadvisory.co.za,maotolegal.co.za",
    ).split(",")
    if domain.strip()
]

# Only these email domains can sign up. Same as the staff list unless set separately.
SIGNUP_ALLOWED_DOMAINS = [
    domain.strip().lower()
    for domain in env("SIGNUP_ALLOWED_DOMAINS", ",".join(STAFF_EMAIL_DOMAINS)).split(",")
    if domain.strip()
]

# ---------------------------------------------------------------------------
# Language and time
# ---------------------------------------------------------------------------

LANGUAGE_CODE = "en-gb"
TIME_ZONE = "Africa/Johannesburg"
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Static files (Sifiso's CSS and images)
# ---------------------------------------------------------------------------

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# Uploaded ticket attachments (Dan). Saved here on a laptop. Never served directly:
# Jack's download view checks who may see each file first, so there's no MEDIA_URL.
# The live site needs lasting storage (Render's disk is wiped on every deploy):
# see "Attachments on the live site" in docs/PROJECT.md before go-live.
MEDIA_ROOT = BASE_DIR / "media"

# Resolved tickets close by themselves after this many days, if nobody reopens them
# (python manage.py close_stale_resolved).
AUTO_CLOSE_AFTER_DAYS = int(env("AUTO_CLOSE_AFTER_DAYS", "5"))

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    # Locally: Django's normal static files. Live: WhiteNoise's compressed,
    # cache-friendly copies made by "collectstatic" during each deploy.
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        if DEBUG
        else "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}

# ---------------------------------------------------------------------------
# HTTPS and cookies on the live site (off locally, where there's no HTTPS)
# ---------------------------------------------------------------------------

if not DEBUG:
    # Render handles HTTPS in front of the app and tells Django via this header
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # Browsers remember to use HTTPS only. Starts at 1 hour; raise it once the live site is settled.
    SECURE_HSTS_SECONDS = int(env("DJANGO_HSTS_SECONDS", "3600"))

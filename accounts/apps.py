from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "accounts"

    def ready(self):
        # Loading the signals is what makes every login attempt get recorded.
        from . import signals  # noqa: F401

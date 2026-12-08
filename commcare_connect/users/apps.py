from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class UsersConfig(AppConfig):
    name = "commcare_connect.users"
    verbose_name = _("Users")

    def ready(self):
        from commcare_connect.users import signals  # noqa: F401

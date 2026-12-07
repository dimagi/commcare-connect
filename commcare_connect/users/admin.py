import logging

from django.contrib import admin
from django.contrib.admin.utils import unquote
from django.contrib.auth import admin as auth_admin
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _

from commcare_connect.organization.models import PrimarySector
from commcare_connect.users.forms import UserAdminChangeForm, UserAdminCreationForm
from commcare_connect.users.models import ConnectIDUserLink
from commcare_connect.utils.security_log import EMAIL_CHANGED, PASSWORD_CHANGED, log_security_event

User = get_user_model()


class WebUserFilter(admin.SimpleListFilter):
    title = _("Web Users")
    parameter_name = "web_users"

    def lookups(self, request, model_admin):
        return (("web_users", _("Web Users")),)

    def queryset(self, request, queryset):
        if self.value() == "web_users":
            return queryset.exclude(email__isnull=True)
        return queryset


@admin.register(User)
class UserAdmin(auth_admin.UserAdmin):
    form = UserAdminChangeForm
    add_form = UserAdminCreationForm
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        (_("Personal info"), {"fields": ("name",)}),
        (
            _("Permissions"),
            {
                "fields": (
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                ),
            },
        ),
        (_("Important dates"), {"fields": ("last_login", "date_joined")}),
    )
    list_display = ["email", "name", "is_superuser"]
    search_fields = ["email", "name"]
    ordering = ["id"]
    list_filter = [
        "is_staff",
        "is_superuser",
        "is_active",
        WebUserFilter,
    ]
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("email", "password1", "password2"),
            },
        ),
    )

    # The admin changes credentials without allauth, so its signals (users/signals.py) do not fire here.

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if change and "email" in form.changed_data:
            log_security_event(EMAIL_CHANGED, logging.INFO, user_id=obj.pk, change="changed")

    def user_change_password(self, request, id, form_url=""):
        before = self._stored_password(request, id)
        response = super().user_change_password(request, id, form_url)
        # A redirect is not proof: Django also redirects when it rejects the submission. A saved password is
        # always stored differently, because it is salted afresh.
        after = self._stored_password(request, id)
        if after is not None and after != before:
            log_security_event(PASSWORD_CHANGED, logging.INFO, user_id=after[0])
        return response

    def _stored_password(self, request, id):
        """The account's pk and its password as stored, or None if there is no such account."""
        user = self.get_object(request, unquote(id))
        return None if user is None else (user.pk, user.password)


@admin.register(PrimarySector)
class PrimarySectorAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "description"]
    search_fields = ["name", "slug", "description"]
    ordering = ["name"]
    prepopulated_fields = {"slug": ("name",)}


@admin.register(ConnectIDUserLink)
class ConnectIDUserLinkAdmin(admin.ModelAdmin):
    list_display = ["user", "commcare_username", "domain"]
    ordering = ["user"]

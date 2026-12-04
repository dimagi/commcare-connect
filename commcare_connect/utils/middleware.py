from django.conf import settings
from django.contrib import messages
from django.http import HttpResponseRedirect
from django.utils.cache import add_never_cache_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _
from pghistory.middleware import HistoryMiddleware
from rest_framework.settings import api_settings

from commcare_connect.utils import request_context
from commcare_connect.utils.commcarehq_api import CommCareTokenException
from commcare_connect.utils.oauth_tokens import TokenRefreshError
from commcare_connect.utils.security_log import REQUEST_DENIED, log_security_event

API_KEY_ERROR = """
    Unable to retrieve applications from CommCare HQ.<br>
    Please re-login using CommCare HQ or add a <a href="{url}">CommCare API Key</a>.
"""

TOKEN_REFRESH_ERROR = _(
    "We couldn't verify your (connected) account (it may have been disconnected "
    "or its session expired). Please log in again and then try again."
)


class SecurityLogMiddleware:
    """Holds the request context open while a request is handled, so security events (utils.security_log)
    logged anywhere in it carry the same `ip` and `request_id`.

    A 401, 403 or 429 that nothing logged a security event for gets a `request_denied` one here, so every
    refusal has one: CSRF failures, PermissionDenied from a view, allauth's rate limits.
    """

    DENIED_STATUSES = frozenset({401, 403, 429})

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        context, token = request_context.begin(request)
        try:
            response = self.get_response(request)
            if response.status_code in self.DENIED_STATUSES and not context.security_events:
                log_security_event(REQUEST_DENIED, status=response.status_code)
        finally:
            request_context.end(token)
        return response


class CustomErrorHandlingMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, *args, **kwargs):
        return self.get_response(*args, **kwargs)

    def process_exception(self, request, exception):
        if isinstance(exception, CommCareTokenException):
            api_url = "#"  # TODO: make this a real URL
            messages.error(request, mark_safe(API_KEY_ERROR.format(url=api_url)))
            return HttpResponseRedirect(_safe_referer(request))
        if isinstance(exception, TokenRefreshError):
            messages.error(request, TOKEN_REFRESH_ERROR)
            return HttpResponseRedirect(_safe_referer(request))


def _safe_referer(request):
    referer = request.headers.get("referer")
    return referer if is_safe_redirect_url(request, referer) else "/"


def is_safe_redirect_url(request, url):
    return bool(url) and url_has_allowed_host_and_scheme(
        url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    )


class CurrentVersionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.include_version_headers = False
        response = self.get_response(request)
        if request.include_version_headers:
            response.headers["X-API-Current-Version"] = api_settings.DEFAULT_VERSION

        return response

    def process_view(self, request, view_func, view_args, view_kwargs):
        if hasattr(view_func, "cls") and view_func.cls.versioning_class is not None:
            request.include_version_headers = True


class CustomPGHistoryMiddleware(HistoryMiddleware):
    def get_context(self, request):
        context = super().get_context(request)
        if request.user.is_authenticated:
            self._add_user_details_to_context(request, context)
        return context

    @staticmethod
    def _add_user_details_to_context(request, context):
        """
        Store user email & username on context to avoid losing them in case the user is deleted, which is critical
        for an audit record to be useful.
        This additionally helps avoid a lookup when displaying this audit record.
        """

        # Even though this would never be false, this ensures that here we use the same user as used by pghistory.
        # Using an assertion to fail hard since this would be critical, hence, to avoid any faulty audit records.
        # Note: "user" in context is the ID of the authenticated user & is added by pghistory
        assert request.user.pk == context["user"]

        # add username to context if user is authenticated
        context["username"] = request.user.username
        context["user_email"] = request.user.email


XSS_PROTECTION_HEADER_VALUE = "1; mode=block"


class SecurityHeadersMiddleware:
    """Adds X-XSS-Protection and Strict-Transport-Security to every response, unless the view already set them."""

    def __init__(self, get_response):
        self.get_response = get_response
        self.headers = {"X-XSS-Protection": XSS_PROTECTION_HEADER_VALUE}
        if hsts := _hsts_header_value():
            self.headers["Strict-Transport-Security"] = hsts

    def __call__(self, request):
        response = self.get_response(request)
        for name, value in self.headers.items():
            response.headers.setdefault(name, value)
        return response


def _hsts_header_value():
    if not settings.SECURE_HSTS_SECONDS:
        return None
    value = f"max-age={settings.SECURE_HSTS_SECONDS}"
    if settings.SECURE_HSTS_INCLUDE_SUBDOMAINS:
        value += "; includeSubDomains"
    if settings.SECURE_HSTS_PRELOAD:
        value += "; preload"
    return value


class NoStoreCacheMiddleware:
    """
    Stops browsers caching pages shown to logged-in users, so they can't be restored (e.g. with the Back button)
    after logout. Views that set their own Cache-Control are left alone.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and "Cache-Control" not in response.headers:
            add_never_cache_headers(response)
            response.headers["Pragma"] = "no-cache"
        return response

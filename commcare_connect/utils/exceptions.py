from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from rest_framework.exceptions import AuthenticationFailed, NotAuthenticated, PermissionDenied, Throttled
from rest_framework.views import exception_handler as drf_exception_handler

from commcare_connect.utils import request_context
from commcare_connect.utils.security_log import AUTH_FAILED, PERMISSION_DENIED, THROTTLED, log_security_event


def exception_handler(exc, context):
    """DRF's exception handler, which also logs a security event for each request it refuses."""
    _log_refusal(exc, context.get("request"))
    return drf_exception_handler(exc, context)


def _log_refusal(exc, request):
    if isinstance(exc, AuthenticationFailed | NotAuthenticated):
        current = request_context.current()
        if current is not None and current.security_events:
            return  # Something more specific was logged already, e.g. login_failed with the username.
        log_security_event(AUTH_FAILED, reason=_reason(exc))
    elif isinstance(exc, PermissionDenied):
        log_security_event(PERMISSION_DENIED, reason=_reason(exc), auth=_auth_method(request))
    elif isinstance(exc, DjangoPermissionDenied):
        log_security_event(PERMISSION_DENIED, reason="permission_denied", auth=_auth_method(request))
    elif isinstance(exc, Throttled):
        log_security_event(THROTTLED)


def _reason(exc):
    """DRF's code for the exception (`not_authenticated`, `permission_denied`...)."""
    codes = exc.get_codes()
    return codes if isinstance(codes, str) else exc.default_code


def _auth_method(request):
    """The class that authenticated the caller (`OAuth2Authentication`, `SessionAuthentication`), if any did."""
    authenticator = getattr(request, "successful_authenticator", None)
    return type(authenticator).__name__ if authenticator else None

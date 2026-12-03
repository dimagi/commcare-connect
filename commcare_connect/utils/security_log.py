"""Security events: who tried to get in, what was refused, what changed on an account and who took data out.

Each event is one line from the `connect.security` logger, `security_event event=<name> key=value ...`, so
they can be searched and counted in the logs (see docs/security-logging.md). Inside a request the line also
carries the route, the organization and opportunity in the URL, the signed-in user, the client IP and a
request ID.
"""

import asyncio
import logging
import re

from commcare_connect.utils import request_context

logger = logging.getLogger("connect.security")

# Refusals
AUTH_FAILED = "auth_failed"
PERMISSION_DENIED = "permission_denied"
THROTTLED = "throttled"
REQUEST_DENIED = "request_denied"
HEALTH_CHECK_DENIED = "health_check_denied"
# Logins
LOGIN_FAILED = "login_failed"
LOGIN_SUCCEEDED = "login_succeeded"
LOGOUT = "logout"
OAUTH_TOKEN_ISSUED = "oauth_token_issued"
# Account changes
PASSWORD_CHANGED = "password_changed"
PASSWORD_RESET = "password_reset"
EMAIL_CHANGED = "email_changed"
# Data leaving Connect
DATA_EXPORTED = "data_exported"

UNSAFE_VALUE = "?"
_SAFE_VALUE = re.compile(r"[A-Za-z0-9_.:@+\-]{1,64}")
# URL kwargs that say what the request was about, and the field each is logged as.
_URL_KWARG_FIELDS = {"org_slug": "org", "opp_id": "opp_id"}


def log_security_event(event: str, level: int = logging.WARNING, **fields):
    """Log a security event. Failures and refusals are warnings; pass `logging.INFO` for things that succeeded.

    `fields` say what happened and to which account (`user_id`). Never pass a secret (password, token) or an
    email address or phone number. A field that is None is left out, and text that isn't a plain token is
    logged as `?`, so a value the caller chose (a username, say) cannot forge a log line.
    """
    logged = {"event": event}
    logged.update({name: _clean(value) for name, value in fields.items() if value is not None})

    context = request_context.current()
    if context is not None:
        request_fields = _request_fields(context, about_user_id=fields.get("user_id"))
        # A field the caller gave wins over the same one read from the URL.
        logged.update({name: value for name, value in request_fields.items() if name not in logged})
        context.security_events += 1

    message = " ".join(["security_event", *(f"{name}={value}" for name, value in logged.items())])
    logger.log(level, message, extra={"security_event": logged})


def _request_fields(context, about_user_id):
    """What the request says about an event: its route, what the URL names, who is signed in and from where."""
    request = context.request
    found = {}
    match = request.resolver_match
    if match is not None:
        found["route"] = f"/{match.route}"
        found.update(_url_kwarg_fields(match.kwargs))
    actor_id = _actor_id(request)
    if actor_id is not None and actor_id != about_user_id:
        found["actor_id"] = actor_id
    found["ip"] = context.ip
    found["request_id"] = context.request_id
    return found


def _url_kwarg_fields(url_kwargs):
    named = {field: url_kwargs.get(kwarg) for kwarg, field in _URL_KWARG_FIELDS.items()}
    return {field: _clean(value) for field, value in named.items() if value is not None}


def log_denied_as_not_found():
    """The signed-in user may not see what they asked for and is about to get a 404, so that the response
    does not reveal it exists. Call this just before raising it, or the refusal looks like a mistyped URL."""
    log_security_event(PERMISSION_DENIED, status=404)


def log_data_export(export: str, **fields):
    """Data about workers or their work is being handed to the caller as a file or an API response.
    `export` names what: the task that built the file, the API view, or a name for a one-off download."""
    log_security_event(DATA_EXPORTED, logging.INFO, export=export, **fields)


def _clean(value):
    if isinstance(value, bool | int):
        return value
    value = str(value)
    return value if _SAFE_VALUE.fullmatch(value) else UNSAFE_VALUE


def _actor_id(request):
    """The pk of the signed-in caller, if there is one.

    Left out in async code (the /status/ view): `request.user` may still have to load the session's user, a
    database query Django refuses to run there.
    """
    if _in_event_loop():
        return None
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return None
    return user.pk


def _in_event_loop():
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True

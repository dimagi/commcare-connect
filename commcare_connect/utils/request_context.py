"""What is known about the request being handled, for code that logs without having the request in hand.

`commcare_connect.utils.middleware.SecurityLogMiddleware` opens a context for each request and closes it when
the response is ready. Outside a request (a Celery task, a management command) there is none.
"""

import ipaddress
import uuid
from contextvars import ContextVar
from dataclasses import dataclass

from django.conf import settings
from django.http import HttpRequest

UNKNOWN_IP = "?"


@dataclass
class RequestContext:
    request: HttpRequest
    # Random per request, on every security event logged while handling it.
    request_id: str
    ip: str
    # How many security events have been logged for this request (see utils.security_log).
    security_events: int = 0


_current: ContextVar[RequestContext | None] = ContextVar("request_context", default=None)


def begin(request: HttpRequest):
    """Open the context for `request`. Returns it and the token to hand to end()."""
    context = RequestContext(request=request, request_id=uuid.uuid4().hex[:16], ip=client_ip(request))
    return context, _current.set(context)


def end(token):
    _current.reset(token)


def current() -> RequestContext | None:
    return _current.get()


def client_ip(request: HttpRequest) -> str:
    """The client's address as allauth's rate limits see it: `ALLAUTH_TRUSTED_PROXY_COUNT` entries from the
    right of X-Forwarded-For, so entries the client sent itself are not used. With no trusted proxies, or
    fewer entries than the setting counts, it is REMOTE_ADDR (as in `AccountAdapter.get_client_ip`).

    A request that skipped a proxy can still put its own text there, so anything that isn't an IP address
    becomes `?` rather than reaching a log line. That includes an IPv6 address with a scope ID
    (`fe80::1%eth0`): ipaddress accepts any text after the `%`, spaces and newlines included.
    """
    try:
        address = ipaddress.ip_address(_client_hop(request).strip())
    except ValueError:
        return UNKNOWN_IP
    if getattr(address, "scope_id", None) is not None:
        return UNKNOWN_IP
    return str(address)


def _client_hop(request: HttpRequest) -> str:
    proxy_count = settings.ALLAUTH_TRUSTED_PROXY_COUNT
    hops = [hop for hop in request.headers.get("x-forwarded-for", "").split(",") if hop.strip()]
    if 0 < proxy_count <= len(hops):
        return hops[-proxy_count]
    return request.META.get("REMOTE_ADDR") or ""

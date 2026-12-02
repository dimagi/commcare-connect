import asyncio
import re
from contextlib import contextmanager

import httpx
from asgiref.sync import async_to_sync

from commcare_connect.opportunity.models import HQApiKey


class CommCareHQAPIException(Exception):
    pass


class CommCareTokenException(CommCareHQAPIException):
    pass


class CommCareHQAccessDenied(CommCareHQAPIException):
    """HQ refused the request because the API key cannot see the resource (401 or 403, or 404 for a resource in a
    domain)."""


ACCESS_DENIED_STATUS_CODES = (401, 403)
# HQ answers 404 for a domain the key's user can't see. The domain list doesn't name a domain, so a 404 there means
# the server URL is wrong, which is ours to fix.
DOMAIN_ACCESS_DENIED_STATUS_CODES = (*ACCESS_DENIED_STATUS_CODES, 404)
# The access check and the setup selects call HQ inside a web request, so they must answer before the proxies in
# front of Connect give up on it. Production has CloudFront in front of the load balancer, and its origin timeout
# defaults to 30s. Giving up first means the user sees our error message instead of a 504 from CloudFront.
HQ_REQUEST_TIMEOUT = 25
# HQ can answer an error with a whole HTML page; keep enough of it to tell what went wrong.
ERROR_BODY_LIMIT = 500
# httpx sends headers as ASCII, so a key or email with any other character can't go in the Authorization header.
# The error names only the character and its position, never the key.
_NON_ASCII_CREDENTIALS = "the API key or its user's email has a character HTTP headers can't carry"
# HQ project space names (its legacy_domain_re): letters, digits, "_", "-", "." and ":", so never "/" or "?".
HQ_DOMAIN_RE = re.compile(r"[\w.:-]+", re.ASCII)


def is_valid_hq_domain_name(domain: str) -> bool:
    """Whether the text is shaped like an HQ project space name, and so is safe to put in an HQ URL path. It
    doesn't ask HQ whether the project space exists."""
    return bool(HQ_DOMAIN_RE.fullmatch(domain)) and bool(domain.strip("."))


def get_domains_for_user(api_key, *, timeout=HQ_REQUEST_TIMEOUT):
    return _fetch_hq_list(
        api_key,
        "/api/v0.5/user_domains/?limit=100",
        action="Failed to fetch domains",
        parse_item=lambda domain: domain["domain_name"],
        timeout=timeout,
        denied_status_codes=ACCESS_DENIED_STATUS_CODES,
    )


def get_applications_for_user_by_domain(api_key: HQApiKey, domain, *, timeout=HQ_REQUEST_TIMEOUT):
    """Return `{"id", "name", "is_released"}` for each app in the domain.

    Asks for HQ's light list, which leaves out each app's modules, forms and builds, so it stays fast for domains
    with many large apps. An HQ server that doesn't have light mode yet ignores the parameter and sends the full
    list, which parses to the same result."""
    return _fetch_hq_list(
        api_key,
        f"/a/{domain}/api/v0.5/application/?light_mode=true",
        action="Failed to fetch applications",
        parse_item=_application_option,
        timeout=timeout,
        denied_status_codes=DOMAIN_ACCESS_DENIED_STATUS_CODES,
    )


def get_app_structure(api_key, app):
    """Fetch the full application structure JSON from CommCare HQ."""
    return _fetch_app(api_key, app.cc_domain, app.cc_app_id, timeout=300).json()


def check_api_key_access(api_key: HQApiKey, paths) -> list[Exception | None]:
    """Ask HQ, concurrently, whether `api_key` may GET each of `paths`, such as `app_path` and
    `mobile_workers_path`.

    Returns one entry per path, in order: None when HQ answers with a 2xx, otherwise the exception
    (CommCareHQAccessDenied when HQ refused the key). A check that fails unexpectedly, such as on a malformed
    server URL, returns its exception rather than raising, so it can't take down the other checks."""
    return _check_access(api_key.hq_server.url, _auth_header(api_key), list(paths))


def app_path(cc_domain, cc_app_id):
    return f"/a/{cc_domain}/api/v0.5/application/{cc_app_id}/"


def mobile_workers_path(cc_domain):
    """One user of the domain's mobile worker list. HQ guards listing and creating mobile workers with the same
    permissions, "Edit Mobile Workers" plus "Access APIs", so a key that can read it can also create the mobile
    worker every new Connect Worker needs to start learning."""
    return f"/a/{cc_domain}/api/v0.5/user/?limit=1"


def _fetch_app(api_key, cc_domain, cc_app_id, timeout) -> httpx.Response:
    action = "Failed to fetch app structure"
    with _hq_errors(action, timeout):
        response = httpx.get(
            f"{api_key.hq_server.url}{app_path(cc_domain, cc_app_id)}",
            headers={"Authorization": _auth_header(api_key)},
            timeout=timeout,
        )
    if not response.is_success:
        raise _domain_response_error(response, action)
    return response


@async_to_sync
async def _check_access(hq_server_url, auth_header, paths):
    try:
        with _hq_errors("Failed to check access", HQ_REQUEST_TIMEOUT):
            client = httpx.AsyncClient(headers={"Authorization": auth_header}, timeout=HQ_REQUEST_TIMEOUT)
    except CommCareHQAPIException as error:
        return [error for _path in paths]
    async with client:
        # A check that raises comes back as its exception, so it can't take down the other checks.
        return await asyncio.gather(
            *(_check_path(client, hq_server_url, path) for path in paths),
            return_exceptions=True,
        )


async def _check_path(client, hq_server_url, path):
    failure = f"Failed to check access to {path}"
    with _hq_errors(failure, HQ_REQUEST_TIMEOUT):
        # httpx's timeout applies to each phase (connect, then each read) separately, so it alone can't stop
        # a slow server from running the check past the deadline. This bounds the whole check.
        async with asyncio.timeout(HQ_REQUEST_TIMEOUT):
            # Streamed, so a successful check reads only the status, not the whole resource.
            async with client.stream("GET", f"{hq_server_url}{path}") as response:
                if response.is_success:
                    return None
                await response.aread()
    raise _domain_response_error(response, failure)


def _domain_response_error(response, action) -> CommCareHQAPIException:
    """The error for a failed request for a resource in a domain, where a 404 means the key can't see the domain."""
    return _response_error(response, action, DOMAIN_ACCESS_DENIED_STATUS_CODES)


def _auth_header(api_key):
    return f"ApiKey {api_key.user.email}:{api_key.api_key}"


def _fetch_hq_list(api_key, path, *, action, parse_item, timeout, denied_status_codes):
    """GET an HQ list endpoint and return `parse_item` of each of its `objects`. Every failure raises
    CommCareHQAPIException, including an answer that isn't the list HQ's API gives, such as a maintenance page
    served with a 200. A status in `denied_status_codes` raises CommCareHQAccessDenied."""
    response = _get_within_deadline(api_key.hq_server.url, _auth_header(api_key), path, action, timeout)
    if not response.is_success:
        raise _response_error(response, action, denied_status_codes)
    try:
        objects = response.json()["objects"]
        if not isinstance(objects, list):
            raise TypeError
    except (ValueError, KeyError, TypeError):
        raise CommCareHQAPIException(f"{action}: HQ's answer has no list of objects: {_error_body(response)}")
    try:
        return [parse_item(item) for item in objects]
    except (KeyError, TypeError, AttributeError) as e:
        raise CommCareHQAPIException(f"{action}: unexpected item in HQ's answer ({e!r})")


@async_to_sync
async def _get_within_deadline(hq_server_url, auth_header, path, action, timeout):
    with _hq_errors(action, timeout):
        async with httpx.AsyncClient(
            timeout=timeout, headers={"Authorization": auth_header}, base_url=hq_server_url
        ) as client:
            # httpx's timeout applies to each phase (connect, then each read) separately, so a slow server that
            # keeps trickling data in would outlast the proxies. This bounds the whole request.
            async with asyncio.timeout(timeout):
                return await client.get(path)


@contextmanager
def _hq_errors(action, timeout):
    """Raise CommCareHQAPIException for every way a call to HQ can fail before HQ answers."""
    try:
        yield
    # A malformed server URL fails outside RequestError: InvalidURL for a bad host (raised as the client parses
    # it), OverflowError for a port out of range.
    except (httpx.RequestError, httpx.InvalidURL, OverflowError) as e:
        raise CommCareHQAPIException(f"{action}: {e}")
    except UnicodeEncodeError as e:
        raise CommCareHQAPIException(f"{action}: {_NON_ASCII_CREDENTIALS} ({e})")
    except TimeoutError:
        raise CommCareHQAPIException(f"{action}: no answer within {timeout}s")


def _application_option(application):
    app_id = application["id"]
    return {
        "id": app_id,
        # HQ can list an app with no name; its id is the next best thing to show.
        "name": application.get("name") or app_id,
        "is_released": _has_released_build(application),
    }


def _has_released_build(application):
    if "has_released_build" in application:
        return bool(application["has_released_build"])
    # HQ's full list, from a server without light mode: the top-level app object is always a draft, and its
    # released builds are listed under "versions".
    return any(version.get("is_released") for version in application.get("versions", []))


def _response_error(response, action, denied_status_codes) -> CommCareHQAPIException:
    message = f"{action} ({response.status_code}): {_error_body(response)}"
    if response.status_code in denied_status_codes:
        return CommCareHQAccessDenied(message)
    return CommCareHQAPIException(message)


def _error_body(response):
    return response.text[:ERROR_BODY_LIMIT]

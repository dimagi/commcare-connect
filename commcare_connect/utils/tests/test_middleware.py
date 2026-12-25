import pytest
from django.contrib.auth.models import AnonymousUser
from django.contrib.messages.middleware import MessageMiddleware
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpResponse, HttpResponseRedirect

from commcare_connect.organization.models import OrganizationEvent
from commcare_connect.utils.middleware import (
    XSS_PROTECTION_HEADER_VALUE,
    CustomErrorHandlingMiddleware,
    CustomPGHistoryMiddleware,
)
from commcare_connect.utils.oauth_tokens import SocialTokenMissingError


def _request_with_messages(rf, **extra):
    request = rf.get("/a/org/opportunity/", **extra)
    SessionMiddleware(lambda r: None).process_request(request)
    MessageMiddleware(lambda r: None).process_request(request)
    return request


@pytest.mark.django_db
@pytest.mark.parametrize(
    "referer,expected_url",
    [
        pytest.param(None, "/", id="no_referer_redirects_to_root"),
        pytest.param("https://evil.example.com/phish", "/", id="offsite_referer_is_rejected"),
        pytest.param(
            "http://testserver/a/org/opportunity/",
            "http://testserver/a/org/opportunity/",
            id="same_host_absolute_referer_is_honored",
        ),
    ],
)
def test_missing_ocs_token_redirect(rf, referer, expected_url):
    extra = {"HTTP_REFERER": referer} if referer else {}
    request = _request_with_messages(rf, **extra)
    middleware = CustomErrorHandlingMiddleware(lambda r: None)

    response = middleware.process_exception(request, SocialTokenMissingError("no token"))

    assert isinstance(response, HttpResponseRedirect)
    assert response.url == expected_url


@pytest.mark.django_db
def test_xss_protection_header(client):
    response = client.get("/accounts/login/")

    assert response.headers["X-XSS-Protection"] == XSS_PROTECTION_HEADER_VALUE


@pytest.mark.django_db
def test_hsts_header(client, settings):
    settings.SECURE_HSTS_SECONDS = 60
    settings.SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    settings.SECURE_HSTS_PRELOAD = True

    response = client.get("/accounts/login/")

    assert response.headers["Strict-Transport-Security"] == "max-age=60; includeSubDomains; preload"


@pytest.mark.django_db
def test_no_store_for_logged_in_user(client, user):
    client.force_login(user)

    response = client.get("/accounts/email/")

    assert "no-store" in response.headers["Cache-Control"]
    assert response.headers["Pragma"] == "no-cache"


def _rename_organization_as(organization, view_user):
    """A view that sets request.user after the middleware has run, as DRF does once it authenticates a token."""

    def view(request):
        request.user = view_user
        organization.name = "Renamed"
        organization.save()
        return HttpResponse()

    return view


def _last_organization_event(organization):
    return OrganizationEvent.objects.filter(pgh_obj=organization).select_related("pgh_context").last()


@pytest.mark.django_db
def test_pghistory_records_user_authenticated_in_the_view(rf, user, organization):
    request = rf.post("/api/anything/")
    request.user = AnonymousUser()

    CustomPGHistoryMiddleware(_rename_organization_as(organization, user))(request)

    metadata = _last_organization_event(organization).pgh_context.metadata
    assert metadata["username"] == user.username
    assert metadata["user_email"] == user.email


@pytest.mark.django_db
def test_pghistory_ignores_anonymous_user_set_in_the_view(rf, organization):
    request = rf.post("/api/anything/")
    request.user = AnonymousUser()

    response = CustomPGHistoryMiddleware(_rename_organization_as(organization, AnonymousUser()))(request)

    assert response.status_code == 200
    assert "username" not in _last_organization_event(organization).pgh_context.metadata


def test_pghistory_request_class_without_a_custom_class_fails(rf, monkeypatch):
    monkeypatch.setattr("commcare_connect.utils.middleware._CUSTOM_REQUEST_CLASSES", {})
    request = rf.post("/api/anything/")
    request.user = AnonymousUser()

    with pytest.raises(KeyError):
        CustomPGHistoryMiddleware(lambda request: HttpResponse())(request)


def test_request_method_pghistory_does_not_track_passes_through(rf, monkeypatch):
    monkeypatch.setattr("commcare_connect.utils.middleware._CUSTOM_REQUEST_CLASSES", {})
    request = rf.head("/api/anything/")
    request.user = AnonymousUser()

    response = CustomPGHistoryMiddleware(lambda request: HttpResponse())(request)

    assert response.status_code == 200

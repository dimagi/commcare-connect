import pytest
from django.http import HttpResponse
from django.urls import clear_url_caches, path, reverse
from django.utils.decorators import method_decorator
from django.views import View

from commcare_connect.organization.decorators import (
    is_user_pm_org_admin,
    org_admin_access_required,
    org_standard_access_required,
    org_view_access_required,
)
from commcare_connect.organization.models import UserOrganizationMembership
from commcare_connect.organization.urls import urlpatterns as org_url_patterns
from commcare_connect.users.tests.factories import MembershipFactory, OrganizationFactory, UserFactory
from commcare_connect.utils.test_utils import check_basic_permissions, grant_all_org_access


class TestAllOrgAccessPermission:
    @pytest.fixture(autouse=True)
    def setup(self, db):
        clear_url_caches()

        # These mount on org-level URLs, which carry no opportunity, so they take the org gates.
        @org_standard_access_required
        def dummy_member_view(request, org_slug):
            return HttpResponse("OK")

        @org_admin_access_required
        def dummy_admin_view(request, org_slug):
            return HttpResponse("OK")

        @org_view_access_required
        def dummy_viewer_view(request, org_slug):
            return HttpResponse("OK")

        @method_decorator(org_admin_access_required, name="dispatch")
        class DummyAdminView(View):
            def get(self, request, *args, **kwargs):
                return HttpResponse("OK")

        @method_decorator(org_view_access_required, name="dispatch")
        class DummyViewerView(View):
            def get(self, request, *args, **kwargs):
                return HttpResponse("OK")

        # Add dummy views to URLs
        org_url_patterns.extend(
            [
                path("admin_fbv/", dummy_admin_view, name="admin_fbv"),
                path("viewer_fbv/", dummy_viewer_view, name="viewer_fbv"),
                path("member_fbv/", dummy_member_view, name="member_fbv"),
                path("admin_cbv/", DummyAdminView.as_view(), name="admin_cbv"),
                path("viewer_cbv/", DummyViewerView.as_view(), name="viewer_cbv"),
            ]
        )

    @pytest.mark.parametrize("url_name", ["admin_fbv", "viewer_fbv", "member_fbv", "admin_cbv", "viewer_cbv"])
    def test_permissions(self, url_name, organization):
        url = reverse(f"organization:{url_name}", args=(organization.slug,))
        check_basic_permissions(UserFactory(), url, "all_org_access", 404)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "program_manager, role, all_org_access, expected",
    [
        (True, UserOrganizationMembership.Role.ADMIN, False, True),
        (True, UserOrganizationMembership.Role.MEMBER, False, False),
        (True, None, True, True),
        (False, UserOrganizationMembership.Role.ADMIN, False, False),
        # ALL_ORG_ACCESS stands in for admin rights, not for the org being a program manager.
        (False, None, True, False),
    ],
)
def test_is_user_pm_org_admin(program_manager, role, all_org_access, expected):
    organization = OrganizationFactory(program_manager=program_manager)
    user = UserFactory()
    if role:
        MembershipFactory(user=user, organization=organization, role=role)
    if all_org_access:
        user = grant_all_org_access(user)

    assert is_user_pm_org_admin(user=user, organization=organization) is expected


@pytest.mark.django_db
def test_is_user_pm_org_admin_without_org():
    assert is_user_pm_org_admin(user=grant_all_org_access(UserFactory()), organization=None) is False


@pytest.mark.django_db
@pytest.mark.parametrize(
    "pk",
    [
        pytest.param("518", id="integer"),
        pytest.param("not-a-uuid", id="garbage"),
        pytest.param("00000000-0000-0000-0000-000000000000", id="unknown-uuid"),
    ],
)
def test_program_gate_returns_404_for_invalid_or_unknown_program_id(client, org_user_admin, organization, pk, caplog):
    client.force_login(org_user_admin)
    url = reverse("program:edit", kwargs={"org_slug": organization.slug, "pk": pk})
    caplog.clear()  # Drops the login event from force_login.

    response = client.get(url)

    assert response.status_code == 404
    # Logged as a refusal, so guessing program IDs shows up in the security log.
    [event] = [r.security_event for r in caplog.records if r.name == "connect.security"]
    assert event["event"] == "permission_denied"
    assert event["status"] == 404
    assert event["actor_id"] == org_user_admin.pk

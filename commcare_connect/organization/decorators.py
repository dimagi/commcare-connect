from functools import wraps

from django.http import Http404, HttpRequest, HttpResponseRedirect
from django.urls import reverse
from rest_framework.permissions import BasePermission

from commcare_connect.opportunity.models import Opportunity
from commcare_connect.program.models import Program
from commcare_connect.program.utils import (
    AccessLevel,
    is_opportunity_pm,
    opportunity_by_id,
    org_access_level_from_request,
    program_access_level_from_request,
    user_access_for_org,
)
from commcare_connect.users.models import User
from commcare_connect.utils.db import get_object_by_uuid_or_int
from commcare_connect.utils.permission_const import ALL_ORG_ACCESS, ORG_MANAGEMENT_SETTINGS_ACCESS
from commcare_connect.utils.security_log import log_denied_as_not_found

from .models import Organization, UserOrganizationMembership


def user_is_org_admin(user, organization):
    """Check if user is admin of the given org, or has ALL_ORG_ACCESS."""
    if user.has_perm(ALL_ORG_ACCESS):
        return True
    return UserOrganizationMembership.objects.filter(
        user=user,
        organization=organization,
        role=UserOrganizationMembership.Role.ADMIN,
    ).exists()


def user_is_org_member(user, organization):
    if user.has_perm(ALL_ORG_ACCESS):
        return True
    return UserOrganizationMembership.objects.filter(user=user, organization=organization).exists()


def is_user_pm_org_admin(user, organization):
    """Check if the org is a program manager and the user is its admin, or has ALL_ORG_ACCESS."""
    return org_is_program_manager(organization) and user_is_org_admin(user, organization)


def org_is_program_manager(organization):
    return bool(organization and organization.program_manager)


def can_edit_org_profile(request: HttpRequest) -> bool:
    if not request.org:
        return False
    return user_can_edit_org_profile(request.user, request.org_membership)


def user_can_edit_org_profile(user: User, membership: UserOrganizationMembership | None) -> bool:
    """Org admins edit their own org's profile; ORG_MANAGEMENT_SETTINGS_ACCESS and ALL_ORG_ACCESS extend that
    to every org."""
    if user.has_perm(ORG_MANAGEMENT_SETTINGS_ACCESS) or user.has_perm(ALL_ORG_ACCESS):
        return True
    return user_access_for_org(membership).has_admin


class IsProgramManagerOrgAdmin(BasePermission):
    """DRF twin of org_pm_required. There is no request.org here, so the acting org comes from the slug."""

    def has_permission(self, request, view):
        org_slug = request.data.get("organization") or view.kwargs.get("org_slug")
        if not org_slug:
            return False
        return is_user_pm_org_admin(request.user, Organization.objects.filter(slug=org_slug).first())


class HasLLODirectoryManagementAccess(BasePermission):
    """Lets in users who hold the llo_directory_management_access permission."""

    def has_permission(self, request, view):
        return request.user.can_access_organization_directory


def can_act_as_program_manager_user(user, org) -> bool:
    # Any member of an org that is program manager, funder or watcher can act as program manager
    return (org_is_program_manager(org) or org.funder or org.watched_programs.exists()) and user_is_org_member(
        user, org
    )


def opp_view_access_required(view_func):
    return _opportunity_access_level_gate(AccessLevel.VIEW)(view_func)


def opp_standard_access_required(view_func):
    return _opportunity_access_level_gate(AccessLevel.STANDARD)(view_func)


def opp_admin_access_required(view_func):
    return _opportunity_access_level_gate(AccessLevel.ADMIN)(view_func)


def org_pm_required(view_func, *args, **kwargs):
    return _get_decorated_function(
        view_func, lambda request, *args, **kwargs: is_user_pm_org_admin(request.user, request.org)
    )


def org_pm_admin_or_llo_directory_access_required(view_func):
    """Lets in the organization's admins and users with access to the LLO Directory, only for program manager
    organizations."""
    return _get_decorated_function(
        view_func,
        lambda request, *args, **kwargs: (
            org_is_program_manager(request.org)
            and (user_is_org_admin(request.user, request.org) or request.user.can_access_organization_directory)
        ),
    )


def org_profile_edit_access_required(view_func):
    return _get_decorated_function(view_func, lambda request, *args, **kwargs: can_edit_org_profile(request))


def _program_access_level_gate(minimum, program_id_kwarg="pk"):
    def decorator(view_func):
        def has_required_access(request, *args, **kwargs):
            program_id = kwargs.get(program_id_kwarg)
            program = Program.objects.filter(program_id=program_id).first()

            request.program = program
            return program_access_level_from_request(request, program) >= minimum

        return _get_decorated_function(view_func, has_required_access)

    return decorator


def _opportunity_gate(has_required_access):
    def decorator(view_func):
        def permission_check(request, *args, **kwargs):
            opportunity = getattr(request, "opportunity", None)
            if opportunity is None:
                opp_id = kwargs.get("opp_id")
                opportunity = opportunity_by_id(opp_id) if opp_id else None
                if opportunity:
                    request.opportunity = opportunity
            return has_required_access(request, opportunity)

        return _get_decorated_function(view_func, permission_check)

    return decorator


def _opportunity_access_level_gate(minimum):
    # AccessLevel() is used to resolve the lazy proxy before comparing; it doesn't support >= directly.
    return _opportunity_gate(lambda request, _opportunity: AccessLevel(request.opp_access_level) >= minimum)


def _org_access_level_gate(minimum):
    def decorator(view_func):
        def has_required_access(request, *args, **kwargs):
            return org_access_level_from_request(request) >= minimum

        return _get_decorated_function(view_func, has_required_access)

    return decorator


program_view_access_required = _program_access_level_gate(AccessLevel.VIEW)
program_standard_access_required = _program_access_level_gate(AccessLevel.STANDARD)
program_admin_access_required = _program_access_level_gate(AccessLevel.ADMIN)

org_view_access_required = _org_access_level_gate(AccessLevel.VIEW)
org_standard_access_required = _org_access_level_gate(AccessLevel.STANDARD)
org_admin_access_required = _org_access_level_gate(AccessLevel.ADMIN)

opportunity_pm_required = _opportunity_gate(is_opportunity_pm)


def _get_decorated_function(view_func, permission_check_function):
    @wraps(view_func)
    def _inner(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            return HttpResponseRedirect("{}?next={}".format(reverse("account_login"), request.path))

        if not permission_check_function(request, *args, **kwargs):
            log_denied_as_not_found()
            raise Http404()

        return view_func(request, *args, **kwargs)

    return _inner


def opportunity_required(view_func):
    """Fetch the opportunity named by the URL and attach it to request.opportunity.

    Object lookup only. Who may reach it is the gate's question, and every view carrying
    this decorator has one.
    """

    @wraps(view_func)
    def _inner(request, org_slug, opp_id, *args, **kwargs):
        if not opp_id:
            raise Http404("Opportunity ID not provided.")

        if not org_slug:
            raise Http404("Organization slug not provided.")

        if getattr(request, "opportunity", None) is None:
            try:
                request.opportunity = get_object_by_uuid_or_int(
                    Opportunity.objects.select_related("program"), opp_id, uuid_field="opportunity_id"
                )
            except Http404:
                # The gate below this decorator would have refused and logged it, had it run first.
                if request.user.is_authenticated:
                    log_denied_as_not_found()
                raise
        return view_func(request, org_slug=org_slug, opp_id=opp_id, *args, **kwargs)

    _inner._has_opportunity_required_decorator = True
    return _inner

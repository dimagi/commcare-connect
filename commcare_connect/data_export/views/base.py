import csv

from django.db.models import Q
from django.http import StreamingHttpResponse
from drf_spectacular.utils import extend_schema
from oauth2_provider.contrib.rest_framework.permissions import TokenHasScope
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.versioning import AcceptHeaderVersioning
from rest_framework.views import APIView

from commcare_connect.data_export.pagination import IdKeysetPagination
from commcare_connect.opportunity.models import (
    Opportunity,
)
from commcare_connect.organization.models import UserOrganizationMembership
from commcare_connect.program.utils import orgs_ids_with_admin_access_to_opportunity
from commcare_connect.utils.file import EchoWriter
from commcare_connect.utils.permission_const import ALL_ORG_ACCESS

STREAM_CHUNK_SIZE = 2000


class BaseDataExportView(APIView):
    permission_classes = [IsAuthenticated, TokenHasScope]
    required_scopes = ["export"]


class BaseDataWriteView(APIView):
    permission_classes = [IsAuthenticated, TokenHasScope]
    required_scopes = ["write"]


def user_is_opportunity_admin(user, opportunity):
    """Admin of any org that has admin access to this opportunity."""
    if user.has_perm(ALL_ORG_ACCESS):
        return True
    return UserOrganizationMembership.objects.filter(
        user=user,
        organization_id__in=orgs_ids_with_admin_access_to_opportunity(opportunity),
        role=UserOrganizationMembership.Role.ADMIN,
    ).exists()


def user_is_opportunity_pm(user, opportunity):
    """Admin of an org that manages this opportunity."""
    if user.has_perm(ALL_ORG_ACCESS):
        return True
    return UserOrganizationMembership.objects.filter(
        user=user,
        organization_id__in=orgs_ids_with_admin_access_to_opportunity(opportunity) - {opportunity.organization_id},
        role=UserOrganizationMembership.Role.ADMIN,
    ).exists()


class OpportunityPermissionMixin:
    opportunity_kwarg = "opp_id"

    def check_opportunity_permission(self, user):
        self.opportunity = get_opportunity_or_404(
            user,
            self.kwargs[self.opportunity_kwarg],
        )

    def check_permissions(self, request):
        super().check_permissions(request)
        self.check_opportunity_permission(request.user)


class OpportunityDataExportView(OpportunityPermissionMixin, BaseDataExportView):
    pass


class OpportunityAdminView(OpportunityPermissionMixin, BaseDataWriteView):
    def check_opportunity_permission(self, user):
        super().check_opportunity_permission(user)
        if not user_is_opportunity_admin(user, self.opportunity):
            raise NotFound()


class OpportunityPMView(OpportunityPermissionMixin, BaseDataWriteView):
    def check_opportunity_permission(self, user):
        super().check_opportunity_permission(user)
        if not user_is_opportunity_pm(user, self.opportunity):
            raise NotFound()


class BaseDataExportListView(BaseDataExportView):
    serializer_class = None
    pagination_class = IdKeysetPagination

    def get_serializer_class(self, *args, **kwargs):
        return self.serializer_class

    def get_queryset(self, *args, **kwargs):
        raise NotImplementedError

    def get_data_generator(self, *args, **kwargs):
        serializer_class = self.get_serializer_class()
        fieldnames = serializer_class().get_fields().keys()
        writer = csv.DictWriter(EchoWriter(), fieldnames=fieldnames)
        objects = self.get_queryset(*args, **kwargs).iterator(chunk_size=STREAM_CHUNK_SIZE)
        yield writer.writeheader()

        for obj in objects:
            serialized_data = serializer_class(obj).data
            yield writer.writerow(serialized_data)

    def paginate_queryset(self, queryset):
        self._paginator = self.pagination_class()
        return self._paginator.paginate_queryset(queryset, self.request)

    def get_paginated_response(self, data):
        return self._paginator.get_paginated_response(data)

    def post_paginate(self, page):
        """Hook called after pagination, before serialization. Override to modify the page list in-place.

        Note: this hook is only called for v2.0 requests (paginated JSON). It is not invoked
        for v1.0 requests, which use streaming CSV via ``get_data_generator``.
        """
        pass

    @extend_schema(
        description=(
            "v1.0: Returns CSV text StreamingHttpResponse. v2.0: Returns paginated JSON with 'next' and 'results'."
        )
    )
    def get(self, *args, **kwargs):
        if self.request.version == "2.0":
            queryset = self.get_queryset(*args, **kwargs)
            page = self.paginate_queryset(queryset)
            self.post_paginate(page)
            serializer_class = self.get_serializer_class()
            serializer = serializer_class(page, many=True)
            return self.get_paginated_response(serializer.data)
        return StreamingHttpResponse(self.get_data_generator(*args, **kwargs), content_type="text/csv")


class V2OnlyVersioning(AcceptHeaderVersioning):
    # DRF's is_allowed_version() always permits the default_version, even if it's
    # not in allowed_versions. Setting None ensures requests without a version header
    # are rejected with 406 instead of falling through to the CSV streaming response.
    default_version = None
    allowed_versions = ["2.0"]


class BaseDataExportListViewV2(BaseDataExportListView):
    """V2-only export view. Returns 406 for non-v2 requests."""

    versioning_class = V2OnlyVersioning


class OpportunityScopedDataView(OpportunityDataExportView, BaseDataExportListView):
    pass


def accessible_opportunities(user):
    return Opportunity.objects.filter(
        Q(organization__memberships__user=user)
        | Q(supervising_organization__memberships__user=user)
        | Q(program__organization__memberships__user=user)
        | Q(program__funder__memberships__user=user),
    ).distinct()


def get_opportunity_or_404(user, opp_id):
    try:
        return accessible_opportunities(user).get(id=opp_id)
    except Opportunity.DoesNotExist:
        raise NotFound()

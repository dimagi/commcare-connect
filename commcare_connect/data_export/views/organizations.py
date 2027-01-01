from django.db.models import Count, Q
from django.http import JsonResponse
from drf_spectacular.utils import extend_schema, extend_schema_view, inline_serializer
from rest_framework.exceptions import NotFound

from commcare_connect.data_export.serializer import (
    ContactExportSerializer,
    LLOEntityDataSerializer,
    OpportunityDataExportSerializer,
    OpportunitySerializer,
    OrganizationDataExportSerializer,
    OrganizationExportSerializer,
    OrganizationMergeExportSerializer,
    ProgramDataExportSerializer,
)
from commcare_connect.data_export.views.base import (
    BaseDataExportListView,
    BaseDataExportListViewV2,
    BaseDataExportView,
    filter_modified_since,
)
from commcare_connect.opportunity.models import (
    Opportunity,
)
from commcare_connect.organization.decorators import HasLLODirectoryManagementAccess
from commcare_connect.organization.models import Contact, Organization, OrganizationMerge
from commcare_connect.program.models import Program
from commcare_connect.utils.permission_const import LLO_ENTITY_INTERNAL_ACCESS


class ProgramOpportunityOrganizationDataView(BaseDataExportView):
    @extend_schema(
        responses=inline_serializer(
            "ProgramOpportunityOrganizationDataSerializer",
            {
                "organizations": OrganizationDataExportSerializer(),
                "opportunities": OpportunityDataExportSerializer(),
                "programs": ProgramDataExportSerializer(),
            },
        )
    )
    def get(self, request):
        organizations = Organization.objects.filter(memberships__user=request.user)
        opportunities = (
            Opportunity.objects.filter(Q(organization__in=organizations) | Q(program__organization__in=organizations))
            .annotate(visit_count=Count("uservisit", distinct=True))
            .distinct()
        )
        programs = Program.objects.filter(organization__in=organizations)

        org_data = OrganizationDataExportSerializer(organizations, many=True).data
        opp_data = OpportunityDataExportSerializer(opportunities, many=True).data
        program_data = ProgramDataExportSerializer(programs, many=True).data
        return JsonResponse({"organizations": org_data, "opportunities": opp_data, "programs": program_data})


class OrganizationProgramDataView(BaseDataExportListView):
    serializer_class = ProgramDataExportSerializer

    def get_queryset(self, request, org_slug):
        return Program.objects.filter(organization__slug=org_slug, organization__memberships__user=self.request.user)


class ProgramOpportunityDataView(BaseDataExportListView):
    serializer_class = OpportunitySerializer

    def get_queryset(self, request, program_id):
        return (
            Opportunity.objects.filter(
                program=program_id,
                program__organization__memberships__user=self.request.user,
            )
            .select_related("learn_app", "deliver_app")
            .prefetch_related("paymentunit_set__pay_rates", "opportunityverificationflags")
        )


@extend_schema_view(
    get=extend_schema(
        description=(
            "Every organization in Connect. Identify organizations by id; the slug is for people, and a deleted "
            "organization's slug can be given to a new one. A merge deletes the source organization, and "
            "organization_merges/ records where it went. modified_since (ISO 8601) returns only the organizations "
            "changed at or after that time. To sync incrementally, pass the time your previous sync started, minus "
            "a few minutes, and update the rows you already have. Run a full sync, without modified_since, now and "
            "then: a change saved in a transaction that commits late can be missed."
        )
    )
)
class OrganizationDataView(BaseDataExportListViewV2):
    serializer_class = OrganizationExportSerializer
    permission_classes = [*BaseDataExportListViewV2.permission_classes, HasLLODirectoryManagementAccess]

    def get_queryset(self, *args, **kwargs):
        organizations = Organization.objects.prefetch_related("countries", "primary_sectors")
        return filter_modified_since(self.request, organizations)


@extend_schema_view(
    get=extend_schema(
        description=(
            "Every merge of one organization into another. The source organization is deleted by its merge, and "
            "its contacts move to the target. A target can itself be merged later, so follow target_id along the "
            "chain to the current organization. Merges are only added: to read new ones, pass the last id you "
            "processed as last_id. Read them all, without last_id, now and then: a merge that commits late can get "
            "a lower id than one you have already read."
        )
    )
)
class OrganizationMergeDataView(BaseDataExportListViewV2):
    serializer_class = OrganizationMergeExportSerializer
    permission_classes = [*BaseDataExportListViewV2.permission_classes, HasLLODirectoryManagementAccess]

    def get_queryset(self, *args, **kwargs):
        return OrganizationMerge.objects.all()


@extend_schema_view(
    get=extend_schema(
        description=(
            "Every contact in Connect, archived ones included, with their organization's id and slug. "
            "modified_since (ISO 8601) returns only the contacts changed at or after that time; pass the time your "
            "previous sync started, minus a few minutes. Run a full sync, without modified_since, now and then: a "
            "change saved in a transaction that commits late can be missed."
        )
    )
)
class ContactDataView(BaseDataExportListViewV2):
    serializer_class = ContactExportSerializer
    permission_classes = [*BaseDataExportListViewV2.permission_classes, HasLLODirectoryManagementAccess]

    def get_queryset(self, *args, **kwargs):
        return filter_modified_since(self.request, Contact.objects.select_related("organization"))


@extend_schema_view(
    get=extend_schema(
        deprecated=True,
        description=(
            "Deprecated: organizations/ replaces this for organization profiles. It needs "
            "llo_directory_management_access and does not list members."
        ),
    )
)
class LLOEntityDataView(BaseDataExportListViewV2):
    """Exports organization profiles. Deprecated in favour of `organizations/`; kept until its consumers move."""

    serializer_class = LLOEntityDataSerializer

    def check_permissions(self, request):
        super().check_permissions(request)
        if not request.user.has_perm(LLO_ENTITY_INTERNAL_ACCESS):
            raise NotFound

    def get_queryset(self, *args, **kwargs):
        return Organization.objects.prefetch_related("countries", "primary_sectors", "members")

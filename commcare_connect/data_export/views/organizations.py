from django.db.models import Count, F, Q
from django.http import JsonResponse
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework.exceptions import NotFound

from commcare_connect.data_export.serializer import (
    LLOEntityDataSerializer,
    OpportunityDataExportSerializer,
    OpportunitySerializer,
    OrganizationDataExportSerializer,
    ProgramDataExportSerializer,
)
from commcare_connect.data_export.views.base import (
    BaseDataExportListView,
    BaseDataExportListViewV2,
    BaseDataExportView,
)
from commcare_connect.opportunity.models import (
    Opportunity,
)
from commcare_connect.organization.models import Organization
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
        organizations = Organization.objects.filter(memberships__user=request.user).annotate(
            role=F("memberships__role")
        )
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


class LLOEntityDataView(BaseDataExportListViewV2):
    """Exports organization profiles. Kept under the `llo_entity` name for existing consumers."""

    serializer_class = LLOEntityDataSerializer

    def check_permissions(self, request):
        super().check_permissions(request)
        if not request.user.has_perm(LLO_ENTITY_INTERNAL_ACCESS):
            raise NotFound

    def get_queryset(self, *args, **kwargs):
        return Organization.objects.prefetch_related("countries", "primary_sectors", "members")

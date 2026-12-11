from django.db.models import F, prefetch_related_objects
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.exceptions import NotFound
from rest_framework.generics import RetrieveAPIView
from rest_framework.response import Response

from commcare_connect.data_export.const import (
    APP_TYPE_BOTH,
    APP_TYPE_DELIVER,
    APP_TYPE_LEARN,
    DELIVER_APP_KEY,
    LEARN_APP_KEY,
    VALID_APP_TYPES,
)
from commcare_connect.data_export.serializer import (
    AssessmentDataSerializer,
    CompletedModuleDataSerializer,
    OpportunityAccessCheckSerializer,
    OpportunitySerializer,
    OpportunityUserDataSerializer,
)
from commcare_connect.data_export.views.base import (
    BaseDataExportView,
    OpportunityDataExportView,
    OpportunityScopedDataView,
    accessible_opportunities,
    get_opportunity_or_404,
)
from commcare_connect.opportunity.models import (
    Assessment,
    CompletedModule,
    OpportunityAccess,
)
from commcare_connect.utils.commcarehq_api import CommCareHQAPIException, get_app_structure


class SingleOpportunityDataView(RetrieveAPIView, BaseDataExportView):
    serializer_class = OpportunitySerializer

    def get_object(self):
        opportunity = get_opportunity_or_404(self.request.user, self.kwargs.get("opp_id"))
        prefetch_related_objects([opportunity], "paymentunit_set__pay_rates")
        return opportunity


class OpportunityAccessCheckView(BaseDataExportView):
    """Batch form of the access check behind ``SingleOpportunityDataView``. An id the user can't
    access maps to ``false`` whether or not it exists, matching that view's 404."""

    @extend_schema(
        request=OpportunityAccessCheckSerializer,
        responses=inline_serializer(
            "OpportunityAccessCheckResponseSerializer",
            {"opportunities": serializers.DictField(child=serializers.BooleanField())},
        ),
    )
    def post(self, request):
        serializer = OpportunityAccessCheckSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        requested_ids = serializer.validated_data["opportunity_ids"]
        accessible_ids = set(
            accessible_opportunities(request.user).filter(id__in=requested_ids).values_list("id", flat=True)
        )
        return Response({"opportunities": {str(opp_id): opp_id in accessible_ids for opp_id in requested_ids}})


class OpportunityUserDataView(OpportunityScopedDataView):
    serializer_class = OpportunityUserDataSerializer

    def get_queryset(self, request, opp_id):
        return OpportunityAccess.objects.filter(opportunity=self.opportunity).annotate(
            username=F("user__username"),
            name=F("user__name"),
            phone=F("user__phone_number"),
            user_invite_status=F("userinvite__status"),
            date_claimed=F("opportunityclaim__date_claimed"),
        )


class CompletedModuleDataView(OpportunityScopedDataView):
    serializer_class = CompletedModuleDataSerializer

    def get_queryset(self, request, opp_id):
        queryset = CompletedModule.objects.filter(opportunity=self.opportunity)
        username = request.query_params.get("username")
        if username:
            queryset = queryset.filter(opportunity_access__user__username=username)
        queryset = queryset.annotate(
            username=F("opportunity_access__user__username"),
        )
        return queryset


class AssessmentDataView(OpportunityScopedDataView):
    serializer_class = AssessmentDataSerializer

    def get_queryset(self, request, opp_id):
        return Assessment.objects.filter(opportunity=self.opportunity).annotate(
            username=F("opportunity_access__user__username"),
        )


class AppStructureView(OpportunityDataExportView):
    def get(self, request, opp_id):
        app_type = request.query_params.get("app_type", APP_TYPE_BOTH)
        if app_type not in VALID_APP_TYPES:
            return Response(
                {"error": f"Invalid app_type. Must be one of: {', '.join(VALID_APP_TYPES)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not self.opportunity.api_key:
            raise NotFound("Opportunity does not have an associated API key.")

        try:
            result = self._fetch_app_structures(app_type)
        except CommCareHQAPIException:
            return Response(
                {"error": "Failed to fetch app structure from CommCare HQ."},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return Response(result)

    def _fetch_app_structures(self, app_type):
        """Fetch from HQ the structure of each requested app the opportunity has; the rest are None."""
        result = {LEARN_APP_KEY: None, DELIVER_APP_KEY: None}
        if app_type in (APP_TYPE_LEARN, APP_TYPE_BOTH) and self.opportunity.learn_app:
            result[LEARN_APP_KEY] = get_app_structure(self.opportunity.api_key, self.opportunity.learn_app)
        if app_type in (APP_TYPE_DELIVER, APP_TYPE_BOTH) and self.opportunity.deliver_app:
            result[DELIVER_APP_KEY] = get_app_structure(self.opportunity.api_key, self.opportunity.deliver_app)
        return result

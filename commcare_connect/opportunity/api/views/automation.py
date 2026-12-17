from django.db.models import prefetch_related_objects
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext_lazy as _
from drf_spectacular.utils import extend_schema, extend_schema_view, inline_serializer
from oauth2_provider.contrib.rest_framework import IsAuthenticatedOrTokenHasScope
from rest_framework import serializers, status
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from commcare_connect.opportunity.api.serializers.automation import (
    OpportunityActivateResponseSerializer,
    PaymentUnitListCreateSerializer,
    PaymentUnitResponseSerializer,
    UserInviteSerializer,
    WorkerMessageSerializer,
    WorkerSuspendSerializer,
    WorkerUsernamesSerializer,
)
from commcare_connect.opportunity.exceptions import WorkersNotFound
from commcare_connect.opportunity.models import Opportunity
from commcare_connect.opportunity.services import (
    message_workers,
    suspend_workers,
    unsuspend_workers,
)
from commcare_connect.opportunity.tasks import add_connect_users
from commcare_connect.organization.decorators import user_is_org_admin
from commcare_connect.program.utils import user_is_opportunity_admin, user_is_opportunity_pm
from commcare_connect.utils.security_log import log_denied_as_not_found


class OpportunityAPIView(APIView):
    """Base view for endpoints scoped to an opportunity — resolves opportunity and checks permissions."""

    permission_classes = [IsAuthenticated]

    def lookup_opportunity(self):
        return get_object_or_404(
            Opportunity.objects.select_related("program__organization"), opportunity_id=self.kwargs["opportunity_id"]
        )

    def get_opportunity(self):
        opportunity = self.lookup_opportunity()
        allowed_orgs = [opportunity.organization, opportunity.program.organization]
        if not any(user_is_org_admin(self.request.user, org) for org in allowed_orgs):
            self.permission_denied(self.request)
        return opportunity


class RestrictedOpportunityAPIView(OpportunityAPIView):
    """Only for users `has_access` lets in. Everyone else gets a 404.

    Writes, so OAuth tokens need the `write` scope; session users pass. A WorkersNotFound from a service becomes
    a 400 that lists the usernames.
    """

    permission_classes = [IsAuthenticatedOrTokenHasScope]
    required_scopes = ["write"]

    @staticmethod
    def has_access(user, opportunity) -> bool:
        raise NotImplementedError

    def get_opportunity(self):
        opportunity = self.lookup_opportunity()
        if not self.has_access(self.request.user, opportunity):
            log_denied_as_not_found()
            raise NotFound()
        return opportunity

    def handle_exception(self, exc):
        if isinstance(exc, WorkersNotFound):
            return Response({"usernames": exc.usernames, "error": exc.message}, status=status.HTTP_400_BAD_REQUEST)
        return super().handle_exception(exc)


class OpportunityAdminAPIView(RestrictedOpportunityAPIView):
    """Only for admins of an org with admin access to the opportunity (and ALL_ORG_ACCESS users), the same
    people the web pages' `opp_admin_access_required` lets in."""

    has_access = staticmethod(user_is_opportunity_admin)


class OpportunityPMAPIView(RestrictedOpportunityAPIView):
    """Only for program manager admins (and ALL_ORG_ACCESS users)."""

    has_access = staticmethod(user_is_opportunity_pm)


class PaymentUnitCreateView(OpportunityAPIView):
    def post(self, request, opportunity_id):
        opportunity = self.get_opportunity()
        serializer = PaymentUnitListCreateSerializer(
            data=request.data, context={"request": request, "opportunity": opportunity}
        )
        serializer.is_valid(raise_exception=True)
        payment_units = serializer.save()
        prefetch_related_objects(payment_units, "pay_rates")
        return Response(
            {"payment_units": PaymentUnitResponseSerializer(payment_units, many=True).data},
            status=status.HTTP_201_CREATED,
        )


class OpportunityActivateView(OpportunityAPIView):
    def post(self, request, opportunity_id):
        opportunity = self.get_opportunity()

        if not opportunity.is_setup_complete:
            return Response(
                {"non_field_errors": [_("Opportunity setup is not complete and cannot be activated.")]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if opportunity.active:
            return Response(
                {"non_field_errors": [_("Opportunity is already active.")]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if opportunity.has_ended:
            return Response(
                {"non_field_errors": [_("Opportunity has ended and cannot be activated.")]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if opportunity.shares_app_with_active_opportunity():
            return Response(
                {"non_field_errors": [_("Cannot reactivate opportunity with reused applications.")]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        opportunity.active = True
        opportunity.modified_by = request.user.email
        opportunity.save(update_fields=["active", "modified_by", "date_modified"])
        return Response(OpportunityActivateResponseSerializer(opportunity).data)


class InviteUsersView(OpportunityAPIView):
    def post(self, request, opportunity_id):
        opportunity = self.get_opportunity()
        serializer = UserInviteSerializer(data=request.data, context={"request": request, "opportunity": opportunity})
        serializer.is_valid(raise_exception=True)
        phone_numbers = serializer.validated_data["phone_numbers"]
        add_connect_users.delay(phone_numbers, opportunity.id)
        return Response(
            {"invited_count": len(phone_numbers), "message": _("User invitations are being processed")},
            status=status.HTTP_202_ACCEPTED,
        )


WORKER_USERNAMES_ERROR = inline_serializer(
    "WorkerUsernamesError",
    fields={
        "usernames": serializers.ListField(child=serializers.CharField()),
        "error": serializers.CharField(),
    },
)


def _worker_usernames_schema(request_serializer, description, success_status=status.HTTP_200_OK):
    """Schema for an endpoint that acts on a list of workers and answers with their usernames."""
    return extend_schema_view(
        post=extend_schema(
            description=description,
            request=request_serializer,
            responses={
                success_status: serializers.ListSerializer(child=serializers.CharField()),
                400: WORKER_USERNAMES_ERROR,
                404: None,
            },
        )
    )


class WorkerSuspensionView(OpportunityPMAPIView):
    def post(self, request, opportunity_id):
        opportunity = self.get_opportunity()
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        usernames = serializer.validated_data["usernames"]
        self.apply(opportunity, usernames, serializer.validated_data)
        return Response(usernames)

    def apply(self, opportunity, usernames, validated_data):
        raise NotImplementedError


@_worker_usernames_schema(
    WorkerSuspendSerializer, "Suspend workers on the opportunity. Fails with 400 if any username is not a worker."
)
class WorkerSuspendView(WorkerSuspensionView):
    serializer_class = WorkerSuspendSerializer

    def apply(self, opportunity, usernames, validated_data):
        suspend_workers(opportunity, usernames, validated_data["reason"])


@_worker_usernames_schema(
    WorkerUsernamesSerializer, "Lift the suspension of workers. Fails with 400 if any username is not a worker."
)
class WorkerUnsuspendView(WorkerSuspensionView):
    serializer_class = WorkerUsernamesSerializer

    def apply(self, opportunity, usernames, validated_data):
        unsuspend_workers(opportunity, usernames)


@_worker_usernames_schema(
    WorkerMessageSerializer,
    "Send a push notification to workers who accepted the opportunity. The message is sent in the background. "
    "Fails with 400 if any username is not such a worker.",
    success_status=status.HTTP_202_ACCEPTED,
)
class WorkerMessageView(OpportunityAdminAPIView):
    def post(self, request, opportunity_id):
        opportunity = self.get_opportunity()
        serializer = WorkerMessageSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        message_workers(opportunity, data["usernames"], data["title"], data["body"])
        return Response(data["usernames"], status=status.HTTP_202_ACCEPTED)

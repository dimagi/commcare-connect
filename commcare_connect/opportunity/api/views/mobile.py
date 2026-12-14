import datetime

import waffle
from django.db import transaction
from django.db.models import Prefetch, Q
from django.http import Http404
from django.utils.timezone import now
from rest_framework import viewsets
from rest_framework.generics import RetrieveAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from commcare_connect.flags.switch_names import API_UUID
from commcare_connect.opportunity.api.serializers.mobile import (
    CompletedWorkSerializer,
    DeliveryProgressSerializer,
    OpportunitySerializer,
    UserLearnProgressSerializer,
)
from commcare_connect.opportunity.models import (
    CompletedWork,
    Opportunity,
    OpportunityAccess,
    OpportunityClaim,
    OpportunityClaimLimit,
    Payment,
    PaymentUnit,
)
from commcare_connect.users.helpers import hq_user_error_response
from commcare_connect.users.models import User
from commcare_connect.utils.db import get_object_or_list_by_uuid_or_int
from commcare_connect.utils.error_codes import ErrorCodes


class OpportunityViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = OpportunitySerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        payment_units = PaymentUnit.objects.order_by("pk").prefetch_related("pay_rates")
        return Opportunity.objects.filter(opportunityaccess__user=self.request.user, archived=False).prefetch_related(
            Prefetch("paymentunit_set", queryset=payment_units)
        )


class UserLearnProgressView(RetrieveAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = UserLearnProgressSerializer

    def get_object(self):
        opportunity_access = get_object_or_list_by_uuid_or_int(
            queryset=OpportunityAccess.objects.filter(user=self.request.user),
            pk_or_pk_list=self.kwargs.get("pk"),
            uuid_field="opportunity__opportunity_id",
            int_field="opportunity_id",
        )
        return dict(
            completed_modules=opportunity_access.unique_completed_modules,
            assessments=opportunity_access.assessment_set.all(),
        )


class UserVisitViewSet(viewsets.GenericViewSet, viewsets.mixins.ListModelMixin):
    serializer_class = CompletedWorkSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return CompletedWork.objects.filter(
            opportunity_access__opportunity=self.kwargs.get("opportunity_id"),
            opportunity_access__user=self.request.user,
        )


class DeliveryProgressView(RetrieveAPIView):
    serializer_class = DeliveryProgressSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        return get_object_or_list_by_uuid_or_int(
            queryset=OpportunityAccess.objects.filter(user=self.request.user),
            pk_or_pk_list=self.kwargs.get("pk"),
            uuid_field="opportunity__opportunity_id",
            int_field="opportunity_id",
        )


class ClaimOpportunityView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, *args, **kwargs):
        # Lock the worker's access so repeated claims, such as a phone retrying after a timeout, run one at a time:
        # a learn-less retry makes the worker's HQ user, which two concurrent requests would both try to create.
        opportunity_access = get_object_or_list_by_uuid_or_int(
            queryset=OpportunityAccess.objects.filter(user=self.request.user).select_for_update(of=("self",)),
            pk_or_pk_list=kwargs.get("pk"),
            uuid_field="opportunity__opportunity_id",
            int_field="opportunity_id",
        )

        if OpportunityClaim.objects.filter(opportunity_access=opportunity_access).exists():
            return self._already_claimed(opportunity_access.opportunity)

        # Lock the opportunity so concurrent claims can't both pass the budget check before either
        # has saved its claim limits.
        opportunity = Opportunity.objects.select_for_update().get(pk=opportunity_access.opportunity_id)
        if opportunity.remaining_budget < opportunity.budget_per_user():
            return Response({"error_code": ErrorCodes.OPPORTUNITY_FULL}, status=400)
        if opportunity.end_date < datetime.date.today():
            return Response({"error_code": ErrorCodes.OPPORTUNITY_ENDED}, status=400)

        with transaction.atomic():
            claim, created = OpportunityClaim.objects.get_or_create(
                opportunity_access=opportunity_access,
                defaults={
                    "end_date": opportunity.end_date,
                },
            )

            if not created:
                return self._already_claimed(opportunity)

            OpportunityClaimLimit.create_claim_limits(opportunity, claim)
            if opportunity.learn_app_id is None:
                # Learn-less opportunities have no "Start learning" step, which is what accepts the invite.
                opportunity_access.accept_invite()
                opportunity_access.save(update_fields=["accepted"])

        if error_response := self._hq_user_error_response(opportunity):
            return error_response
        return Response(status=201)

    def _already_claimed(self, opportunity):
        # On a learn-less opportunity the claim is the only call that makes the worker's HQ user, so a retry after
        # HQ failed has to try again. Learn opportunities made it at "Start learning".
        if opportunity.learn_app_id is None and (error_response := self._hq_user_error_response(opportunity)):
            return error_response
        return Response({"error_code": ErrorCodes.OPPORTUNITY_ALREADY_CLAIMED}, status=200)

    def _hq_user_error_response(self, opportunity):
        return hq_user_error_response(self.request.user, opportunity.deliver_app.cc_domain, opportunity)


def confirm_payments(request, user: User, payments_data: list):
    if not payments_data or not isinstance(payments_data, list):
        return Response(status=400)

    payment_map = {}

    for item in payments_data:
        payment_id = item.get("id")
        confirmed = item.get("confirmed")

        if payment_id is None:
            return Response(status=400)

        if confirmed and confirmed == "true":
            confirmed = True
        elif confirmed and confirmed == "false":
            confirmed = False
        else:
            return Response({"error_code": ErrorCodes.INVALID_FLAG}, status=400)

        payment_map[str(payment_id)] = confirmed

    payments = get_object_or_list_by_uuid_or_int(
        queryset=Payment.objects.filter(
            Q(organization__memberships__user=user) | Q(opportunity_access__user=user),
        ),
        pk_or_pk_list=list(payment_map.keys()),
        uuid_field="payment_id",
    )

    if len(payments) != len(payment_map):
        raise Http404

    lookup_keys = list(payment_map.keys())
    use_int_pk = not waffle.switch_is_active(API_UUID) and all(val.isdigit() for val in lookup_keys)

    for payment in payments:
        payment_key = str(payment.pk) if use_int_pk else str(payment.payment_id)
        payment.confirmed = payment_map[payment_key]
        payment.confirmation_date = now()

    Payment.objects.bulk_update(payments, ["confirmed", "confirmation_date"])

    return Response(status=200)


class ConfirmPaymentView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, *args, **kwargs):
        payment_data = [{"id": kwargs.get("pk"), "confirmed": self.request.data.get("confirmed")}]
        return confirm_payments(self.request, self.request.user, payment_data)


class ConfirmPaymentsView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        return confirm_payments(request, request.user, request.data.get("payments", []))

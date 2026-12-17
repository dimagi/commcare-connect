from django.db import transaction
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers
from waffle import switch_is_active

from commcare_connect.flags.switch_names import OPTIONAL_DAILY_LIMIT
from commcare_connect.opportunity.models import (
    DeliverUnit,
    Opportunity,
    OpportunityClaim,
    OpportunityClaimLimit,
    PaymentUnit,
)


class PaymentUnitItemSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    description = serializers.CharField(required=False, default="")
    amount = serializers.IntegerField(min_value=0)
    org_amount = serializers.IntegerField(min_value=0, required=False)
    max_total = serializers.IntegerField(min_value=1)
    # Required, but null opts the payment unit out of a daily limit when OPTIONAL_DAILY_LIMIT is on
    max_daily = serializers.IntegerField(min_value=1, allow_null=True)
    # Without a required unit the payment unit never completes, and its visits have no limits
    required_deliver_units = serializers.ListField(child=serializers.IntegerField(), allow_empty=False)
    optional_deliver_units = serializers.ListField(child=serializers.IntegerField(), required=False, default=list)
    start_date = serializers.DateField(required=False, allow_null=True, default=None)
    end_date = serializers.DateField(required=False, allow_null=True, default=None)

    def validate_max_daily(self, value):
        if value is None and not switch_is_active(OPTIONAL_DAILY_LIMIT):
            raise serializers.ValidationError(_("This field may not be null."))
        return value

    def validate(self, data):
        opportunity = self.context["opportunity"]

        if data.get("org_amount") is None:
            raise serializers.ValidationError({"org_amount": _("org_amount is required.")})

        if data["start_date"] and data["end_date"] and data["end_date"] < data["start_date"]:
            raise serializers.ValidationError({"end_date": _("End date cannot be earlier than start date.")})
        opportunity.validate_payment_unit_dates(data["start_date"], data["end_date"])

        required = data.get("required_deliver_units", [])
        optional = data.get("optional_deliver_units", [])

        overlap = set(required) & set(optional)
        if overlap:
            raise serializers.ValidationError(
                {
                    "required_deliver_units": _("Deliver units cannot be both required and optional: {ids}").format(
                        ids=sorted(overlap)
                    )
                }
            )

        all_du_ids = set(required + optional)
        if all_du_ids:
            valid_ids = set(
                DeliverUnit.objects.assignable(opportunity).filter(id__in=all_du_ids).values_list("id", flat=True)
            )
            invalid = all_du_ids - valid_ids
            if invalid:
                raise serializers.ValidationError(
                    {
                        "required_deliver_units": _("Invalid or already-assigned deliver unit IDs: {ids}").format(
                            ids=sorted(invalid)
                        )
                    }
                )

        return data


class PaymentUnitListCreateSerializer(serializers.Serializer):
    payment_units = PaymentUnitItemSerializer(many=True, min_length=1)

    def validate(self, data):
        seen_du_ids = set()
        for item in data["payment_units"]:
            item_dus = set(item.get("required_deliver_units", []) + item.get("optional_deliver_units", []))
            overlap = seen_du_ids & item_dus
            if overlap:
                raise serializers.ValidationError(
                    {
                        "payment_units": _("Deliver units assigned to multiple payment units: {ids}").format(
                            ids=sorted(overlap)
                        )
                    }
                )
            seen_du_ids.update(item_dus)
        self._validate_budget_covers_claimants(data["payment_units"])
        return data

    def _validate_budget_covers_claimants(self, payment_units):
        opportunity = self.context["opportunity"]
        proposed_units = [
            PaymentUnit(max_total=pu["max_total"], amount=pu["amount"], org_amount=pu.get("org_amount") or 0)
            for pu in payment_units
        ]
        existing_units = opportunity.paymentunit_set.prefetch_related("pay_rates")
        opportunity.validate_budget_for_payment_units([*proposed_units, *existing_units])

    @transaction.atomic
    def create(self, validated_data):
        opportunity = self.context["opportunity"]
        created = []
        for pu_data in validated_data["payment_units"]:
            pu = PaymentUnit(
                opportunity=opportunity,
                name=pu_data["name"],
                description=pu_data.get("description", ""),
                amount=pu_data["amount"],
                org_amount=pu_data.get("org_amount", 0),
                max_total=pu_data["max_total"],
                max_daily=pu_data["max_daily"],
                start_date=pu_data.get("start_date"),
                end_date=pu_data.get("end_date"),
            )
            pu.pay_rate_created_by = self.context["request"].user.email
            pu.save()
            self._assign_deliver_units(pu_data.get("required_deliver_units", []), pu, optional=False)
            self._assign_deliver_units(pu_data.get("optional_deliver_units", []), pu, optional=True)
            created.append(pu)
        claims = OpportunityClaim.objects.filter(opportunity_access__opportunity=opportunity)
        for claim in claims:
            OpportunityClaimLimit.create_claim_limits(opportunity, claim)
        return created

    def _assign_deliver_units(self, deliver_unit_ids, payment_unit, optional):
        """Assign the opportunity's assignable deliver units to the given payment unit in a single query.

        Raises ValidationError if any of the requested deliver units are already
        assigned to another of the opportunity's payment units (re-checked here under
        transaction to protect against races between validate() and create()).
        """
        unique_ids = set(deliver_unit_ids)
        if not unique_ids:
            return
        updated = (
            DeliverUnit.objects.assignable(payment_unit.opportunity)
            .filter(id__in=unique_ids)
            .update(payment_unit=payment_unit, optional=optional)
        )
        if updated != len(unique_ids):
            raise serializers.ValidationError(
                {"required_deliver_units": _("One or more deliver units are already assigned to a payment unit.")}
            )


class PaymentUnitResponseSerializer(serializers.ModelSerializer):
    amount = serializers.IntegerField(source="current_flw_amount", read_only=True)
    org_amount = serializers.IntegerField(source="current_org_amount", read_only=True)
    required_deliver_units = serializers.SerializerMethodField()
    optional_deliver_units = serializers.SerializerMethodField()

    class Meta:
        model = PaymentUnit
        fields = [
            "id",
            "payment_unit_id",
            "name",
            "description",
            "amount",
            "org_amount",
            "max_total",
            "max_daily",
            "required_deliver_units",
            "optional_deliver_units",
            "start_date",
            "end_date",
        ]

    def get_required_deliver_units(self, obj):
        return list(obj.deliver_units.filter(optional=False).values_list("id", flat=True))

    def get_optional_deliver_units(self, obj):
        return list(obj.deliver_units.filter(optional=True).values_list("id", flat=True))


class OpportunityActivateResponseSerializer(serializers.ModelSerializer):
    class Meta:
        model = Opportunity
        fields = ["id", "opportunity_id", "name", "active"]


class UserInviteSerializer(serializers.Serializer):
    phone_numbers = serializers.ListField(child=serializers.CharField(), min_length=1)

    def validate(self, data):
        opportunity = self.context["opportunity"]
        if not opportunity.is_setup_complete:
            raise serializers.ValidationError(_("Please finish setting up the opportunity before inviting users."))
        if not opportunity.active:
            raise serializers.ValidationError(_("Opportunity must be active to invite users."))
        if opportunity.has_ended:
            raise serializers.ValidationError(_("Opportunity has ended."))
        return data


class WorkerUsernamesSerializer(serializers.Serializer):
    usernames = serializers.ListField(child=serializers.CharField(), min_length=1, max_length=100)

    def validate_usernames(self, usernames):
        return list(dict.fromkeys(usernames))


class WorkerSuspendSerializer(WorkerUsernamesSerializer):
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")


class WorkerMessageSerializer(WorkerUsernamesSerializer):
    title = serializers.CharField(
        required=False, allow_blank=True, default="", help_text="Blank means “Notification from Connect”."
    )
    body = serializers.CharField()

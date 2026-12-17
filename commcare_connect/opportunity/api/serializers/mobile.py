from operator import attrgetter

from django.db.models import Max, Q, Sum
from rest_framework import serializers

from commcare_connect.cache import quickcache
from commcare_connect.opportunity.models import (
    Assessment,
    AssignedTask,
    CommCareApp,
    CompletedModule,
    CompletedWork,
    CompletedWorkStatus,
    LearnModule,
    Opportunity,
    OpportunityAccess,
    OpportunityClaim,
    OpportunityClaimLimit,
    OpportunityVerificationFlags,
    Payment,
    PaymentUnit,
    UserVisit,
    VisitValidationStatus,
)


class LearnModuleSerializer(serializers.ModelSerializer):
    time_estimate_minutes = serializers.IntegerField(source="estimated_minutes", read_only=True)

    class Meta:
        model = LearnModule
        fields = ["slug", "name", "description", "time_estimate", "time_estimate_minutes", "id"]


class CommCareAppSerializer(serializers.ModelSerializer):
    organization = serializers.SlugRelatedField(read_only=True, slug_field="slug")
    learn_modules = LearnModuleSerializer(many=True)
    install_url = serializers.SerializerMethodField()
    passing_score = serializers.SerializerMethodField()

    class Meta:
        model = CommCareApp
        fields = [
            "cc_domain",
            "cc_app_id",
            "name",
            "description",
            "organization",
            "learn_modules",
            "passing_score",
            "install_url",
            "id",
        ]

    def get_install_url(self, obj):
        return f"{obj.hq_server.url}/a/{obj.cc_domain}/apps/download/{obj.cc_app_id}/media_profile.ccpr?latest=true"

    def get_passing_score(self, obj):
        if obj.passing_score is None:
            return -1
        return obj.passing_score


class PaymentUnitSerializer(serializers.ModelSerializer):
    amount = serializers.IntegerField(source="current_flw_amount", read_only=True)

    class Meta:
        model = PaymentUnit
        fields = ["id", "payment_unit_id", "name", "display_name", "max_total", "max_daily", "amount", "end_date"]


def _is_api_v2(context):
    return getattr(context.get("request"), "version", None) == "2.0"


class MobilePaymentUnitSerializer(PaymentUnitSerializer):
    max_daily = serializers.SerializerMethodField()

    def get_max_daily(self, obj):
        if obj.max_daily is not None or _is_api_v2(self.context):
            return obj.max_daily
        # Apps before API 2.0 can't parse a null max_daily and hide the whole opportunity.
        # A daily cap of max_total never triggers before the total limit
        return obj.max_total


class OpportunityClaimLimitSerializer(serializers.ModelSerializer):
    payment_unit_id = serializers.UUIDField(
        source="payment_unit.payment_unit_id",
        read_only=True,
    )

    class Meta:
        model = OpportunityClaimLimit
        fields = ["max_visits", "payment_unit", "payment_unit_id"]


class OpportunityClaimSerializer(serializers.ModelSerializer):
    max_payments = serializers.SerializerMethodField()
    payment_units = serializers.SerializerMethodField()

    class Meta:
        model = OpportunityClaim
        fields = ["max_payments", "end_date", "date_claimed", "payment_units", "id"]

    def get_max_payments(self, obj):
        # return 1 for old opportunities
        return obj.opportunityclaimlimit_set.aggregate(max_visits=Sum("max_visits")).get("max_visits", 0) or -1

    def get_payment_units(self, obj):
        return OpportunityClaimLimitSerializer(
            obj.opportunityclaimlimit_set.order_by("payment_unit_id"), many=True
        ).data


class OpportunityVerificationFlagsSerializer(serializers.ModelSerializer):
    class Meta:
        model = OpportunityVerificationFlags
        fields = ["form_submission_start", "form_submission_end"]


class OpportunitySerializer(serializers.ModelSerializer):
    organization = serializers.SlugRelatedField(read_only=True, slug_field="slug")
    learn_app = CommCareAppSerializer()
    deliver_app = CommCareAppSerializer()
    currency = serializers.CharField(source="currency_id", read_only=True)
    claim = serializers.SerializerMethodField()
    learn_progress = serializers.SerializerMethodField()
    deliver_progress = serializers.SerializerMethodField()
    max_visits_per_user = serializers.SerializerMethodField()
    daily_max_visits_per_user = serializers.SerializerMethodField()
    budget_per_visit = serializers.SerializerMethodField()
    budget_per_user = serializers.SerializerMethodField()
    payment_units = serializers.SerializerMethodField()
    is_user_suspended = serializers.SerializerMethodField()
    verification_flags = OpportunityVerificationFlagsSerializer(source="opportunityverificationflags", read_only=True)

    class Meta:
        model = Opportunity
        fields = [
            "id",
            "opportunity_id",
            "name",
            "description",
            "short_description",
            "date_created",
            "date_modified",
            "organization",
            "learn_app",
            "deliver_app",
            "start_date",
            "end_date",
            "max_visits_per_user",
            "daily_max_visits_per_user",
            "budget_per_visit",
            "total_budget",
            "claim",
            "learn_progress",
            "deliver_progress",
            "currency",
            "is_active",
            "budget_per_user",
            "payment_units",
            "is_user_suspended",
            "verification_flags",
        ]

    def get_claim(self, obj):
        opp_access = _get_opp_access(self.context.get("request").user, obj)
        claim = OpportunityClaim.objects.filter(opportunity_access=opp_access)
        if claim.exists():
            return OpportunityClaimSerializer(claim.first()).data
        return None

    def get_learn_progress(self, obj):
        opp_access = _get_opp_access(self.context.get("request").user, obj)
        total_modules = LearnModule.objects.filter(app=opp_access.opportunity.learn_app)
        completed_modules = opp_access.unique_completed_modules
        return {"total_modules": total_modules.count(), "completed_modules": completed_modules.count()}

    def get_deliver_progress(self, obj):
        opp_access = _get_opp_access(self.context.get("request").user, obj)
        return opp_access.visit_count

    def get_max_visits_per_user(self, obj):
        # return 1 for older opportunities
        return obj.max_visits_per_user or -1

    def get_daily_max_visits_per_user(self, obj):
        if _is_api_v2(self.context):
            return obj.daily_max_visits_per_user_v2 or -1
        return obj.daily_max_visits_per_user or -1

    def get_budget_per_visit(self, obj):
        return obj.flw_budget_per_visit or -1

    def get_budget_per_user(self, obj):
        return obj.budget_per_user(include_org_pay=False)

    def get_payment_units(self, obj):
        # OpportunityViewSet loads the units with their pay rates
        payment_units = sorted(obj.paymentunit_set.all(), key=attrgetter("pk"))
        return MobilePaymentUnitSerializer(payment_units, many=True, context=self.context).data

    def get_is_user_suspended(self, obj):
        opp_access = _get_opp_access(self.context.get("request").user, obj)
        return opp_access.suspended


@quickcache(vary_on=["user.pk", "opportunity.pk"], timeout=60 * 60)
def _get_opp_access(user, opportunity):
    return OpportunityAccess.objects.filter(user=user, opportunity=opportunity).first()


def remove_opportunity_access_cache(user, opportunity):
    return _get_opp_access.clear(user, opportunity)


class CompletedModuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = CompletedModule
        fields = ["module", "date", "duration", "id"]


class AssessmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Assessment
        fields = ["date", "score", "passing_score", "passed", "id"]


class UserLearnProgressSerializer(serializers.Serializer):
    completed_modules = serializers.SerializerMethodField()
    assessments = serializers.SerializerMethodField()

    def get_completed_modules(self, obj: dict):
        return CompletedModuleSerializer(obj.get("completed_modules"), many=True).data

    def get_assessments(self, obj: dict):
        return AssessmentSerializer(obj.get("assessments"), many=True).data


class UserVisitSerializer(serializers.ModelSerializer):
    deliver_unit_name = serializers.CharField(source="deliver_unit.name")
    deliver_unit_slug = serializers.CharField(source="deliver_unit.slug")

    class Meta:
        model = UserVisit
        fields = [
            "id",
            "user_visit_id",
            "status",
            "visit_date",
            "deliver_unit_name",
            "deliver_unit_slug",
            "entity_id",
            "entity_name",
            "reason",
        ]


# NOTE: this serializer is only required to avoid introducing breaking changes
# to the deliver progress API
class CompletedWorkSerializer(serializers.ModelSerializer):
    deliver_unit_name = serializers.CharField(source="payment_unit.name")
    deliver_unit_slug = serializers.CharField(source="payment_unit.pk")
    deliver_unit_slug_id = serializers.CharField(source="payment_unit.payment_unit_id")
    visit_date = serializers.SerializerMethodField()
    flags = serializers.SerializerMethodField()

    class Meta:
        model = CompletedWork
        fields = [
            "id",
            "status",
            "visit_date",
            "deliver_unit_name",
            "deliver_unit_slug",
            "deliver_unit_slug_id",
            "entity_id",
            "entity_name",
            "reason",
            "flags",
            "last_modified",
        ]

    def get_flags(self, obj):
        visits = obj.uservisit_set.exclude(status=VisitValidationStatus.approved).values_list("flag_reason", flat=True)
        flags = {}
        for visit in visits:
            if not visit:
                continue
            for slug, reason in visit.get("flags", []):
                flags[slug] = reason
        return flags

    def get_visit_date(self, obj):
        try:
            return obj.last_visit_date
        except AttributeError:
            return obj.completion_date


class PaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payment
        fields = ["id", "payment_id", "amount", "date_paid", "confirmed", "confirmation_date"]


class AssignedTaskSerializer(serializers.ModelSerializer):
    task_name = serializers.CharField(source="task_type.name")
    task_description = serializers.CharField(source="task_type.description")
    task_mode = serializers.CharField(source="task_type.mode")
    slug = serializers.CharField(source="task_type.slug")

    class Meta:
        model = AssignedTask
        fields = [
            "assigned_task_id",
            "task_name",
            "task_description",
            "task_mode",
            "slug",
            "status",
            "due_date",
            "date_created",
            "date_modified",
            "connect_channel_id",
        ]


class DeliveryProgressSerializer(serializers.Serializer):
    deliveries = serializers.SerializerMethodField()
    payments = serializers.SerializerMethodField()
    max_payments = serializers.SerializerMethodField()
    payment_accrued = serializers.IntegerField()
    end_date = serializers.SerializerMethodField()
    assigned_tasks = serializers.SerializerMethodField()

    def _get_claim(self, obj):
        # opportunityclaim is a reverse one-to-one: accessing it raises
        # RelatedObjectDoesNotExist when the access has not been claimed yet.
        # The mobile app can hit this endpoint before the claim exists, so
        # degrade gracefully instead of 500ing.
        try:
            return obj.opportunityclaim
        except OpportunityClaim.DoesNotExist:
            return None

    def get_end_date(self, obj):
        claim = self._get_claim(obj)
        return claim.end_date if claim is not None else None

    def get_max_payments(self, obj):
        claim = self._get_claim(obj)
        if claim is None:
            return -1
        return claim.opportunityclaimlimit_set.aggregate(max_visits=Sum("max_visits")).get("max_visits", 0) or -1

    def get_payments(self, obj):
        return PaymentSerializer(obj.payment_set.all(), many=True).data

    def get_deliveries(self, obj):
        completed_works = (
            CompletedWork.objects.filter(opportunity_access=obj)
            .exclude(status=CompletedWorkStatus.over_limit)
            .exclude(status=CompletedWorkStatus.incomplete)
            # Work moves to pending on its first visit, before every required and optional deliver unit
            # has one. Hide it until a full set is done or mobile shows it as pending indefinitely.
            # Rejected work stays visible so the worker sees the rejection.
            .filter(Q(saved_completed_count__gt=0) | Q(status=CompletedWorkStatus.rejected))
            .annotate(last_visit_date=Max("uservisit__visit_date"))
        )
        return CompletedWorkSerializer(completed_works, many=True).data

    def get_assigned_tasks(self, obj):
        assigned_tasks = (
            AssignedTask.objects.filter(opportunity_access=obj).select_related("task_type").order_by("due_date")
        )
        return AssignedTaskSerializer(assigned_tasks, many=True).data

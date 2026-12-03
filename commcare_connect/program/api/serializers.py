from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers
from waffle import flag_is_active, switch_is_active

from commcare_connect.commcarehq.models import HQServer
from commcare_connect.flags.flag_names import LEARN_LESS_OPPORTUNITIES
from commcare_connect.flags.switch_names import AUTOMATIC_VISIT_VERIFICATION
from commcare_connect.opportunity.forms import API_KEY_CANNOT_CREATE_MOBILE_WORKERS
from commcare_connect.opportunity.models import (
    CommCareApp,
    Country,
    Currency,
    DeliverUnit,
    DeliveryType,
    HQApiKey,
    LearnModule,
    Opportunity,
)
from commcare_connect.organization.models import Organization
from commcare_connect.program.models import Program, ProgramApplication, ProgramApplicationStatus
from commcare_connect.utils.commcarehq_api import (
    CommCareHQAccessDenied,
    CommCareHQAPIException,
    check_api_key_access,
    get_applications_for_user_by_domain,
    is_valid_hq_domain_name,
    mobile_workers_path,
)


class ProgramCreateSerializer(serializers.ModelSerializer):
    organization = serializers.SlugRelatedField(slug_field="slug", queryset=Organization.objects.all())
    delivery_type = serializers.SlugRelatedField(slug_field="slug", queryset=DeliveryType.objects.all())
    currency = serializers.SlugRelatedField(slug_field="code", queryset=Currency.objects.all())
    country = serializers.SlugRelatedField(slug_field="name", queryset=Country.objects.all())

    class Meta:
        model = Program
        fields = [
            "name",
            "description",
            "organization",
            "delivery_type",
            "budget",
            "currency",
            "country",
            "start_date",
            "end_date",
        ]

    def validate_organization(self, value):
        if not value.program_manager:
            raise serializers.ValidationError(_("Organization must be a program manager organization."))
        return value

    def validate(self, data):
        if data["end_date"] <= data["start_date"]:
            raise serializers.ValidationError({"end_date": _("End date must be after start date.")})
        return data

    def create(self, validated_data):
        user = self.context["request"].user
        return Program.objects.create(
            created_by=user.email,
            modified_by=user.email,
            **validated_data,
        )


class ProgramResponseSerializer(serializers.ModelSerializer):
    organization = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    delivery_type = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    currency = serializers.SlugRelatedField(slug_field="code", read_only=True)
    country = serializers.SlugRelatedField(slug_field="name", read_only=True)

    class Meta:
        model = Program
        fields = [
            "program_id",
            "name",
            "slug",
            "description",
            "organization",
            "delivery_type",
            "budget",
            "currency",
            "country",
            "start_date",
            "end_date",
        ]


class ProgramApplicationCreateSerializer(serializers.ModelSerializer):
    organization = serializers.SlugRelatedField(slug_field="slug", queryset=Organization.objects.all())

    class Meta:
        model = ProgramApplication
        fields = ["organization"]

    def validate_organization(self, value):
        program = self.context["program"]
        if ProgramApplication.objects.filter(program=program, organization=value).exists():
            raise serializers.ValidationError(_("Organization already has an application for this program."))
        return value

    def create(self, validated_data):
        user = self.context["request"].user
        return ProgramApplication.objects.create(
            program=self.context["program"],
            organization=validated_data["organization"],
            status=ProgramApplicationStatus.INVITED,
            created_by=user.email,
            modified_by=user.email,
        )


class ProgramApplicationResponseSerializer(serializers.ModelSerializer):
    program = serializers.UUIDField(source="program.program_id", read_only=True)
    organization = serializers.SlugRelatedField(slug_field="slug", read_only=True)

    class Meta:
        model = ProgramApplication
        fields = ["program_application_id", "program", "organization", "status"]


class CommCareAppInputSerializer(serializers.Serializer):
    hq_server_url = serializers.SlugRelatedField(slug_field="url", queryset=HQServer.objects.all(), source="hq_server")
    api_key = serializers.CharField(max_length=50)
    cc_domain = serializers.CharField(max_length=255)
    cc_app_id = serializers.CharField(max_length=50)

    def validate_cc_domain(self, value):
        if not is_valid_hq_domain_name(value):
            raise serializers.ValidationError(_("Enter an HQ project space name."))
        return value


class LearnAppInputSerializer(CommCareAppInputSerializer):
    description = serializers.CharField()
    passing_score = serializers.IntegerField(min_value=0, max_value=100)


class ProgramOpportunityCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    description = serializers.CharField()
    short_description = serializers.CharField(max_length=50)
    organization = serializers.SlugRelatedField(slug_field="slug", queryset=Organization.objects.all())
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    total_budget = serializers.IntegerField(min_value=1)
    is_test = serializers.BooleanField(required=False, default=True)
    # Left out or null, the opportunity has no Learn app. Only programs with the learn-less flag on may do that.
    learn_app = LearnAppInputSerializer(required=False, allow_null=True)
    deliver_app = CommCareAppInputSerializer()

    def validate_organization(self, value):
        program = self.context["program"]
        if not ProgramApplication.objects.filter(
            program=program,
            organization=value,
            status=ProgramApplicationStatus.ACCEPTED,
        ).exists():
            raise serializers.ValidationError(_("Organization must have an accepted application for this program."))
        return value

    def validate(self, data):
        program = self.context["program"]

        learn_data = data.get("learn_app")
        if learn_data is None:
            self._check_learn_less_allowed(data)
        elif learn_data["cc_app_id"] == data["deliver_app"]["cc_app_id"]:
            raise serializers.ValidationError(_("Learn app and deliver app must be different."))

        start_date = data["start_date"]
        end_date = data["end_date"]
        if start_date >= end_date:
            raise serializers.ValidationError({"end_date": _("End date must be after start date.")})
        if not (program.start_date <= start_date <= program.end_date):
            raise serializers.ValidationError(
                {"start_date": _("Start date must be within the program's start and end dates.")}
            )
        if not (program.start_date <= end_date <= program.end_date):
            raise serializers.ValidationError(
                {"end_date": _("End date must be within the program's start and end dates.")}
            )

        other_budgets = Opportunity.objects.filter(program=program).aggregate(total=Sum("total_budget"))["total"] or 0
        if other_budgets + data["total_budget"] > program.budget:
            raise serializers.ValidationError({"total_budget": _("Budget exceeds the program budget.")})

        return data

    def _check_learn_less_allowed(self, data):
        """Refuse a request without a Learn app unless the flag is on, with the error it got before the Learn app
        became optional."""
        # ProgramAPIView.get_program sets request.program and request.org, so the flag reaches both.
        if flag_is_active(self.context["request"], LEARN_LESS_OPPORTUNITIES):
            return
        error = "required" if "learn_app" not in data else "null"
        raise serializers.ValidationError({"learn_app": [self.fields["learn_app"].error_messages[error]]})

    def _resolve_api_key(self, user, hq_server, api_key_string):
        try:
            api_key, __ = HQApiKey.objects.get_or_create(
                user=user,
                hq_server=hq_server,
                api_key=api_key_string,
            )
            return api_key
        except IntegrityError:
            raise serializers.ValidationError({"api_key": _("This API key is already registered to another user.")})

    def _check_mobile_worker_access(self, api_key, domains, key_field):
        """Refuse a key that can't create mobile workers in the domains, as every new worker needs one.
        `key_field` is the app input the key came from, which the error is reported against."""
        domains = sorted(domains)
        errors = check_api_key_access(api_key, [mobile_workers_path(domain) for domain in domains])
        refused = [
            API_KEY_CANNOT_CREATE_MOBILE_WORKERS.format(domain=domain)
            for domain, error in zip(domains, errors)
            if isinstance(error, CommCareHQAccessDenied)
        ]
        if refused:
            raise serializers.ValidationError({key_field: {"api_key": refused}})
        if any(errors):
            raise serializers.ValidationError(
                {"non_field_errors": [_("Could not reach CommCare HQ to check the API key.")]}
            )

    def _get_hq_app_name(self, api_key, domain, cc_app_id):
        """Fetch the app name from HQ. Results cached per (api_key, domain) to avoid duplicate calls."""
        if not hasattr(self, "_apps_cache"):
            self._apps_cache = {}
        cache_key = (api_key.pk, domain)
        if cache_key not in self._apps_cache:
            try:
                self._apps_cache[cache_key] = get_applications_for_user_by_domain(api_key, domain)
            except CommCareHQAPIException:
                raise serializers.ValidationError({"non_field_errors": [_("Failed to fetch apps from CommCare HQ.")]})
        for app in self._apps_cache[cache_key]:
            if app["id"] == cc_app_id:
                return app["name"]
        raise serializers.ValidationError(
            {
                "non_field_errors": [
                    _("App '{cc_app_id}' not found in domain '{domain}'.").format(cc_app_id=cc_app_id, domain=domain)
                ]
            }
        )

    @transaction.atomic
    def create(self, validated_data):
        user = self.context["request"].user
        program = self.context["program"]
        organization = validated_data["organization"]
        learn_data = validated_data.get("learn_app")
        deliver_data = validated_data["deliver_app"]

        learn_api_key = (
            self._resolve_api_key(user, learn_data["hq_server"], learn_data["api_key"]) if learn_data else None
        )
        deliver_api_key = self._resolve_api_key(user, deliver_data["hq_server"], deliver_data["api_key"])

        # The opportunity keeps one key and server: the Learn app's, or the Deliver app's when there is no Learn app.
        # It creates every worker's mobile worker with that key in both domains.
        key_field, key_data, api_key = (
            ("learn_app", learn_data, learn_api_key) if learn_data else ("deliver_app", deliver_data, deliver_api_key)
        )
        domains = {app_data["cc_domain"] for app_data in (learn_data, deliver_data) if app_data}
        self._check_mobile_worker_access(api_key, domains, key_field)

        learn_app = None
        if learn_data:
            learn_app = self._get_or_create_app(
                organization,
                learn_data,
                learn_api_key,
                description=learn_data["description"],
                passing_score=learn_data["passing_score"],
            )
        deliver_app = self._get_or_create_app(organization, deliver_data, deliver_api_key, description="")

        opportunity = Opportunity.objects.create(
            name=validated_data["name"],
            description=validated_data["description"],
            short_description=validated_data["short_description"],
            organization=organization,
            program=program,
            learn_app=learn_app,
            deliver_app=deliver_app,
            start_date=validated_data["start_date"],
            end_date=validated_data["end_date"],
            total_budget=validated_data["total_budget"],
            is_test=validated_data["is_test"],
            currency=program.currency,
            country=program.country,
            delivery_type=program.delivery_type,
            api_key=api_key,
            hq_server=key_data["hq_server"],
            active=False,
            automatic_visit_verification=switch_is_active(AUTOMATIC_VISIT_VERIFICATION),
            created_by=user.email,
            modified_by=user.email,
        )
        return opportunity

    def _get_or_create_app(self, organization, app_data, api_key, **defaults):
        """The organization's record of the HQ app, created with its HQ name and `defaults` if it has none."""
        user = self.context["request"].user
        app_name = self._get_hq_app_name(api_key, app_data["cc_domain"], app_data["cc_app_id"])
        app, __ = CommCareApp.objects.get_or_create(
            cc_app_id=app_data["cc_app_id"],
            cc_domain=app_data["cc_domain"],
            organization=organization,
            hq_server=app_data["hq_server"],
            defaults={"name": app_name, "created_by": user.email, "modified_by": user.email, **defaults},
        )
        return app


class DeliverUnitResponseSerializer(serializers.ModelSerializer):
    class Meta:
        model = DeliverUnit
        fields = ["id", "slug", "name"]


class LearnModuleResponseSerializer(serializers.ModelSerializer):
    time_estimate_minutes = serializers.IntegerField(source="estimated_minutes", read_only=True)

    class Meta:
        model = LearnModule
        fields = ["id", "slug", "name", "description", "time_estimate", "time_estimate_minutes"]


class ProgramOpportunityResponseSerializer(serializers.ModelSerializer):
    organization = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    program_id = serializers.UUIDField(source="program.program_id", read_only=True)
    learn_app = serializers.SerializerMethodField()
    deliver_app = serializers.SerializerMethodField()
    currency = serializers.SlugRelatedField(slug_field="code", read_only=True)
    country = serializers.SlugRelatedField(slug_field="name", read_only=True)
    # Opportunity.managed was dropped once every opportunity belonged to a program. Kept as a
    # constant so existing API clients that read it don't break; remove in a later API version.
    managed = serializers.SerializerMethodField()

    class Meta:
        model = Opportunity
        fields = [
            "id",
            "opportunity_id",
            "name",
            "description",
            "short_description",
            "organization",
            "managed",
            "program_id",
            "start_date",
            "end_date",
            "total_budget",
            "is_test",
            "learn_app",
            "deliver_app",
            "currency",
            "country",
            "active",
        ]

    def get_managed(self, obj):
        return True

    def get_learn_app(self, obj):
        app = obj.learn_app
        if app is None:
            return None
        return {
            "cc_domain": app.cc_domain,
            "cc_app_id": app.cc_app_id,
            "name": app.name,
            "learn_modules": LearnModuleResponseSerializer(LearnModule.objects.filter(app=app), many=True).data,
        }

    def get_deliver_app(self, obj):
        app = obj.deliver_app
        return {
            "cc_domain": app.cc_domain,
            "cc_app_id": app.cc_app_id,
            "name": app.name,
            "deliver_units": DeliverUnitResponseSerializer(DeliverUnit.objects.for_opportunity(obj), many=True).data,
        }

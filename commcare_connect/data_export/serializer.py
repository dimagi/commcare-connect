import json

from django.contrib.gis.geos import GEOSException, GEOSGeometry
from django.db import IntegrityError
from django.utils.timezone import localdate
from django.utils.translation import gettext_lazy as _
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from commcare_connect.audit.models import AuditReport, AuditReportEntry
from commcare_connect.commcarehq.api import bulk_create_or_update_cases_by_work_areas
from commcare_connect.data_export.const import ATTACHMENT_FIELDS, OPPORTUNITY_ACCESS_CHECK_MAX_IDS
from commcare_connect.microplanning.helpers import unassign_work_areas_for_opportunity
from commcare_connect.microplanning.models import SRID, ImplementationArea, WorkArea, WorkAreaGroup, WorkAreaStatus
from commcare_connect.microplanning.services import prepare_work_area_assignments, save_work_area_assignments
from commcare_connect.microplanning.tasks import parse_lon_lat_centroid
from commcare_connect.opportunity.api.serializers.mobile import (
    CommCareAppSerializer,
    OpportunityClaimLimitSerializer,
    OpportunityVerificationFlagsSerializer,
    PaymentUnitSerializer,
)
from commcare_connect.opportunity.models import (
    Assessment,
    AssignedTask,
    CompletedModule,
    CompletedWork,
    LabsRecord,
    Opportunity,
    OpportunityAccess,
    OpportunityClaimLimit,
    Payment,
    PaymentInvoice,
    TaskType,
    TaskTypeModeChoices,
    UserVisit,
)
from commcare_connect.organization.models import Contact, Organization, OrganizationMerge
from commcare_connect.program.models import Program
from commcare_connect.utils.ocs_api import user_has_connected_ocs


class LonLatPointField(serializers.Field):
    default_error_messages = {"invalid": "Centroid must be in 'lon lat' format."}

    def to_internal_value(self, data):
        try:
            return parse_lon_lat_centroid(data)
        except (GEOSException, ValueError, TypeError, AttributeError):
            self.fail("invalid")

    def to_representation(self, value):
        return f"{value.x} {value.y}"


class WKTPolygonField(serializers.Field):
    default_error_messages = {
        "invalid": "Invalid WKT.",
        "wrong_type": "Expected a WKT Polygon.",
    }

    def to_internal_value(self, data):
        try:
            geom = GEOSGeometry(data, srid=SRID)
        except (GEOSException, ValueError, TypeError):
            self.fail("invalid")

        if geom.geom_type != "Polygon":
            self.fail("wrong_type")

        return geom

    def to_representation(self, value):
        return value.wkt


class OpportunityDataExportSerializer(serializers.ModelSerializer):
    organization = serializers.SlugRelatedField(read_only=True, slug_field="slug")
    supervising_organization = serializers.SlugRelatedField(read_only=True, slug_field="slug")
    program = serializers.SerializerMethodField()
    visit_count = serializers.SerializerMethodField()

    class Meta:
        model = Opportunity
        fields = [
            "id",
            "name",
            "date_created",
            "organization",
            "supervising_organization",
            "end_date",
            "is_active",
            "is_test",
            "program",
            "visit_count",
        ]

    def get_program(self, obj) -> int:
        return obj.program_id

    def get_visit_count(self, obj) -> int:
        return getattr(obj, "visit_count", 0)


class OpportunityAccessCheckSerializer(serializers.Serializer):
    opportunity_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        min_length=1,
        max_length=OPPORTUNITY_ACCESS_CHECK_MAX_IDS,
    )


class OrganizationDataExportSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organization
        fields = ["id", "slug", "name", "funder"]


class ProgramDataExportSerializer(serializers.ModelSerializer):
    organization = serializers.SlugRelatedField(read_only=True, slug_field="slug")
    funder = serializers.SlugRelatedField(read_only=True, slug_field="slug")
    watchers = serializers.SlugRelatedField(read_only=True, slug_field="slug", many=True)
    delivery_type = serializers.SlugRelatedField(read_only=True, slug_field="slug")
    currency = serializers.CharField(source="currency_id", read_only=True)

    class Meta:
        model = Program
        fields = ["id", "name", "delivery_type", "currency", "organization", "funder", "watchers"]


class OpportunityUserDataSerializer(serializers.Serializer):
    username = serializers.CharField()
    name = serializers.CharField()
    phone = serializers.CharField()
    date_learn_started = serializers.DateTimeField()
    user_invite_status = serializers.CharField()
    payment_accrued = serializers.IntegerField()
    suspended = serializers.BooleanField()
    suspension_date = serializers.DateTimeField()
    suspension_reason = serializers.CharField()
    invited_date = serializers.DateTimeField()
    completed_learn_date = serializers.DateTimeField()
    last_active = serializers.DateTimeField()
    date_claimed = serializers.DateField()
    claim_limits = serializers.SerializerMethodField()

    @extend_schema_field(OpportunityClaimLimitSerializer.many_init())
    def get_claim_limits(self, obj):
        claim_limits = OpportunityClaimLimit.objects.filter(opportunity_claim__opportunity_access=obj)
        data = OpportunityClaimLimitSerializer(claim_limits, many=True).data
        return [dict(row) for row in data]


class UserVisitDataSerializer(serializers.ModelSerializer):
    username = serializers.SerializerMethodField()
    user_id = serializers.UUIDField(source="user.user_id")

    class Meta:
        model = UserVisit
        fields = [
            "id",
            "opportunity_id",
            "username",
            "user_id",
            "user_visit_id",
            "deliver_unit",
            "entity_id",
            "entity_name",
            "visit_date",
            "status",
            "reason",
            "location",
            "flagged",
            "flag_reason",
            "form_json",
            "completed_work",
            "status_modified_date",
            "review_status",
            "review_created_on",
            "justification",
            "date_created",
            "completed_work_id",
            "deliver_unit_id",
        ]

    def get_username(self, obj) -> str:
        return obj.username


class UserVisitDataWithAttachmentsSerializer(UserVisitDataSerializer):
    """Visit rows plus the attachment lists the caller asked for.

    ``include`` names which of ``ATTACHMENT_FIELDS`` to keep; the rest are dropped, so a
    caller only pays for — and a CSV header only carries — the attachments requested.
    Both fields read a prefetched list when the view supplied one (see
    ``UserVisitDataView``), falling back to a per-row query otherwise.
    """

    images = serializers.SerializerMethodField()
    audio = serializers.SerializerMethodField()

    class Meta(UserVisitDataSerializer.Meta):
        fields = UserVisitDataSerializer.Meta.fields + list(ATTACHMENT_FIELDS)

    def __init__(self, *args, include=ATTACHMENT_FIELDS, **kwargs):
        super().__init__(*args, **kwargs)
        for field in ATTACHMENT_FIELDS:
            if field not in include:
                self.fields.pop(field)

    def get_images(self, obj):
        blobs = getattr(obj, "_prefetched_images", None)
        if blobs is None:
            blobs = obj.images
        return [{"blob_id": b.blob_id, "name": b.name, "parent_id": b.parent_id} for b in blobs]

    def get_audio(self, obj):
        # Only AudioAttachment rows, which is where audio has landed since migration 0136.
        # Audio received before that is still a BlobMeta row with an audio/* content type and
        # carries no transcript or translation; it is deliberately not listed here, though the
        # attachment endpoint will still serve it by blob_id.
        attachments = getattr(obj, "_prefetched_audio", None)
        if attachments is None:
            attachments = obj.audio
        return [
            {
                "blob_id": a.blob_id,
                "name": a.name,
                "content_type": a.content_type,
                "transcript": a.transcript,
                "translation": a.translation,
            }
            for a in attachments
        ]


class CompletedWorkDataSerializer(serializers.ModelSerializer):
    username = serializers.SerializerMethodField()
    opportunity_id = serializers.SerializerMethodField()

    class Meta:
        model = CompletedWork
        fields = [
            "username",
            "opportunity_id",
            "payment_unit_id",
            "status",
            "last_modified",
            "entity_id",
            "entity_name",
            "reason",
            "status_modified_date",
            "payment_date",
            "date_created",
            "saved_completed_count",
            "saved_approved_count",
            "saved_payment_accrued",
            "saved_payment_accrued_usd",
            "saved_org_payment_accrued",
            "saved_org_payment_accrued_usd",
        ]

    def get_username(self, obj) -> str:
        return obj.username

    def get_opportunity_id(self, obj) -> int:
        return obj.opportunity_id


class PaymentDataSerializer(serializers.ModelSerializer):
    username = serializers.SerializerMethodField()
    opportunity_id = serializers.SerializerMethodField()
    organization = serializers.SlugRelatedField(read_only=True, slug_field="slug")

    class Meta:
        model = Payment
        fields = [
            "username",
            "opportunity_id",
            "created_at",
            "amount",
            "amount_usd",
            "date_paid",
            "payment_unit",
            "confirmed",
            "confirmation_date",
            "organization",
            "invoice_id",
            "payment_method",
            "payment_operator",
        ]

    def get_username(self, obj) -> str:
        return obj.username

    def get_opportunity_id(self, obj) -> int:
        return obj.opportunity_id


class InvoiceDataSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentInvoice
        fields = [
            "opportunity_id",
            "amount",
            "amount_usd",
            "date",
            "invoice_number",
            "service_delivery",
            "exchange_rate",
        ]


class InvoiceLineItemSerializer(serializers.Serializer):
    """One row of an invoice's line items, as the invoice review page shows them."""

    month = serializers.DateField()
    payment_unit_id = serializers.UUIDField()
    payment_unit_name = serializers.CharField()
    number_approved = serializers.IntegerField()
    late_delta_units = serializers.IntegerField()
    flw_amount_local = serializers.DecimalField(source="flw_pay.local", max_digits=15, decimal_places=2)
    flw_amount_usd = serializers.DecimalField(source="flw_pay.usd", max_digits=15, decimal_places=2)
    org_amount_local = serializers.DecimalField(source="org_pay.local", max_digits=15, decimal_places=2)
    org_amount_usd = serializers.DecimalField(source="org_pay.usd", max_digits=15, decimal_places=2)
    total_amount_local = serializers.DecimalField(source="total_pay.local", max_digits=15, decimal_places=2)
    total_amount_usd = serializers.DecimalField(source="total_pay.usd", max_digits=15, decimal_places=2)
    # The rate itself. Named `exchange_rate_value` to match the invoice, whose `exchange_rate` is an id.
    exchange_rate_value = serializers.DecimalField(source="exchange_rate", max_digits=10, decimal_places=6)


class InvoiceDataV2Serializer(InvoiceDataSerializer):
    """v2 adds the invoice's id, status and period, and the rate itself. The v1 CSV stays as it was."""

    invoice_id = serializers.UUIDField(source="payment_invoice_id", read_only=True)
    # `exchange_rate` is the ExchangeRate's id, kept as in v1; this is the rate itself.
    exchange_rate_value = serializers.DecimalField(
        source="exchange_rate.rate", max_digits=10, decimal_places=6, read_only=True, allow_null=True
    )

    class Meta(InvoiceDataSerializer.Meta):
        fields = InvoiceDataSerializer.Meta.fields + [
            "invoice_id",
            "status",
            "start_date",
            "end_date",
            "exchange_rate_value",
        ]


class InvoiceDetailSerializer(InvoiceDataV2Serializer):
    """One invoice with its line items, the rows the invoice review page shows. Line items are read
    from the `line_items` the view attaches to the invoice."""

    line_items = InvoiceLineItemSerializer(many=True, read_only=True)

    class Meta(InvoiceDataV2Serializer.Meta):
        fields = InvoiceDataV2Serializer.Meta.fields + ["line_items"]


class AssessmentDataSerializer(serializers.ModelSerializer):
    username = serializers.SerializerMethodField()

    class Meta:
        model = Assessment
        fields = ["username", "app", "opportunity_id", "date", "score", "passing_score", "passed"]

    def get_username(self, obj) -> str:
        return obj.username


class LabsRecordDataSerializer(serializers.ModelSerializer):
    username = serializers.SerializerMethodField()

    class Meta:
        model = LabsRecord
        fields = [
            "id",
            "username",
            "experiment",
            "opportunity_id",
            "organization_id",
            "program_id",
            "labs_record_id",
            "type",
            "data",
            "public",
        ]

    def get_username(self, obj) -> str:
        return obj.user.username if obj.user else None


class CompletedModuleDataSerializer(serializers.ModelSerializer):
    username = serializers.SerializerMethodField()

    class Meta:
        model = CompletedModule
        fields = ["username", "module", "opportunity_id", "date", "duration"]

    def get_username(self, obj) -> str:
        return obj.username


class OpportunitySerializer(serializers.ModelSerializer):
    organization = serializers.SlugRelatedField(read_only=True, slug_field="slug")
    currency = serializers.CharField(source="currency_id", read_only=True)
    learn_app = CommCareAppSerializer(allow_null=True)  # null for a learn-less opportunity
    deliver_app = CommCareAppSerializer()
    payment_units = PaymentUnitSerializer(source="paymentunit_set", many=True)
    verification_flags = OpportunityVerificationFlagsSerializer(source="opportunityverificationflags", read_only=True)
    budget_per_user = serializers.SerializerMethodField()
    budget_per_visit = serializers.IntegerField(source="flw_budget_per_visit", read_only=True)

    class Meta:
        model = Opportunity
        fields = [
            "id",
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
            "budget_per_user",
            "budget_per_visit",
            "total_budget",
            "currency",
            "is_active",
            "payment_units",
            "verification_flags",
        ]

    def get_budget_per_user(self, obj) -> int:
        return obj.budget_per_user(include_org_pay=False)


class TaskTypeDataSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaskType
        fields = [
            "id",
            "task_type_id",
            "name",
            "slug",
            "description",
            "unit_name",
            "case_property",
            "is_active",
            "archived",
            "duration",
            "mode",
        ]


class AssignedTaskDataSerializer(serializers.ModelSerializer):
    task_type_name = serializers.CharField(source="task_type.name", read_only=True)
    username = serializers.CharField(source="opportunity_access.user.username", read_only=True)

    class Meta:
        model = AssignedTask
        fields = [
            "id",
            "assigned_task_id",
            "task_type",
            "task_type_name",
            "username",
            "completed_at",
            "duration",
            "status",
            "due_date",
            "date_created",
        ]


class AssignedTaskCreateSerializer(serializers.Serializer):
    """Assigns a task to a worker. Applies the same rules as ``CreateTaskForm``."""

    task_type_id = serializers.UUIDField(source="task_type")
    username = serializers.CharField(source="opportunity_access")
    due_date = serializers.DateField()

    def validate_task_type_id(self, value):
        opportunity = self.context["view"].opportunity
        try:
            return TaskType.objects.get(task_type_id=value, app=opportunity.deliver_app, is_active=True)
        except TaskType.DoesNotExist:
            raise serializers.ValidationError(_("No active task type with this ID exists for this opportunity."))

    def validate_username(self, value):
        opportunity = self.context["view"].opportunity
        try:
            return OpportunityAccess.objects.select_related("user").get(
                opportunity=opportunity, user__username=value, accepted=True, suspended=False
            )
        except OpportunityAccess.DoesNotExist:
            raise serializers.ValidationError(_("No active worker with this username exists on this opportunity."))

    def validate_due_date(self, value):
        if value < localdate():
            raise serializers.ValidationError(_("The due date cannot be in the past."))
        return value

    def validate(self, attrs):
        task_type = attrs["task_type"]
        user = self.context["request"].user
        if task_type.mode == TaskTypeModeChoices.OCS and not user_has_connected_ocs(user):
            raise serializers.ValidationError(
                {"task_type_id": _("Connect your Open Chat Studio account in Connect to assign OCS tasks.")}
            )
        return attrs

    def create(self, validated_data):
        return AssignedTask.assign(**validated_data, assigned_by=self.context["request"].user)


class WorkAreaGroupDataSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkAreaGroup
        fields = ["id", "name", "ward", "opportunity"]


class GeoCentroidBoundarySerializer(serializers.ModelSerializer):
    centroid = serializers.SerializerMethodField()
    boundary = serializers.SerializerMethodField()

    def get_centroid(self, obj) -> dict:
        return json.loads(obj.centroid.geojson)

    def get_boundary(self, obj) -> dict:
        return json.loads(obj.boundary.geojson)


class WorkAreaDataSerializer(GeoCentroidBoundarySerializer):
    work_area_group_name = serializers.SerializerMethodField()
    username = serializers.CharField(source="opportunity_access.user.username", read_only=True, default=None)

    class Meta:
        model = WorkArea
        fields = [
            "id",
            "slug",
            "ward",
            "status",
            "building_count",
            "expected_visit_count",
            "case_id",
            "case_properties",
            "work_area_group",
            "work_area_group_name",
            "username",
            "centroid",
            "boundary",
        ]

    def get_work_area_group_name(self, obj) -> str | None:
        if obj.work_area_group_id is None:
            return None
        return obj.work_area_group.name


class ImplementationAreaDataSerializer(GeoCentroidBoundarySerializer):
    class Meta:
        model = ImplementationArea
        fields = ["id", "name", "centroid", "boundary"]


class OrganizationExportSerializer(serializers.ModelSerializer):
    countries = serializers.SlugRelatedField(many=True, read_only=True, slug_field="code")
    primary_sectors = serializers.SlugRelatedField(many=True, read_only=True, slug_field="slug")

    class Meta:
        model = Organization
        fields = [
            "id",
            "slug",
            "name",
            "short_name",
            "is_test",
            "program_manager",
            "funder",
            "verified",
            "status",
            "has_used_connect",
            "year_of_establishment",
            "team_size",
            "flws_managed",
            "countries",
            "regions",
            "primary_sectors",
            "website",
            "office_address",
            "contact_emails",
            "eoi_links",
            "notes",
            "latest_msa_link",
            "latest_work_order_link",
            "date_created",
            "date_modified",
        ]


class OrganizationMergeExportSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrganizationMerge
        fields = ["id", "source_id", "source_slug", "source_name", "target_id", "target_slug", "merged_at"]


class ContactExportSerializer(serializers.ModelSerializer):
    organization_id = serializers.IntegerField(read_only=True)
    organization = serializers.SlugRelatedField(read_only=True, slug_field="slug")

    class Meta:
        model = Contact
        fields = [
            "id",
            "contact_id",
            "organization_id",
            "organization",
            "name",
            "title",
            "email",
            "phone",
            "is_main_poc",
            "notes",
            "is_archived",
            "date_created",
            "date_modified",
        ]


class LLOEntityDataSerializer(serializers.ModelSerializer):
    """Exports the organization profile that used to be modelled as a separate LLO entity."""

    countries = serializers.SlugRelatedField(many=True, read_only=True, slug_field="code")
    primary_sectors = serializers.SlugRelatedField(many=True, read_only=True, slug_field="slug")
    members = serializers.SlugRelatedField(many=True, read_only=True, slug_field="email")

    class Meta:
        model = Organization
        fields = [
            "id",
            "name",
            "short_name",
            "has_used_connect",
            "year_of_establishment",
            "team_size",
            "flws_managed",
            "countries",
            "regions",
            "primary_sectors",
            "website",
            "office_address",
            "contact_emails",
            "eoi_links",
            "notes",
            "verified",
            "members",
        ]


class AuditReportDataSerializer(serializers.ModelSerializer):
    completed_by_username = serializers.CharField(source="completed_by.username", read_only=True, default=None)

    class Meta:
        model = AuditReport
        fields = [
            "id",
            "audit_report_id",
            "opportunity",
            "period_start",
            "period_end",
            "status",
            "completed_by_username",
            "completed_date",
            "date_created",
            "date_modified",
        ]


class AuditReportEntryDataSerializer(serializers.ModelSerializer):
    audit_report_uuid = serializers.UUIDField(source="audit_report.audit_report_id", read_only=True)
    username = serializers.CharField(source="opportunity_access.user.username", read_only=True)

    class Meta:
        model = AuditReportEntry
        fields = [
            "id",
            "audit_report_entry_id",
            "audit_report",
            "audit_report_uuid",
            "opportunity_access",
            "username",
            "results",
            "flagged",
            "reviewed",
            "review_action",
            "date_created",
            "date_modified",
        ]


class WorkAreaGroupWriteSerializer(serializers.ModelSerializer):
    # Derived from member WorkAreas' boundaries via update_centroid() — never client-writable,
    # exposed here read-only so the response reflects the current computed value.
    centroid = LonLatPointField(read_only=True)

    class Meta:
        model = WorkAreaGroup
        fields = ["name", "ward", "centroid"]

    def validate_name(self, value):
        opportunity = self.context["view"].opportunity
        qs = WorkAreaGroup.objects.filter(opportunity=opportunity, name=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(_("A work area group with this name already exists."))
        return value

    def create(self, validated_data):
        try:
            return WorkAreaGroup.objects.create(opportunity=self.context["view"].opportunity, **validated_data)
        except IntegrityError:
            raise serializers.ValidationError({"name": _("A work area group with this name already exists.")})


class WorkAreaBulkUpdateListSerializer(serializers.ListSerializer):
    def validate(self, attrs):
        ids = [item["id"].id for item in attrs]
        duplicates = sorted({wa_id for wa_id in ids if ids.count(wa_id) > 1})
        if duplicates:
            raise serializers.ValidationError(_("Duplicate work area IDs in request: %(ids)s") % {"ids": duplicates})
        return attrs

    def create(self, validated_data):
        opportunity = self.context["view"].opportunity
        user = self.context["request"].user

        # Lock every area in the request, in id order, before anything else. Locking only the
        # areas being assigned would let two requests that edit each other's areas deadlock.
        ids = [item["id"].id for item in validated_data]
        locked = WorkArea.objects.filter(opportunity=opportunity).select_for_update().order_by("pk").in_bulk(ids)

        plan = prepare_work_area_assignments(
            opportunity,
            {item["id"].id: item["opportunity_access"] for item in validated_data if item.get("opportunity_access")},
        )

        instances = []
        touched_fields = set()
        needs_visit_status_update = []
        needs_hq_resync = []
        to_unassign = []
        recompute_group_ids = set()

        for item in validated_data:
            item = item.copy()
            instance = item.pop("id")
            instance = plan.work_areas.get(instance.id) or locked.get(instance.id, instance)
            has_access_key = "opportunity_access" in item
            access = item.pop("opportunity_access", None)
            old_group_id = instance.work_area_group_id

            for field, value in item.items():
                setattr(instance, field, value)
                touched_fields.add(field)

            if "expected_visit_count" in item:
                needs_visit_status_update.append(instance)

            if "boundary" in item and instance.work_area_group_id is not None:
                # Group centroid is derived from member WorkAreas' boundaries, so an edit here
                # needs a recompute even without a group change.
                recompute_group_ids.add(instance.work_area_group_id)

            if instance.work_area_group_id != old_group_id:
                recompute_group_ids.update({instance.work_area_group_id, old_group_id})

            # An area whose worker changes goes to HQ, edits included, when the assignment is saved.
            # If its HQ chunk fails, its edits stay saved here but don't reach HQ.
            worker_changes = instance.id in plan.previous
            if has_access_key and access is None:
                # Explicit `opportunity_access: null` — unassign rather than silently ignore.
                to_unassign.append(instance)
            elif item and instance.opportunity_access_id and not worker_changes:
                # Includes an area sent with the worker it already has: only its edits go to HQ.
                needs_hq_resync.append(instance)

            instances.append(instance)

        if touched_fields:
            # Must run before the group-centroid recompute below: update_centroid() re-reads
            # member WorkAreas' boundaries from the DB, so it needs this write already committed.
            WorkArea.objects.bulk_update(instances, fields=list(touched_fields))

        recompute_group_ids.discard(None)
        if recompute_group_ids:
            groups = list(WorkAreaGroup.objects.filter(pk__in=recompute_group_ids))
            for group in groups:
                group.update_centroid(commit=False)
            WorkAreaGroup.objects.bulk_update(groups, ["centroid"])

        for instance in needs_visit_status_update:
            if instance.id in plan.previous:
                # Saved with its new worker in its HQ chunk, which sends it to HQ; a failed
                # chunk keeps the old status.
                instance.status = instance.recalculated_status()
            else:
                instance.update_status()

        if needs_hq_resync:
            bulk_create_or_update_cases_by_work_areas(needs_hq_resync, opportunity)

        if plan.to_assign:
            # Side-channeled on the serializer instance: ListSerializer.save() only returns
            # instances, so this is how the view recovers failed_ids/skipped counts.
            self.assign_result = save_work_area_assignments(opportunity, plan, user)

        if to_unassign:
            result = unassign_work_areas_for_opportunity(opportunity, [wa.id for wa in to_unassign], user)
            # See assign_result above: same side-channel, for the unassign path.
            self.unassign_result = result
            unassigned_ids = set(result["unassigned_ids"])
            for wa in to_unassign:
                if wa.id in unassigned_ids:
                    wa.opportunity_access = None
                    wa.status = WorkAreaStatus.UNASSIGNED

        return instances


class WorkAreaBulkUpdateSerializer(serializers.ModelSerializer):
    id = serializers.PrimaryKeyRelatedField(queryset=WorkArea.objects.none())
    centroid = LonLatPointField(required=False)
    boundary = WKTPolygonField(required=False)
    work_area_group = serializers.PrimaryKeyRelatedField(
        queryset=WorkAreaGroup.objects.none(),
        required=False,
        allow_null=True,
    )
    opportunity_access = serializers.PrimaryKeyRelatedField(
        queryset=OpportunityAccess.objects.none(),
        required=False,
        allow_null=True,
    )

    class Meta:
        model = WorkArea
        list_serializer_class = WorkAreaBulkUpdateListSerializer
        fields = [
            "id",
            "work_area_group",
            "opportunity_access",
            "expected_visit_count",
            "target_population",
            "centroid",
            "boundary",
            "case_properties",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        opportunity = self.context["view"].opportunity

        self.fields["id"].queryset = WorkArea.objects.filter(opportunity=opportunity).select_related("work_area_group")
        self.fields["work_area_group"].queryset = WorkAreaGroup.objects.filter(opportunity=opportunity)
        self.fields["opportunity_access"].queryset = OpportunityAccess.objects.filter(opportunity=opportunity)

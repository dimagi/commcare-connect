import copy
import csv
import io
import logging
import uuid
from collections import defaultdict
from dataclasses import dataclass
from functools import partial

from django.core.exceptions import ImproperlyConfigured
from django.core.files.storage import storages
from django.db import transaction
from django.db.models import Count, F, Q
from django.http import FileResponse, JsonResponse, StreamingHttpResponse
from django.utils.translation import gettext_lazy as _
from drf_spectacular.utils import extend_schema, inline_serializer
from oauth2_provider.contrib.rest_framework.permissions import TokenHasScope
from rest_framework import serializers, status
from rest_framework.exceptions import NotFound
from rest_framework.generics import GenericAPIView, ListCreateAPIView, RetrieveAPIView, get_object_or_404
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.versioning import AcceptHeaderVersioning
from rest_framework.views import APIView
from waffle import flag_is_active

from commcare_connect.audit.models import AuditReport, AuditReportEntry
from commcare_connect.data_export.const import (
    APP_TYPE_BOTH,
    APP_TYPE_DELIVER,
    APP_TYPE_LEARN,
    ATTACHMENT_FIELDS,
    DELIVER_APP_KEY,
    LEARN_APP_KEY,
    VALID_APP_TYPES,
)
from commcare_connect.data_export.pagination import IdKeysetPagination
from commcare_connect.data_export.serializer import (
    AssessmentDataSerializer,
    AssignedTaskCreateSerializer,
    AssignedTaskDataSerializer,
    AuditReportDataSerializer,
    AuditReportEntryDataSerializer,
    CompletedModuleDataSerializer,
    CompletedWorkDataSerializer,
    ImplementationAreaDataSerializer,
    InvoiceDataSerializer,
    InvoiceDataV2Serializer,
    InvoiceDetailSerializer,
    LabsRecordDataSerializer,
    LLOEntityDataSerializer,
    OpportunityAccessCheckSerializer,
    OpportunityDataExportSerializer,
    OpportunitySerializer,
    OpportunityUserDataSerializer,
    OrganizationDataExportSerializer,
    PaymentDataSerializer,
    ProgramDataExportSerializer,
    TaskTypeDataSerializer,
    UserVisitDataSerializer,
    UserVisitDataWithAttachmentsSerializer,
    WorkAreaBulkUpdateSerializer,
    WorkAreaDataSerializer,
    WorkAreaGroupDataSerializer,
    WorkAreaGroupWriteSerializer,
)
from commcare_connect.flags.flag_names import MICROPLANNING
from commcare_connect.microplanning.models import ImplementationArea, WorkArea, WorkAreaGroup
from commcare_connect.microplanning.tasks import ImplementationAreaCSVImporter, WorkAreaCSVImporter
from commcare_connect.opportunity.exceptions import TaskAlreadyAssignedError
from commcare_connect.opportunity.models import (
    Assessment,
    AssignedTask,
    AudioAttachment,
    BlobMeta,
    CompletedModule,
    CompletedWork,
    LabsRecord,
    Opportunity,
    OpportunityAccess,
    Payment,
    PaymentInvoice,
    TaskType,
    UserVisit,
)
from commcare_connect.opportunity.utils.invoice_line_items import get_invoice_line_items
from commcare_connect.organization.models import Organization, UserOrganizationMembership
from commcare_connect.program.models import Program
from commcare_connect.program.utils import orgs_ids_with_admin_access_to_opportunity
from commcare_connect.users.models import User
from commcare_connect.utils.commcarehq_api import CommCareHQAPIException, get_app_structure
from commcare_connect.utils.file import EchoWriter
from commcare_connect.utils.itertools import batched
from commcare_connect.utils.oauth_tokens import TokenRefreshError
from commcare_connect.utils.ocs_api import OcsApiError
from commcare_connect.utils.permission_const import ALL_ORG_ACCESS, LLO_ENTITY_INTERNAL_ACCESS
from commcare_connect.utils.security_log import log_data_export, log_denied_as_not_found

STREAM_CHUNK_SIZE = 2000
BULK_MAX_ITEMS = 100  # JSON bulk-update: per-item FK validation + possible HQ sync/notification
CSV_IMPORT_MAX_ROWS = 500  # CSV bulk-create: closer to raw bulk_create, cheaper per row
logger = logging.getLogger(__name__)


class BaseDataExportView(APIView):
    permission_classes = [IsAuthenticated, TokenHasScope]
    required_scopes = ["export"]

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        if request.method == "GET" and response.status_code < 400:
            log_data_export(type(self).__name__)
        return response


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
        self.opportunity = _get_opportunity_or_404(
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
            log_denied_as_not_found()
            raise NotFound()


class OpportunityPMView(OpportunityPermissionMixin, BaseDataWriteView):
    def check_opportunity_permission(self, user):
        super().check_opportunity_permission(user)
        if not user_is_opportunity_pm(user, self.opportunity):
            log_denied_as_not_found()
            raise NotFound()


class MicroplanningFlagRequiredMixin:
    def check_opportunity_permission(self, user):
        if not hasattr(super(), "check_opportunity_permission"):
            raise ImproperlyConfigured(
                "MicroplanningFlagRequiredMixin must be combined with OpportunityPermissionMixin "
                "listed after it in the class bases."
            )
        super().check_opportunity_permission(user)
        # flag_is_active() reads request.opportunity for opportunity-scoped flags; these
        # API views aren't behind OrganizationMiddleware, so it's never set otherwise.
        self.request.opportunity = self.opportunity
        if not flag_is_active(self.request, MICROPLANNING):
            raise NotFound("Microplanning flag is not enabled for this opportunity.")


class BulkListMixin:
    """Forces list input and caps batch size, so an unbounded payload can't blow up memory
    or DB pressure. DRF's ListSerializer already supports `max_length` natively. Shared by
    bulk-create and bulk-update views."""

    def get_serializer(self, *args, **kwargs):
        kwargs["many"] = True
        kwargs["max_length"] = BULK_MAX_ITEMS
        return super().get_serializer(*args, **kwargs)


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


def _accessible_opportunities(user):
    return Opportunity.objects.filter(
        Q(organization__memberships__user=user)
        | Q(supervising_organization__memberships__user=user)
        | Q(program__organization__memberships__user=user)
        | Q(program__funder__memberships__user=user),
    ).distinct()


def _get_opportunity_or_404(user, opp_id):
    return _get_accessible_or_404(_accessible_opportunities(user), opp_id)


def _get_accessible_or_404(accessible, object_id):
    """The object with this ID among those the caller may see, or NotFound. If it exists they were refused,
    which is logged; if it does not, nothing was. The caller cannot tell the two apart."""
    try:
        return accessible.get(id=object_id)
    except accessible.model.DoesNotExist:
        if accessible.model.objects.filter(id=object_id).exists():
            log_denied_as_not_found()
        raise NotFound()


@dataclass(frozen=True)
class ScopedAttachment:
    """A stored attachment the caller is allowed to read, from either attachment model."""

    blob_id: str
    name: str
    content_type: str | None


def _get_scoped_attachment(request, opportunity):
    """Resolve the ``blob_id`` query param to an attachment of a visit in ``opportunity``.

    Attachments live in one of two models: images and other form attachments are ``BlobMeta``
    rows keyed by the form they came from, while audio is an ``AudioAttachment`` row keyed by
    the visit (see ``_save_attachment`` in ``opportunity.tasks``). ``blob_id`` is unique across
    both, so the caller needs to know only the id, not which model holds it.
    """
    blob_id = request.query_params["blob_id"]
    blob_meta = BlobMeta.objects.filter(blob_id=blob_id).first()
    if blob_meta is not None:
        # A form with several deliver units creates one UserVisit per unit, all sharing the xform_id.
        if not UserVisit.objects.filter(xform_id=blob_meta.parent_id, opportunity=opportunity).exists():
            raise NotFound()
        return ScopedAttachment(blob_meta.blob_id, blob_meta.name, blob_meta.content_type)

    audio = AudioAttachment.objects.filter(blob_id=blob_id, user_visit__opportunity=opportunity).first()
    if audio is None:
        raise NotFound()
    return ScopedAttachment(audio.blob_id, audio.name, audio.content_type)


def _get_program_or_404(user, program_id):
    return _get_accessible_or_404(Program.objects.filter(organization__memberships__user=user).distinct(), program_id)


def _get_org_or_404(user, org_id):
    return _get_accessible_or_404(Organization.objects.filter(memberships__user=user).distinct(), org_id)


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


class SingleOpportunityDataView(RetrieveAPIView, BaseDataExportView):
    serializer_class = OpportunitySerializer

    def get_object(self):
        return _get_opportunity_or_404(self.request.user, self.kwargs.get("opp_id"))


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
            _accessible_opportunities(request.user).filter(id__in=requested_ids).values_list("id", flat=True)
        )
        return Response({"opportunities": {str(opp_id): opp_id in accessible_ids for opp_id in requested_ids}})


class OpportunityScopedDataView(OpportunityDataExportView, BaseDataExportListView):
    pass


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


class UserVisitDataView(OpportunityScopedDataView):
    serializer_class = UserVisitDataSerializer

    def _requested_attachments(self):
        """The attachment lists the caller opted into, as ``?images=true`` / ``?audio=true``."""
        return [field for field in ATTACHMENT_FIELDS if self.request.query_params.get(field, "").lower() == "true"]

    def get_serializer_class(self, *args, **kwargs):
        attachments = self._requested_attachments()
        if not attachments:
            return UserVisitDataSerializer
        # The view instantiates serializers itself (with and without many=True), so the
        # requested fields are bound here rather than passed through serializer context.
        return partial(UserVisitDataWithAttachmentsSerializer, include=attachments)

    def get_queryset(self, request, opp_id):
        return (
            UserVisit.objects.filter(opportunity=self.opportunity)
            .annotate(username=F("user__username"))
            .select_related("user")
        )

    def post_paginate(self, page):
        self._prefetch_attachments(page, self._requested_attachments())

    def get_data_generator(self, *args, **kwargs):
        serializer_class = self.get_serializer_class()
        # .fields, not .get_fields(): the serializer drops the attachment fields the caller
        # did not ask for, and only the bound .fields reflects that.
        fieldnames = serializer_class().fields.keys()
        writer = csv.DictWriter(EchoWriter(), fieldnames=fieldnames)
        yield writer.writeheader()

        queryset = self.get_queryset(*args, **kwargs)
        attachments = self._requested_attachments()
        visits = queryset.iterator(chunk_size=STREAM_CHUNK_SIZE)

        if not attachments:
            for visit in visits:
                yield writer.writerow(serializer_class(visit).data)
            return

        # Attachments are fetched a batch at a time so each batch costs one query per
        # attachment type instead of one per row.
        for batch in batched(visits, STREAM_CHUNK_SIZE):
            self._prefetch_attachments(batch, attachments)
            for visit in batch:
                yield writer.writerow(serializer_class(visit).data)

    def _prefetch_attachments(self, visits, attachments):
        if "images" in attachments:
            self._prefetch_images(visits)
        if "audio" in attachments:
            self._prefetch_audio(visits)

    def _prefetch_images(self, visits):
        xform_ids = [v.xform_id for v in visits]
        blobs_by_parent = defaultdict(list)
        for blob in BlobMeta.objects.filter(parent_id__in=xform_ids, content_type__startswith="image/"):
            blobs_by_parent[blob.parent_id].append(blob)
        for visit in visits:
            visit._prefetched_images = blobs_by_parent.get(visit.xform_id, [])

    def _prefetch_audio(self, visits):
        # Audio hangs off the visit, not the form, so it is grouped by visit id rather than
        # by xform_id the way images are.
        audio_by_visit = defaultdict(list)
        for attachment in AudioAttachment.objects.filter(user_visit_id__in=[v.pk for v in visits]):
            audio_by_visit[attachment.user_visit_id].append(attachment)
        for visit in visits:
            visit._prefetched_audio = audio_by_visit.get(visit.pk, [])


class CompletedWorkDataView(OpportunityScopedDataView):
    serializer_class = CompletedWorkDataSerializer

    def get_queryset(self, request, opp_id):
        return (
            CompletedWork.objects.filter(opportunity_access__opportunity=self.opportunity)
            .annotate(
                username=F("opportunity_access__user__username"),
                opportunity_id=F("opportunity_access__opportunity_id"),
            )
            .select_related("opportunity_access")
        )


class PaymentDataView(OpportunityScopedDataView):
    serializer_class = PaymentDataSerializer

    def get_queryset(self, request, opp_id):
        return Payment.objects.filter(
            Q(opportunity_access__opportunity=self.opportunity) | Q(invoice__opportunity=self.opportunity)
        ).annotate(
            username=F("opportunity_access__user__username"),
            opportunity_id=F("opportunity_access__opportunity_id"),
        )


class InvoiceDataView(OpportunityScopedDataView):
    def get_serializer_class(self, *args, **kwargs):
        if self.request.version == "2.0":
            return InvoiceDataV2Serializer
        return InvoiceDataSerializer

    @extend_schema(
        description=(
            "v1.0: Returns CSV text StreamingHttpResponse, one row per invoice. v2.0: Returns paginated JSON "
            "with 'next' and 'results', with the invoice's id, status, period and exchange rate."
        ),
        responses=InvoiceDataV2Serializer,
    )
    def get(self, *args, **kwargs):
        return super().get(*args, **kwargs)

    def get_queryset(self, request, opp_id):
        return PaymentInvoice.objects.filter(opportunity=self.opportunity).select_related("exchange_rate")


class InvoiceDetailDataView(OpportunityDataExportView, RetrieveAPIView):
    """One invoice with its line items, the rows the invoice review page shows."""

    serializer_class = InvoiceDetailSerializer

    # The invoice list view also resolves to "..._invoice_retrieve", so name this one.
    @extend_schema(operation_id="export_opportunity_invoice_detail")
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_object(self):
        invoice = get_object_or_404(
            PaymentInvoice.objects.select_related("exchange_rate"),
            opportunity=self.opportunity,
            payment_invoice_id=self.kwargs["invoice_id"],
        )
        invoice.line_items = get_invoice_line_items(invoice)
        return invoice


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


class LabsRecordDataView(BaseDataExportView, ListCreateAPIView):
    serializer_class = LabsRecordDataSerializer

    def _check_get_permissions(self, request):
        params = request.query_params
        if params.get("opportunity_id"):
            opp_id = params.get("opportunity_id")
            self.opportunity = _get_opportunity_or_404(request.user, opp_id)
        elif params.get("program_id"):
            program_id = params.get("program_id")
            self.program = _get_program_or_404(request.user, program_id)
        elif params.get("organization_id"):
            org_id = params.get("organization_id")
            self.organization = _get_org_or_404(request.user, org_id)
        else:
            self.public = True

    def _check_edit_permissions(self, request):
        data = request.data
        many = isinstance(data, list)
        if not many:
            data = [data]
        self.data = data
        opps = set()
        orgs = set()
        programs = set()
        for item in self.data:
            if item.get("opportunity_id"):
                opps.add(item["opportunity_id"])
            if item.get("program_id"):
                programs.add(item["program_id"])
            if item.get("organization_id"):
                orgs.add(item["organization_id"])
            if not any(item.get(k) for k in ("opportunity_id", "program_id", "organization_id")) and item.get("id"):
                # No explicit scope provided — resolve ownership from the existing record so that a
                # bare {"id": N} cannot bypass the ownership check and target any record by raw PK.
                try:
                    record = LabsRecord.objects.get(pk=item["id"])
                except LabsRecord.DoesNotExist:
                    raise NotFound()
                if record.opportunity_id:
                    opps.add(record.opportunity_id)
                elif record.program_id:
                    programs.add(record.program_id)
                elif record.organization_id:
                    orgs.add(record.organization_id)
        for opp_id in opps:
            _get_opportunity_or_404(request.user, opp_id)
        for program_id in programs:
            _get_program_or_404(request.user, program_id)
        for org_id in orgs:
            _get_org_or_404(request.user, org_id)

    def check_permissions(self, request):
        super().check_permissions(request)
        if request.method == "GET":
            self._check_get_permissions(request)
        elif request.method in ["POST", "DELETE"]:
            self._check_edit_permissions(request)

    def get_queryset(self):
        filters = {}
        query_params = self.request.query_params.copy()
        for key, value in query_params.items():
            filters[key] = value
        queryset = LabsRecord.objects.filter(**filters)
        if hasattr(self, "public"):
            queryset = queryset.filter(public=self.public)
        if hasattr(self, "opportunity"):
            queryset = queryset.filter(opportunity=self.opportunity)
        if hasattr(self, "program"):
            queryset = queryset.filter(program=self.program)
        if hasattr(self, "organization"):
            queryset = queryset.filter(organization=self.organization)
        queryset = queryset.annotate(
            username=F("user__username"),
        )
        return queryset

    def create(self, request, *args, **kwargs):
        # Handles upsert (update or create) for LabsRecord via JSON data

        instances = []
        for item in self.data:
            item = item.copy()
            username = item.pop("username", None)
            user = None
            if username:
                user = User.objects.get(username=username)
                item["user"] = user
            pk = item.pop("id", None)
            obj, created = LabsRecord.objects.update_or_create(defaults=item, **{"id": pk})
            instances.append(obj)
        serializer = self.get_serializer(instances, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def delete(self, request, *args, **kwargs):
        ids = [item["id"] for item in self.data]
        user = request.user
        accessible_ids = (
            LabsRecord.objects.filter(
                Q(opportunity__organization__memberships__user=user)
                | Q(opportunity__program__organization__memberships__user=user)
                | Q(program__organization__memberships__user=user)
                | Q(organization__memberships__user=user)
                | Q(opportunity__isnull=True, program__isnull=True, organization__isnull=True),
                pk__in=ids,
            )
            .distinct()
            .values_list("pk", flat=True)
        )
        LabsRecord.objects.filter(pk__in=accessible_ids).delete()
        return Response(status=status.HTTP_200_OK)


class AttachmentView(OpportunityDataExportView):
    """Streams one attachment of a visit in this opportunity — image, audio or any other
    attachment the form carried — identified by the ``blob_id`` the visit export reports."""

    def get(self, request, *args, **kwargs):
        scoped = _get_scoped_attachment(request, self.opportunity)
        attachment = storages["default"].open(scoped.blob_id)
        return FileResponse(attachment, filename=scoped.name, content_type=scoped.content_type)


# Signed URLs are consumed by a follow-up request made immediately after issuance.
ATTACHMENT_SIGNED_URL_EXPIRY = 60 * 10  # seconds (10 minutes)


def _default_storage_supports_signed_urls():
    """True when the default storage is S3-backed and can produce a portable signed URL.

    django-storages is a production-only dependency, so it may be absent entirely; when it
    is, there is no S3 backend and therefore no portable URL.
    """
    try:
        from storages.backends.s3boto3 import S3Boto3Storage
    except ImportError:
        return False
    return isinstance(storages["default"], S3Boto3Storage)


def _get_attachment_signed_url(blob_id, expire=ATTACHMENT_SIGNED_URL_EXPIRY):
    """Return a pre-signed GET URL for ``blob_id`` in the default (S3) storage.

    Caller must guard with ``_default_storage_supports_signed_urls()`` first.
    """
    # Create a storage handler which allows pre-authed url's, retaining the existing
    # config of the default handler.
    signed_storage = copy.copy(storages["default"])
    signed_storage.querystring_auth = True
    return signed_storage.url(blob_id, expire=expire, http_method="GET")


class AttachmentSignedUrlView(OpportunityDataExportView):
    def get(self, request, *args, **kwargs):
        scoped = _get_scoped_attachment(request, self.opportunity)
        if not _default_storage_supports_signed_urls():
            return Response(status=status.HTTP_501_NOT_IMPLEMENTED)
        return Response({"attachment_signed_url": _get_attachment_signed_url(scoped.blob_id)})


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

        result = {LEARN_APP_KEY: None, DELIVER_APP_KEY: None}

        try:
            if app_type in (APP_TYPE_LEARN, APP_TYPE_BOTH) and self.opportunity.learn_app:
                result[LEARN_APP_KEY] = get_app_structure(self.opportunity.api_key, self.opportunity.learn_app)

            if app_type in (APP_TYPE_DELIVER, APP_TYPE_BOTH) and self.opportunity.deliver_app:
                result[DELIVER_APP_KEY] = get_app_structure(self.opportunity.api_key, self.opportunity.deliver_app)
        except CommCareHQAPIException:
            return Response(
                {"error": "Failed to fetch app structure from CommCare HQ."},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return Response(result)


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
            .prefetch_related("paymentunit_set", "opportunityverificationflags")
        )


class TaskTypeDataView(OpportunityDataExportView, BaseDataExportListViewV2):
    serializer_class = TaskTypeDataSerializer

    def get_queryset(self, *args, **kwargs):
        # Same set the create-task UI offers. Task types made before TaskType.opportunity
        # existed have it NULL, so filtering on it would hide them.
        return TaskType.objects.filter(app=self.opportunity.deliver_app)


class AuditReportDataView(OpportunityDataExportView, BaseDataExportListViewV2):
    serializer_class = AuditReportDataSerializer

    def get_queryset(self, *args, **kwargs):
        return AuditReport.objects.filter(opportunity=self.opportunity).select_related("completed_by")


class AuditReportEntryDataView(OpportunityDataExportView, BaseDataExportListViewV2):
    serializer_class = AuditReportEntryDataSerializer

    def get_queryset(self, *args, **kwargs):
        qs = AuditReportEntry.objects.filter(
            audit_report__opportunity=self.opportunity,
        ).select_related("audit_report", "opportunity_access__user")

        audit_report_id = self.request.query_params.get("audit_report_id")
        if audit_report_id:
            try:
                parsed_uuid = uuid.UUID(audit_report_id)
            except ValueError:
                raise serializers.ValidationError({"audit_report_id": "Must be a valid UUID."})
            qs = qs.filter(audit_report__audit_report_id=parsed_uuid)
        return qs


class AssignedTaskDataView(OpportunityDataExportView, BaseDataExportListViewV2):
    serializer_class = AssignedTaskDataSerializer

    def get_queryset(self, *args, **kwargs):
        return AssignedTask.objects.filter(opportunity_access__opportunity=self.opportunity).select_related(
            "task_type", "opportunity_access__user"
        )


class AssignedTaskCreateView(OpportunityPMView, GenericAPIView):
    """Assigns a task to a worker, as the Create Task button does. PM admins only, like that button."""

    serializer_class = AssignedTaskCreateSerializer

    @extend_schema(responses={201: AssignedTaskDataSerializer})
    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            assigned_task = serializer.save()
        except TaskAlreadyAssignedError:
            return Response(
                {"error": _("This task type is already assigned to this worker.")},
                status=status.HTTP_409_CONFLICT,
            )
        except TokenRefreshError:
            return Response(
                {"error": _("Your Open Chat Studio connection has expired. Reconnect it in Connect and try again.")},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except CommCareHQAPIException:
            logger.exception("HQ update failed assigning a task on opportunity %s", self.opportunity.id)
            return Response(
                {"error": _("Task creation failed: could not update CommCare HQ. Please try again.")},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        except OcsApiError:
            logger.exception("Failed to start the OCS session for a task on opportunity %s", self.opportunity.id)
            return Response(
                {"error": _("Task creation failed: could not start the chatbot session. Please try again.")},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        return Response(AssignedTaskDataSerializer(assigned_task).data, status=status.HTTP_201_CREATED)


class WorkAreaGroupDataView(OpportunityDataExportView, BaseDataExportListViewV2):
    serializer_class = WorkAreaGroupDataSerializer

    def get_queryset(self, *args, **kwargs):
        return WorkAreaGroup.objects.filter(opportunity=self.opportunity)


class WorkAreaDataView(OpportunityDataExportView, BaseDataExportListViewV2):
    serializer_class = WorkAreaDataSerializer

    def get_queryset(self, *args, **kwargs):
        return WorkArea.objects.filter(opportunity=self.opportunity).select_related("work_area_group")


class ImplementationAreaDataView(OpportunityDataExportView, BaseDataExportListViewV2):
    serializer_class = ImplementationAreaDataSerializer

    def get_queryset(self, *args, **kwargs):
        return ImplementationArea.objects.filter(opportunity=self.opportunity)


class LLOEntityDataView(BaseDataExportListViewV2):
    """Exports organization profiles. Kept under the `llo_entity` name for existing consumers."""

    serializer_class = LLOEntityDataSerializer

    def check_permissions(self, request):
        super().check_permissions(request)
        if not request.user.has_perm(LLO_ENTITY_INTERNAL_ACCESS):
            raise NotFound

    def get_queryset(self, *args, **kwargs):
        return Organization.objects.prefetch_related("countries", "primary_sectors", "members")


class WorkAreaGroupWriteView(MicroplanningFlagRequiredMixin, OpportunityAdminView, APIView):
    """Upsert: creates a WorkAreaGroup when the payload has no `id`, updates the matching
    one (scoped to this opportunity)"""

    def post(self, request, *args, **kwargs):
        pk = request.data.get("id")
        instance = None
        if pk:
            try:
                instance = WorkAreaGroup.objects.get(pk=pk, opportunity=self.opportunity)
            except WorkAreaGroup.DoesNotExist:
                raise NotFound()

        serializer = WorkAreaGroupWriteSerializer(
            instance, data=request.data, partial=bool(instance), context={"view": self}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK if instance else status.HTTP_201_CREATED)


class WorkAreaBulkUpdateView(MicroplanningFlagRequiredMixin, OpportunityAdminView, BulkListMixin, GenericAPIView):
    http_method_names = ["patch", "options"]
    serializer_class = WorkAreaBulkUpdateSerializer

    def patch(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        assigning_access = any("opportunity_access" in item for item in serializer.validated_data)
        if assigning_access and not user_is_opportunity_pm(request.user, self.opportunity):
            raise NotFound()

        try:
            serializer.save()
        except CommCareHQAPIException:
            transaction.set_rollback(True)
            logger.exception("Failed to bulk sync work areas to HQ for opportunity %s", self.opportunity.id)
            return Response(
                {
                    "error": _(
                        "Failed to sync with CommCare HQ. Please try again, and if the issue persists, contact us."
                    )
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )

        assign_result = getattr(serializer, "assign_result", None)
        if assign_result and assign_result["failed_ids"]:
            return Response(
                {
                    "error": _("Failed to sync %(count)d work area(s) with CommCare HQ. Please try again.")
                    % {"count": len(assign_result["failed_ids"])}
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )

        unassign_result = getattr(serializer, "unassign_result", None)
        if unassign_result:
            return Response(
                {
                    "results": serializer.data,
                    "unassign_skipped": unassign_result["skipped"],
                    "unassign_failed_ids": unassign_result["failed_ids"],
                }
            )
        return Response(serializer.data)


class CSVImporterBulkCreateView(APIView):
    csv_importer_class = None
    item_name = "items"

    def get_fieldnames(self):
        return list(self.csv_importer_class.HEADERS.values())

    def row_from_item(self, item):
        raise NotImplementedError

    def items_to_csv(self, items):
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=self.get_fieldnames())
        writer.writeheader()
        for item in items:
            writer.writerow(self.row_from_item(item))
        buffer.seek(0)
        return buffer

    def post(self, request, *args, **kwargs):
        items = request.data
        if not isinstance(items, list):
            return Response(
                {"error": _("Expected a list of %(name)s.") % {"name": self.item_name}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(items) > CSV_IMPORT_MAX_ROWS:
            return Response(
                {"error": _("Ensure this list has no more than %(max)d elements.") % {"max": CSV_IMPORT_MAX_ROWS}},
                status=status.HTTP_400_BAD_REQUEST,
            )

        csv_source = self.items_to_csv(items)
        result = self.csv_importer_class(self.opportunity.id, csv_source).run()

        if "errors" in result:
            return Response({"errors": list(result["errors"].keys())}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_201_CREATED)


class WorkAreaBulkCreateView(MicroplanningFlagRequiredMixin, OpportunityAdminView, CSVImporterBulkCreateView):
    csv_importer_class = WorkAreaCSVImporter
    item_name = "Work Areas"

    def get_fieldnames(self):
        return [
            *WorkAreaCSVImporter.HEADERS.values(),
            WorkAreaCSVImporter.GROUP_NAME_HEADER,
            WorkAreaCSVImporter.OPTIONAL_HEADERS["implementation_area"],
        ]

    def row_from_item(self, item):
        return {
            "Area Slug": item.get("slug", ""),
            "Ward": item.get("ward", ""),
            "Centroid": item.get("centroid", ""),
            "Boundary": item.get("boundary", ""),
            "Building Count": item.get("building_count", 0),
            "Expected Visit Count": item.get("expected_visit_count", 0),
            "Target Population": item.get("target_population", 0),
            "LGA": item.get("lga", ""),
            "State": item.get("state", ""),
            "Work Area Group Name": item.get("work_area_group_name", ""),
            "Implementation Area": item.get("implementation_area_name", ""),
        }


class ImplementationAreaBulkCreateView(
    MicroplanningFlagRequiredMixin, OpportunityAdminView, CSVImporterBulkCreateView
):
    csv_importer_class = ImplementationAreaCSVImporter
    item_name = "Implementation Areas"

    def row_from_item(self, item):
        return {
            "Implementation Area Name": item.get("name", ""),
            "Centroid": item.get("centroid", ""),
            "Boundary": item.get("boundary", ""),
        }

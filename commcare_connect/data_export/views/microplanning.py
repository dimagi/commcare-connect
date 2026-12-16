import csv
import io
import logging

from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils.translation import gettext_lazy as _
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response
from rest_framework.views import APIView
from waffle import flag_is_active

from commcare_connect.data_export.serializer import (
    ImplementationAreaDataSerializer,
    WorkAreaBulkUpdateSerializer,
    WorkAreaDataSerializer,
    WorkAreaGroupDataSerializer,
    WorkAreaGroupWriteSerializer,
)
from commcare_connect.data_export.views.base import (
    BaseDataExportListViewV2,
    OpportunityAdminView,
    OpportunityDataExportView,
)
from commcare_connect.flags.flag_names import MICROPLANNING
from commcare_connect.microplanning.exceptions import WorkAreasNotReassignable
from commcare_connect.microplanning.models import ImplementationArea, WorkArea, WorkAreaGroup
from commcare_connect.microplanning.tasks import ImplementationAreaCSVImporter, WorkAreaCSVImporter
from commcare_connect.program.utils import user_is_managing_org_admin
from commcare_connect.utils.commcarehq_api import CommCareHQAPIException

BULK_MAX_ITEMS = 100  # JSON bulk-update: per-item FK validation + possible HQ sync/notification
CSV_IMPORT_MAX_ROWS = 500  # CSV bulk-create: closer to raw bulk_create, cheaper per row
logger = logging.getLogger(__name__)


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
        if assigning_access and not user_is_managing_org_admin(request.user, self.opportunity):
            raise NotFound()

        try:
            serializer.save()
        except WorkAreasNotReassignable as e:
            # Raised before the serializer writes anything, so there is nothing to roll back.
            return Response(e.response_data(), status=status.HTTP_400_BAD_REQUEST)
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

        return self._saved_response(serializer)

    def _saved_response(self, serializer):
        """The response once the update is saved, reporting any work areas HQ failed to sync."""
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

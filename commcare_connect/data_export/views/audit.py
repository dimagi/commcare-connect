import uuid

from rest_framework import serializers

from commcare_connect.audit.models import AuditReport, AuditReportEntry
from commcare_connect.data_export.serializer import (
    AuditReportDataSerializer,
    AuditReportEntryDataSerializer,
)
from commcare_connect.data_export.views.base import (
    BaseDataExportListViewV2,
    OpportunityDataExportView,
)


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

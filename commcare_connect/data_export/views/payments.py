from django.db.models import F, Q
from drf_spectacular.utils import extend_schema
from rest_framework.generics import RetrieveAPIView, get_object_or_404

from commcare_connect.data_export.serializer import (
    CompletedWorkDataSerializer,
    InvoiceDataSerializer,
    InvoiceDataV2Serializer,
    InvoiceDetailSerializer,
    PaymentDataSerializer,
)
from commcare_connect.data_export.views.base import (
    OpportunityDataExportView,
    OpportunityScopedDataView,
)
from commcare_connect.opportunity.models import (
    CompletedWork,
    Payment,
    PaymentInvoice,
)
from commcare_connect.opportunity.utils.invoice_line_items import get_invoice_line_items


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
